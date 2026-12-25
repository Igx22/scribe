"""Telegram videos through a sign-in: the TDL program, the session and the download with it.

A stand-in for TDL (tests/tdl_stand_in.py) is installed from a made-up release archive and runs as a
real child process; the terminal is a pseudo-terminal of the test.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import select
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
import termios
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error

import core
import media_input
import recording_pipeline
import scribe as app
import telegram_video
import tests
from tests import test_telegram_video

PRIVATE = "https://t.me/c/1234567890/123"
PUBLIC = "https://t.me/Example_Talks/123"
VIDEO = test_telegram_video.VIDEO
WAITING = "Another Scribe run is using the Telegram session. Waiting until it ends"
PROGRAM = f"#!{sys.executable} -IBS\n" + Path(__file__).with_name("tdl_stand_in.py").read_text(encoding="utf-8")
# What must never reach the console, which is copied to a log file.
SECRETS = ("QR-CODE", "█", "correct horse", "alice_account", "secret chat", "Alice & Bob")


# Lets a program given with -c import Scribe's modules.
SOURCES = f"import sys; sys.dont_write_bytecode = True; sys.path.insert(0, {str(core.SOURCE_DIR)!r})"


def box(kind, content=b""):
    """One box of an MP4 file: its length, its kind and its content."""
    return (8 + len(content)).to_bytes(4, "big") + kind + content


def mp4(*tracks, brand=b"isom"):
    """The outline of an MP4 file with tracks of these kinds; the word "vide" in its data means nothing."""
    return box(b"ftyp", brand + bytes(4)) + box(b"mdat", VIDEO) + box(b"moov", b"".join(
        box(b"trak", box(b"mdia", box(b"hdlr", bytes(8) + kind + bytes(12)))) for kind in tracks))


def release():
    """A TDL release archive whose program is the stand-in."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        for member, content in (("LICENSE", "AGPL"), ("../escape", "never unpacked"), ("tdl", PROGRAM)):
            info = tarfile.TarInfo(member)
            info.size = len(content.encode())
            tar.addfile(info, io.BytesIO(content.encode()))
    return archive.getvalue()


class Terminal:
    """A pseudo-terminal on which a person answers the password question."""

    def __init__(self, password):
        self.master, self.slave = os.openpty()
        self.password = password
        self.screen = ""
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        answered = 0
        while not self.closed.is_set() or select.select([self.master], [], [], 0)[0]:
            if select.select([self.master], [], [], .02)[0]:
                try:
                    data = os.read(self.master, 65536)
                except OSError:  # Linux, after the last program on the terminal ended
                    return
                if not data:
                    return
                self.screen += data.decode(errors="replace")
            if self.screen.count("2FA Password") > answered:
                answered += 1
                os.write(self.master, self.password.encode() + b"\n")

    def close(self):
        self.closed.set()
        self.thread.join()
        os.close(self.master)
        os.close(self.slave)


