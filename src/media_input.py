"""YouTube acquisition, and the verified storage of downloaded videos that every video source shares."""
from __future__ import annotations

from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import errno
import importlib.metadata
import io
import math
from http.cookiejar import NETSCAPE_MAGIC_RGX  # ty: ignore[missing-module-member]  # defined at runtime; typeshed omits it
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from typing import TYPE_CHECKING, Literal, NoReturn, NotRequired, Self, TypedDict, cast
import unicodedata
from urllib.parse import parse_qs, urlsplit

if __name__ == "__main__":
    # scribe.sh runs this file with -I, which leaves the file's own folder off sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

if TYPE_CHECKING:
    import argparse


MEDIA_EXTENSIONS = {".mkv", ".mp4", ".webm"}
# The FFmpeg executable the imageio-ffmpeg wheel of each platform carries.
BUNDLED_FFMPEG = {"macos-arm64": "ffmpeg-macos-aarch64-*", "linux-x86_64": "ffmpeg-linux-x86_64-*"}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
YOUTUBE_OFFLINE_ERROR = "--youtube requires online mode. Use -f with the saved video in --offline mode."


type ExtractorIssue = Literal["cookie-read", "disk", "403", "expired", "access", "sign-in", "javascript",
                              "network", "ffmpeg", "unavailable", "unknown"]
"""What a yt-dlp diagnostic or failure is about, as `DownloadMessages.reason` classifies it."""

type CommentStatus = Literal["complete", "partial", "empty", "disabled", "unavailable"]
"""How completely YouTube returned a video's comments."""


class YouTubeComment(TypedDict):
    """One comment of a Comment snapshot, normalized from a yt-dlp comment entry."""
    id: str
    parent: str  # "root" for a top-level comment, otherwise the parent comment's id
    author: str
    text: str
    published: NotRequired[str]  # YouTube's own time label, e.g. "2 days ago"


class YouTubeStream(TypedDict):
    """One downloaded stream in the YouTube metadata; a field yt-dlp left unknown is absent."""
    format_id: NotRequired[str]
    ext: NotRequired[str]
    vcodec: NotRequired[str]
    acodec: NotRequired[str]
    width: NotRequired[int]
    height: NotRequired[int]
    fps: NotRequired[float]
    language: NotRequired[str]
    abr: NotRequired[float]


@dataclass(frozen=True)
class VideoSource:
    """A site Scribe downloads videos from."""
    name: str  # as messages call it
    state_folder: str  # holds the locks, records and scratch folders inside the output folder


YOUTUBE = VideoSource("YouTube", ".scribe-youtube")


class VideoDetails(TypedDict):
    """What every source tells about a completed download, before Scribe publishes the file."""
    id: str  # unique within the source; part of the file name, so it holds no path separator
    url: str
    title: NotRequired[str]
    duration: NotRequired[float]


class VideoRecord(VideoDetails):
    """`<output>/<state folder>/<hex video ID>.json`: a published video and its details."""
    filename: str
    media_path: str
    sha256: str


class YouTubeVideoDetails(VideoDetails):
    """What yt-dlp reported about a completed YouTube download, before Scribe publishes the file."""
    channel: NotRequired[str]
    language: NotRequired[str]
    streams: list[YouTubeStream]
    publication_date: NotRequired[str]  # ISO calendar day


class YouTubeMetadata(YouTubeVideoDetails, VideoRecord):
    """The `VideoRecord` of a published YouTube recording."""


class YtDlpFormat(TypedDict):
    """A format yt-dlp selected, or its single-file result; yt-dlp reports an unknown field as None."""
    format_id: NotRequired[str | None]
    ext: NotRequired[str | None]
    vcodec: NotRequired[str | None]
    acodec: NotRequired[str | None]
    width: NotRequired[int | None]
    height: NotRequired[int | None]
    fps: NotRequired[float | None]
    language: NotRequired[str | None]
    abr: NotRequired[float | None]


class YtDlpDownload(TypedDict):
    """One entry of yt-dlp's `requested_downloads`."""
    filepath: NotRequired[str | None]


