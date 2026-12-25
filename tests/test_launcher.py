"""The launcher window's logic, its command line and the report opening, with every native_* boundary replaced."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import cast
import unittest
from unittest.mock import Mock, patch

import billing
import core
import launcher
import model_setup
import recording_pipeline
import scribe as app
import telegram_video
from tests import LAUNCHER_NATIVES, partial_options

URL = "https://youtu.be/FLoC0dhY4u4"
POST = "https://t.me/CHANNEL/123"
CHROME = launcher.BROWSERS[0]


def choice(**values):
    base = {"mode": "file", "file": "", "url": "", "judge": False, "cookies": False, "browser": "",
            "download_only": False}
    return cast(launcher.Choice, {**base, **values})


class BrowserTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def installed(self, *names):
        return lambda browser: browser.name in names

    def test_default_browser_comes_first_then_the_table_order(self):
        installed = self.installed("chrome", "firefox", "safari")
        for default, first in (("/Applications/Firefox.app", "firefox"), ("/Applications/Velja.app", "chrome"),
                               (None, "chrome")):
            with self.subTest(default=default):
                choices = launcher.browser_choices("darwin", self.home, installed, default)
                self.assertEqual(choices[0]["value"], first)
                self.assertEqual({c["value"] for c in choices}, {"chrome", "firefox", "safari"})
                self.assertEqual(choices[0]["label"].endswith("(default browser)"), first == "firefox")
        self.assertEqual(launcher.browser_choices("darwin", self.home, self.installed(), "/Applications/Safari.app"), [])

    def test_linux_matches_the_desktop_entry_including_snap_names(self):
        installed = self.installed("chrome", "brave", "firefox")
        for entry, first in (("brave-browser.desktop", "brave"), ("firefox_firefox.desktop\n", "firefox"),
                             ("google-chrome.desktop", "chrome"), ("org.gnome.Epiphany.desktop", "chrome")):
            with self.subTest(entry=entry):
                self.assertEqual(launcher.browser_choices("linux", self.home, installed, entry)[0]["value"], first)

    def test_chromium_browser_names_its_last_used_profile(self):
        for system, root in (("darwin", self.home / "Library/Application Support/Google/Chrome"),
                             ("linux", self.home / ".config/google-chrome")):
            (root / "Profile 1").mkdir(parents=True)
            cases = [({"profile": {"last_used": "Profile 1"}}, "chrome:Profile 1", "Chrome, Profile 1"),
                     ({"profile": {"last_used": "Default"}}, "chrome", "Chrome"),
                     ({"profile": {"last_used": "Profile 9"}}, "chrome", "Chrome"),
                     ({"profile": {"last_used": "a:b"}}, "chrome", "Chrome"),
                     ({"profile": ["unexpected"]}, "chrome", "Chrome"), ("not json", "chrome", "Chrome")]
            for content, value, label in cases:
                with self.subTest(system=system, content=content):
                    (root / "Local State").write_text(content if isinstance(content, str) else json.dumps(content))
                    self.assertEqual(launcher.browser_choices(system, self.home, self.installed("chrome"), None),
                                     [{"value": value, "label": label}])

    def test_every_browser_is_one_yt_dlp_accepts(self):
        accepted = {"brave", "chrome", "chromium", "edge", "firefox", "opera", "safari", "vivaldi", "whale"}
        self.assertLessEqual({browser.name for browser in launcher.BROWSERS}, accepted)


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.video = self.root / "talk ' $(x).MP4"
        self.video.write_bytes(b"video")
        self.browsers: list[launcher.BrowserChoice] = [{"value": "chrome:Profile 1", "label": "Chrome, Profile 1"}]

    def test_hints_match_the_command_line_rules(self):
        cases = [(choice(), launcher.FILE_MISSING), (choice(file=str(self.root / "notes.txt")), launcher.FILE_TYPE),
                 (choice(file=str(self.root / "missing.mkv")), "File not found"), (choice(file=str(self.video)), ""),
                 (choice(mode="youtube"), launcher.URL_MISSING), (choice(mode="youtube", url="  "), launcher.URL_MISSING),
                 (choice(mode="youtube", url="https://example.com/watch?v=FLoC0dhY4u4"), launcher.URL_INVALID),
                 (choice(mode="youtube", url="https://www.youtube.com/playlist?list=PL1"), launcher.URL_INVALID),
                 (choice(mode="youtube", url=" youtu.be/FLoC0dhY4u4 "), ""),
                 (choice(mode="youtube", url=URL, cookies=True, browser="netscape"), launcher.BROWSER_MISSING),
                 (choice(mode="youtube", url=URL, cookies=True, browser="chrome:Profile 1"), "")]
        for value, expected in cases:
            with self.subTest(value=value):
                error = launcher.choice_error(value, self.browsers)
                self.assertTrue(error.startswith(expected) if expected else not error, error)

    def test_arguments_always_save_to_the_data_folder(self):
        data = self.root / "data"
        self.assertEqual(launcher.scribe_arguments(choice(file=str(self.video), judge=True, cookies=True, browser="x"), data),
                         ["-f", str(self.video), "--judge", "--output-dir", str(data)])
        self.assertEqual(launcher.scribe_arguments(choice(mode="youtube", url="youtu.be/FLoC0dhY4u4"), data),
                         ["--youtube", URL, "--output-dir", str(data)])
        self.assertEqual(launcher.scribe_arguments(choice(mode="youtube", url=URL, judge=True, cookies=True,
                                                          browser="chrome:Profile 1"), data),
                         ["--youtube", URL, "--cookies-from-browser", "chrome:Profile 1", "--judge", "--output-dir", str(data)])

    def test_page_options_are_narrowed(self):
        self.assertEqual(launcher.read_choice({"mode": "youtube", "url": URL, "judge": True}),
                         choice(mode="youtube", url=URL, judge=True))
        for value in (None, [], {"mode": "folder"}, {"mode": "file", "file": 3}, {"mode": "file", "judge": "yes"},
                      {"mode": "telegram", "download_only": "yes"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                launcher.read_choice(value)

    def test_filled_in_source_opens_its_tab_with_the_hint_run_would_show(self):
        data = self.root / "data"
        empty = launcher.initial_state(None, None, data, [])
        self.assertEqual((empty["mode"], empty["file"], empty["url"], empty["error"]), ("file", None, "", ""))
        self.assertEqual(empty["data_dir"], str(data))
        state = launcher.initial_state(str(self.video), None, data, [])
        self.assertEqual(state["file"], {"path": str(self.video), "name": self.video.name, "size": 5})
        self.assertEqual(state["error"], "")
        state = launcher.initial_state(str(self.root / "notes.txt"), None, data, [])
        self.assertEqual((state["file"] or {}).get("size"), None)
        self.assertEqual(state["error"], launcher.FILE_TYPE)
        state = launcher.initial_state(None, "https://example.com/x", data, [])
        self.assertEqual((state["mode"], state["url"], state["error"]), ("youtube", "https://example.com/x", launcher.URL_INVALID))

    def test_notice_gives_the_model_download_size_until_the_models_are_in_place(self):
        self.assertEqual(launcher.models_notice(0), "")
        self.assertEqual(launcher.models_notice(3_380_000_000), "The first run downloads about 3.4 GB of speech models.")
        self.assertIn("about 110 MB of", launcher.models_notice(110_000_000))
        self.assertIn("about 1 MB of", launcher.models_notice(1))
        data = self.root / "data"
        self.assertEqual(launcher.initial_state(None, None, data, [])["notice"], "")
        self.assertIn("3.4 GB", launcher.initial_state(None, None, data, [], 3_380_000_000)["notice"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.video = self.root / "talk.webm"
        self.video.write_bytes(b"video")
        self.api = launcher.Api(launcher.initial_state(None, None, self.root / "data", []))
        self.close, self.choose = Mock(), Mock(return_value=str(self.video))
        self.api._attach(self.close, self.choose)

    def test_run_with_a_problem_keeps_the_window_open(self):
        self.assertEqual(self.api.run({"mode": "file"}), {"error": launcher.FILE_MISSING})
        self.assertEqual(self.api.run("unexpected"), {"error": "The window sent no options."})
        self.close.assert_not_called()
        self.assertIsNone(self.api._result())

    def test_run_closes_the_window_with_the_arguments(self):
        self.assertEqual(self.api.run({"mode": "file", "file": str(self.video), "judge": True}), {})
        self.close.assert_called_once()
        self.assertEqual(self.api._result(), ["-f", str(self.video), "--judge", "--output-dir", str(self.root / "data")])

    def test_a_telegram_post_is_processed_or_only_downloaded(self):
        output = ["--output-dir", str(self.root / "data")]
        private = "https://t.me/c/1234567890/7/123?single"
        for options, expected in (({"url": POST}, ["--tg-video", POST]),
                                  ({"url": " t.me/CHANNEL/123 "}, ["--tg-video", POST]),
                                  ({"url": private, "judge": True}, ["--tg-video", private, "--judge"]),
                                  ({"url": POST, "download_only": True}, ["--tg-video-download", POST]),
                                  ({"url": POST, "download_only": True, "judge": True}, ["--tg-video-download", POST])):
            with self.subTest(options=options):
                self.assertEqual(self.api.run({"mode": "telegram", **options}), {})
                self.assertEqual(self.api._result(), [*expected, *output])

    def test_only_download_only_starts_ticked(self):
        page = launcher.PAGE.read_text(encoding="utf-8")
        self.assertIn('<input type="checkbox" id="download-only" checked>', page)
        self.assertIn('<input type="checkbox" id="judge">', page)

    def test_download_only_belongs_to_the_telegram_tab(self):
        self.assertEqual(self.api.run({"mode": "youtube", "url": URL, "judge": True, "download_only": True}), {})
        self.assertEqual(self.api._result(), ["--youtube", URL, "--judge", "--output-dir", str(self.root / "data")])

    def test_a_wrong_telegram_link_keeps_the_window_open_with_a_hint(self):
        missing = "Enter a Telegram post link first."
        invitation = "This is an invitation. Copy the link of a post instead."
        invalid = "That doesn't look like a Telegram post link."
        for url, hint in (("", missing), ("  ", missing), ("https://t.me/+INVITATION", invitation),
                          ("t.me/joinchat/INVITATION", invitation), ("https://t.me/CHANNEL", invalid),
                          ("https://t.me/CHANNEL/123?comment=4", invalid), ("https://example.com/+INVITATION", invalid),
                          ("tg://resolve?domain=CHANNEL&post=123", invalid), (URL, invalid)):
            for download_only in (False, True):
                with self.subTest(url=url, download_only=download_only):
                    self.assertEqual(self.api.run({"mode": "telegram", "url": url, "download_only": download_only}),
                                     {"error": hint})
        self.close.assert_not_called()
        self.assertIsNone(self.api._result())

    def test_the_window_tells_whether_a_telegram_session_is_saved(self):
        with patch.object(telegram_video, "SESSION", self.root / "telegram"), \
                patch.object(launcher, "native_telegram_line", LAUNCHER_NATIVES["native_telegram_line"]):
            self.assertEqual(self.api.state()["telegram"], "Not signed in · a QR code may appear in the terminal")
            self.assertFalse(telegram_video.SESSION.exists(), "looking must not create the folder")
            telegram_video.SESSION.mkdir()
            (telegram_video.SESSION / telegram_video.SIGNED_IN).touch()
            self.assertEqual(self.api.state()["telegram"], "Signed in to Telegram")

    def test_cancel_closes_without_arguments(self):
        self.api.cancel()
        self.close.assert_called_once()
        self.assertIsNone(self.api._result())

    def test_choose_file_starts_in_the_current_folder_or_movies(self):
        self.assertEqual(self.api.choose_file(str(self.video)), launcher.file_info(str(self.video)))
        self.choose.assert_called_with(str(self.root))
        with patch.object(Path, "home", return_value=self.root):
            self.api.choose_file()
        self.choose.assert_called_with(str(self.root))
        self.choose.return_value = None
        self.assertIsNone(self.api.choose_file())

    def test_the_page_sees_only_its_api(self):
        public = {name for name in dir(self.api) if not name.startswith("_")}
        self.assertEqual(public, {"state", "choose_file", "run", "cancel"})


class BillingLineTests(unittest.TestCase):
    def test_the_window_shows_what_pays_from_local_facts_only(self):
        native = LAUNCHER_NATIVES["native_billing_line"]
        plan = ("Pays with ChatGPT plan · a***@example.com", False)
        key = ("Pays with API key · per request", False)
        unset = ("Payment is not set up · run ./scribe.sh --setup", True)
        record = cast(billing.Credentials, {"client_id": "issued", "access_token": "access", "refresh_token": "refresh",
                                            "expires_in": 3600, "saved_at": 0, "email": "alice@example.com"})
        cases = [({"SCRIBE_BILLING": "chatgpt-plan"}, record, plan),
                 ({"SCRIBE_BILLING": "chatgpt-plan", "OPENAI_API_KEY": "sk-test"}, None, unset),
                 ({"SCRIBE_BILLING": "api-key", "OPENAI_API_KEY": "sk-test"}, record, key),
                 ({"OPENAI_API_KEY": "sk-test"}, None, key),
                 ({"OPENAI_API_KEY": "PASTE_API_KEY_HERE"}, None, unset),
                 ({"SCRIBE_BILLING": "none", "OPENAI_API_KEY": "sk-test"}, record, unset),
                 ({}, None, unset)]
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(billing, "CREDENTIALS", Path(temporary) / "chatgpt.json"), \
                patch.object(billing, "http_json", side_effect=AssertionError("Network forbidden")), \
                patch.object(launcher, "native_billing_line", native):
            for environment, saved, expected in cases:
                with self.subTest(environment=environment, signed_in=saved is not None), \
                        patch.dict(os.environ, environment, clear=True):
                    billing.CREDENTIALS.unlink(missing_ok=True)
                    if saved is not None:
                        billing.save_credentials(saved)
                    api = launcher.Api(launcher.initial_state(None, None, Path(temporary), []))
                    self.assertEqual(api.state()["billing"], {"text": expected[0], "warning": expected[1]})
                    # The console line of a run describes the same payer.
                    console = billing.console_line()
                    self.assertEqual(console == "Billing: not set up · run ./scribe.sh --setup", expected[1])
                    self.assertEqual(expected[0].removeprefix("Pays with ").split(" · ")[0] in console, not expected[1])

    def test_the_page_shows_the_line_under_the_destination_and_never_blocks_run(self):
        page = launcher.PAGE.read_text(encoding="utf-8")
        self.assertLess(page.index('id="dest"'), page.index('id="billing"'), "the line sits under Saves to")
        self.assertLess(page.index('id="billing"'), page.index('class="status"'))
        self.assertIn("showBilling(state.billing)", page)
        self.assertNotIn('$("run").disabled', page)


class RunTests(unittest.TestCase):
    """launcher.run from the window's answer to the console window."""

    notice = ""  # what the window showed in the last start()

    def start(self, options, outcome="started", missing=0):
        def show(api):
            self.notice = api.state()["notice"]
            if options is not None:
                self.assertEqual(api.run(options), {})

        with patch.object(model_setup, "missing_download_size", side_effect=[missing]) as size, \
                patch.object(launcher, "native_browser_installed", return_value=False), \
                patch.object(launcher, "native_default_browser", return_value=None), \
                patch.object(launcher, "native_show_window", side_effect=show), \
                patch.object(launcher, "native_open_console", return_value=outcome) as console, \
                patch.object(launcher, "native_run_here", return_value=5) as here, \
                patch.object(launcher, "native_exit") as leave, \
                patch.object(core, "say") as say:
            status = launcher.run(url=URL)
        leave.assert_called_once_with(status)
        size.assert_called_once_with(core.APP_DATA / "models", transcription_model=core.DEFAULT_TRANSCRIPTION_MODEL)
        return status, console, here, "\n".join(str(call.args[0]) for call in say.call_args_list)

    def test_cancel_starts_nothing(self):
        status, console, _, output = self.start(None)
        self.assertEqual(status, 0)
        console.assert_not_called()
        self.assertIn("Cancelled.", output)

    def test_window_shows_the_notice_only_while_default_models_are_missing(self):
        self.start(None)
        self.assertEqual(self.notice, "")
        self.start(None, missing=3_380_000_000)
        self.assertIn("3.4 GB", self.notice)
        # A manifest or platform problem belongs to the run, not to the window.
        status, _, _, _ = self.start(None, missing=core.AppError("models-manifest.json is missing"))
        self.assertEqual((status, self.notice), (0, ""))

    def test_run_prints_and_starts_the_command_from_the_scribe_folder(self):
        status, console, here, output = self.start({"mode": "youtube", "url": URL, "judge": True})
        self.assertEqual(status, 0)
        line = console.call_args.args[0]
        self.assertIn(line, output)
        self.assertTrue(line.startswith(f"cd {core.APP_DIR} && {core.APP_DIR / 'scribe.sh'} --youtube {URL} --judge"))
        self.assertTrue(line.endswith(f"--output-dir {core.APP_DATA}"))
        here.assert_not_called()

    def test_without_a_terminal_the_run_continues_here(self):
        status, console, here, output = self.start({"mode": "youtube", "url": URL}, outcome="unavailable")
        self.assertEqual(status, 5)
        here.assert_called_once_with(console.call_args.args[0])

    def test_a_console_failure_is_reported(self):
        status, _, here, output = self.start({"mode": "youtube", "url": URL}, outcome="Cannot open a Terminal window: (-1743).")
        self.assertEqual(status, 1)
        self.assertIn("-1743", output)
        here.assert_not_called()


