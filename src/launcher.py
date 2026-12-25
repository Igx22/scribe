"""launcher: the window that builds a scribe.sh command and starts it in a new console window.

`./scribe.sh` without arguments, or with --ui, shows launcher.html in the system web view through
pywebview. The page chooses a recording, a YouTube link or a Telegram post and the options; Run builds
an ordinary scribe.sh command and starts it in a new console window, so the command line stays the
single way a run happens. The functions named native_* are the only ones that touch the operating system, and each
has a macOS and a Linux branch; tests replace them.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
from typing import Literal, NamedTuple, NoReturn, TypedDict
import webbrowser

import billing
import core
import media_input
import model_setup
import recording_monitor
import telegram_video

PAGE = core.SOURCE_DIR / "launcher.html"
TITLE = "Scribe"
WIDTH, HEIGHT = 420, 492  # the content area is 28 px shorter on macOS
FILE_TYPES = ("Video (*.mkv;*.mp4;*.webm)",)
# A selected link may lack its scheme, for example youtu.be/VIDEO_ID or t.me/CHANNEL/123.
LINK_HOSTS = ("youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "t.me")
# Linux has no one terminal: TERMINAL first, then Debian's alternative, then common ones.
LINUX_TERMINALS = ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm")
# Asks macOS for the application that opens https links: the default browser, or a browser picker.
DEFAULT_BROWSER_JXA = """ObjC.import('AppKit');
function run() {
    var app = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString('https://example.invalid/'));
    if (!app || app.isNil()) throw new Error('No default HTTPS browser is configured');
    return ObjC.unwrap(app.path);
}
"""
TERMINAL_APPLESCRIPT = """on run argv
    tell application "Terminal"
        activate
        do script (item 1 of argv)
    end tell
end run
"""

FILE_MISSING = "Choose a file first."
FILE_TYPE = "Scribe takes MKV, MP4 or WebM files."
URL_MISSING = "Enter a YouTube link first."
URL_INVALID = "That doesn't look like a YouTube video link."
BROWSER_MISSING = "Choose a browser for the cookies."
POST_MISSING = "Enter a Telegram post link first."
POST_INVITATION = "This is an invitation. Copy the link of a post instead."
POST_INVALID = "That doesn't look like a Telegram post link."

SIGNED_IN = "Signed in to Telegram"
NOT_SIGNED_IN = "Not signed in · a QR code may appear in the terminal"


class Browser(NamedTuple):
    """A browser yt-dlp reads cookies from, as macOS and Linux name it."""
    name: str                      # the --cookies-from-browser value
    label: str
    mac_app: str                   # application bundle in /Applications or ~/Applications
    mac_profiles: str              # Chromium profile root under ~/Library/Application Support
    linux_commands: tuple[str, ...]
    linux_profiles: str            # Chromium profile root under ~/.config


# In order of preference when the default browser is not among them.
BROWSERS = (
    Browser("chrome", "Chrome", "Google Chrome.app", "Google/Chrome",
            ("google-chrome", "google-chrome-stable"), "google-chrome"),
    Browser("brave", "Brave", "Brave Browser.app", "BraveSoftware/Brave-Browser",
            ("brave-browser", "brave"), "BraveSoftware/Brave-Browser"),
    Browser("edge", "Edge", "Microsoft Edge.app", "Microsoft Edge",
            ("microsoft-edge", "microsoft-edge-stable"), "microsoft-edge"),
    Browser("chromium", "Chromium", "Chromium.app", "Chromium", ("chromium", "chromium-browser"), "chromium"),
    Browser("vivaldi", "Vivaldi", "Vivaldi.app", "Vivaldi", ("vivaldi", "vivaldi-stable"), "vivaldi"),
    Browser("opera", "Opera", "Opera.app", "", ("opera",), ""),
    Browser("firefox", "Firefox", "Firefox.app", "", ("firefox",), ""),
    Browser("safari", "Safari", "Safari.app", "", (), ""),
)


class BrowserChoice(TypedDict):
    value: str
    label: str


class FileInfo(TypedDict):
    path: str
    name: str
    size: int | None


class BillingLine(TypedDict):
    """The window's line about what pays for OpenAI requests; the window only shows it."""
    text: str
    warning: bool