class YtDlpInfo(YtDlpFormat):
    """yt-dlp's result for a completed download, limited to the fields Scribe reads."""
    id: str
    title: NotRequired[str | None]
    channel: NotRequired[str | None]
    duration: NotRequired[float | None]
    upload_date: NotRequired[str | None]
    requested_formats: NotRequired[list[YtDlpFormat] | None]
    requested_downloads: NotRequired[list[YtDlpDownload] | None]


class TransferStatus(TypedDict):
    """A yt-dlp progress-hook update, limited to the fields Scribe reports; an unknown value is None."""
    status: str
    downloaded_bytes: NotRequired[int | None]
    total_bytes: NotRequired[int | None]
    total_bytes_estimate: NotRequired[float | None]
    speed: NotRequired[float | None]
    eta: NotRequired[float | None]


class CookieOptions(TypedDict):
    """yt-dlp options that supply the user's YouTube session: a browser profile or a cookie file."""
    cookiesfrombrowser: NotRequired[tuple[str, str | None, None, None]]
    cookiefile: NotRequired[io.StringIO]


class MediaError(RuntimeError):
    pass


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def youtube_id(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.netloc.lower()
        path = parts.path.rstrip("/").split("/")
        if parts.scheme in ("http", "https"):
            ids: list[str] = []
            if host == "youtu.be" and len(path) == 2:
                ids = path[1:]
            elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
                if path == ["", "watch"]:
                    ids = parse_qs(parts.query, keep_blank_values=True).get("v", [])
                elif len(path) == 3 and path[1] in ("shorts", "embed", "live", "v"):
                    ids = path[2:]
            if len(ids) == 1 and VIDEO_ID.fullmatch(ids[0]):
                return ids[0]
    except ValueError:
        pass
    raise MediaError("--youtube requires one YouTube video URL (watch, share, Shorts or embed), e.g. "
                     "https://www.youtube.com/watch?v=VIDEO_ID.")


def ffmpeg_version(executable: str | Path) -> str | None:
    try:
        result = subprocess.run([executable, "-version"], check=True, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.match(r"ffmpeg version n?((\d+)\.[^\s]+)", result.stdout)
    if match and int(match[2]) >= 6:
        return cast(str, match[1])  # group 1 always takes part in a match
    return None


def ffmpeg_hint() -> Path:
    return Path(sys.prefix) / ".scribe-ffmpeg"


def system_ffmpeg() -> str | None:
    try:
        remembered = ffmpeg_hint().read_text().strip()
    except OSError:
        remembered = ""
    candidates = (os.getenv("IMAGEIO_FFMPEG_EXE"), shutil.which("ffmpeg"), remembered)
    for candidate in dict.fromkeys(filter(None, candidates)):
        executable = shutil.which(candidate)
        if executable and ffmpeg_version(executable):
            return os.path.abspath(executable)
    return None


def bundled_ffmpeg() -> str | None:
    pattern = BUNDLED_FFMPEG.get(core.platform_id() or "")
    if pattern is None:
        return None
    try:
        import imageio_ffmpeg
        binaries = Path(imageio_ffmpeg.__file__).with_name("binaries")
        binary = next(binaries.glob(pattern), None)
        if binary and ffmpeg_version(binary):
            return str(binary)
    except ImportError:
        pass
    return None


def prepare_ffmpeg() -> bool:
    """Remember a usable system path, or confirm the optional bundle is healthy."""
    executable = system_ffmpeg()
    if executable:
        hint = ffmpeg_hint()
        # The launcher can run concurrently. A reader sees either complete path.
        with tempfile.NamedTemporaryFile(mode="w", dir=hint.parent, delete=False) as temp:
            temp.write(executable + "\n")
        try:
            os.replace(temp.name, hint)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return True
    return bundled_ffmpeg() is not None


def ffmpeg_executable() -> str:
    executable = system_ffmpeg() or bundled_ffmpeg()
    if executable is None:
        raise MediaError("FFmpeg 6 or newer is required. Run ./scribe.sh --setup to prepare FFmpeg.")
    return executable


def deno_executable() -> Path:
    return Path(sysconfig.get_path("scripts")) / "deno"


def ensure_media_tools(say: Callable[[str], object]) -> None:
    try:
        import yt_dlp
        import yt_dlp_ejs
        versions = [importlib.metadata.version(name) for name in ("yt-dlp", "yt-dlp-ejs")]
        runtime = subprocess.run([deno_executable(), "--version"], check=True, capture_output=True, text=True, timeout=15)
        versions.append(" ".join(runtime.stdout.splitlines()[0].split()[:2]))
        executable = ffmpeg_executable()
        versions.append(f"FFmpeg {ffmpeg_version(executable)} ({executable})")
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError, IndexError):
        raise MediaError("Media tools are unavailable. Run ./scribe.sh --setup to prepare yt-dlp, EJS, Deno and FFmpeg.") from None
    say(f"Media tools ready: yt-dlp {versions[0]}, EJS {versions[1]}, {versions[2]}, {versions[3]}.")


def verify_video(path: Path, duration: float | None = None) -> bool:
    """Decode both tracks before publication and check for a prematurely ended transfer."""
    if path.suffix.lower() not in MEDIA_EXTENSIONS or path.is_symlink() or not path.is_file():
        return False
    result = subprocess.run([ffmpeg_executable(), "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode",
                             "-abort_on", "empty_output_stream", "-i", str(path), "-map", "0:V:0", "-map", "0:a:0",
                             "-progress", "pipe:1", "-nostats", "-f", "null", "-"], capture_output=True, text=True)
    if result.returncode or result.stderr:
        return False
    if isinstance(duration, (int, float)) and duration > 3:
        times = re.findall(r"(?m)^out_time_us=(\d+)$", result.stdout)
        return bool(times) and int(times[-1]) / 1_000_000 >= duration - 3
    return True


class DownloadProgress:
    def __init__(self, say: Callable[[str], object], initial_stage: str = "YouTube download") -> None:
        self.say = say
        self.initial_stage = initial_stage
        self.finished = threading.Event()
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)
        self.label = ""
        self.started: float = 0
        self.detail = ""

    def stage(self, label: str) -> None:
        self.label, self.started, self.detail = label, time.monotonic(), ""
        self.say(f"  {label}...")

    def __enter__(self) -> Self:
        self.stage(self.initial_stage)
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.finished.set()
        self.thread.join()

    def heartbeat(self) -> None:
        while not self.finished.wait(core.PROGRESS_INTERVAL):
            elapsed = int(time.monotonic() - self.started)
            self.say(f"  {self.label} · elapsed {elapsed}s{self.detail}")

    def transfer(self, status: TransferStatus) -> None:
        if status.get("status") == "downloading":
            done = status.get("downloaded_bytes") or 0
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            detail = f" · {done / 1_000_000:.1f} MB"
            if total:
                detail += f" ({min(done / total, 1):.0%})"
            if speed := status.get("speed"):
                detail += f" · {speed / 1_000_000:.1f} MB/s"
            if (eta := status.get("eta")) is not None:
                detail += f" · ETA {int(eta)}s"
            self.detail = detail

    def postprocess(self, status: Mapping[str, object]) -> None:
        if status.get("status") == "started" and status.get("postprocessor") == "Merger":
            self.stage("FFmpeg merge")


