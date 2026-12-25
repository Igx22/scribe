"""Telegram acquisition: the link of one post, the ways to get its video, and --tg-video-download.

Scribe gets a video from Telegram's public web page without a sign-in, or through TDL
(github.com/iyear/tdl) with the user's Telegram session. TDL is a separate program: Scribe downloads
a pinned release, starts it as a child process and reads its text output and its log.
"""
from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import http.client
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import tarfile
import tempfile
import termios
import threading
import time
from types import FrameType
from typing import cast
from urllib.parse import parse_qs, urlsplit
import urllib.request

import core
import media_input


TELEGRAM = media_input.VideoSource("Telegram", ".scribe-telegram")
CHANNEL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
NUMBER = re.compile(r"[1-9][0-9]{0,18}")
OFFLINE_ERROR = "A Telegram download requires online mode. Use -f with the saved video in --offline mode."


# TDL and its release files by core.platform_id(), each with its SHA-256. Scribe depends on what this
# version prints and logs: check follow() and tdl_failure() against the source before changing it.
TDL_VERSION = "v0.20.4"
TDL_RELEASES = {
    "macos-arm64": ("tdl_MacOS_arm64.tar.gz", "7ea79e68c3f46a5dccdbd0356220a3a689cc00d715fbce9dcabde7f18bb99365"),
    "linux-x86_64": ("tdl_Linux_64bit.tar.gz", "be251adca3ff96c14fd0417f179e9ff119b8073ed3b3c0ac6fe43ec05ebbda77")}