class WindowState(TypedDict):
    """What launcher.html shows when it opens."""
    mode: Literal["file", "youtube"]
    file: FileInfo | None
    url: str
    data_dir: str
    browsers: list[BrowserChoice]
    error: str
    notice: str
    billing: BillingLine
    telegram: str  # whether a Telegram sign-in is saved


class Choice(TypedDict):
    """What the page sends when the user presses Run."""
    mode: Literal["file", "youtube", "telegram"]
    file: str
    url: str  # the link on the chosen tab
    judge: bool
    cookies: bool
    browser: str
    download_only: bool  # counts on the Telegram tab only


def current_system() -> Literal["darwin", "linux"]:
    """Scribe targets macOS and Linux; any other system takes the Linux branches."""
    return "darwin" if sys.platform == "darwin" else "linux"


def chromium_profile(root: Path) -> str | None:
    """The profile of the browser's last used window; None for the default profile or an unreadable state."""
    try:
        profile = json.loads((root / "Local State").read_text(encoding="utf-8"))["profile"]["last_used"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (isinstance(profile, str) and profile not in ("", "Default") and ":" not in profile
            and profile.isprintable() and (root / profile).is_dir()):
        return profile
    return None


def profile_root(browser: Browser, system: str, home: Path) -> Path | None:
    if system == "darwin":
        return home / "Library/Application Support" / browser.mac_profiles if browser.mac_profiles else None
    return home / ".config" / browser.linux_profiles if browser.linux_profiles else None


def is_default(browser: Browser, system: str, default: str) -> bool:
    """macOS names the default browser by its application path, Linux by its desktop entry."""
    if system == "darwin":
        return Path(default).name == browser.mac_app
    entry = default.strip().lower().removesuffix(".desktop")
    # Snap names its entries PACKAGE_APPLICATION, for example firefox_firefox.desktop.
    return entry in browser.linux_commands or entry.split("_")[0] in browser.linux_commands


def browser_choices(system: str, home: Path, installed: Callable[[Browser], bool],
                    default: str | None) -> list[BrowserChoice]:
    """Installed cookie browsers, the default browser first; a Chromium browser names its last used profile."""
    found = [browser for browser in BROWSERS if installed(browser)]
    first = next((browser for browser in found if default and is_default(browser, system, default)), None)
    if first is not None:
        found = [first, *(browser for browser in found if browser is not first)]
    choices: list[BrowserChoice] = []
    for browser in found:
        value, label = browser.name, browser.label
        root = profile_root(browser, system, home)
        profile = chromium_profile(root) if root is not None else None
        if profile:
            value, label = f"{value}:{profile}", f"{label}, {profile}"
        if browser is first:
            label += " (default browser)"
        choices.append({"value": value, "label": label})
    return choices


def normalize_url(text: str) -> str:
    """Trim a pasted link and add the https:// a bare youtu.be/…, youtube.com/… or t.me/… link lacks."""
    text = text.strip()
    if text.lower().startswith(tuple(host + "/" for host in LINK_HOSTS)):
        text = "https://" + text
    return text


def file_info(path: str) -> FileInfo:
    try:
        size: int | None = Path(path).stat().st_size
    except OSError:
        size = None
    return {"path": path, "name": Path(path).name, "size": size}


def choice_error(choice: Choice, browsers: Sequence[BrowserChoice]) -> str:
    """The hint the window shows under the form; empty when the choice can run."""
    if choice["mode"] == "file":
        if not choice["file"]:
            return FILE_MISSING
        path = Path(choice["file"])
        if path.suffix.lower() not in media_input.MEDIA_EXTENSIONS:
            return FILE_TYPE
        if not path.is_file():
            return f"File not found: {path}"
    elif choice["mode"] == "telegram":
        url = normalize_url(choice["url"])
        if not url:
            return POST_MISSING
        try:
            telegram_video.telegram_post(url)
        except telegram_video.InvitationLink:  # the command line's messages are too long for the window's one line
            return POST_INVITATION
        except media_input.MediaError:
            return POST_INVALID
    else:
        url = normalize_url(choice["url"])
        if not url:
            return URL_MISSING
        try:
            media_input.youtube_id(url)
        except media_input.MediaError:
            return URL_INVALID
        if choice["cookies"] and choice["browser"] not in {browser["value"] for browser in browsers}:
            return BROWSER_MISSING
    return ""


def read_choice(value: object) -> Choice:
    """Narrow what the page sent; anything else is a page error, not a user error."""
    if not isinstance(value, dict):
        raise ValueError("The window sent no options.")
    mode, file, url = value.get("mode"), value.get("file", ""), value.get("url", "")
    judge, cookies, browser = value.get("judge", False), value.get("cookies", False), value.get("browser", "")
    download_only = value.get("download_only", False)
    if (mode not in ("file", "youtube", "telegram") or not isinstance(file, str) or not isinstance(url, str)
            or not isinstance(judge, bool) or not isinstance(cookies, bool) or not isinstance(browser, str)
            or not isinstance(download_only, bool)):
        raise ValueError("The window sent options Scribe does not understand.")
    return {"mode": "file" if mode == "file" else "telegram" if mode == "telegram" else "youtube", "file": file,
            "url": url, "judge": judge, "cookies": cookies, "browser": browser, "download_only": download_only}


def scribe_arguments(choice: Choice, data_dir: Path) -> list[str]:
    """The scribe.sh arguments for a valid choice. Every launch saves to the Scribe data folder."""
    if choice["mode"] == "file":
        arguments = ["-f", choice["file"]]
    elif choice["mode"] == "telegram":
        url = normalize_url(choice["url"])
        if choice["download_only"]:  # accepts no processing option
            return ["--tg-video-download", url, "--output-dir", str(data_dir)]
        arguments = ["--tg-video", url]
    else:
        arguments = ["--youtube", normalize_url(choice["url"])]
        if choice["cookies"]:
            arguments += ["--cookies-from-browser", choice["browser"]]
    if choice["judge"]:
        arguments.append("--judge")
    return [*arguments, "--output-dir", str(data_dir)]


def models_notice(size: int) -> str:
    """What the window says while a run would first download models; nothing once they are in place."""
    if not size:
        return ""
    amount = f"{size / 1000**3:.1f} GB" if size >= 1000**3 else f"{max(1, round(size / 1000**2))} MB"
    return f"The first run downloads about {amount} of speech models."


def initial_state(file: str | None, url: str | None, data_dir: Path,
                  browsers: list[BrowserChoice], missing_models: int = 0) -> WindowState:
    """A filled-in source is shown as given, with the hint Run would show for it."""
    state: WindowState = {"mode": "youtube" if url is not None else "file",
                          "file": file_info(file) if file else None, "url": url or "",
                          "data_dir": str(data_dir), "browsers": browsers, "error": "",
                          "notice": models_notice(missing_models), "billing": {"text": "", "warning": False},
                          "telegram": ""}
    if file is not None or url is not None:
        state["error"] = choice_error({"mode": state["mode"], "file": file or "", "url": url or "",
                                       "judge": False, "cookies": False, "browser": "",
                                       "download_only": False}, browsers)
    return state


def console_command(arguments: Sequence[str], app_dir: Path) -> str:
    """The shell line a console window runs: scribe.sh from the Scribe folder, so its console log lands in data/log."""
    return f"cd {shlex.quote(str(app_dir))} && {shlex.join([str(app_dir / 'scribe.sh'), *arguments])}"


def linux_terminal(environ: Mapping[str, str], which: Callable[[str], str | None]) -> list[str] | None:
    """The terminal to open on Linux: TERMINAL, then the first installed of LINUX_TERMINALS."""
    configured = shlex.split(environ.get("TERMINAL", ""))
    if configured and which(configured[0]):
        return configured
    return next(([path] for name in LINUX_TERMINALS if (path := which(name))), None)


def linux_terminal_command(terminal: Sequence[str], line: str) -> list[str]:
    """Run the line in a new terminal window and keep the window open to read the output."""
    script = line + '; printf "\\nScribe finished. Press Enter to close this window. "; read -r _'
    name = Path(terminal[0]).name
    # gnome-terminal and xfce4-terminal read -e as one string; their own options take the argument list.
    separator = {"gnome-terminal": "--", "xfce4-terminal": "-x"}.get(name, "-e")
    return [*terminal, separator, "/bin/bash", "-c", script]


class Api:
    """What launcher.html calls through window.pywebview.api. pywebview exposes the public methods only."""

    def __init__(self, state: WindowState) -> None:
        self._state = state
        self._arguments: list[str] | None = None
        self._close: Callable[[], None] = lambda: None
        self._choose: Callable[[str], str | None] = lambda directory: None

    def _attach(self, close: Callable[[], None], choose: Callable[[str], str | None]) -> None:
        self._close, self._choose = close, choose

    def _result(self) -> list[str] | None:
        """The scribe.sh arguments after Run; None after Cancel or when the window was closed."""
        return self._arguments

    def state(self) -> WindowState:
        text, warning = native_billing_line()
        self._state["billing"] = {"text": text, "warning": warning}
        self._state["telegram"] = native_telegram_line()
        return self._state

    def choose_file(self, current: str = "") -> FileInfo | None:
        try:
            # The folder -f searches for bare names and --monitor-dir watches by default.
            videos = recording_monitor.default_monitor_directory()
        except core.AppError:
            videos = Path.home()
        folder = Path(current).parent if current else videos
        path = self._choose(str(folder if folder.is_dir() else Path.home()))
        return file_info(path) if path else None

    def run(self, options: object) -> dict[str, str]:
        try:
            choice = read_choice(options)
        except ValueError as exc:
            return {"error": str(exc)}
        error = choice_error(choice, self._state["browsers"])
        if error:
            return {"error": error}
        self._arguments = scribe_arguments(choice, Path(self._state["data_dir"]))
        self._close()
        return {}

    def cancel(self) -> None:
        self._close()


def run(file: str | None = None, url: str | None = None) -> int:
    """Show the window; after Run, start the scribe.sh command in a new console window."""
    system = current_system()
    browsers = browser_choices(system, Path.home(), native_browser_installed, native_default_browser())
    # A run from the window uses the default models, which it downloads itself when they are missing.
    try:
        missing = model_setup.missing_download_size(core.APP_DATA / "models",
                                                    transcription_model=core.DEFAULT_TRANSCRIPTION_MODEL)
    except core.AppError:
        missing = 0  # The notice is only a hint; the run itself reports a broken installation.
    api = Api(initial_state(file, url, core.APP_DATA, browsers, missing))
    native_show_window(api)
    arguments = api._result()
    if arguments is None:
        core.say("Cancelled.")
        status = 0
    else:
        line = console_command(arguments, core.APP_DIR)
        core.say("Starting in a new console window; to repeat the run, use:\n  " + line)
        outcome = native_open_console(line)
        if outcome == "started":
            status = 0
        elif outcome == "unavailable":
            core.say("No terminal application found; running here.")
            status = native_run_here(line)
        else:
            core.say("ERROR: " + outcome + (
                " Allow automation of Terminal in System Settings > Privacy & Security > Automation,"
                " or run the command above yourself." if system == "darwin" else " Run the command above yourself."))
            status = 1
    native_exit(status)
    return status  # Reached only when a test replaces native_exit.


def native_show_window(api: Api) -> None:
    """Show the window until Run, Cancel or its close button; pywebview is imported only here."""
    try:
        import webview
    except ImportError:
        raise core.AppError("The launcher window needs pywebview, which is not installed. Run ./scribe.sh --setup "
                            "with internet access, or pass -f FILE, --youtube URL or --tg-video URL.") from None
    window = webview.create_window(TITLE, str(PAGE), js_api=api, width=WIDTH, height=HEIGHT, resizable=False)
    if window is None:
        raise core.AppError("pywebview could not create the launcher window.")
    shown = window

    def close() -> None:
        # pywebview (cocoa) resolves the page's promise of an API call with evaluate_js and waits for
        # it without a timeout; destroying the window inside the call deadlocks that wait. Close
        # after the call has returned.
        threading.Timer(0.1, shown.destroy).start()

    def choose(directory: str) -> str | None:
        paths = shown.create_file_dialog(webview.FileDialog.OPEN, directory=directory, file_types=FILE_TYPES)
        return str(paths[0]) if paths else None

    api._attach(close, choose)
    try:
        webview.start()
    except webview.WebViewException as exc:
        # On Linux: neither GTK with WebKitGTK nor Qt is importable.
        raise core.AppError(f"The launcher window cannot start: {exc}") from None


def native_billing_line() -> tuple[str, bool]:
    """What pays for a run: the saved choice, the API key and the ChatGPT sign-in file; no network request."""
    return billing.launcher_line()


def native_telegram_line() -> str:
    """Whether a Telegram sign-in is saved, from a local file; no network request."""
    return SIGNED_IN if telegram_video.signed_in() else NOT_SIGNED_IN


def native_exit(status: int) -> NoReturn:
    """Leave without joining pywebview's helper threads: one may still wait on the closed web view."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


def native_browser_installed(browser: Browser) -> bool:
    if current_system() == "darwin":
        return any((folder / browser.mac_app).is_dir() for folder in (Path("/Applications"), Path.home() / "Applications"))
    return any(shutil.which(command) for command in browser.linux_commands)


def native_default_browser() -> str | None:
    """macOS: the path of the application that opens https links. Linux: the desktop entry xdg-settings names."""
    if current_system() == "darwin":
        command, script = ["/usr/bin/osascript", "-l", "JavaScript"], DEFAULT_BROWSER_JXA
    else:
        command, script = ["xdg-settings", "get", "default-web-browser"], None
    try:
        result = subprocess.run(command, input=script, capture_output=True, text=True, timeout=15, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def native_open_reports(paths: Sequence[Path]) -> bool:
    """Open the reports in the default browser, in order; the last one ends up in front."""
    if current_system() == "darwin":
        # `open -a` with the https handler keeps a browser picker such as Velja in control and never
        # hands the .html to an editor that is registered for that file type.
        browser = native_default_browser()
        if not browser:
            return False
        try:
            subprocess.run(["/usr/bin/open", "-a", browser, *map(str, paths)], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return False
        return True
    return all([webbrowser.open(path.as_uri()) for path in paths])


def native_open_console(line: str) -> str:
    """Run the line in a new console window: "started", "unavailable" on Linux without a terminal, or an error."""
    if current_system() == "darwin":
        try:
            subprocess.run(["/usr/bin/osascript", "-", line], input=TERMINAL_APPLESCRIPT, capture_output=True,
                           text=True, timeout=60, check=True)
        except subprocess.CalledProcessError as exc:
            return f"Cannot open a Terminal window: {exc.stderr.strip() or exc}."
        except (OSError, subprocess.SubprocessError) as exc:
            return f"Cannot open a Terminal window: {exc}."
        return "started"
    terminal = linux_terminal(os.environ, shutil.which)
    if terminal is None:
        return "unavailable"
    try:
        # The window outlives this process, and no pipe of ours keeps a caller waiting for it.
        subprocess.Popen(linux_terminal_command(terminal, line), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        return f"Cannot open {terminal[0]}: {exc}."
    return "started"


def native_run_here(line: str) -> int:
    return subprocess.call(["/bin/bash", "-c", line])