class DownloadMessages:
    """Classify extractor diagnostics without forwarding raw text or cookie data."""
    def __init__(self) -> None:
        self.warnings: set[ExtractorIssue] = set()

    def debug(self, _message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        self.warnings.add(self.reason(message))

    error = warning

    @staticmethod
    def reason(message: str) -> ExtractorIssue:
        message = message.lower()
        if re.search(r"find-generic-password failed|cannot decrypt .*cookies|cookies could not be decrypted", message):
            return "cookie-read"
        if re.search(r"unable to open for writing|permission denied|no space left on device|read-only file system", message):
            return "disk"
        if re.search(r"\bhttp(?: error| status(?: code)?)? 403\b", message):
            return "403"
        if re.search(r"cookies?.*(?:no longer valid|expired)|(?:expired|invalidated).*session", message):
            return "expired"
        if re.search(r"private video|video is private|for members only|members.only|(?:account|membership) required|not (?:been )?granted access", message):
            return "access"
        if re.search(r"(?:sign[ -]in|log[ -]in) to (?:confirm|view|watch|access|continue|verify)|"
                     r"(?:please|must|need to|requires? you to) (?:sign[ -]in|log[ -]in)|"
                     r"(?:sign[ -]in|login|authentication) (?:is )?required", message):
            return "sign-in"
        if re.search(r"javascript runtime|challenge solving failed|ejs.*(?:unavailable|not found)", message):
            return "javascript"
        if re.search(r"unable to download (?:api|webpage)|network|timed out|certificate|resolve host|getaddrinfo", message):
            return "network"
        if "ffmpeg" in message:
            return "ffmpeg"
        if re.search(r"video unavailable|video is not available|has been removed", message):
            return "unavailable"
        return "unknown"

    def failure(self, exc: Exception, authenticated: bool) -> NoReturn:
        cause = self.reason(str(exc))
        if authenticated and cause in ("unknown", "sign-in", "access") and "cookie-read" in self.warnings:
            raise MediaError("yt-dlp could not read or decrypt the supplied browser session. Check browser and Keychain permissions.") from None
        if authenticated and (cause == "expired" or "expired" in self.warnings):
            raise MediaError("The supplied YouTube session has expired. Sign in again or export a fresh cookie file.") from None
        if authenticated and cause in ("sign-in", "access"):
            raise MediaError("YouTube rejected the supplied session or the account lacks access to this video.") from None
        if cause == "unknown" and "javascript" in self.warnings:
            cause = "javascript"
        messages = {
            "403": "YouTube returned HTTP 403 while downloading the video.",
            "disk": "Could not write the YouTube download. Check the output directory permissions and disk space.",
            "javascript": "YouTube extraction could not use its JavaScript support. Check Deno and EJS with ./scribe.sh --setup.",
            "network": "The connection to YouTube failed. Check the network and try again.",
            "ffmpeg": "FFmpeg could not finish the YouTube media. Check the available disk space and run ./scribe.sh --setup.",
            "unavailable": "YouTube reports that this video is unavailable.",
        }
        raise MediaError(messages.get(cause, "yt-dlp could not download this completed YouTube video.")) from None


class SignInRequired(MediaError):
    pass


def _reject_live(info: Mapping[str, object], *, incomplete: bool) -> None:
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise MediaError("--youtube accepts completed videos. Wait until YouTube finishes processing the stream.")


def read_cookie_file(path: Path) -> io.StringIO:
    """Reject malformed lines before yt-dlp can echo them in its parser warnings."""
    try:
        contents = path.expanduser().read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise MediaError("Could not read the supplied Netscape cookie file.") from None
    lines = contents.splitlines()
    if not lines or not NETSCAPE_MAGIC_RGX.match(lines[0]):
        raise MediaError("The supplied cookie file must use Netscape format.")
    for line in lines[1:]:
        if not line.strip() or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        fields = line.removeprefix("#HttpOnly_").split("\t")
        if (len(fields) != 7 or fields[1] != ("TRUE" if fields[0].startswith(".") else "FALSE")
                or fields[3] not in ("TRUE", "FALSE")
                or (fields[4] and (not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", fields[4])
                                   or not math.isfinite(float(fields[4]))))):
            raise MediaError("The supplied Netscape cookie file contains a malformed entry.")
    return io.StringIO(contents)


def youtube_credentials(cookie_file: Path | None, browser: str | None) -> CookieOptions:
    if browser is not None:
        name, _, profile = browser.partition(":")
        return {"cookiesfrombrowser": (name.lower(), profile or None, None, None)}
    if cookie_file is not None:
        # yt-dlp updates the jar when closing. Keep that write in memory.
        return {"cookiefile": read_cookie_file(cookie_file)}
    return {}


def download_attempt(url: str, scratch: Path, say: Callable[[str], object], *, cookie_file: Path | None = None,
                     browser: str | None = None) -> YtDlpInfo:
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.cookies import CookieLoadError
        from yt_dlp.utils import DownloadError
        ffmpeg = ffmpeg_executable()
        deno = deno_executable()
        if not os.access(deno, os.X_OK):
            raise FileNotFoundError
    except (ImportError, OSError, RuntimeError):
        raise MediaError("YouTube download tools are unavailable. Run ./scribe.sh --setup first.") from None
    logger = DownloadMessages()
    with DownloadProgress(say) as progress:
        # types-yt-dlp rejects documented values used in these options (cachedir=False, skip_download=True,
        # a cookie stream, a browser tuple with None, a keyword-only match_filter, hooks reading a TypedDict) and
        # demands logger methods yt-dlp never calls. Every YoutubeDL(options) call here therefore carries an ignore.
        options: dict[str, object] = {
            "outtmpl": str(scratch).replace("%", "%%") + "/video.%(ext)s", "noplaylist": True,
            "allowed_extractors": ["youtube"], "match_filter": _reject_live,
            "ffmpeg_location": ffmpeg, "js_runtimes": {"deno": {"path": str(deno)}},
            "cachedir": False, "quiet": True, "logger": logger,
            "progress_hooks": [progress.transfer], "postprocessor_hooks": [progress.postprocess]}
        try:
            options.update(youtube_credentials(cookie_file, browser))
            with YoutubeDL(options) as downloader:  # ty: ignore[invalid-argument-type]  # narrower stub, see above
                # types-yt-dlp's info dict lacks requested_downloads and several stream fields Scribe reads.
                return cast(YtDlpInfo, downloader.extract_info(url, download=True))
        except CookieLoadError:
            raise MediaError("yt-dlp could not read the supplied browser session or Netscape cookie file.") from None
        except DownloadError as exc:
            authenticated = browser is not None or cookie_file is not None
            if not authenticated and logger.reason(str(exc)) in ("sign-in", "access"):
                raise SignInRequired("YouTube requires sign-in for this video. Rerun with "
                                     f"./scribe.sh --youtube '{url}' --cookies-from-browser brave "
                                     "or use --cookies FILE with a Netscape cookie file.") from None
            logger.failure(exc, authenticated)
        except (OSError, ValueError):
            if cookie_file is not None or browser is not None:
                raise MediaError("yt-dlp could not use the supplied browser session or Netscape cookie file.") from None
            raise MediaError("yt-dlp could not read or write the download files.") from None


COMMENT_FIELDS = ("id", "parent", "author", "text")
YOUTUBE_TOP_COMMENT_LIMIT = 100


def normalize_youtube_comments(entries: Iterable[object]) -> tuple[list[YouTubeComment], bool]:
    rows: list[YouTubeComment] = []
    seen, invalid = set(), False
    for entry in entries:
        if (not isinstance(entry, dict) or any(not isinstance(entry.get(key), str) for key in ("id", "parent", "text"))
                or not entry["id"] or entry["id"] == "root" or not entry["parent"]):
            invalid = True
            continue
        if entry["id"] in seen:
            continue
        seen.add(entry["id"])
        row = {key: entry.get(key) for key in COMMENT_FIELDS}
        if not isinstance(row["author"], str):
            row["author"] = ""
        label = entry.get("published", entry.get("_time_text"))
        if isinstance(label, str) and label.strip():
            row["published"] = label
        rows.append(cast(YouTubeComment, row))  # id, parent and text checked above; author normalized
    return rows, invalid


class CommentMessages(DownloadMessages):
    def __init__(self) -> None:
        super().__init__()
        self.incomplete = False
        self.confirmed_empty = False
        self.confirmed_disabled = False

    def debug(self, message: str) -> None:  # ty: ignore[lost-keyword-for-regular-parameter]  # yt-dlp passes it positionally
        # yt-dlp's returned comment_count is computed from extracted rows.
        # Its comment-header progress marker reflects the upstream count.
        if re.fullmatch(r"\[youtube\] Downloading ~0 comments", message.strip()):
            self.confirmed_empty = True

    def warning(self, message: str) -> None:
        super().warning(message)
        if re.search(r"YouTube said:.*\bcomments?\s+(?:(?:on|for) this video\s+)?"
                     r"(?:(?:are|have been)\s+)?(?:turned off|disabled)\b", message, re.I):
            self.confirmed_disabled = True
        if re.search(r"\b(?:sign|log)[ -]in to (?:see|read) comments\b", message, re.I):
            self.warnings.add("sign-in")
        if re.search(r"comments looping|incomplete data.*(?:giving up|retrying did not help|reply thread)|"
                     r"unable to download comment", message, re.I):
            self.incomplete = True

    def error(self, message: str) -> None:
        super().warning(message)
        self.incomplete = True


def fetch_youtube_comments(video_id: str, args: argparse.Namespace, say: Callable[[str], object], *,
                           top: bool = False) -> tuple[CommentStatus, list[YouTubeComment]]:
    """Retrieve the full discussion or YouTube's top threads without downloading media."""
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.cookies import CookieLoadError
        from yt_dlp.utils import DownloadError
    except ImportError:
        raise MediaError("YouTube comment extraction tools are unavailable.") from None
    credentials = (args.cookies, args.cookies_from_browser)
    extractor_args = {"comment_sort": ["top" if top else "new"], "raise_incomplete_data": ["true"]}
    if top:
        # yt-dlp limits total comments, parents, replies, and replies per thread.
        limit = str(YOUTUBE_TOP_COMMENT_LIMIT)
        extractor_args["max_comments"] = [limit, limit, "0", "0"]
    stage = "Fetching top YouTube comments" if top else "Fetching YouTube comments"
    for cookie_file, browser in ((None, None), credentials) if any(credentials) else ((None, None),):
        logger = CommentMessages()
        options: dict[str, object] = {
            "getcomments": True, "noplaylist": True, "allowed_extractors": ["youtube"],
            "ignore_no_formats_error": True, "ignoreerrors": True,
            "cachedir": False, "quiet": True, "logger": logger, "socket_timeout": 20,
            "extractor_args": {"youtube": extractor_args},
            "js_runtimes": {"deno": {"path": str(deno_executable())}}}
        try:
            options.update(youtube_credentials(cookie_file, browser))
            with DownloadProgress(say, initial_stage=stage), \
                    YoutubeDL(options) as downloader:  # ty: ignore[invalid-argument-type]  # narrower stub, see download_attempt
                info = downloader.extract_info(watch_url(video_id), download=False)
        except DownloadError as exc:
            logger.error(str(exc))
            info = None
        except (CookieLoadError, OSError, ValueError):
            info = None
        if not cookie_file and not browser and any(credentials) and logger.warnings & {"sign-in", "access"}:
            say("  YouTube requires sign-in for comments; retrying with the supplied cookie source.")
            continue
        if not isinstance(info, dict) or info.get("id") != video_id:
            return "unavailable", []
        raw = info.get("comments")
        count = info.get("comment_count")
        if isinstance(raw, list):
            rows, malformed = normalize_youtube_comments(raw)
            if top:
                parents = [row for row in rows if row["parent"] == "root"]
                malformed |= len(parents) != len(rows)
                rows = parents[:YOUTUBE_TOP_COMMENT_LIMIT]
            if rows:
                status = "partial" if malformed or count is None or logger.incomplete else "complete"
                return status, rows
            if not raw and count == 0 and logger.confirmed_empty and not logger.incomplete:
                return "empty", []
        if raw is None and count is None and logger.confirmed_disabled and not logger.incomplete:
            return "disabled", []
        return "unavailable", []
    return "unavailable", []


def youtube_publication_day(value: object) -> date | None:
    """Parse a YouTube calendar day without deriving it from a timestamp."""
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2})", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def lookup_youtube_publication_day(video_id: str, args: argparse.Namespace,
                                   say: Callable[[str], object]) -> date | None:
    """Try a metadata-only date lookup for a previously verified download."""
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.cookies import CookieLoadError
        from yt_dlp.utils import DownloadError
    except ImportError:
        return None
    credentials = (args.cookies, args.cookies_from_browser)
    attempts = ((None, None), credentials) if any(credentials) else ((None, None),)
    with DownloadProgress(say, initial_stage="Looking up YouTube publication date"):
        for cookie_file, browser in attempts:
            logger = DownloadMessages()
            options: dict[str, object] = {
                "skip_download": True, "noplaylist": True, "allowed_extractors": ["youtube"],
                "ignore_no_formats_error": True, "cachedir": False, "quiet": True, "logger": logger,
                "socket_timeout": 10, "retries": 0, "extractor_retries": 0,
                "js_runtimes": {"deno": {"path": str(deno_executable())}}}
            try:
                options.update(youtube_credentials(cookie_file, browser))
                with YoutubeDL(options) as downloader:  # ty: ignore[invalid-argument-type]  # narrower stub, see download_attempt
                    info = downloader.extract_info(watch_url(video_id), download=False)
            except DownloadError as exc:
                logger.error(str(exc))
                info = None
            except (CookieLoadError, MediaError, OSError, ValueError):
                return None
            if isinstance(info, dict) and info.get("id") == video_id:
                day = youtube_publication_day(info.get("upload_date"))
                if day is not None:
                    return day
            if not logger.warnings & {"sign-in", "access"}:
                break
    return None