TDL_FOLDER = core.APP_DATA / "tdl"
# The only variables TDL gets. Scribe's own hold API keys, and TDL_STORAGE or TDL_NS would lead TDL
# to another session. TDL_PROXY stays: TDL ignores the usual proxy variables.
TDL_ENVIRONMENT = ("PATH", "TERM", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ", "TDL_PROXY")

# The home folder of TDL, which keeps the Telegram session in .tdl inside it. Not under data/: a copy
# of the Scribe folder must not hand over a Telegram account.
SESSION = Path.home() / ".config" / "scribe" / "telegram"
# Exists while the session is known to work; TDL's own files look the same without a sign-in.
SIGNED_IN = "signed-in"

STOP_WAIT = 5  # seconds TDL gets to end after an interrupt
CHAT_LIST_LIMIT = 600  # seconds
STALL_LIMIT = 600  # seconds without new data; Telegram can make a client wait for minutes

# The name of the scratch file: the post's number and the original name. A file name may have 255 bytes;
# 240 remain beside the number, TDL's ".tmp" and "_". `len` counts bytes, and filenamify cuts to
# characters of at most 4 bytes, so a name that fits stays whole and only a longer one is cut.
NAME_TEMPLATE = ("{{ .MessageID }}_{{ $name := filenamify .FileName 1000 }}{{ if gt (len $name) 240 }}"
                 "{{ filenamify .FileName 60 }}{{ else }}{{ $name }}{{ end }}")

# TDL's output, without its terminal codes.
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PROGRESS_LINE = re.compile(r" \.\.\. +(\d{1,3}\.\d)% \[[^\]]*\] \[(\d+(?:\.\d+)?) (B|KB|MB|GB|TB) in ")
DONE_LINE = re.compile(r" \.\.\. done! \[\d+(?:\.\d+)? (?:B|KB|MB|GB|TB) in [^\]]*\]$")
UNITS = {unit: 1024 ** power for power, unit in enumerate(("B", "KB", "MB", "GB", "TB"))}

NO_CONNECTION = "The connection to Telegram failed. Check the network and try again."
NOT_WRITTEN = "Could not write the Telegram download. Check the output directory permissions and disk space."
NO_VIDEO = "This post was deleted or holds no video. Check in Telegram that the link is that of the post with the video."
REJECTED = "Telegram no longer accepts the saved sign-in."
NOT_ON_PAGE = ("Telegram's public web page does not offer this video: the file is too big for the page, or the post "
               "has no video.")
NO_ACCESS = ("Your Telegram account has no access to the channel of this post. Open the link in Telegram, join the channel "
             "if you can, and run the command again.")
SIGN_IN_EXPLANATION = """
The sign-in gives this computer a session with full access to your Telegram account. Scribe uses it
only to download the videos you ask for. The session is kept in {folder},
readable only by you. TDL, the program that reads Telegram for Scribe, also requests the list of your
chats, because it cannot open links to private channels without it. Scribe discards the list.
To withdraw the access, end the session in Telegram: Settings > Devices. It should be listed there as
Telegram Desktop, not as Scribe.

To sign in, open Telegram on your phone, choose Settings > Devices > Link Desktop Device and scan the
QR code. The code renews itself until you scan it; Ctrl+C cancels. If your account has two-step
verification, type your Telegram password here when asked.

"""


@dataclass(frozen=True)
class TelegramPost:
    """The identity of a post: its channel and its number. A topic number is not part of it."""
    channel: str  # a public name in lower case, or the numeric ID of a private channel
    number: str

    @property
    def public(self) -> bool:
        return not self.channel.isdigit()

    @property
    def id(self) -> str:
        return f"{self.channel}-{self.number}"

    @property
    def url(self) -> str:
        return f"https://t.me/{'' if self.public else 'c/'}{self.channel}/{self.number}"


class InvitationLink(media_input.MediaError):
    """The link invites to a channel instead of naming a post."""


def telegram_post(url: str) -> TelegramPost:
    """Read the link of one post, or raise MediaError saying which kind of link it is instead."""
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
    except ValueError:
        raise _rejected("This is not the link of a Telegram post.") from None
    path = parts.path.strip("/").split("/")
    if parts.scheme == "tg":
        raise _rejected("tg:// links are not supported.")
    if parts.scheme == "https" and parts.netloc.lower() == "t.me":
        if path[0].startswith("+") or path[0] == "joinchat":
            raise _rejected("This is an invitation, not the link of a post.", InvitationLink)
        private = path[0] == "c"
        channel, *numbers = path[1:] if private and len(path) > 1 else path
        if (NUMBER if private else CHANNEL_NAME).fullmatch(channel):
            if not numbers:
                raise _rejected("This link names a channel without a post.")
            if len(numbers) <= 2 and all(NUMBER.fullmatch(number) for number in numbers):
                if "comment" in query:
                    raise _rejected("This link points to a video in the comments under a post, which Scribe cannot download.")
                return TelegramPost(channel.lower(), numbers[-1])  # the number before it is a topic
    raise _rejected("This is not the link of a Telegram post.")


def _rejected(problem: str, kind: type[media_input.MediaError] = media_input.MediaError) -> media_input.MediaError:
    return kind(
        f"{problem} In Telegram, open the menu of the post that holds the video and choose Copy Link or Copy Post Link. "
        "A post link looks like https://t.me/CHANNEL/123 or https://t.me/c/CHANNEL_ID/123.")


def web_failure(message: str) -> media_input.MediaError:
    """Name the cause of a failed web download without forwarding the text yt-dlp reported."""
    reason = media_input.DownloadMessages.reason(message)
    if reason == "disk":
        return media_input.MediaError(NOT_WRITTEN)
    if status := re.search(r"\bHTTP Error (\d{3})\b", message):
        return media_input.MediaError(f"Telegram's web server answered with HTTP {status[1]}. Try again later.")
    if reason == "network" or re.search(r"unable to download|got error|content too short|did not get any data", message, re.I):
        return media_input.MediaError(NO_CONNECTION)
    return media_input.MediaError("yt-dlp could not download this Telegram video.")


def download_from_web(post: TelegramPost, scratch: Path) -> tuple[Path, media_input.VideoDetails] | None:
    """Download the video from Telegram's public web page with yt-dlp, without a sign-in.

    None means that the page does not offer the file. Every failure, a network error included, raises
    MediaError, so that it is never taken for a missing file.
    """
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import YoutubeDLError
        ffmpeg = media_input.ffmpeg_executable()
    except ImportError:
        raise media_input.MediaError("yt-dlp is unavailable. Run ./scribe.sh --setup first.") from None
    with media_input.DownloadProgress(core.say, initial_stage="Telegram download without a sign-in") as progress:
        options: dict[str, object] = {
            "outtmpl": str(scratch).replace("%", "%%") + "/video.%(ext)s", "noplaylist": True,
            "allowed_extractors": ["telegram:embed"], "ffmpeg_location": ffmpeg,
            "cachedir": False, "quiet": True, "logger": media_input.DownloadMessages(),
            "progress_hooks": [progress.transfer]}
        try:
            with YoutubeDL(options) as downloader:  # ty: ignore[invalid-argument-type]  # narrower stub, see media_input.download_attempt
                # "single" selects this post's own video in an album.
                info = cast("Mapping[str, object] | None", downloader.extract_info(f"{post.url}?single", download=True))
        except YoutubeDLError as exc:
            raise web_failure(str(exc)) from None
        except (OSError, ValueError):
            raise media_input.MediaError("yt-dlp could not read or write the download files.") from None
    if info is None:
        return None
    file = media_input.downloaded_file(info, post.number, scratch)
    details: media_input.VideoDetails = {"id": post.id, "url": post.url}
    # For a post without text "title" is a name yt-dlp made up; "fulltitle" is what the page had.
    if isinstance(title := info.get("fulltitle"), str) and title:
        details["title"] = title
    if isinstance(duration := info.get("duration"), (int, float)):
        details["duration"] = duration
    return file, details


# --- The TDL program ---

def tdl_program() -> Path:
    """The pinned TDL release in the application's data folder, downloaded and checked on first use."""
    program = TDL_FOLDER / f"tdl-{TDL_VERSION}"
    if program.is_file():
        return program
    release = TDL_RELEASES.get(core.platform_id() or "")
    if release is None:
        raise media_input.MediaError("Telegram downloads with a sign-in need macOS on Apple Silicon or Linux x86_64.")
    file, checksum = release
    core.say(f"Downloading TDL {TDL_VERSION}, the program that reads Telegram (about 14 MB, once)...")
    archive = download_release(f"https://github.com/iyear/tdl/releases/download/{TDL_VERSION}/{file}")
    if hashlib.sha256(archive).hexdigest() != checksum:
        raise media_input.MediaError(
            "The downloaded TDL file does not match the checksum stored in Scribe. Nothing was unpacked or started. "
            "Run the command again; if the message repeats, the file on the release page or your connection is not to be trusted.")
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            content = tar.extractfile("tdl")
            if content is None:
                raise KeyError("tdl")
            TDL_FOLDER.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="install-", dir=TDL_FOLDER) as temp:
                unpacked = Path(temp) / "tdl"
                unpacked.write_bytes(content.read())
                unpacked.chmod(0o755)
                os.replace(unpacked, program)
    except (tarfile.TarError, KeyError):
        raise media_input.MediaError(f"The TDL release file {file} holds no program.") from None
    return program


