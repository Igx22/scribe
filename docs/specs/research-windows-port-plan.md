# Windows 11 port: implementation plan

Working plan for the [Windows 11 port specification](research-windows-port.md). It maps the spec's decisions to the code as of commit `6e654f1`; line numbers go stale as the code changes. Nothing here is implemented, and no issue tracks it yet. The native port was shelved on 2026-12-13 in favour of running the Linux port inside WSL2 ([decision](../adr/0001-key-design-decisions.md#windows-is-supported-through-wsl2-not-natively)); this plan stays as research.

## Context

Scribe runs only on macOS 14+ with Apple Silicon. The goal is a native run on Windows 11 x64 from Command Prompt or PowerShell, without WSL and without a GPU. The owner's decisions: native Windows, CPU only, verification on a Windows 11 machine reached over the local network.

Done means that `scribe.cmd --setup` and `scribe.cmd -f file.mkv` run the same pipeline (WhisperX Turbo, Nemotron 3, text reconciliation, final report), while macOS behavior and checkpoint keys stay unchanged.

## Measured and assumed

Measured on 2026-12-04:

- Every pin in `requirements.txt` has a `win_amd64` wheel for cp312 and cp313 on PyPI. `torch 2.8.0` there is the CPU build; `ctranslate2`, `torchcodec`, `numba`, `deno` and `imageio-ffmpeg` have wheels too.
- The NVIDIA/NeMo-Speech.cpp v0.3.0 release has `nemo-speech-0.3.0-windows-x86_64-cpu.zip` (8.7 MB) with a `.sha256` file. Its libraries sit next to the executable.
- The repository has no CI. Fourteen test files depend on `/bin/bash`, `fcntl`, a pseudo-terminal or Darwin.

Not verified; checked on the device first:

- transitive dependencies under `--only-binary=:all:`;
- pyannote imports with only a warning when torchcodec finds no FFmpeg libraries;
- WhisperX int8 speed on an x86 CPU;
- `venv\Scripts\python.exe` is a redirector, so `os.getppid()` differs from the supervisor's PID;
- Windows Terminal honors `\r\033[2K` without enabling virtual terminal processing.

## What blocks Windows today

| Where | Problem on Windows |
| --- | --- |
| `scribe.sh`, `judge.sh` | Bash; `uname` and `sw_vers`; `data/.venv/bin/python3`; `venv --symlinks` |
| `src/scribe.py:245` | `os.execv("/bin/bash", scribe.sh)` |
| `src/recording_pipeline.py:806-810` | Hard Darwin/arm64 check |
| `src/console_log.py:199-222,251-266` | `os.openpty`, `termios`, `fcntl.ioctl`, `SIGWINCH`, `selectors` on descriptors |
| `src/stage_progress.py:226-230` | `selectors` on a pipe; Windows `select` accepts only sockets |
| `fcntl.flock` at five sites, `src/judge/bundle.py:5,31` | No `fcntl`; the module-level import breaks the whole judge; no `os.O_NOFOLLOW` |
| `src/resources/models-manifest.json:252-256` | Nemotron runtime only as `macos-aarch64-cpu.tar.gz`, with dylibs and symlinks |
| `src/model_setup.py:50-72` | `tarfile` only, symlinks, `chmod` |
| `requirements.txt:2-3` | `mlx` and `mlx-whisper`: backend unverified on x86 |
| `src/media_input.py:90` | Glob `ffmpeg-macos-aarch64-*` |
| `src/media_input.py:122` | `Scripts/deno` without `.exe` |
| `src/media_input.py:505`, `src/judge/bundle.py:142` | `os.link` fails on exFAT and FAT32 |
| `src/media_input.py:528` | The YouTube file name keeps `<>"|?*` |
| `src/recording_pipeline.py:774` | `/usr/bin/open`; a soft fallback already exists |
| `src/scribe.py:40` | Bare names searched only in `~/Movies` |
| `-I` in launch commands | Ignores `PYTHONUTF8` and `PYTHONUNBUFFERED`; the locale encoding is a legacy code page |

## Steps

### 0. Remote access to the verification machine

One-time steps by the owner on the Windows 11 machine; passwords and enabling the service stay with the owner:

1. Install and start the OpenSSH Server optional feature, set to start automatically.
2. Authorize the development machine's public key: `C:\ProgramData\ssh\administrators_authorized_keys` for an administrator account, otherwise `%USERPROFILE%\.ssh\authorized_keys`.
3. Add a host alias on the development machine.
4. Install 64-bit Python 3.13 from python.org, Git and the Microsoft Visual C++ Redistributable.

Commands then run from the development machine over SSH. Code is synchronized over the same connection: a `windows-port` branch pushed to a clone on the machine, with `receive.denyCurrentBranch=updateInstead`. Nothing goes to GitHub until it is verified. The owner creates `.env` on Windows.

### 1. Shared base (`src/core.py`)

- `core.file_lock(path, wait=False)`: a context manager using `fcntl.flock` on POSIX and `msvcrt.locking` on byte 0 on Windows; a held lock raises `BlockingIOError`. Move `stage_progress.py:78`, `recording_pipeline.py:200,435`, `media_input.py:545` and `judge/bundle.py:29` onto it.
- One platform check: macOS 14+/arm64 or Windows/AMD64. `mlx` and `all` are refused on Windows with a clear error, in `configure_mode` and in `--setup`.
- `core.atomic_write`: a bounded retry of `os.replace` on `PermissionError`, on Windows only.
- `requirements.txt`: the marker `; sys_platform == "darwin"` on `mlx` and `mlx-whisper`. Side effect on macOS: one no-op reinstall, and the time-estimate history resets because its key includes the file's hash.