def downloaded_file(info: Mapping[str, object], video_id: str, scratch: Path) -> Path:
    """The one file yt-dlp says it saved for this video, or MediaError."""
    downloads = cast("list[YtDlpDownload]", info.get("requested_downloads") or [])
    file = Path(downloads[0].get("filepath") or "") if len(downloads) == 1 else Path()
    if file.parent != scratch or info.get("id") != video_id:
        raise MediaError("yt-dlp did not return a completed media file for this video.")
    return file


def _source_metadata(info: YtDlpInfo, video_id: str) -> YouTubeVideoDetails:
    fields = ("format_id", "ext", "vcodec", "acodec", "width", "height", "fps", "language", "abr")
    streams = info.get("requested_formats") or [info]
    # Keys come from the fixed tuples here; the comprehensions leave out None values.
    metadata = cast(YouTubeVideoDetails, {
        "id": video_id, "url": watch_url(video_id),
        **{key: info[key] for key in ("title", "channel", "duration", "language") if info.get(key) is not None},
        "streams": [{key: stream[key] for key in fields if stream.get(key) is not None} for stream in streams]})
    day = youtube_publication_day(info.get("upload_date"))
    if day is not None:
        metadata["publication_date"] = day.isoformat()
    return metadata


def _publish_media(source: Path, target: Path) -> None:
    if sys.platform != "darwin":
        os.link(source, target)
        return
    from ctypes import CDLL, c_char_p, c_int, c_uint, get_errno
    rename = CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [c_char_p, c_char_p, c_uint]
    rename.restype = c_int
    if rename(os.fsencode(source), os.fsencode(target), 0x00000004) == 0:  # RENAME_EXCL
        return
    error = get_errno()
    if error in (errno.ENOTSUP, errno.EINVAL):
        # Some volumes lack exclusive rename. Reserve the name before replacing it.
        with target.open("xb"):
            pass
        try:
            os.replace(source, target)
        except OSError:
            target.unlink(missing_ok=True)
            raise
    else:
        raise OSError(error, os.strerror(error), target)