def download_release(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=90, context=core.ssl_context()) as response:
            return cast(bytes, response.read())
    except (OSError, http.client.HTTPException):  # URLError is an OSError
        raise media_input.MediaError("Could not download TDL from github.com. Check the network and try again.") from None


@contextmanager
def signals_to(handler: Callable[[int, FrameType | None], object]) -> Generator[None]:
    """Give Ctrl+C, SIGTERM and SIGHUP to `handler` in this block. One that this run ignores, as after nohup, stays ignored."""
    previous = {}
    if threading.current_thread() is threading.main_thread():  # no other thread can receive a signal
        previous = {number: signal.signal(number, handler) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
                    if signal.getsignal(number) is not signal.SIG_IGN}
    try:
        yield
    finally:
        for number, handler_before in previous.items():
            signal.signal(number, handler_before)


@contextmanager
def uninterrupted() -> Generator[None]:
    """Hold back these signals until the block ends."""
    arrived: list[int] = []
    try:
        with signals_to(lambda number, _: arrived.append(number)):
            yield
    finally:
        for number in arrived:
            signal.raise_signal(number)


@contextmanager
def cleaned_up(scratch: Path) -> Generator[None]:
    """Let a signal end Scribe only after TDL is stopped and the scratch folder deleted. Every use of TDL needs this block.

    Elsewhere SIGTERM and SIGHUP end Scribe at once. Here TDL would live on and keep the session locked,
    so they first unwind the block like Ctrl+C, and then end Scribe as they always do. Only the first signal
    interrupts: a closed window sends several, and none may cut the cleanup short.
    """
    received: list[int] = []

    def interrupt(number: int, _: FrameType | None) -> None:
        received.append(number)
        if len(received) == 1:
            raise KeyboardInterrupt

    try:
        with signals_to(interrupt):
            try:
                yield
            finally:
                if received:
                    shutil.rmtree(scratch, ignore_errors=True)
    finally:
        if received and received[0] != signal.SIGINT:
            signal.raise_signal(received[0])


