"""Telegram acquisition: the link of one post, the ways to get its video, and --tg-video-download."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
import re
import shlex
import tempfile
from typing import cast
from urllib.parse import parse_qs, urlsplit

import core
import media_input


TELEGRAM = media_input.VideoSource("Telegram", ".scribe-telegram")
CHANNEL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
NUMBER = re.compile(r"[1-9][0-9]{0,18}")
OFFLINE_ERROR = "A Telegram download requires online mode. Use -f with the saved video in --offline mode."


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
            raise _rejected("This is an invitation, not the link of a post.")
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


def _rejected(problem: str) -> media_input.MediaError:
    return media_input.MediaError(
        f"{problem} In Telegram, open the menu of the post that holds the video and choose Copy Link or Copy Post Link. "
        "A post link looks like https://t.me/CHANNEL/123 or https://t.me/c/CHANNEL_ID/123.")


def web_failure(message: str) -> media_input.MediaError:
    """Name the cause of a failed web download without forwarding the text yt-dlp reported."""
    reason = media_input.DownloadMessages.reason(message)
    if reason == "disk":
        return media_input.MediaError(
            "Could not write the Telegram download. Check the output directory permissions and disk space.")
    if status := re.search(r"\bHTTP Error (\d{3})\b", message):
        return media_input.MediaError(f"Telegram's web server answered with HTTP {status[1]}. Try again later.")
    if reason == "network" or re.search(r"unable to download|got error|content too short|did not get any data", message, re.I):
        return media_input.MediaError("The connection to Telegram failed. Check the network and try again.")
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
    downloads = cast("list[media_input.YtDlpDownload]", info.get("requested_downloads") or [])
    file = Path(downloads[0].get("filepath") or "") if len(downloads) == 1 else Path()
    if file.parent != scratch or info.get("id") != post.number:
        raise media_input.MediaError("yt-dlp did not return a completed media file for this Telegram post.")
    details: media_input.VideoDetails = {"id": post.id, "url": post.url}
    # For a post without text "title" is a name yt-dlp made up; "fulltitle" is what the page had.
    if isinstance(title := info.get("fulltitle"), str) and title:
        details["title"] = title
    if isinstance(duration := info.get("duration"), (int, float)):
        details["duration"] = duration
    return file, details


def obtain(post: TelegramPost, output: Path, state: Path, *, saved_only: bool = False) -> Path:
    """The verified video of a post in the output folder, saved earlier or downloaded now.

    The caller holds the post's lock, `media_input.video_lock(TELEGRAM, ...)`, which yields `state`.
    `saved_only` is --summary-only: without an earlier download it raises MediaError.
    """
    if reused := media_input.reuse_video(TELEGRAM, post.id, output, state, core.say):
        return reused[0]
    if saved_only:
        raise media_input.MediaError("--summary-only needs a verified local Telegram download and its saved transcript.")
    with tempfile.TemporaryDirectory(prefix=f"{post.id}-", dir=state) as temp:
        found = download_from_web(post, Path(temp)) if post.public else None
        if found is None:
            raise sign_in_required(post)
        file, details = found
        return media_input.publish_video(TELEGRAM, file, details, output, state, core.say)[0]


def sign_in_required(post: TelegramPost) -> media_input.MediaError:
    """Why the anonymous route gave no file."""
    cause = ("Telegram's public web page does not offer this video: the file is too big for the page, or the post "
             "has no video." if post.public else "This post is in a private channel.")
    return media_input.MediaError(f"{cause} Downloading it needs a Telegram sign-in, which is not supported yet. "
                                  "You can save the video in the Telegram app and pass the file with -f.")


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