def _published_name(output: Path, title: str, video_id: str, extension: str) -> Path:
    title = "".join(" " if c in "/\\:" else c for c in title if not unicodedata.category(c).startswith("C"))
    title = " ".join(title.split()).strip(". ")
    # Leave space for collision suffixes and Scribe's report/temporary filenames.
    title = title.encode()[:150].decode(errors="ignore").rstrip(". ")
    number = 1
    while True:
        label = f"{title} [{video_id}]" if title else video_id
        if number > 1:
            label = f"{title or 'Video'} ({number}) [{video_id}]"
        reserved = (*MEDIA_EXTENSIONS, ".log.md", ".summary.md", ".summary.html", ".summary.err")
        if not any(os.path.lexists(output / (label + suffix)) for suffix in reserved):
            return output / (label + extension)
        number += 1


def _state_file(state: Path, video_id: str, suffix: str) -> Path:
    # Video IDs are case-sensitive even on case-insensitive volumes.
    return state / f"{video_id.encode().hex()}{suffix}"


@contextmanager
def video_lock(source: VideoSource, output: Path, video_id: str, say: Callable[[str], object]) -> Generator[Path]:
    """Hold the lock of one video and yield the source's state folder."""
    state = output / source.state_folder
    state.mkdir(parents=True, exist_ok=True)
    with waiting_lock(_state_file(state, video_id, ".lock"), f"Waiting for the active {source.name} run for {video_id}...", say):
        yield state


