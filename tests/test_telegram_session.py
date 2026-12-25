"""Telegram videos through a sign-in: the TDL program, the session and the download with it.

A stand-in for TDL (tests/tdl_stand_in.py) is installed from a made-up release archive and runs as a
real child process; the terminal is a pseudo-terminal of the test.
"""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import select
import shlex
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
import scribe as app
import telegram_video
import tests
from tests import test_telegram_video

PRIVATE = "https://t.me/c/1234567890/123"
PUBLIC = "https://t.me/Example_Talks/123"
VIDEO = test_telegram_video.VIDEO
STAND_IN = Path(__file__).with_name("tdl_stand_in.py")
# What must never reach the console, which is copied to a log file.
SECRETS = ("QR-CODE", "█", "correct horse", "alice_account", "secret chat", "Alice & Bob")


def release(control, *, name="tdl"):
    """A TDL release archive whose program is the stand-in, played by the files in `control`."""
    script = STAND_IN.read_text(encoding="utf-8").replace("@CONTROL@", str(control))
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        for member, content in (("LICENSE", "AGPL"), ("../escape", "never unpacked"), (name, f"#!{sys.executable} -IBS\n{script}")):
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
        self.plan(login="ok", password="", download="ok", name="Alice talks.mp4", lists_needed=1, pause=0)
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123", link=False))
        self.archive = release(self.control)
        self.releases = []

        def download_release(url):
            self.releases.append(url)
            return self.archive

        self.replace(patch.object(telegram_video, "SESSION", self.session), patch.object(telegram_video, "TDL_FOLDER", self.programs),
                     patch.object(telegram_video, "download_release", download_release),
                     patch.object(telegram_video, "STOP_WAIT", .3),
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

    def open_terminal(self, password="correct horse"):
        """Give the runs of this test a terminal, as in a console window."""
        terminal = self.terminal = Terminal(password)
        self.addCleanup(terminal.close)
        self.replace(patch.object(telegram_video, "open_terminal", lambda: os.dup(terminal.slave)))

    def signed_in(self):
        """A session saved by an earlier run, whose calls and requests are forgotten."""
        self.open_terminal()
        self.assertEqual(self.download("https://t.me/c/1234567890/1")[0], 0)
        for path in self.output.glob("*.mp4"):
            path.unlink()
        (self.control / "calls.jsonl").unlink()
        self.requests.clear()
        self.releases.clear()

    def assert_nothing_left(self):
        """No video, no scratch folder and no secret of the run."""
        self.assertEqual(self.videos(), [])
        self.assertEqual([path for path in (self.output / ".scribe-telegram").iterdir() if path.is_dir()], [])


class SignInTests(SessionCase):
    def test_private_video_is_downloaded_after_a_sign_in_and_later_ones_need_none(self):
        self.open_terminal()
        self.plan(password="correct horse")
        code, out, err = self.download(PRIVATE)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.videos(), ["Alice talks [1234567890-123].mp4"])
        self.assertEqual((self.output / self.videos()[0]).read_bytes(), VIDEO)
        self.assertEqual([call["arguments"][0] for call in self.calls()], ["login", "chat", "dl"])
        self.assertEqual(self.download("https://t.me/c/1234567890/124")[0], 0)
        self.assertEqual([call["arguments"][0] for call in self.calls()], ["login", "chat", "dl", "dl"])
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
        self.assertIn("private channel. Downloading it needs a Telegram sign-in.", out)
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
        self.open_terminal()
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        self.assertEqual(self.download(PUBLIC)[0], 0)
        self.assertEqual((self.releases, self.calls()), ([], []))

    def test_with_a_saved_session_the_web_page_is_not_asked(self):
        self.signed_in()
        self.page = test_telegram_video.web_page(test_telegram_video.video_player("Example_Talks/123"))
        self.assertEqual(self.download(PUBLIC)[0], 0)
        self.assertEqual(self.requests, [])
        self.assertEqual([call["arguments"][0] for call in self.calls()], ["dl"])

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
                self.assert_nothing_left()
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
        self.assertEqual([call["arguments"][0] for call in self.calls()], ["login"])
        self.assert_nothing_left()

    def test_a_new_sign_in_is_needed_when_telegram_ended_the_session(self):
        self.signed_in()
        for play in ("session ended", "fails inside the file: rpc error code 401: SESSION_REVOKED"):
            with self.subTest(play):
                self.plan(download=play)
                code, _, err = self.download(PRIVATE)
                self.assertEqual(code, 2)
                self.assertIn("Telegram no longer accepts the saved sign-in", err)
                self.assertFalse(telegram_video.signed_in())
                self.plan(download="ok")
                self.assertEqual(self.download("https://t.me/c/1234567890/124")[0], 0)
                self.assertTrue(telegram_video.signed_in())
                (self.output / "Alice talks [1234567890-124].mp4").unlink()
                self.assert_nothing_left()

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
        archive, logs = self.control / "release.tar.gz", self.control / "log"
        archive.write_bytes(self.archive)
        sources = f"import sys; sys.dont_write_bytecode = True; sys.path.insert(0, {str(core.SOURCE_DIR)!r})"
        worker = f"""{sources}
import hashlib
from pathlib import Path
import core, media_input, scribe, telegram_video
archive = Path({str(archive)!r}).read_bytes()
telegram_video.SESSION, telegram_video.TDL_FOLDER = Path({str(self.session)!r}), Path({str(self.programs)!r})
telegram_video.download_release = lambda url: archive
telegram_video.TDL_RELEASES = {{core.platform_id(): ("tdl.tar.gz", hashlib.sha256(archive).hexdigest())}}
core.load_env = lambda: None
media_input.verify_video = lambda path, duration=None: True
raise SystemExit(scribe.main(["--tg-video-download", {PRIVATE!r}, "--output-dir", {str(self.output)!r}]))
"""
        logger = f"""{sources}
import fcntl, os, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
import console_log
raise SystemExit(console_log.mirror([sys.executable, "-I", "-B", "-c", {worker!r}], console_log.DailyRunLog({str(logs)!r})))
"""
        self.open_terminal()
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