class SessionCase(test_telegram_video.TelegramCase):
    terminal: Terminal
    installed: Path

    @classmethod
    def setUpClass(cls):
        """One installed TDL for the tests that are not about its installation: macOS checks each new program for 0.2 s."""
        super().setUpClass()
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.installed = Path(folder.name) / "tdl"
        cls.installed.write_text(PROGRAM, encoding="utf-8")
        cls.installed.chmod(0o755)

    def setUp(self):
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.session = root / "config" / "telegram"
        self.programs = root / "data" / "tdl"
        self.control = root / "control"
        self.control.mkdir()
        (self.control / "video").write_bytes(VIDEO)
        self.plan(login="ok", password="", chats="ok", download="ok", name="Alice talks.mp4", lists_needed=1, pause=0,
                  stubborn=False)
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123", link=False))
        self.archive = release()
        # A test run started in the background ignores Ctrl+C, which some tests send.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.releases = []

        def download_release(url):
            self.releases.append(url)
            return self.archive

        self.replace(patch.object(telegram_video, "SESSION", self.session), patch.object(telegram_video, "TDL_FOLDER", self.programs),
                     patch.object(telegram_video, "download_release", download_release),
                     patch.dict(telegram_video.TDL_RELEASES, {
                         platform: (file, hashlib.sha256(self.archive).hexdigest())
                         for platform, (file, _) in telegram_video.TDL_RELEASES.items()}))

    def plan(self, **changes):
        """What the stand-in plays from now on."""
        path = self.control / "plan.json"
        saved = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**saved, **changes}))

    def calls(self, command=None):
        """The starts of TDL so far, or those of one command."""
        path = self.control / "calls.jsonl"
        calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [call for call in calls if command is None or call["arguments"][0] == command]

    def open_terminal(self, password="correct horse", *, installed=True):
        """Give the runs of this test a terminal, as in a console window, and by default an installed TDL."""
        if installed and not self.programs.exists():
            self.programs.mkdir(parents=True)
            os.link(self.installed, self.programs / f"tdl-{telegram_video.TDL_VERSION}")
        terminal = self.terminal = Terminal(password)
        self.addCleanup(terminal.close)
        self.replace(patch.object(telegram_video, "open_terminal", lambda: os.dup(terminal.slave)))

    def save_session(self, **state):
        """What TDL keeps in its database."""
        database = self.session / ".tdl/data/default"
        database.parent.mkdir(parents=True, exist_ok=True)
        database.write_text(json.dumps(state))

    def signed_in(self):
        """The files that an earlier run with a sign-in leaves, and a terminal for another one."""
        self.open_terminal()
        self.save_session(authorized=True, lists=1)
        (self.session / telegram_video.SIGNED_IN).touch()

    def commands(self):
        return [call["arguments"][0] for call in self.calls()]

    def until(self, happened):
        deadline = time.monotonic() + 20
        while not happened():
            self.assertLess(time.monotonic(), deadline, "waited in vain")
            time.sleep(.005)

    def assert_nothing_left(self, printed):
        """No video, no scratch folder, and no secret of the run in the output folder or in what it printed."""
        self.assertEqual(self.videos(), [])
        self.assertEqual([path for path in (self.output / ".scribe-telegram").iterdir() if path.is_dir()], [])
        saved = [f"{path.name}\n{path.read_text(errors='replace') if path.is_file() else ''}" for path in self.output.rglob("*")]
        for secret in SECRETS:
            for text in (printed, *saved):
                self.assertNotIn(secret, text)

    def tdl_pid(self):
        """The process of a stand-in that waits for the test."""
        path = self.control / "pid"
        self.until(lambda: path.exists() and path.read_text())
        return int(path.read_text())

    def assert_tdl_is_gone(self, pid):
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        with (self.session / ".tdl/data/default").open() as database:
            fcntl.flock(database, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def worker(self, *setup):
        """The source of a program that runs --tg-video-download as a process of its own, with the replacements of these tests."""
        archive = self.control / "release.tar.gz"
        archive.write_bytes(self.archive)
        return "\n".join((f"""{SOURCES}
import hashlib, os, signal
from pathlib import Path
import core, media_input, scribe, telegram_video
archive = Path({str(archive)!r}).read_bytes()
telegram_video.SESSION, telegram_video.TDL_FOLDER = Path({str(self.session)!r}), Path({str(self.programs)!r})
telegram_video.download_release = lambda url: archive
telegram_video.TDL_RELEASES = {{core.platform_id(): ("tdl.tar.gz", hashlib.sha256(archive).hexdigest())}}
core.load_env = lambda: None
media_input.verify_video = lambda path, duration=None: True""", *setup,
            f"""raise SystemExit(scribe.main(["--tg-video-download", {PRIVATE!r}, "--output-dir", {str(self.output)!r}]))"""))


class SignInTests(SessionCase):
    def test_private_video_is_downloaded_after_a_sign_in_and_later_ones_need_none(self):
        self.open_terminal(installed=False)
        self.plan(password="correct horse")
        code, out, err = self.download(PRIVATE)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.videos(), ["Alice talks [1234567890-123].mp4"])
        self.assertEqual((self.output / self.videos()[0]).read_bytes(), VIDEO)
        self.assertEqual(self.commands(), ["login", "chat", "dl"])
        self.assertEqual(self.download("https://t.me/c/1234567890/124")[0], 0)
        self.assertEqual(self.commands(), ["login", "chat", "dl", "dl"])
        self.assertEqual(len(self.releases), 1)
        self.assertEqual(self.requests, [])

    def test_scribe_explains_the_access_before_the_code_and_logs_only_the_outcome(self):
        self.open_terminal()
        self.plan(password="correct horse")
        code, out, err = self.download(PRIVATE)
        self.assertEqual(code, 0)
        time.sleep(.05)
        screen = " ".join(self.terminal.screen.split())
        explanation, _, code_and_later = screen.partition("QR-CODE")
        for expected in ("full access to your Telegram account", str(self.session), "requests the list of your chats",
                         "Settings > Devices", "as Telegram Desktop, not as Scribe", "renews itself until you scan it; Ctrl+C cancels"):
            self.assertIn(expected, explanation)
        self.assertIn("2FA Password", code_and_later)
        self.assertNotIn("secret chat", screen)
        self.assertIn("private channel. Downloading the video needs a Telegram sign-in.", out)
        self.assertEqual(out.count("Signed in to Telegram."), 1)
        for secret in SECRETS:
            self.assertNotIn(secret, out + err)

    def test_public_video_the_web_page_does_not_offer_is_downloaded_after_a_sign_in(self):
        self.open_terminal()
        code, out, err = self.download(PUBLIC)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("public web page does not offer this video", out)
        self.assertEqual([url.partition("?")[0] for url in self.requests], [PUBLIC.lower()])
        self.assertEqual(self.videos(), ["Alice talks [example_talks-123].mp4"])

    def test_small_public_video_needs_neither_a_sign_in_nor_tdl(self):
        self.open_terminal(installed=False)
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        self.assertEqual(self.download(PUBLIC)[0], 0)
        self.assertEqual((self.releases, self.calls()), ([], []))

    def test_with_a_saved_session_the_web_page_is_not_asked(self):
        self.signed_in()
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        self.assertEqual(self.download(PUBLIC)[0], 0)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.commands(), ["dl"])

    def test_without_a_terminal_a_needed_sign_in_is_an_error_that_names_the_command(self):
        for url in (PUBLIC, PRIVATE):
            with self.subTest(url=url):
                code, _, err = self.download(url)
                self.assertEqual(code, 2)
                self.assertIn("this run has no terminal", err)
                command = shlex.split(err.splitlines()[-1])
                self.assertEqual(command, [str(core.APP_DIR / "scribe.sh"), "--tg-video-download", url.lower(),
                                           "--output-dir", str(self.output)])
        self.assertEqual((self.releases, self.calls()), ([], []))

    def test_a_sign_in_that_did_not_succeed_saves_nothing_and_restores_the_terminal(self):
        self.open_terminal(password="wrong password")
        settings = termios.tcgetattr(self.terminal.slave)
        for changes in ({"login": "not scanned"}, {"login": "ok", "password": "correct horse"},
                        {"login": "killed at the password"}):
            with self.subTest(changes=changes):
                self.plan(**changes)
                code, out, err = self.download(PRIVATE)
                self.assertEqual(code, 2)
                self.assertIn("The Telegram sign-in did not succeed", err)
                self.assertNotIn("Signed in", out)
                self.assertEqual(termios.tcgetattr(self.terminal.slave), settings)
                self.assertEqual(self.calls("dl"), [])
                self.assert_nothing_left(out + err)
        self.plan(login="ok", password="")
        self.assertEqual(self.download(PRIVATE)[0], 0)

    def test_ctrl_c_cancels_the_sign_in_although_tdl_reports_success(self):
        self.open_terminal()
        self.plan(login="cancelled")
        out = io.StringIO()
        with self.assertRaises(KeyboardInterrupt), redirect_stdout(out):
            app.main(["--tg-video-download", PRIVATE, "--output-dir", str(self.output)])
        self.assertIn("The Telegram sign-in was cancelled.", out.getvalue())
        self.assertFalse(telegram_video.signed_in())
        self.assertEqual(self.commands(), ["login"])
        self.assert_nothing_left(out.getvalue())

    def test_when_telegram_ended_the_session_one_new_sign_in_repeats_the_download(self):
        self.signed_in()
        for number, state in ((123, {}), (124, {"authorized": True, "lists": 1, "ends inside the file": True})):
            with self.subTest(state):
                self.save_session(**state)
                (self.control / "calls.jsonl").unlink(missing_ok=True)
                code, out, err = self.download(f"https://t.me/c/1234567890/{number}")
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Telegram no longer accepts the saved sign-in.", out)
                self.assertEqual(self.commands(), ["dl", "login", "chat", "dl"])
                self.assertIn(f"Alice talks [1234567890-{number}].mp4", self.videos())
                self.assertTrue(telegram_video.signed_in())

    def test_a_session_rejected_after_a_new_sign_in_is_an_error_and_never_a_loop(self):
        self.plan(download="session ended")
        self.open_terminal()
        for url, expected in ((PRIVATE, ["login", "chat", "dl"]), (PRIVATE, ["dl", "login", "chat", "dl"]),
                              (PUBLIC, ["dl", "login", "chat", "dl"])):
            with self.subTest(url=url, expected=expected):
                code, out, err = self.download(url)
                self.assertEqual(code, 2)
                self.assertIn("Telegram no longer accepts the saved sign-in", err)
                self.assertEqual(self.commands(), expected)
                self.assertFalse(telegram_video.signed_in())
                self.assert_nothing_left(out + err)
            self.signed_in()
            (self.control / "calls.jsonl").unlink()

    def test_a_rejected_session_leaves_a_small_public_video_to_the_web_page(self):
        self.signed_in()
        self.save_session()
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        code, out, err = self.download(PUBLIC)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Telegram no longer accepts the saved sign-in.", out)
        self.assertEqual(self.commands(), ["dl"])
        self.assertEqual(len(self.videos()), 1)
        self.assertFalse(telegram_video.signed_in())

    def test_a_rejected_session_asks_for_a_sign_in_only_after_the_web_page(self):
        self.signed_in()
        self.save_session()
        code, out, err = self.download(PUBLIC)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.requests), 1)
        self.assertLess(out.index("no longer accepts the saved sign-in"), out.index("public web page does not offer this video"))
        self.assertEqual(self.commands(), ["dl", "login", "chat", "dl"])

    def test_after_a_rejected_session_a_failed_web_download_never_asks_for_a_sign_in(self):
        self.signed_in()
        self.save_session()
        self.page = 429
        code, out, err = self.download(PUBLIC)
        self.assertEqual(code, 2)
        self.assertIn("HTTP 429", err)
        self.assertEqual(self.commands(), ["dl"])
        self.assert_nothing_left(out + err)

    def test_a_sign_in_of_another_run_during_the_web_download_is_used(self):
        self.signed_in()
        self.save_session()

        def other_run(post, scratch):
            with (self.session.parent / "telegram.lock").open() as lock:  # the session is free meanwhile
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertFalse(telegram_video.signed_in())
                self.save_session(authorized=True, lists=1)
                (self.session / telegram_video.SIGNED_IN).touch()

        with patch.object(telegram_video, "download_from_web", side_effect=other_run) as web:
            code, _, err = self.download(PUBLIC)
        self.assertEqual((code, err), (0, ""))
        web.assert_called_once()
        self.assertEqual(self.commands(), ["dl", "dl"])

    def test_without_a_terminal_a_rejected_session_is_an_error_that_names_the_command(self):
        self.signed_in()
        self.save_session()
        with patch.object(telegram_video, "open_terminal", lambda: None):
            code, out, err = self.download(PRIVATE)
        self.assertEqual(code, 2)
        self.assertIn("Telegram no longer accepts the saved sign-in.", err)
        self.assertIn("this run has no terminal", err)
        self.assertEqual(shlex.split(err.splitlines()[-1])[1:3], ["--tg-video-download", PRIVATE])
        self.assertEqual(self.commands(), ["dl"])
        self.assertFalse(telegram_video.signed_in())
        self.assert_nothing_left(out + err)

    def test_only_the_owner_can_read_the_session(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        self.signed_in()
        self.assertEqual(self.download(PRIVATE)[0], 0)
        paths = [self.session, *self.session.rglob("*")]
        self.assertIn(self.session / ".tdl/data/default", paths)
        for path in paths:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)
        self.assertEqual({call["umask"] for call in self.calls()}, {0o077})
        # The video itself is an ordinary file.
        self.assertEqual((self.output / self.videos()[0]).stat().st_mode & 0o777, 0o666)

    def test_tdl_gets_a_private_home_and_no_variable_of_scribe_or_of_the_users_own_tdl(self):
        self.open_terminal()
        with patch.dict(os.environ, {"TDL_STORAGE": "x", "TDL_NS": "x", "TDL_PROXY": "socks5://localhost:1", "GITHUB_TOKEN": "x",
                                     "OPENAI_API_KEY": "x"}):
            self.assertEqual(self.download(PRIVATE)[0], 0)
        login, chats, download = self.calls()
        for call in (login, chats, download):
            self.assertEqual(call["home"], str(self.session))
            self.assertIn("TDL_PROXY", call["environment"])
            self.assertFalse({"TDL_STORAGE", "TDL_NS", "GITHUB_TOKEN", "OPENAI_API_KEY"} & set(call["environment"]))
        # Only the sign-in has a terminal, and it stays in Scribe's session to be allowed to read it.
        self.assertEqual([(call["terminals"], call["own_session"]) for call in (login, chats, download)],
                         [([True] * 3, False), ([False] * 3, True), ([False] * 3, True)])
        self.assertFalse(login["marker"])

    def test_summary_only_never_signs_in_or_downloads(self):
        self.signed_in()
        code, _, err = self.run_scribe("--tg-video", PRIVATE, "--summary-only", "--output-dir", str(self.output))
        self.assertEqual(code, 2)
        self.assertIn("--summary-only needs a verified local Telegram download", err)
        self.assertEqual(self.calls(), [])

    def test_the_terminal_is_used_only_in_the_foreground(self):
        """The real open_terminal, in a session of its own with and without a controlling terminal."""
        program = f"""
import fcntl, os, sys, termios
sys.path.insert(0, {str(core.SOURCE_DIR)!r})
import telegram_video
if len(sys.argv) > 1:
    fcntl.ioctl(os.open(sys.argv[1], os.O_RDWR), termios.TIOCSCTTY, 0)
found = [telegram_video.open_terminal() is not None]
if os.fork() == 0:
    os.setpgid(0, 0)
    os._exit(telegram_video.open_terminal() is not None)
found.append(bool(os.waitstatus_to_exitcode(os.wait()[1])))
print(found)
"""
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        for arguments, expected in (([], "[False, False]"), ([os.ttyname(slave)], "[True, False]")):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-I", "-B", "-c", program, *arguments], start_new_session=True,
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
                self.assertEqual((result.stdout.strip(), result.stderr), (expected, ""))

    def test_the_console_log_of_a_real_terminal_run_holds_no_secret(self):
        """scribe.sh's way: the console logger mirrors the output of a worker that signs in on /dev/tty."""
        self.plan(password="correct horse")
        logs = self.control / "log"
        logger = f"""{SOURCES}
import fcntl, os, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
import console_log
raise SystemExit(console_log.mirror([sys.executable, "-I", "-B", "-c", {self.worker()!r}], console_log.DailyRunLog({str(logs)!r})))
"""
        self.open_terminal(installed=False)
        slave = self.terminal.slave
        result = subprocess.run([sys.executable, "-I", "-B", "-c", logger], stdin=slave, stdout=slave, stderr=slave,
                                start_new_session=True, timeout=60)
        log = "".join(path.read_text(encoding="utf-8") for path in logs.iterdir())
        self.assertEqual(result.returncode, 0, log)
        self.assertEqual(self.videos(), ["Alice talks [1234567890-123].mp4"])
        self.assertIn("Signed in to Telegram.", log)
        self.assertIn("QR-CODE", self.terminal.screen)
        self.assertNotIn("correct horse", self.terminal.screen)
        for secret in SECRETS:
            self.assertNotIn(secret, log)