@contextmanager
def waiting_lock(path: Path, waiting: str, say: Callable[[str], object]) -> Generator[None]:
    """Hold the lock on a file, saying `waiting` if another run holds it. The system releases it with the process."""
    import fcntl
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say(waiting)
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def reuse_video(source: VideoSource, video_id: str, output: Path, state: Path,
                say: Callable[[str], object]) -> tuple[Path, VideoRecord] | None:
    """Find an earlier download by its ID and hash, also after a rename that kept the ID."""
    record_path = _state_file(state, video_id, ".json")
    saved = core.read_json(record_path, {})
    if (not isinstance(saved, dict) or saved.get("id") != video_id
            or not re.fullmatch(r"[a-f0-9]{64}", str(saved.get("sha256")))):
        return None
    named = re.compile(rf"(?:{re.escape(video_id)}|.+ \[{re.escape(video_id)}\])")
    candidates = sorted(output.iterdir(), key=lambda path: path.name != saved.get("filename"))
    for path in candidates:
        if (not named.fullmatch(path.stem) or path.suffix.lower() not in MEDIA_EXTENSIONS
                or path.is_symlink() or not path.is_file()):
            continue
        try:
            if core.digest_file(path) != saved["sha256"]:
                continue
        except OSError:
            continue
        if str(path) != saved.get("media_path"):
            saved.update(filename=path.name, media_path=str(path))
            core.save_json(record_path, saved)
        say(f"Reusing verified {source.name} video: {path.name}")
        return path, cast(VideoRecord, saved)  # Scribe's own file, matched by id and media digest above
    return None