@contextmanager
def tdl(*arguments: str, output: int = subprocess.DEVNULL, terminal: int | None = None) -> Generator[subprocess.Popen[bytes]]:
    """Run TDL on Scribe's session; it is stopped when the block ends.

    On a `terminal` it stays in Scribe's process group, or it could not read the password. Otherwise
    it gets a session of its own, so that it can never ask anything.
    """
    program = tdl_program()
    SESSION.mkdir(parents=True, exist_ok=True, mode=0o700)
    make_private()
    process = None
    try:
        with uninterrupted():  # a TDL that has started must be known here
            process = subprocess.Popen(
                [program, *arguments], stdin=subprocess.DEVNULL if terminal is None else terminal,
                stdout=output if terminal is None else terminal, stderr=subprocess.STDOUT,
                env={**{name: os.environ[name] for name in TDL_ENVIRONMENT if name in os.environ}, "HOME": str(SESSION)},
                umask=0o077, start_new_session=terminal is None)
        yield process
    except OSError as exc:
        if process is not None:
            raise
        raise media_input.MediaError(f"The TDL program could not be started: {exc.strerror}. Delete {program} "
                                     "to download it again.") from None
    finally:
        with uninterrupted():
            if process is not None:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try:
                        process.wait(STOP_WAIT)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if process.stdout is not None:
                    process.stdout.close()
            make_private()


# --- The session ---

@contextmanager
def session_lock() -> Generator[None]:
    """Hold the one lock of the session: TDL lets a single process use it. Every start of TDL needs this lock.

    The file is beside the session folder, so that deleting the folder to sign out leaves the lock in place.
    """
    SESSION.parent.mkdir(parents=True, exist_ok=True)
    with media_input.waiting_lock(SESSION.with_name(SESSION.name + ".lock"),
                                  "Another Scribe run is using the Telegram session. Waiting until it ends...", core.say):
        yield


def signed_in() -> bool:
    """Whether a sign-in is saved. Only a request can tell whether Telegram still accepts it."""
    return (SESSION / SIGNED_IN).is_file()


def make_private() -> None:
    """TDL creates its files readable by everyone; the umask does not cover files of an earlier run."""
    for folder, _, files in os.walk(SESSION):
        os.chmod(folder, 0o700)
        for name in files:
            path = Path(folder, name)
            if not path.is_symlink():
                path.chmod(0o600)


def open_terminal() -> int | None:
    """The controlling terminal, or None for a run without one or in the background, which may not read it."""
    try:
        terminal = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return None
    try:
        if os.tcgetpgrp(terminal) == os.getpgrp():
            return terminal
    except OSError:
        pass
    os.close(terminal)
    return None


def sign_in(reason: str, command: str) -> None:
    """Show the QR code on the terminal and save the session, or raise MediaError.

    TDL, the explanation and the password use the terminal directly, because standard output is
    copied to a log. `reason` says why the video needs a sign-in; `command` is what to run in a
    terminal when this run has none.
    """
    terminal = open_terminal()
    if terminal is None:
        raise media_input.MediaError(
            f"{reason} Downloading the video needs a Telegram sign-in, and this run has no terminal that can show the QR code. "
            f"Run this command in a terminal; it saves the video and the sign-in for later runs:\n{command}")
    try:
        core.say(f"{reason} Downloading the video needs a Telegram sign-in.")
        tdl_program()  # its messages come before the explanation
        with open(terminal, "w", encoding="utf-8", closefd=False) as screen:
            screen.write(SIGN_IN_EXPLANATION.format(folder=SESSION))
        # TDL replaces the old session as soon as it connects, before the code is scanned.
        (SESSION / SIGNED_IN).unlink(missing_ok=True)
        settings = termios.tcgetattr(terminal)
        try:
            with tdl("login", "-T", "qr", terminal=terminal) as process:
                code = process.wait()
        finally:
            # TDL stopped at the password question leaves the terminal without echo and Ctrl+C.
            termios.tcsetattr(terminal, termios.TCSANOW, settings)
            termios.tcflush(terminal, termios.TCIFLUSH)
        # TDL also exits with 0 after an interrupted sign-in, so only an accepted request proves it.
        if code or not read_chat_list():
            raise media_input.MediaError(
                "The Telegram sign-in did not succeed: it was cancelled, the password was wrong or the connection failed. "
                "Run the command again to repeat it.")
    except KeyboardInterrupt:
        core.say("The Telegram sign-in was cancelled.")
        raise
    finally:
        os.close(terminal)
    (SESSION / SIGNED_IN).touch(mode=0o600)
    core.say(f"Signed in to Telegram. The session is saved in {SESSION}, so later runs need no sign-in.")