class ParallelRunTests(SessionCase):
    def arguments(self, url):
        return ["--tg-video-download", url, "--output-dir", str(self.output)]

    def start(self, pool, url):
        return pool.submit(app.main, self.arguments(url))

    def test_a_second_run_waits_for_the_sign_in_of_the_first_and_uses_it(self):
        self.open_terminal()
        self.plan(login="scanned later")
        out = io.StringIO()
        with redirect_stdout(out), ThreadPoolExecutor(2) as pool:
            try:
                first = self.start(pool, PRIVATE)
                self.until(self.calls)
                second = self.start(pool, "https://t.me/c/1234567890/124")
                self.until(lambda: WAITING in out.getvalue() or second.done())
            finally:
                (self.control / "scanned").touch()
            self.assertEqual((first.result(), second.result()), (0, 0))
        self.assertEqual(out.getvalue().count(WAITING), 1)
        self.assertEqual(self.commands(), ["login", "chat", "dl", "dl"])
        self.assertEqual(self.videos(), ["Alice talks [1234567890-123].mp4", "Alice talks [1234567890-124].mp4"])

    def test_a_web_download_a_saved_video_and_processing_leave_the_session_to_other_runs(self):
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        with telegram_video.session_lock(), ThreadPoolExecutor(1) as pool:
            for expected in ("Saved Telegram video", "Reusing verified Telegram video"):
                out = io.StringIO()
                with redirect_stdout(out):
                    run = self.start(pool, PUBLIC)
                    self.until(lambda: run.done() or WAITING in out.getvalue())
                self.assertNotIn(WAITING, out.getvalue())
                self.assertIn(expected, out.getvalue())

        def process(sources, args):
            with patch.object(core, "say", side_effect=AssertionError("the run still holds the session")), telegram_video.session_lock():
                return 1

        self.signed_in()
        with patch.object(recording_pipeline, "process_files", side_effect=process) as processed, \
                patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "SCRIBE_BILLING": "api-key"}):
            code, _, err = self.run_scribe("--tg-video", PRIVATE, "--output-dir", str(self.output),
                                           "--transcription-model", "gpt-transcribe-online")
        self.assertEqual((code, err), (1, ""))
        processed.assert_called_once()

    def test_a_run_that_waited_for_a_session_rejected_meanwhile_says_so(self):
        self.signed_in()
        out = io.StringIO()
        with redirect_stdout(out), ThreadPoolExecutor(1) as pool, patch.object(telegram_video, "open_terminal", lambda: None):
            with telegram_video.session_lock():
                run = self.start(pool, PUBLIC)
                self.until(lambda: WAITING in out.getvalue() or run.done())
                (self.session / telegram_video.SIGNED_IN).unlink()
            with self.assertRaisesRegex(core.AppError, "this run has no terminal"):
                run.result()
        self.assertIn("no longer accepts the saved sign-in", out.getvalue())
        self.assertEqual((len(self.requests), self.calls()), (1, []))

    def test_ctrl_c_ends_the_wait(self):
        self.signed_in()
        out = io.StringIO()
        waiter = threading.get_ident()

        def interrupt():
            self.until(lambda: WAITING in out.getvalue())
            signal.pthread_kill(waiter, signal.SIGINT)

        with telegram_video.session_lock(), redirect_stdout(out), ThreadPoolExecutor(1) as pool:
            pool.submit(interrupt)
            with self.assertRaises(KeyboardInterrupt):
                app.main(self.arguments(PRIVATE))
        self.assert_nothing_left(out.getvalue())
        self.assertEqual(self.download(PRIVATE)[0], 0)