def publish_video(source: VideoSource, download: Path, details: VideoDetails, output: Path, state: Path,
                  say: Callable[[str], object]) -> tuple[Path, VideoRecord]:
    """Verify a completed download, save its record and move it to the output folder under a free name."""
    with DownloadProgress(say, initial_stage=f"Verifying {source.name} media"):
        if not verify_video(download, details.get("duration")):
            raise MediaError(f"The completed {source.name} download must contain readable video and audio in MKV, MP4 or WebM.")
    target = _published_name(output, details.get("title") or "", details["id"], download.suffix.lower())
    record: VideoRecord = {**details, "filename": target.name, "media_path": str(target),
                           "sha256": core.digest_file(download)}
    # Publish without replacing unrelated files. Keep the verified media if processing fails.
    core.save_json(_state_file(state, details["id"], ".json"), record)
    _publish_media(download, target)
    say(f"Saved {source.name} video: {target}")
    return target, record


def obtain_youtube(video_id: str, output: Path, state: Path, args: argparse.Namespace, *,
                   say: Callable[[str], object]
                   ) -> tuple[Path, YouTubeMetadata]:  # ty: ignore[invalid-implicit-return]  # the authenticated attempt returns or raises
    summary_only = getattr(args, "summary_only", False)
    if reused := reuse_video(YOUTUBE, video_id, output, state, say):
        path, saved = reused[0], cast(YouTubeMetadata, reused[1])  # saved from YouTubeVideoDetails below
        if summary_only and youtube_publication_day(saved.get("publication_date")) is None:
            day = lookup_youtube_publication_day(video_id, args, say)
            if day is not None:
                saved["publication_date"] = day.isoformat()
                try:
                    core.save_json(_state_file(state, video_id, ".json"), saved)
                except OSError:
                    say("  Could not save the publication date for future reports.")
        return path, saved

    if summary_only:
        raise MediaError("--summary-only needs a verified local YouTube download and its saved transcript.")
    for authenticated in (False, True):
        with tempfile.TemporaryDirectory(prefix=f"{video_id}-", dir=state) as temp:
            scratch = Path(temp)
            try:
                info = download_attempt(watch_url(video_id), scratch, say, cookie_file=args.cookies if authenticated else None,
                                        browser=args.cookies_from_browser if authenticated else None)
            except SignInRequired:
                if authenticated or (args.cookies is None and args.cookies_from_browser is None):
                    raise
                say("YouTube requires sign-in; retrying with the supplied cookie source.")
                continue
            filepath = downloaded_file(info if isinstance(info, dict) else {}, video_id, scratch)
            target, record = publish_video(YOUTUBE, filepath, _source_metadata(info, video_id), output, state, say)
            return target, cast(YouTubeMetadata, record)  # the YouTubeVideoDetails given above plus the record fields


if __name__ == "__main__":
    raise SystemExit(0 if sys.argv[1:] == ["--prepare-ffmpeg"] and prepare_ffmpeg() else 1)