def read_chat_list() -> bool:
    """Whether Telegram accepts the session. The list itself is discarded unread.

    TDL keeps the access key of each listed chat in the session, and it cannot open the link of a
    private channel without that key.
    """
    with media_input.DownloadProgress(core.say, initial_stage="Checking access to your Telegram chats"), \
            tdl("chat", "ls", "-o", "json") as process:
        try:
            return process.wait(CHAT_LIST_LIMIT) == 0
        except subprocess.TimeoutExpired:
            return False


# --- The download with the session ---

class SessionRejected(media_input.MediaError):
    """Telegram does not accept the saved session, for example because the user ended it."""


class UnknownChannel(media_input.MediaError):
    """TDL cannot open the link of a private channel: no access, or a channel it has not listed yet."""


def download_with_saved_session(post: TelegramPost, scratch: Path) -> tuple[Path, media_input.VideoDetails] | None:
    """Download with the saved session. None: there is none, or Telegram no longer accepts it."""
    with cleaned_up(scratch), session_lock():
        if signed_in():  # asked under the lock: another run may have signed in or lost the session meanwhile
            try:
                return download_with_session(post, scratch)
            except SessionRejected:
                pass
    return None


def download_after_sign_in(post: TelegramPost, scratch: Path, reason: str, command: str) -> tuple[Path, media_input.VideoDetails]:
    """Download after the one sign-in of this run. `reason` and `command`: see sign_in."""
    with cleaned_up(scratch), session_lock():
        if signed_in():  # another run signed in since this one looked
            try:
                return download_with_session(post, scratch)
            except SessionRejected:
                reason = REJECTED
        sign_in(reason, command)
        return download_with_session(post, scratch)


def download_with_session(post: TelegramPost, scratch: Path) -> tuple[Path, media_input.VideoDetails]:
    """Download with the session as it is. After SessionRejected it no longer counts as saved."""
    try:
        try:
            return tdl_download(post, scratch)
        except UnknownChannel:
            # The account may have joined the channel after TDL read the list of chats.
            read_chat_list()
            return tdl_download(post, scratch)
    except SessionRejected:
        (SESSION / SIGNED_IN).unlink(missing_ok=True)
        raise


def tdl_download(post: TelegramPost, scratch: Path) -> tuple[Path, media_input.VideoDetails]:
    """Download the file of one post with TDL and check that it is complete.

    Exit code 0 proves nothing: TDL also returns it for a post without a file and after an
    interrupted download, which can leave an incomplete file under its final name.
    """
    folder = Path(tempfile.mkdtemp(prefix="tdl-", dir=scratch))
    log = TdlLog()
    with media_input.DownloadProgress(core.say, initial_stage="Telegram download") as progress, \
            tdl("dl", "-u", post.url, "-d", str(folder), "--restart", "--disable-progress-ps", "--reconnect-timeout", "0",
                "--template", NAME_TEMPLATE, output=subprocess.PIPE) as process:
        finished, error = follow(process, log, folder, progress)
        code = process.wait()
    files = list(folder.iterdir())
    if code == 0 and not files and re.search(r"\t(?:Message may be deleted|Message has no media)", log.text):
        raise media_input.MediaError(NO_VIDEO)
    if code or not finished or len(files) != 1 or files[0].suffix == ".tmp" or not files[0].is_file():
        raise tdl_failure(error)
    return named_video(files[0], post)