class TdlProgramTests(SessionCase):
    def test_a_wrong_checksum_unpacks_and_starts_nothing(self):
        self.open_terminal()
        self.archive += b"changed"
        code, _, err = self.download(PRIVATE)
        self.assertEqual(code, 2)
        self.assertIn("does not match the checksum", err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.programs.exists())

    def test_the_pinned_release_of_the_platform_is_downloaded_and_only_its_program_kept(self):
        self.open_terminal()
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
        self.open_terminal()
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
        self.assert_nothing_left()
        for secret in SECRETS:
            self.assertNotIn(secret, out + err)

    def test_exit_code_0_without_a_complete_file_is_a_failure(self):
        for play in ("exits early with the file", "partial file"):
            with self.subTest(play):
                self.fails(play, "did not download a complete video")
        self.assertIn(str(self.session / ".tdl/log/latest.log"), self.download(PRIVATE)[2])

    def test_a_post_without_a_video_says_so(self):
        for play in ("deleted", "no media", "error: resolve message: invalid message 123", "error: resolve message: get single message"):
            with self.subTest(play):
                self.fails(play, "This post was deleted or holds no video")
        (self.control / "video").write_bytes(b"\xff\xd8\xff\xe0 a photo")
        self.plan(name="987654321.jpg")
        self.fails("ok", "This post was deleted or holds no video")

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

    def test_a_download_without_new_data_ends_although_tdl_keeps_printing(self):
        with patch.object(telegram_video, "STALL_LIMIT", .3):
            self.fails("stalled", "No data arrived from Telegram for")
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.control / "pid").read_text()), 0)

    def test_an_interrupted_run_stops_tdl_and_leaves_nothing(self):
        self.plan(download="interrupted")
        with self.assertRaises(KeyboardInterrupt), redirect_stdout(io.StringIO()):
            app.main(["--tg-video-download", PRIVATE, "--output-dir", str(self.output)])
        self.assertTrue((self.control / "stopped").exists())
        self.assert_nothing_left()
        self.assertTrue(telegram_video.signed_in())

    def test_a_channel_joined_after_the_sign_in_is_found_by_listing_the_chats_once_more(self):
        self.plan(lists_needed=2)
        self.assertEqual(self.download(PRIVATE)[0], 0)
        self.assertEqual([call["arguments"][0] for call in self.calls()], ["dl", "chat", "dl"])
        self.plan(lists_needed=9)
        code, _, err = self.download("https://t.me/c/1234567890/124")
        self.assertEqual(code, 2)
        self.assertIn("Your Telegram account has no access to the channel", err)
        self.assertEqual([call["arguments"][0] for call in self.calls()][3:], ["dl", "chat", "dl"])

    def test_progress_is_reported_without_the_text_of_tdl(self):
        self.plan(download="slow", pause=.5)
        with patch.object(core, "PROGRESS_INTERVAL", .1):
            code, out, err = self.download(PRIVATE)
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"Telegram download · elapsed \d+s · 4\.2 MB \(10%\)")
        for secret in SECRETS:
            self.assertNotIn(secret, out)
        # Without readable progress only the elapsed time is known; the file still counts.
        self.plan(download="unreadable output")
        self.assertEqual(self.download("https://t.me/c/1234567890/124")[0], 0)

    def test_the_video_is_named_by_its_original_file_name(self):
        mp4, webm = b"\0\0\0\x18ftypisom" + VIDEO, b"\x1a\x45\xdf\xa3 webm " + VIDEO
        for number, (name, video, expected) in enumerate((
                ("Talk 5. Part.mp4", mp4, "Talk 5. Part [1234567890-{}].mp4"),
                ("5301234567890123456.mp4", mp4, "1234567890-{}.mp4"),  # Telegram's number: the sender gave no name
                ("A very long name of a talk that Alice gave to Bob in 2026.mp4", mp4,
                 "A very long name of a talk that Alice gave to Bob [1234567890-{}].mp4"),
                ("recording.unknown", webm, "recording.unknown [1234567890-{}].webm")), 200):
            with self.subTest(name), patch.object(media_input, "verify_video", return_value=True):
                (self.control / "video").write_bytes(video)
                self.plan(name=name)
                self.assertEqual(self.download(f"https://t.me/c/1234567890/{number}")[0], 0)
                self.assertIn(expected.format(number), self.videos())


if __name__ == "__main__":
    unittest.main()
