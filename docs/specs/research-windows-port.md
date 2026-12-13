# Windows 11 port

Proposed specification for running Scribe natively on Windows 11 x64. It is not implemented and not yet tracked in an issue. The [implementation plan](research-windows-port-plan.md) maps these decisions to the current code. The native port was shelved on 2026-12-13 in favour of running the Linux port inside WSL2 ([decision](../adr/0001-key-design-decisions.md#windows-is-supported-through-wsl2-not-natively)); this document stays as research.

## Problem Statement

Scribe runs only on macOS 14+ with Apple Silicon. A person with a Windows 11 PC on an Intel or AMD processor cannot use it at all. The launcher is a Bash script that refuses any other system. The local speaker diarization runtime is downloaded only as a macOS build. Several parts of the application rely on facilities Windows does not have, such as pseudo-terminals and POSIX file locks. Today the only way round is to process recordings on a Mac.

## Solution

A Windows user clones the repository, runs `scribe.cmd --setup` from Command Prompt, PowerShell or Windows Terminal, and then uses the same options as on macOS. Scribe prepares its Python environment, media tools and models under the application's `data` folder. It recognizes speech with WhisperX Turbo and separates voices with Nemotron 3 on the CPU, reconciles the text and writes the same transcript log and final report. Scribe itself needs no WSL, no GPU and no administrator rights.

| Area | Windows 11 x64 |
| --- | --- |
| Launchers | `scribe.cmd` and `judge.cmd`, with the options of `./scribe.sh` and `./judge.sh` |
| Recognizers | `whisperx` (default), `gpt-transcribe-online`, `gpt-transcribe+whisperx` |
| Diarizers | `nemotron` (default), `community-1` |
| Device | CPU only |
| Unavailable modes | `mlx` and `all`, refused with a message that names the available modes |
| Unavailable integration | Finder Quick Action |
| Default video folder | `~/Videos` |
| Outputs, checkpoints, resume, `--offline`, `--monitor-dir`, `--youtube`, `--judge` | Same contracts as on macOS |

Nothing changes for a macOS user: the same launcher, the same modes, and every existing checkpoint is still reused.

### How a Windows run starts

<a id="d001"></a>

**D001. A Windows run from `scribe.cmd` to the exports**

```plantuml
@startuml
skinparam shadowing false
skinparam defaultFontColor #172B36
actor "Windows user" as user
participant "scribe.cmd" as cmd
participant "Console log\nsupervisor" as log
participant "Launcher\n(standard library)" as launcher
participant "pip" as pip
participant "Scribe CLI" as cli
participant "Nemotron 3\nruntime" as nemo

user -> cmd : scribe.cmd -f talk.mkv
group#DBEAFE #EFF6FF Windows additions
  cmd -> cmd : Find Python 3.12 or 3.13
  cmd -> log : Start with the launcher command
  log -> launcher : Run as a child,\nstdout and stderr through pipes
  launcher -> launcher : Check the platform\nand the environment stamp
  alt Environment missing or stale
    alt Offline run
      launcher --> user : Error: run --setup online first
    else Online run
      launcher -> pip : Create the environment,\ninstall the pinned wheels
      pip --> launcher : Installed
      launcher -> launcher : Prepare FFmpeg, write the stamp
    end
  end
  launcher -> cli : Run in the environment\n(isolated, UTF-8, unbuffered)
end
cli -> cli : Extract audio,\nrecognize speech on the CPU
group#DBEAFE #EFF6FF Windows additions
  cli -> nemo : nemo-speech.exe diarize,\noutput drained by a reader thread
  nemo --> cli : Voice intervals as JSON
end
cli -> cli : Text reconciliation,\nsummaries, exports
cli --> log : Console output and exit status
group#DBEAFE #EFF6FF Windows additions
  log -> log : Mirror to the console as text,\nwrite the run log
end
log --> user : Output and exit status
@enduml
```

## User Stories

1. As a Windows user, I want to run Scribe from Command Prompt, PowerShell or Windows Terminal, so that I do not need a Mac or WSL.
2. As a Windows user, I want `scribe.cmd --setup` to create the Python environment under the application's `data` folder, so that nothing is installed globally.
3. As a Windows user, I want setup to tell me how to install Python 3.12 or 3.13 when none is found, so that I know the next step.
4. As a Windows user, I want setup to ignore the Microsoft Store placeholder that only opens the Store, so that I get Scribe's own instructions instead of a Store window.
5. As a Windows user, I want setup to refuse a 32-bit or Arm Python with a clear message, so that I do not get a half-installed environment.
6. As a Windows user, I want setup to install only prebuilt packages, so that I need no compiler.
7. As a Windows user, I want setup to prepare FFmpeg, yt-dlp and Deno without separate downloads, so that media handling works immediately.
8. As a Windows user, I want setup to reuse an FFmpeg 6+ already on my `PATH`, so that I do not download another copy.
9. As a Windows user, I want setup to download and verify the Windows build of the Nemotron 3 runtime, so that speaker diarization works offline.
10. As a Windows user, I want a damaged runtime detected by size and SHA-256 on every start, so that a broken executable never runs.
11. As a Windows user, I want a repeat `--setup` to reuse valid downloads, so that I do not download gigabytes again.
12. As a Windows user, I want `scribe.cmd -f talk.mkv` to write the transcript log and the final report, so that I get the same result as a macOS user.
13. As a Windows user, I want `--offline` to recognize locally with no API calls or downloads, so that I can work without a connection or a key.
14. As a Windows user, I want `gpt-transcribe-online` and `gpt-transcribe+whisperx` to work, so that I can choose paid recognition.
15. As a Windows user, I want `mlx` and `all` refused with a message that names the modes available to me, so that I am not left with an import error.
16. As a Windows user, I want `--setup --transcription-model mlx` refused before any download, so that I do not fetch models I cannot use.
17. As a Windows user, I want `--diarization-model community-1` to work after I provide `HF_TOKEN`, so that I have the same choice of diarizer.
18. As a Windows user, I want `--youtube URL` to download, verify and process a video, so that the YouTube workflow works.
19. As a Windows user, I want a downloaded video named after its title with only characters Windows permits, so that the file can be created.
20. As a Windows user, I want the final report of a YouTube run to open in my default browser, so that I see the result without looking for the file.
21. As a Windows user, I want `--monitor-dir` without a folder to watch `~/Videos`, so that OBS recordings are picked up.
22. As a Windows user, I want `-f name.mkv` to look in `./data` and in my `Videos` folder, so that bare names work as they do on macOS.
23. As a Windows user, I want Cyrillic and other non-Latin text shown correctly in the console, so that I can read Russian speaker names and titles.
24. As a Windows user, I want recordings and folders with non-Latin names or spaces to be processed, so that I do not have to rename files.
25. As a Windows user whose account name is not Latin, I want Scribe to run from my profile folder, so that my user name is not an obstacle.
26. As a Windows user, I want each run's console output saved under `data\log`, so that I can inspect a failure afterwards.
27. As a Windows user, I want credentials redacted in the console log, so that a shared log does not leak my API key.
28. As a Windows user, I want progress lines to refresh in place in an interactive console, so that a long recognition does not flood the window.
29. As a Windows user, I want Ctrl+C to stop the run, print the final messages and keep completed outputs, so that interruption is safe.
30. As a Windows user, I want a rerun after an interruption to reuse checkpoints, so that finished stages are not repeated or paid for twice.
31. As a Windows user, I want a second Scribe instance for the same recording or the same output refused, so that two runs cannot corrupt each other.
32. As a Windows user, I want a lock released when its process ends or crashes, so that a stale lock never blocks the next run.
33. As a Windows user, I want a completed pair skipped, so that reprocessing happens only when I ask for it.
34. As a Windows user, I want `--summary-only` to rebuild the report from the final transcript, so that I can change detail levels without recognition.
35. As a Windows user, I want `scribe.cmd --judge` and `judge.cmd` to work, so that I can produce the debate judge report.
36. As a Windows user, I want a brief file lock held by an antivirus scanner or an editor not to fail a run, so that results are reliable.
37. As a Windows user, I want the documentation to state the install path constraint, so that I avoid path-length failures.
38. As a Windows user on a volume without hard links, such as exFAT, I want a downloaded video published anyway, so that an external drive works as an output folder.
39. As a Windows user, I want the same `.env` file and the same precedence of options, so that configuration is identical on both systems.
40. As a person who moves the `data` folder between a Mac and a Windows PC, I want recognition checkpoints reused and diarization repeated with the local runtime, so that results stay honest about which runtime produced them.
41. As a macOS user, I want `./scribe.sh` to behave exactly as before, so that the port does not disturb my workflow.
42. As a macOS user, I want my existing checkpoints and completed pairs still recognized, so that nothing is reprocessed or paid for again.
43. As a macOS user, I want `mlx` and `all` to remain available, so that I lose no mode.
44. As the Scribe owner, I want the launcher logic for Windows written once in Python, so that it can be tested without a Windows shell.
45. As the Scribe owner, I want one file-locking facility in the shared base, so that every lock behaves the same on both systems.
46. As the Scribe owner, I want the model manifest to describe the diarization runtime per platform, so that adding a platform is a data change.
47. As the Scribe owner, I want no new Python dependency for the port, so that the portable application stays simple.
48. As a contributor on Windows, I want the mocked unit suite to run there, with macOS-only tests skipped for a stated reason, so that I can verify changes.
49. As a contributor on macOS, I want the Windows launcher and runtime logic exercised by tests on macOS, so that regressions are caught without a Windows machine.

## Implementation Decisions

**Supported platforms**

- Scribe supports macOS 14+ on Apple Silicon and 64-bit Windows on an x86-64 processor. Windows 11 is the tested and documented version. Windows on Arm is refused.
- One platform check serves the launcher and the pipeline. As today, the pipeline applies it only when local recognition is needed.
- On Windows, `mlx` and `all` are refused at mode selection and at `--setup`, before any model download. The message names `whisperx`, `gpt-transcribe-online` and `gpt-transcribe+whisperx`.

**Launchers**

- `scribe.cmd` and `judge.cmd` are thin wrappers. They find a Python 3.12 or 3.13 interpreter, first through the Python launcher for Windows and then on `PATH`, and hand over to Python.
- The launcher logic lives in a new standard-library module that mirrors the Bash launcher: scan the options, check the platform, validate the environment stamp, create the environment, install the pinned packages with the same pip flags, prepare FFmpeg and the judge packages, then run the entry point.
- The module knows both environment layouts, so the same code can later serve macOS. `scribe.sh` and `judge.sh` stay unchanged in this work.
- Windows has no process replacement. The launcher runs each next step as a child and returns its exit status.
- Running the entry point with an unmanaged Python on Windows delegates to the Python launcher instead of Bash.
- The environment is created without symbolic links, so no administrator rights or Developer Mode are needed.
- Every Scribe process on Windows runs isolated, in UTF-8 mode and unbuffered. Isolated mode ignores the Python environment variables that would otherwise select these.

**Console log**

- The console log contract is unchanged: one file per run under `data/log`, credentials redacted, the worker's exit status preserved, and a logging failure never stops the run.
- Windows has no pseudo-terminal. The supervisor reads the worker's two output streams through pipes with one reader thread each. It writes to the console as text, so that non-Latin characters survive any console code page.
- The Windows environment's interpreter starts the real interpreter as a child, so the supervisor is not the worker's direct parent. On Windows a worker counts as supervised when the marker is present. The macOS parent check stays.
- The supervisor tells the worker whether the real console is interactive. Progress lines then refresh in place as on macOS. Third-party progress bars see a pipe and stay line-based.
- Ctrl+C reaches every process attached to the console. The supervisor ignores it and drains the worker's final messages, as on macOS.

**Native process output**

- The diarization runtime's output is drained by a reader thread into a queue instead of a selector, which on Windows accepts only sockets. One implementation serves both systems and keeps the bounded tail, live messages and terminate-on-interruption behavior.

**File locking**

- The shared base gains one lock facility used by the output lock, the recording-content lock, the YouTube lock, the timing-history lock and the judge cache lock.
- A non-waiting request fails at once when the lock is held; a waiting request blocks until it is free. The existing messages and retry counts stay.
- On macOS it keeps the advisory whole-file lock. On Windows it locks the first byte of the lock file. Both are held by an open handle, so the system releases them when the process ends.
- The judge no longer imports a POSIX-only module when it loads, and its lock file is refused when it is a symbolic link.

**Atomic writes**

- On Windows, replacing a file fails while another program holds it open. The shared atomic write retries a bounded number of times on a permission error, on Windows only. This follows general Windows behavior and was not measured in Scribe.

**Nemotron 3 runtime per platform**

- The model manifest describes one diarization runtime per platform: archive, install directory, archive root, executable and the verified member list. Each archive download entry names its platform, so a system downloads only its own runtime.
- The manifest reader resolves the current platform's runtime before returning, so callers keep reading one runtime and one identity.
- The macOS diarization identity stays byte-for-byte the same. Checkpoint keys include it, and any change would orphan existing checkpoints.
- The Windows identity names its own runtime build and archive hash. Diarization checkpoints are therefore separate per runtime, while recognition checkpoints are shared between systems.
- The Windows runtime is a zip without symbolic links. Installation reads each listed member, checks size and SHA-256, and never extracts archive paths, as the tokenizer archive does today. The staged-directory swap that preserves the previous install is kept.
- The Windows member list follows the macOS policy and is recorded from the published archive after its checksum is confirmed.

**Dependencies**

- The MLX packages are limited to macOS by environment markers. All other pins stay the same on both systems.
- Editing the requirements file changes its hash. On macOS this causes one no-op reinstall and resets the learned time estimates, whose key includes that hash.
- The port adds no Python dependency: locks, zip archives and threads come from the standard library.

**Media tools**

- The bundled FFmpeg is selected by platform. A system FFmpeg 6+ is still preferred.
- The Deno executable is resolved with its Windows file extension.
- A downloaded video is published by an exclusive hard link. Where the volume has no hard links, Scribe reserves the name exclusively and then replaces it, which is the existing fallback for volumes without exclusive rename. The judge's report publication follows the same rule.
- On Windows, published names also drop the characters Windows forbids. Names on macOS are unchanged.
- After a YouTube run the final report opens with the system's default application. The existing message with the path remains the fallback.
- A bare `-f` name is searched in `./data` and in the platform's video folder, the one `--monitor-dir` already uses.

**Text encoding**

- Text files Scribe writes for itself state UTF-8 explicitly.
- Output captured from FFmpeg and Deno is decoded leniently, so an unexpected byte cannot fail a run.

**Path length**

- Scribe neither enables nor requires Windows long-path support. The documentation recommends a short install path. Device verification measures the longest path a run produces.

**Documentation**

- README gains the Windows requirements and install steps and marks `mlx` and `all` as Apple Silicon only.
- The usage guide gains Windows setup, limitations and recovery notes.
- AGENTS.md names both launchers and the Windows test command.
- The key design decisions gain one entry: Windows runs the same CPU pipeline, and its launcher logic is in Python. The glossary needs no change.

## Testing Decisions

A good test here checks behavior a user or a caller can observe: a refusal message, a file that exists with verified contents, an exit status, a second instance turned away. It does not assert which system call was used.

Existing seams are reused:

- **CLI entry point with isolated runtime paths and a patched platform.** It covers the platform check, the refusal of `mlx` and `all`, the default video folder and report opening. Prior art: the CLI and mode tests that patch the platform to macOS.
- **Model preparation with a fixture manifest and a patched download.** It covers the zip runtime: install, offline integrity check, repair from the checked archive, a checksum failure that preserves the existing install, and the platform filter on downloads. Prior art: the Nemotron runtime tests built on a tar fixture.
- **Diarization with a replaced native runner.** It covers the Windows executable name and command line. The native runner itself is exercised with a short real child process.
- **Console log helper run as a real process around a real child.** These tests are platform-neutral and exercise the Windows branch when run on Windows: separate streams, non-Latin text, exit status, logging failure.

Two new seams are introduced:

- **The lock facility in the shared base.** It is tested by contention between two handles and through the existing "another instance" behaviors. Tests that take a POSIX lock directly switch to it.
- **The Python launcher's entry function, with the child-process runner and the platform patched.** It covers both environment layouts: a ready environment, a stale stamp, `--offline` without an environment, a missing Python and the judge packages. It replaces "run Bash in a fake checkout" for Windows, where a fake interpreter cannot be a script.

Platform-specific tests are skipped with a stated reason: Bash launcher, pseudo-terminal and Finder tests on Windows.

The mocked suite is not enough for this port. Verification on a Windows 11 x64 machine covers:

1. Dependency resolution of the pinned requirements with prebuilt packages only.
2. The mocked unit suite.
3. `--setup`: environment, FFmpeg, Deno, models and the Nemotron 3 runtime.
4. An `--offline` run on a synthetic two-voice sample: a transcript log with voices and no API calls.
5. A full run with an API key: the final report, non-Latin text in the console and in the console log.
6. `--youtube` on a short public video, and `--monitor-dir` on a growing file.
7. A second instance refused by the lock, and an interrupted run resumed from checkpoints.

On macOS, the mocked suite and a repeat of a completed recording confirm that it is still skipped and that checkpoint keys are unchanged.

## Out of Scope

- GPU acceleration through CUDA or Vulkan.
- MLX recognition on Windows.
- A pseudo-console on Windows for third-party progress bars.
- File Explorer integration comparable to the Finder Quick Action.
- Linux and WSL2.
- Windows on Arm.
- Continuous integration on a Windows runner.
- Moving `scribe.sh` onto the Python launcher.
- An installer or any packaging.
- Tuning thread counts or model choices for x86 processors.

## Further Notes

Measured on 2026-12-04:

- Every package pinned in the requirements file has a Windows x64 wheel for Python 3.12 and 3.13 on PyPI. The PyTorch wheel there is the CPU build.
- The NeMo-Speech.cpp v0.3.0 release has a Windows x64 CPU archive of 8.7 MB with a published checksum. Its build notes say the dependent libraries sit next to the executable. CUDA and Vulkan archives exist as well.
- MLX 0.32.4 also has a Windows x64 wheel. Its speed and correctness on x86 were not examined.

Assumptions to confirm on the device before the documentation states them:

- Transitive dependencies resolve with prebuilt packages only.
- The Community-1 diarizer loads although its audio decoding library finds no FFmpeg libraries. Scribe passes audio in memory.
- The environment's interpreter on Windows starts the real interpreter as a child process.
- Windows Terminal honors the in-place refresh sequences without extra console configuration.
- PyTorch loads on a clean Windows 11 without a separately installed Microsoft Visual C++ Redistributable.
- File identity from the file system is stable enough for the change detection that guards a recording during processing.
- Recognition speed on an x86 CPU is acceptable. No estimate exists.

Risks:

- Antivirus scanning can briefly lock or quarantine a freshly written executable. The bounded retry covers only the short lock.
- Long YouTube titles together with a deep install path can exceed the 260-character limit.

The owner deferred issue tracking for this work. When it starts, the findings above move to its issue, as the project's rules for verification notes require.