def follow(process: subprocess.Popen[bytes], log: TdlLog, folder: Path,
           progress: media_input.DownloadProgress) -> tuple[bool, str]:
    """Report the progress until TDL ends: whether it wrote the whole file, and the error it printed.

    Its output holds chat names and is never forwarded. After a failure inside the file TDL waits
    forever and only its log names the error; a wait that Telegram asked for is silent. New data shows in
    the output or, should Scribe fail to read that, in the size of the file in `folder`.
    """
    assert process.stdout is not None
    pending, received, written, finished, error = b"", "", 0, False, ""
    changed = time.monotonic()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            if selector.select(.5):
                data = os.read(process.stdout.fileno(), 65536)
                *lines, pending = (pending + (data or b"\n")).split(b"\n")
                for raw in lines:
                    line = ANSI.sub("", raw.decode(errors="replace")).rstrip()
                    if match := PROGRESS_LINE.search(line):
                        percent, amount, unit = match.groups()
                        if amount + unit != received:
                            received, changed = amount + unit, time.monotonic()
                            done = int(float(amount) * UNITS[unit])
                            status: media_input.TransferStatus = {"status": "downloading", "downloaded_bytes": done}
                            if share := float(percent) / 100:
                                status["total_bytes_estimate"] = done / share
                            progress.transfer(status)
                    elif DONE_LINE.search(line):
                        finished = True
                    elif error or line.startswith(("Error: ", "Current database is used")):
                        error = (error + "\n" + line)[:10_000]
            else:
                data = None
            if failure := log.download_error():
                raise tdl_failure(failure)
            if data == b"":
                return finished, error
            if (size := folder_size(folder)) > written:
                written, changed = size, time.monotonic()
            if time.monotonic() - changed > STALL_LIMIT:
                raise media_input.MediaError(
                    f"No data arrived from Telegram for {STALL_LIMIT // 60} minutes. Telegram may be limiting requests, or the "
                    "connection may be down. Check the network and try again later.")


def folder_size(folder: Path) -> int:
    try:
        return sum(path.stat().st_size for path in folder.iterdir())
    except FileNotFoundError:  # TDL has just renamed the file
        return 0


class TdlLog:
    """What one run of TDL appends to its log file. It stays in the session folder and is never shown."""

    def __init__(self) -> None:
        self.path = SESSION / ".tdl/log/latest.log"
        self.position = self.path.stat().st_size if self.path.is_file() else 0
        self.text = ""

    def download_error(self) -> str:
        """The error that ended the transfer of the file, or ""."""
        try:
            with self.path.open("rb") as file:
                if os.fstat(file.fileno()).st_size < self.position:
                    self.position = 0  # TDL started a new log file
                file.seek(self.position)
                data = file.read()
        except FileNotFoundError:
            return ""
        complete = data[:data.rfind(b"\n") + 1]
        self.position += len(complete)
        self.text += complete.decode(errors="replace")
        found = re.search(r"\tDownload error\t(.*)", self.text)
        if found is None:
            return ""
        try:
            return str(json.loads(found[1])["error"])
        except (ValueError, KeyError, TypeError):
            return "Download error"


def tdl_failure(error: str) -> media_input.MediaError:
    """Name the cause of a failed TDL run without forwarding its text, which can hold chat names."""
    def reports(pattern: str) -> bool:
        return re.search(pattern, error) is not None

    if reports(r"not authorized\. please login first|rpc error code 401\b|AUTH_KEY_DUPLICATED"):
        return SessionRejected(f"{REJECTED} Run the command again to sign in.")
    if reports("failed to get result from "):
        return UnknownChannel(NO_ACCESS)
    if reports("CHANNEL_PRIVATE|CHANNEL_INVALID"):
        return media_input.MediaError(NO_ACCESS)
    if reports("USERNAME_NOT_OCCUPIED|USERNAME_INVALID|validate domain"):
        return media_input.MediaError("Telegram knows no channel with the name in this link. Copy the link of the post again.")
    if reports(r"no space left on device|create file: |create dir|permission denied|disk quota exceeded|file too large"):
        return media_input.MediaError(NOT_WRITTEN)
    if reports("Current database is used by another process"):
        return media_input.MediaError("Another program is using the Telegram session, probably a TDL that outlived a "
                                      "stopped Scribe run. Wait a minute and run the command again.")
    if reports(r"dial failed|dial tcp|read tcp|write tcp|i/o timeout|network is unreachable|no route to host|connection reset|\bEOF\b"):
        return media_input.MediaError(NO_CONNECTION)
    if reports(r"invalid message \d") or reports("get single message") and not reports("rpc error"):
        return media_input.MediaError(NO_VIDEO)
    return media_input.MediaError("TDL, the program that reads Telegram, did not download a complete video. Try again. "
                                  f"Its own log may name the cause: {SESSION / '.tdl/log/latest.log'}")