class ConsoleTests(unittest.TestCase):
    def test_console_line_keeps_every_argument_literal(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "Scribe ' \" $(touch INJECTED) ; app"
            app_dir.mkdir()
            captured = Path(tmp) / "captured.json"
            script = app_dir / "scribe.sh"
            script.write_text('#!/bin/bash\nprintf "%s\\n" "$PWD" "$@" > "$CAPTURED"\n')
            script.chmod(0o755)
            arguments = ["-f", "/videos/a ' b $(touch INJECTED).mkv", "--output-dir", str(app_dir / "data")]
            line = launcher.console_command(arguments, app_dir)
            subprocess.run(["/bin/bash", "-c", line], check=True, cwd=tmp, env={**os.environ, "CAPTURED": str(captured)})
            self.assertEqual(captured.read_text().splitlines(), [str(app_dir), *arguments])
            self.assertEqual(list(Path(tmp).rglob("INJECTED")), [])

    def test_linux_terminal_prefers_terminal_then_the_known_list(self):
        def which(*found):
            return lambda name: f"/usr/bin/{name}" if name in found else None
        self.assertEqual(launcher.linux_terminal({"TERMINAL": "kitty --single-instance"}, which("kitty", "xterm")),
                         ["kitty", "--single-instance"])
        self.assertEqual(launcher.linux_terminal({"TERMINAL": "missing"}, which("konsole", "xterm")), ["/usr/bin/konsole"])
        self.assertEqual(launcher.linux_terminal({}, which("xterm", "x-terminal-emulator")), ["/usr/bin/x-terminal-emulator"])
        self.assertIsNone(launcher.linux_terminal({}, which()))

    def test_linux_terminal_command_keeps_the_window_open(self):
        for terminal, separator in (("/usr/bin/gnome-terminal", "--"), ("/usr/bin/xfce4-terminal", "-x"),
                                    ("/usr/bin/konsole", "-e"), ("/usr/bin/x-terminal-emulator", "-e"), ("xterm", "-e")):
            with self.subTest(terminal=terminal):
                command = launcher.linux_terminal_command([terminal], "cd /app && /app/scribe.sh")
                self.assertEqual(command[:5], [terminal, separator, "/bin/bash", "-c", command[4]])
                self.assertTrue(command[4].startswith("cd /app && /app/scribe.sh; "))
                self.assertIn("read -r _", command[4])

    def test_native_console_on_linux_starts_a_detached_terminal_or_reports_none(self):
        native = LAUNCHER_NATIVES["native_open_console"]
        with patch.object(launcher, "current_system", return_value="linux"), patch.dict(os.environ, {"TERMINAL": ""}), \
                patch.object(launcher.shutil, "which", side_effect=lambda name: "/usr/bin/xterm" if name == "xterm" else None), \
                patch.object(launcher.subprocess, "Popen") as popen:
            self.assertEqual(native("cd /app && /app/scribe.sh"), "started")
            self.assertEqual(popen.call_args.args[0][:2], ["/usr/bin/xterm", "-e"])
            self.assertTrue(popen.call_args.kwargs["start_new_session"])
            self.assertEqual(popen.call_args.kwargs["stdout"], subprocess.DEVNULL)
        with patch.object(launcher, "current_system", return_value="linux"), patch.dict(os.environ, {"TERMINAL": ""}), \
                patch.object(launcher.shutil, "which", return_value=None), patch.object(launcher.subprocess, "Popen") as popen:
            self.assertEqual(native("line"), "unavailable")
            popen.assert_not_called()

    def test_native_console_on_macos_uses_terminal_and_reports_a_denial(self):
        native = LAUNCHER_NATIVES["native_open_console"]
        with patch.object(launcher, "current_system", return_value="darwin"), \
                patch.object(launcher.subprocess, "run") as run:
            self.assertEqual(native("cd /app && /app/scribe.sh"), "started")
            self.assertEqual(run.call_args.args[0], ["/usr/bin/osascript", "-", "cd /app && /app/scribe.sh"])
            self.assertIn('tell application "Terminal"', run.call_args.kwargs["input"])
            run.side_effect = subprocess.CalledProcessError(1, "osascript", stderr="Not authorized (-1743)\n")
            self.assertEqual(native("line"), "Cannot open a Terminal window: Not authorized (-1743).")


class ReportOpeningTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "meeting.mkv"
        self.source.write_bytes(b"recording")
        self.summary = self.root / "meeting.summary.html"
        self.judge = self.root / "meeting.judge.html"

    def test_existing_reports_open_and_missing_ones_are_no_error(self):
        args = partial_options(output_dir=self.root, judge=True)
        with patch.object(launcher, "native_open_reports", return_value=True) as native:
            recording_pipeline.open_reports([self.source], args)
            native.assert_not_called()
            self.summary.write_text("summary")
            recording_pipeline.open_reports([self.source], args)
            native.assert_called_with([self.summary])
            self.judge.write_text("judge")
            recording_pipeline.open_reports([self.source], args)
            native.assert_called_with([self.summary, self.judge])
            recording_pipeline.open_reports([self.source], partial_options(output_dir=self.root, judge=False))
            native.assert_called_with([self.summary])

    def test_reports_that_cannot_open_are_printed(self):
        self.summary.write_text("summary")
        with patch.object(launcher, "native_open_reports", return_value=False), patch.object(core, "say") as say:
            recording_pipeline.open_reports([self.source], partial_options(output_dir=self.root, judge=False))
        self.assertIn(str(self.summary), say.call_args.args[0])

    def test_file_runs_open_reports_only_after_success(self):
        self.summary.write_text("summary")
        for status, opened in ((0, True), (1, False)):
            with self.subTest(status=status), patch.object(core, "load_env"), \
                    patch.object(recording_pipeline, "process_files", return_value=status), \
                    patch.object(launcher, "native_open_reports", return_value=True) as native:
                self.assertEqual(app.main(["-f", str(self.source), "--output-dir", str(self.root)]), status)
                self.assertEqual(native.called, opened)

    def test_batch_processing_alone_never_opens_reports(self):
        """recording_monitor calls process_files directly, so --monitor-dir opens nothing."""
        self.summary.write_text("summary")
        (self.root / "meeting.log.md").write_text("log")
        args = partial_options(output_dir=self.root, judge=False, force=False, summary_only=False)
        with patch.object(launcher, "native_open_reports") as native:
            self.assertEqual(recording_pipeline.process_files([self.source], args), 0)
        native.assert_not_called()

    def test_native_open_reports_uses_the_https_handler_on_macos(self):
        native = LAUNCHER_NATIVES["native_open_reports"]
        reports = [self.summary, self.judge]
        with patch.object(launcher, "current_system", return_value="darwin"), \
                patch.object(launcher, "native_default_browser", return_value="/Applications/Velja.app"), \
                patch.object(launcher.subprocess, "run") as run:
            self.assertTrue(native(reports))
            self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-a", "/Applications/Velja.app", *map(str, reports)])
            run.side_effect = OSError("no open")
            self.assertFalse(native(reports))
        with patch.object(launcher, "current_system", return_value="darwin"), \
                patch.object(launcher, "native_default_browser", return_value=None), \
                patch.object(launcher.subprocess, "run") as run:
            self.assertFalse(native(reports))
            run.assert_not_called()

    def test_native_open_reports_uses_webbrowser_elsewhere(self):
        native = LAUNCHER_NATIVES["native_open_reports"]
        with patch.object(launcher, "current_system", return_value="linux"), \
                patch.object(launcher.webbrowser, "open", return_value=True) as browser:
            self.assertTrue(native([self.summary, self.judge]))
        self.assertEqual([call.args[0] for call in browser.call_args_list], [self.summary.as_uri(), self.judge.as_uri()])

    def test_native_default_browser_asks_the_system(self):
        native = LAUNCHER_NATIVES["native_default_browser"]
        for system, command in (("darwin", "/usr/bin/osascript"), ("linux", "xdg-settings")):
            with self.subTest(system=system), patch.object(launcher, "current_system", return_value=system), \
                    patch.object(launcher.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, "answer\n", "")
                self.assertEqual(native(), "answer")
                self.assertEqual(run.call_args.args[0][0], command)
                run.side_effect = FileNotFoundError(command)
                self.assertIsNone(native())


class CommandLineTests(unittest.TestCase):
    def main(self, argv):
        with patch.object(core, "load_env"), patch.object(launcher, "run", return_value=0) as run, \
                patch.object(recording_pipeline, "process_files", return_value=0) as process:
            status = app.main(argv)
        return status, run, process

    def test_no_arguments_and_ui_open_the_window(self):
        for argv in ([], ["--ui"]):
            with self.subTest(argv=argv):
                status, run, process = self.main(argv)
                self.assertEqual(status, 0)
                run.assert_called_once_with(file=None, url=None)
                process.assert_not_called()

    def test_ui_fills_in_one_source_without_checking_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "data").mkdir()
            (root / "data/talk.mkv").write_bytes(b"x")
            with patch.object(Path, "cwd", return_value=root), patch.object(Path, "home", return_value=root):
                for argv, expected in ((["--ui", "-f", "talk.mkv"], {"file": str(root / "data/talk.mkv"), "url": None}),
                                       (["--ui", "-f", "notes.txt"], {"file": str(root / "notes.txt"), "url": None}),
                                       (["-f", "/abs/x.mkv", "--ui"], {"file": "/abs/x.mkv", "url": None}),
                                       (["--ui", "--youtube", "not a link"], {"file": None, "url": "not a link"})):
                    with self.subTest(argv=argv):
                        status, run, _ = self.main(argv)
                        self.assertEqual(status, 0)
                        run.assert_called_once_with(**expected)

    def test_ui_rejects_any_other_option(self):
        for argv in (["--ui", "--judge"], ["--ui", "--youtube", URL, "--cookies-from-browser", "brave"],
                     ["--ui", "-f", "a.mkv", "-f", "b.mkv"], ["--ui", "--offline"], ["--ui", "--monitor-dir"],
                     ["--ui", "--output-dir", "x"], ["--ui", "--setup"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as caught:
                self.main(argv)
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("--ui", stderr.getvalue())

    def test_options_without_a_source_are_an_error(self):
        for argv in (["--force"], ["--judge"], ["--offline"], ["--summary-only"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as caught:
                self.main(argv)
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("Choose a source", stderr.getvalue())
            self.assertIn("without arguments", stderr.getvalue())

    def test_the_folder_scan_is_gone(self):
        with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
            self.main(["--input-dir", "."])
        self.assertIn("unrecognized arguments: --input-dir", stderr.getvalue())

    def test_show_prompt_needs_no_source(self):
        with patch.object(core, "say"):
            status, run, process = self.main(["--show-prompt"])
        self.assertEqual(status, 0)
        run.assert_not_called()
        process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