class TdlProgramTests(SessionCase):
    def test_a_wrong_checksum_unpacks_and_starts_nothing(self):
        self.open_terminal(installed=False)
        self.archive += b"changed"
        code, _, err = self.download(PRIVATE)
        self.assertEqual(code, 2)
        self.assertIn("does not match the checksum", err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.programs.exists())

    def test_the_pinned_release_of_the_platform_is_downloaded_and_only_its_program_kept(self):
        self.open_terminal(installed=False)
        for system, machine, file in (("Darwin", "arm64", "tdl_MacOS_arm64.tar.gz"), ("Linux", "x86_64", "tdl_Linux_64bit.tar.gz")):
            with self.subTest(system), patch.object(platform, "system", return_value=system), \
                    patch.object(platform, "machine", return_value=machine):
                self.assertEqual(self.download(PRIVATE)[0], 0)
                self.assertEqual(self.releases, [f"https://github.com/iyear/tdl/releases/download/v0.20.4/{file}"])
                program, = self.programs.rglob("*")
                self.assertTrue(os.access(program, os.X_OK))
                program.unlink()
                (self.output / self.videos()[0]).unlink()
                self.releases.clear()

    def test_a_failed_download_of_tdl_is_an_error(self):
        self.open_terminal(installed=False)
        with patch.object(telegram_video, "download_release", tests.TELEGRAM_DOWNLOAD_RELEASE), \
                patch("urllib.request.urlopen", side_effect=urllib.error.URLError("refused")):
            code, _, err = self.download(PRIVATE)
        self.assertEqual(code, 2)
        self.assertIn("Could not download TDL from github.com", err)
        self.assertFalse(telegram_video.signed_in())