def named_video(file: Path, post: TelegramPost) -> tuple[Path, media_input.VideoDetails]:
    """The downloaded file with an extension Scribe knows, and its original name as the title."""
    details: media_input.VideoDetails = {"id": post.id, "url": post.url}
    name = file.name.removeprefix(f"{post.number}_")
    kind = file.suffix.lower()
    video_name = kind in media_input.MEDIA_EXTENSIONS or (mimetypes.guess_type(name)[0] or "").startswith("video/")
    title = name.removesuffix(file.suffix) if video_name else name
    if not re.fullmatch(r"\d{15,}", title):  # TDL's own name for a video without one: Telegram's number of the file
        details["title"] = title
    if kind not in media_input.MEDIA_EXTENSIONS:
        # A cut name has no extension, and a sender can give any name.
        with file.open("rb") as content:
            head = content.read(64)
        if head[4:8] == b"ftyp" and (video_name or has_video_track(file)):
            kind = ".mov" if head[8:12] == b"qt  " else ".mp4"
        elif head.startswith(b"\x1a\x45\xdf\xa3"):
            kind = ".webm" if b"webm" in head else ".mkv"
        elif not video_name:
            raise media_input.MediaError(NO_VIDEO)
        file = file.rename(file.with_name(f"video{kind}"))
    # The umask of TDL protects the session. The video gets the permissions of an ordinary new file.
    ordinary = file.with_name("ordinary")
    ordinary.touch()
    file.chmod(ordinary.stat().st_mode & 0o777)
    return file, details


def has_video_track(file: Path) -> bool:
    """Whether an MP4 or MOV file has a video track, silent or not. Voice (.m4a) and photos (.heic) use the same container."""
    with file.open("rb") as content:
        while len(head := content.read(16)) >= 8:  # one box after another: its length, its kind, its content
            size, start = int.from_bytes(head[:4]), 8
            if size == 1:
                size, start = int.from_bytes(head[8:16]), 16
            if size < start:
                break
            content.seek(start - len(head), os.SEEK_CUR)
            if head[4:8] == b"moov":  # the index, a few MB for a video of many hours
                index = content.read(min(size - start, 1 << 26))
                return re.search(rb"hdlr.{8}vide", index, re.DOTALL) is not None
            content.seek(size - start, os.SEEK_CUR)
    return False


def obtain(post: TelegramPost, output: Path, state: Path, *, saved_only: bool = False) -> Path:
    """The verified video of a post in the output folder, saved earlier or downloaded now.

    The caller holds the post's lock, `media_input.video_lock(TELEGRAM, ...)`, which yields `state`.
    `saved_only` is --summary-only: without an earlier download it raises MediaError.
    """
    for leftover in state.glob(f"{post.id}-*/"):  # the scratch folder of a run that was killed
        shutil.rmtree(leftover, ignore_errors=True)
    if reused := media_input.reuse_video(TELEGRAM, post.id, output, state, core.say):
        return reused[0]
    if saved_only:
        raise media_input.MediaError("--summary-only needs a verified local Telegram download and its saved transcript.")
    with tempfile.TemporaryDirectory(prefix=f"{post.id}-", dir=state) as temp:
        saved = signed_in()
        found = download_with_saved_session(post, Path(temp)) if saved else None
        reason = REJECTED if saved else "This post is in a private channel."
        if found is None and post.public:
            if saved:
                core.say(f"{REJECTED} Trying Telegram's public web page.")
            reason = NOT_ON_PAGE
            found = download_from_web(post, Path(temp))
        file, details = found or download_after_sign_in(
            post, Path(temp), reason,
            shlex.join([str(core.APP_DIR / "scribe.sh"), "--tg-video-download", post.url, "--output-dir", str(output)]))
        return media_input.publish_video(TELEGRAM, file, details, output, state, core.say)[0]


def download_only(post: TelegramPost, output: Path) -> int:
    """--tg-video-download: save the video, print where it is and the command that processes it."""
    try:
        with media_input.video_lock(TELEGRAM, output, post.id, core.say) as state:
            video = obtain(post, output, state)
    except (media_input.MediaError, OSError) as exc:
        raise core.AppError(str(exc)) from None
    command = [str(core.APP_DIR / "scribe.sh"), "-f", str(video), "--output-dir", str(output)]
    core.say(f"The video is ready: {video}\nNothing was transcribed. To process it, run:\n{shlex.join(command)}")
    return 0
