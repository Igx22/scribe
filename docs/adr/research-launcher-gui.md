# Research: the launcher window toolkit

The reading and measurements behind the decision
[The launcher window is an HTML page in the system web view](0001-key-design-decisions.md#the-launcher-window-is-an-html-page-in-the-system-web-view).
Measured results and assumptions are marked as such.

## The question

`./scribe.sh` without arguments should open a small window: a file or a YouTube link, two
check boxes and a browser list. The window had to work on macOS now and on common Linux
desktops, at least Ubuntu, later, without one implementation per system and without a large
download for a dialog.

## Measured comparison

Measured on 2026-12-13 on an Apple Silicon Mac with Homebrew Python 3.13.1, in fresh
environments installed with `pip install --only-binary=:all:`, as `scribe.sh` installs
`requirements.txt`. Linux wheel sizes come from PyPI; nothing was installed on Linux.

| Option | Installed on macOS (measured) | Linux x86_64 wheel (PyPI) | Licence | Linux system packages | Installs with `--only-binary` |
| --- | --- | --- | --- | --- | --- |
| PySide6-Essentials 6.12.1 | 361 MB (Qt libraries 231 MB; the universal2 wheel carries both architectures) | 85 MB; installed size not measured | LGPL-3 or GPL | glibc 2.34 or newer; `libxcb-cursor0` for X11 (assumption, from the Qt 6.5 documentation) | yes |
| PyQt6 6.12.1 | 242 MB | 8.5 MB plus PyQt6-Qt6 | GPL-3, which conflicts with Scribe's MIT licence | as PySide6 | yes |
| wxPython 4.3.2 | 115 MB, plus numpy, which Scribe already has | no Linux wheel; a 66 MB source build that needs the GTK headers | LGPL with the wxWindows exception | GTK 3 and a build toolchain, or the distribution's `python3-wxgtk` | no on Linux |
| pywebview 6.2.1 | 13 MB, nearly all of it PyObjC | 0.5 MB, pure Python | BSD-3 | GTK, WebKitGTK and PyGObject, or a Qt backend | no: its dependency `proxy_tools` exists only as source, and with `--only-binary` pip falls back to pywebview 3.4 |
| tkinter | nothing in the environment, but Homebrew's `python-tk@3.13` (pulls another Python and Tcl/Tk; size not measured) | standard library | PSF and Tcl BSD | `python3-tk` | not installed by pip |
| An HTML form on localhost | nothing (standard `http.server` and `webbrowser`) | nothing | — | none | — |
| One native dialog per system (osascript; yad or zenity) | nothing | nothing | — | yad for one form with check boxes and a list; zenity needs a second dialog for the check boxes | — |

A PySide6 dialog with two check boxes, a list and two buttons took 2.64 s to start cold and
0.23 s warm, measured off screen.

pywebview won on size, licence and one page for both systems. A localhost form was rejected
because it opens a browser tab rather than a window and needs its own server lifecycle; one
dialog per system, because the macOS AppleScript dialog of issue #48 has neither real check
boxes nor a list, and a second implementation would follow on Linux.

## Installation

- `requirements-launcher.txt` pins pywebview 6.2.1 and its dependencies with system markers:
  PyObjC 13.1 on macOS, PyGObject 3.50.0 on Linux. `scribe.sh` installs it without
  `--only-binary`, like the judge's requirements. Measured: installing it into an existing
  `data/.venv` built `proxy_tools` 0.1.0 from source and installed the rest as wheels.
- pywebview also needs `typing_extensions`, which the main requirements already bring in
  through their own dependencies, so the launcher file does not pin it.

## Findings from the prototype

- **Deadlock on closing (measured on macOS).** pywebview's Cocoa backend resolves the page's
  promise of a Python call with `evaluate_js` and waits for that without a timeout.
  Destroying the window inside the call deadlocks the wait. `launcher.py` closes the window
  0.1 s after the call returns.
- **Exit (measured on macOS).** After the window closes, a pywebview helper thread can still
  wait on the destroyed web view, so a normal interpreter exit, which joins threads, could
  hang. `launcher.native_exit` flushes the output and leaves with `os._exit`.
- **Coming to the front (read in the pywebview 6.2.1 source, not observed).** The Cocoa
  backend calls `activateIgnoringOtherApps` when the application starts, which should bring
  the window in front even when a Finder or Services item starts it in the background. The
  prototype used `on_top`; the launcher does not, because a floating window could cover the
  file dialog. This needs the live check from a Finder and a Services item.
- **Dropping a file onto the page** gives the page a file name but no path without a
  separate pywebview mechanism, so the launcher offers only the file dialog.

## Linux: assumptions, not verified

The window has not been run on Linux, so none of this has been executed. It is what the code is
written against.

- **Backend.** pywebview 6.2.1 uses GTK 3 with WebKit2 4.1 and Soup 3, falling back to
  WebKit2 4.0 and Soup 2.4, read from `webview/platforms/gtk.py`. On KDE (`KDE_FULL_SESSION`)
  it tries Qt first and falls back to GTK; `PYWEBVIEW_GUI` forces a backend.
- **Ubuntu packages for the GTK backend** (assumption, for Ubuntu 22.04 and 24.04):
  `gir1.2-gtk-3.0` and `gir1.2-webkit2-4.1` at run time; to build PyGObject 3.50.0 from
  source, `build-essential`, `pkg-config`, `python3-dev`, `libcairo2-dev` and
  `libgirepository1.0-dev`. PyGObject 3.52 and later need `libgirepository-2.0-dev`
  instead; the pin stays at 3.50.0, the version pywebview's `gtk` extra names.
- **Terminal.** `launcher.native_open_console` tries `TERMINAL`, then
  `x-terminal-emulator`, `gnome-terminal`, `konsole`, `xfce4-terminal` and `xterm`.
  gnome-terminal takes the command after `--` and xfce4-terminal after `-x`; the others
  after `-e`. Debian's `x-terminal-emulator` is expected to accept `-e` with an argument
  list, as its policy requires, but the wrappers of some terminals may join the arguments.
  Without any terminal the run continues in the calling terminal.
- **Default browser.** `xdg-settings get default-web-browser` names a desktop entry, such
  as `firefox_firefox.desktop` for the Snap package; the launcher matches its stem against
  the executable names of its browser table.
- **Reports** open through Python's `webbrowser`, which uses `xdg-open` and the desktop's
  default browser.
- **Fonts.** The page lists Cantarell, Ubuntu, Noto Sans and DejaVu Sans after the system
  fonts of macOS.
- **Cookies of Snap and Flatpak browsers** live outside `~/.config`, so the last used
  profile is not found there and the browser is offered without a profile.