class SessionDownloadTests(SessionCase):
    def setUp(self):
        super().setUp()
        self.signed_in()

    def fails(self, play, expected, url=PRIVATE):
        self.plan(download=play)
        code, out, err = self.download(url)
        self.assertEqual(code, 2, play)
        self.assertIn(expected, err, play)
        self.assert_nothing_left(out + err)

    def test_exit_code_0_without_a_complete_file_is_a_failure(self):
        for play in ("exits early with the file", "partial file"):
            with self.subTest(play):
                self.fails(play, "did not download a complete video")
        self.assertIn(str(self.session / ".tdl/log/latest.log"), self.download(PRIVATE)[2])

    def test_a_post_without_a_video_says_so(self):
        for play in ("deleted", "no media", "error: resolve message: invalid message 123", "error: resolve message: get single message"):
            with self.subTest(play):
                self.fails(play, "This post was deleted or holds no video")
        sound, picture = mp4(b"soun"), box(b"ftyp", b"heic" + bytes(4)) + box(b"meta", box(b"hdlr", bytes(8) + b"pict"))
        for name, content in (("987654321.jpg", b"\xff\xd8\xff\xe0 a photo"), ("voice.m4a", sound), ("voice", sound),
                              ("IMG_1.heic", picture), ("IMG_1", picture)):
            with self.subTest(name):
                (self.control / "video").write_bytes(content)
                self.plan(name=name)
                self.fails("ok", "This post was deleted or holds no video")

    def test_a_silent_video_and_another_container_keep_their_own_message(self):
        for name, content in (("clip.mp4", mp4(b"vide")), ("clip.m4v", mp4(b"vide")), ("clip", mp4(b"vide")),
                              ("clip.mov", mp4(b"vide", brand=b"qt  "))):
            with self.subTest(name):
                (self.control / "video").write_bytes(content)
                self.plan(name=name)
                self.fails("ok", "must contain readable video and audio")

    def test_a_failure_inside_the_file_ends_tdl_which_would_wait_forever(self):
        for error, expected in (("write: no space left on device", "Could not write the Telegram download"),
                                ("rpc error code 400: FILE_REFERENCE_EXPIRED", "did not download a complete video"),
                                ("retry limit reached: read tcp: i/o timeout", "connection to Telegram failed")):
            with self.subTest(error):
                self.fails(f"fails inside the file: {error}", expected)

    def test_other_failures_name_their_cause(self):
        for error, expected in (("rpc error code 400: CHANNEL_PRIVATE", "has no access to the channel"),
                                ("rpc error code 400: USERNAME_NOT_OCCUPIED", "no channel with the name"),
                                ("dial failed: dial tcp: i/o timeout", "connection to Telegram failed"),
                                ("create file: open x: permission denied", "Could not write the Telegram download"),
                                ("something new", "did not download a complete video")):
            with self.subTest(error):
                self.fails(f"error: {error}", expected)
        self.fails("killed", "did not download a complete video")
        with (self.session / ".tdl/data/default").open() as database:  # as by a TDL that outlived a killed Scribe
            fcntl.flock(database, fcntl.LOCK_EX)
            self.fails("ok", "Another program is using the Telegram session")

    def test_a_download_without_new_data_ends_although_tdl_keeps_printing(self):
        pid = self.control / "pid"

        def run_out_of_time():
            self.until(lambda: pid.exists() and pid.read_text())
            setattr(telegram_video, "STALL_LIMIT", .05)

        with patch.multiple(telegram_video, STALL_LIMIT=600, STOP_WAIT=.05), ThreadPoolExecutor(1) as pool:
            pool.submit(run_out_of_time)
            self.fails("stalled", "No data arrived from Telegram for")
        self.assert_tdl_is_gone(int(pid.read_text()))

    def test_a_growing_file_is_progress_although_the_output_cannot_be_read(self):
        self.plan(download="grows without readable output")

        def finish():
            self.tdl_pid()
            with patch.object(telegram_video, "STALL_LIMIT", .4):
                time.sleep(1.2)
                (self.control / "go on").touch()
                time.sleep(.2)

        with ThreadPoolExecutor(1) as pool:
            finished = pool.submit(finish)
            code, _, err = self.download(PRIVATE)
            finished.result()
        self.assertEqual((code, err), (0, ""))

    def test_an_interrupted_run_stops_tdl_and_leaves_nothing(self):
        self.plan(download="interrupted")
        out = io.StringIO()
        with self.assertRaises(KeyboardInterrupt), redirect_stdout(out):
            app.main(["--tg-video-download", PRIVATE, "--output-dir", str(self.output)])
        self.assertTrue((self.control / "stopped").exists())
        self.assert_nothing_left(out.getvalue())
        self.assertTrue(telegram_video.signed_in())
        self.plan(download="ok")
        code, out, _ = self.download(PRIVATE)
        self.assertEqual(code, 0)
        self.assertNotIn(WAITING, out)

    def test_the_scratch_folder_of_a_killed_run_is_deleted_by_the_next_one(self):
        state = self.output / ".scribe-telegram"
        killed, other = state / "1234567890-123-x1y2", state / "1234567890-1234-x1y2"
        for folder in (killed, other):
            (folder / "tdl-z").mkdir(parents=True)
            (folder / "tdl-z" / "123_Alice talks.mp4.tmp").write_bytes(b"part")
        self.assertEqual(self.download(PRIVATE)[0], 0)
        self.assertEqual([path for path in state.iterdir() if path.is_dir()], [other])

    def test_a_channel_joined_after_the_sign_in_is_found_by_listing_the_chats_once_more(self):
        self.plan(lists_needed=2)
        self.assertEqual(self.download(PRIVATE)[0], 0)
        self.assertEqual(self.commands(), ["dl", "chat", "dl"])
        self.plan(lists_needed=9)
        code, _, err = self.download("https://t.me/c/1234567890/124")
        self.assertEqual(code, 2)
        self.assertIn("Your Telegram account has no access to the channel", err)
        self.assertEqual(self.commands()[3:], ["dl", "chat", "dl"])

    def test_progress_is_reported_without_the_text_of_tdl(self):
        self.plan(download="slow", pause=.25)
        with patch.object(core, "PROGRESS_INTERVAL", .05):
            code, out, err = self.download(PRIVATE)
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"Telegram download · elapsed \d+s · 4\.2 MB \(10%\)")
        for secret in SECRETS:
            self.assertNotIn(secret, out)
        # Without readable progress only the elapsed time is known; the file still counts.
        self.plan(download="unreadable output")
        self.assertEqual(self.download("https://t.me/c/1234567890/124")[0], 0)

    def test_the_video_is_named_by_its_original_file_name(self):
        video, webm = mp4(b"vide", b"soun"), b"\x1a\x45\xdf\xa3 webm " + VIDEO
        for number, (name, content, expected) in enumerate((
                ("Talk 5. Part.mp4", video, "Talk 5. Part [1234567890-{}].mp4"),
                ("5301234567890123456.mp4", video, "1234567890-{}.mp4"),  # Telegram's number: the sender gave no name
                ("Upload.m4v", video, "Upload [1234567890-{}].mp4"),
                ("A very long name of a talk that Alice gave to Bob in 2026.mp4", video,
                 "A very long name of a talk that Alice gave to Bob in 2026 [1234567890-{}].mp4"),
                # A name that TDL could not write as a file is cut, and its extension goes with the rest.
                ("Alice talks. " * 20 + ".mp4", video, f"{('Alice talks. ' * 5)[:60].strip()} [1234567890-{{}}].mp4"),
                ("\N{GRINNING FACE}" * 59 + ".webm", webm, "\N{GRINNING FACE}" * 37 + " [1234567890-{}].webm"),
                ("recording.unknown", webm, "recording.unknown [1234567890-{}].webm")), 200):
            with self.subTest(name), patch.object(media_input, "verify_video", return_value=True):
                (self.control / "video").write_bytes(content)
                self.plan(name=name)
                self.assertEqual(self.download(f"https://t.me/c/1234567890/{number}")[0], 0)
                self.assertIn(expected.format(number), self.videos())