### 2. Nemotron runtime per platform

The per-platform manifest structure arrived with the Linux port in [#24](https://github.com/Igx22/scribe/issues/24); a Windows port would add its entry to it.

- `models-manifest.json`: one runtime entry and `identity` (`runtime_version`, `runtime_sha256`) per platform; archive entries in `files[]` gain a `platform` field. The macOS `identity` stays byte-identical, or existing checkpoints are orphaned.
- `core.model_manifest()` places the current platform's runtime in `diarization.runtime` and `identity`, so `recognition.py:66` and `recording_pipeline.py:239` do not change.
- `model_setup.ensure_diarization_runtime`: a `zipfile` branch modeled on `ensure_whisperx_tokenizers`, reading each member and checking size and SHA-256 without extracting archive paths.
- Record the Windows member list (executable and libraries) with sizes and SHA-256 from the verified zip.
- Consequence: diarization of one recording is cached separately on macOS and on Windows.

### 3. Processes and console

- `stage_progress.run_native`: a reader thread and a queue instead of `selectors`; one implementation for both systems.
- `console_log.mirror`: a Windows branch with two pipes and two threads, console output through `sys.stdout`, the log through the existing `LogStream` and `DailyRunLog`. On Windows the supervisor marker counts by presence, without the `getppid` comparison.
- Live progress needs no port work: stages print plain lines at `core.PROGRESS_INTERVAL`, with no `isatty()` check and no in-place redraw.
- The Windows worker runs with `-X utf8 -u`. Add `errors="replace"` to `text=True` at `recognition.py:57` and `media_input.py:60,130,145`, and `encoding="utf-8"` at `media_input.py:75,104`.

### 4. Launcher

- New `src/launcher.py`, standard library only: a port of `scribe.sh:28-140` covering the option scan, platform check, environment stamp, venv, pip with the same flags, `prepare_ffmpeg`, `prepare_judge` and the run of `scribe.py`. Environment paths depend on the platform.
- `scribe.cmd` and `judge.cmd`: thin wrappers that find Python (`py -3.13`, `py -3.12`, `python`) and start `console_log.py` with `launcher.py`.
- `scribe.py:245`: on Windows a child process and its exit status instead of `execv` into Bash.
- `scribe.sh` stays untouched. Moving it onto `launcher.py` is a separate later proposal.

### 5. Media tools

- `bundled_ffmpeg()`: a glob per platform (`ffmpeg-win-x86_64-*.exe`; confirm the name in the wheel).
- `deno_executable()`: `.exe` on Windows.
- `_publish_media` and `judge/bundle.py:142`: when `os.link` fails, the existing fallback of reserving the name with `xb` and then `os.replace`.
- `_published_name`: on Windows also replace `<>"|?*`.
- Report opening: `os.startfile` on Windows.
- `scribe.py:40`: the video folder from `recording_monitor.default_monitor_directory()`.

### 6. Tests

- Bash, pseudo-terminal and Finder tests: `skipIf(os.name == "nt")` with a reason.
- New tests: `core.file_lock` under contention, `launcher.py` with mocks for both environment layouts, the zip runtime, the pipe mode of `console_log`, the refusal of `mlx` on Windows.
- `test_content_cache.py:368` and `test_progress.py:57`: `fcntl` replaced by `core.file_lock`.
- Running the suite on the Windows machine reveals the remaining failures.

### 7. Documentation

- README: requirements, Windows install, the note that `mlx` and `all` are Apple Silicon only.
- `docs/USAGE.md`: setup and Windows limitations, including a short install path such as `C:\scribe` because of the 260-character limit, and no Finder action.
- `AGENTS.md`: both launchers and the Windows test command.
- `docs/adr/0001-key-design-decisions.md`: one entry stating that Windows runs the same CPU pipeline and its launcher logic is in Python.

## Out of scope, to propose separately

CUDA and Vulkan; measuring MLX on x86; a Windows pseudo-console; File Explorer integration; a GitHub Actions `windows-latest` job; Linux and WSL2, which after this port need little more than a `linux-x86_64` runtime entry.

## Verification

On the Windows 11 machine:

1. `py -3.13 -m pip install --dry-run --only-binary=:all: -r requirements.txt` resolves the transitive dependencies.
2. `data\.venv\Scripts\python.exe -I -B -X utf8 -m unittest discover -s tests -t . -v`.
3. `scribe.cmd --setup` prepares the environment, FFmpeg, Deno, the models and the Nemotron runtime.
4. `scribe.cmd -f sample.mkv --offline` writes a transcript log with voices and makes no API calls. The sample is a synthetic two-voice clip; no private recording is copied.
5. With the owner's API key: a full run, the final report, Cyrillic text in the console and in `data\log\`.
6. `--youtube` on a short public video; `--monitor-dir`; a second instance refused by the lock; Ctrl+C followed by a rerun that reuses checkpoints.

On macOS: the full mocked suite, and a repeat of a completed recording without `--force`, which must still be skipped with unchanged checkpoint keys.

The report states the model and effort, the reused stages, the measured stage times on x86 and the limitations.