class StopTests(SessionCase):
    """However a run is ended while TDL works, TDL ends with it and leaves nothing behind."""

    def stages(self):
        """Each command of TDL, waiting without output."""
        self.open_terminal()
        for command, changes in (("dl", {"download": "silent"}), ("chat", {"chats": "silent"}), ("login", {"login": "silent"})):
            self.plan(**{"download": "ok", "chats": "ok", "login": "ok", **changes})
            for name in ("pid", "interrupted", "calls.jsonl"):
                (self.control / name).unlink(missing_ok=True)
            self.save_session(authorized=True, lists=1)
            marker = self.session / telegram_video.SIGNED_IN
            marker.touch() if command == "dl" else marker.unlink(missing_ok=True)
            yield command

    def start(self, *setup, **options):
        """Scribe as a process of its own, on the terminal of the test."""
        terminal = f"telegram_video.open_terminal = lambda: os.open({os.ttyname(self.terminal.slave)!r}, os.O_RDWR | os.O_NOCTTY)"
        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", self.worker(terminal, *setup)], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)
        self.addCleanup(lambda: (process.kill(), process.communicate()) if process.poll() is None else None)
        return process

    def test_a_kill_or_a_closed_window_stops_tdl_and_cleans_up(self):
        for number in (signal.SIGTERM, signal.SIGHUP):
            for command in self.stages():
                with self.subTest(command, signal=number.name):
                    settings = termios.tcgetattr(self.terminal.slave)
                    process = self.start()
                    pid = self.tdl_pid()
                    process.send_signal(number)
                    printed, _ = process.communicate(timeout=20)
                    self.assertEqual(process.returncode, -number, printed)  # as Scribe ends everywhere else
                    self.assert_tdl_is_gone(pid)
                    self.assert_nothing_left(printed)
                    self.assertEqual(self.commands()[-1], command)
                    self.assertEqual(telegram_video.signed_in(), command == "dl")
                    self.assertEqual(termios.tcgetattr(self.terminal.slave), settings)

    def test_a_kill_of_scribe_sh_reaches_the_run_behind_the_console_log(self):
        self.signed_in()
        self.plan(download="silent")
        logger = f"""{SOURCES}
import console_log
command = [sys.executable, "-I", "-B", "-c", {self.worker()!r}]
raise SystemExit(console_log.mirror(command, console_log.DailyRunLog({str(self.control / "log")!r})))
"""
        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", logger], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (process.kill(), process.communicate()) if process.poll() is None else None)
        pid = self.tdl_pid()
        process.terminate()
        printed, _ = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM, printed)
        self.assert_tdl_is_gone(pid)
        self.assert_nothing_left(printed)

    def test_more_signals_do_not_cut_the_cleanup_short(self):
        self.signed_in()
        self.plan(download="silent", stubborn=True)
        process = self.start("telegram_video.STOP_WAIT = .5")
        pid = self.tdl_pid()
        process.send_signal(signal.SIGHUP)
        self.until((self.control / "interrupted").exists)
        for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            process.send_signal(number)
        printed, _ = process.communicate(timeout=20)
        self.assertEqual(process.returncode, -signal.SIGHUP, printed)
        self.assert_tdl_is_gone(pid)
        self.assert_nothing_left(printed)

    def test_the_terminal_window_of_a_sign_in_is_closed(self):
        self.open_terminal()
        self.plan(login="silent")
        window = Terminal("")
        program = self.worker("import fcntl, termios", "fcntl.ioctl(0, termios.TIOCSCTTY, 0)")
        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", program], stdin=window.slave, stdout=window.slave,
                                   stderr=window.slave, start_new_session=True)
        self.addCleanup(lambda: (process.kill(), process.wait()) if process.poll() is None else None)
        pid = self.tdl_pid()
        window.close()
        self.assertEqual(process.wait(20), -signal.SIGHUP)
        self.assert_tdl_is_gone(pid)
        self.assert_nothing_left("")  # the window showed the code

    def test_a_run_started_with_nohup_survives_a_closed_window(self):
        self.signed_in()
        self.plan(download="silent")
        process = self.start("signal.signal(signal.SIGHUP, signal.SIG_IGN)")
        self.tdl_pid()
        process.send_signal(signal.SIGHUP)
        time.sleep(.1)
        (self.control / "go on").touch()
        printed, _ = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, printed)
        self.assertEqual(len(self.videos()), 1)

    def test_ctrl_c_while_tdl_is_being_stopped_skips_neither_the_kill_nor_the_permissions(self):
        """The first Ctrl+C stops TDL, or the stall limit does; the next one comes while Scribe waits for it."""
        main = threading.get_ident()
        self.signed_in()
        self.plan(download="silent", stubborn=True)
        for stalled in (False, True):
            with self.subTest(stalled=stalled):
                for name in ("pid", "interrupted"):
                    (self.control / name).unlink(missing_ok=True)
                readable = self.session / ".tdl/readable"

                def interrupt():
                    self.tdl_pid()
                    readable.touch()
                    readable.chmod(0o666)
                    if stalled:
                        setattr(telegram_video, "STALL_LIMIT", 0)
                    else:
                        signal.pthread_kill(main, signal.SIGINT)
                    self.until((self.control / "interrupted").exists)
                    signal.pthread_kill(main, signal.SIGINT)

                out = io.StringIO()
                with patch.multiple(telegram_video, STOP_WAIT=.5, STALL_LIMIT=600), ThreadPoolExecutor(1) as pool, \
                        redirect_stdout(out):
                    sent = pool.submit(interrupt)
                    with self.assertRaises(KeyboardInterrupt):
                        app.main(["--tg-video-download", PRIVATE, "--output-dir", str(self.output)])
                    sent.result()
                self.assert_tdl_is_gone(self.tdl_pid())
                self.assertEqual(readable.stat().st_mode & 0o777, 0o600)
                self.assert_nothing_left(out.getvalue())

    def test_ctrl_c_while_tdl_starts_stops_it(self):
        self.signed_in()
        self.plan(download="silent")
        start, started = subprocess.Popen, []

        def interrupted_start(*arguments, **options):
            started.append(start(*arguments, **options))
            signal.raise_signal(signal.SIGINT)
            return started[0]

        with patch("subprocess.Popen", interrupted_start), redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            app.main(["--tg-video-download", PRIVATE, "--output-dir", str(self.output)])
        self.assertIsNotNone(started[0].returncode)
        self.assert_tdl_is_gone(started[0].pid)


if __name__ == "__main__":
    unittest.main()
