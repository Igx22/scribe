# Key design decisions

Scribe keeps the key decisions of the recording pipeline in this file; those of the debate judge
are in [debate judge design decisions](0002-debate-judge-decisions.md). Each entry says what was decided
and why; the code and [usage guide](../USAGE.md) say what the application does.
Replace an entry when its decision changes. Terms follow the [glossary](../../GLOSSARY.md).

## Portable application with everything under `data/`

Scribe is a launcher plus one entry point, with no packaging step. The Python
environment, models and caches live under the application's `data/` folder and are
never installed globally, so a copy of the folder is a working installation once
the disposable environment is recreated. Docker integration is deferred.

## Static types describe the existing data

ty and ruff's annotation rules check the code as development-only tools from
`requirements-dev.txt`; nothing joins the runtime requirements. Data shapes are
`TypedDict`s over the existing dicts, so on-disk formats, cache keys and judge hashes
stay byte-identical; dataclasses and pydantic were rejected because they change
serialization, and pydantic would add a runtime dependency.

## Recognition and diarization are independent; anchors are fixed

Recognition supplies words and a separate diarization pass supplies voice/time
anchors. Text reconciliation may rewrite the words inside an anchor, and a response
that moves, omits or duplicates an anchor is rejected. A wording fix can therefore
never silently change who spoke or when, and better words are never mistaken for
better voice attribution.

## Uncertainty is preserved instead of repaired

A reconciliation response that fails validation gets two corrective retries per
part; after that Scribe keeps the source text for that part, marks the result
partial and continues. Losing only speaker-uncertainty annotations is recoverable:
the corrected words are kept and the whole turn is marked uncertain. An honest
partial transcript was preferred over failing the recording or accepting a response
that erased uncertain speech.

## Speaker names come only from validated transcript evidence

Names are display metadata attached to fixed voices, established by cited
introductions or address/response exchanges across the whole recording; with exactly
two voices, one voice's third-person reference to the other also counts when it
attributes something that voice said, and yields to any direct evidence. Conflicting
or uncertain evidence leaves the anonymous labels A, B, C. External knowledge, a file
name or title included, is never used, because a confident wrong name is worse than
an anonymous label.

## Checkpoints are keyed by recording content

Processing results live under `data/.cache/<full-source-sha256>/`, and each stage
key includes its model, settings and upstream inputs. File names and timestamps are
not identity, so a renamed or copied recording reuses its work and model variants
coexist. A metadata-only change during processing triggers a content re-check
instead of a rejection: an attribute update during playback, likely from the media
player, once failed an otherwise valid run.

## Exports are never pipeline inputs

The `.log.md` transcript and the final report are exports. `--summary-only` reads
the selected internal final JSON, even when the log was edited or is missing. This
replaced an earlier contract that summarized the edited log; it keeps manual edits
safe while summaries stay tied to a validated transcript and its frozen source views.

## Completed results are skipped regardless of settings

An existing log plus a summary means the recording is done, even after models or
settings change, and even when the cache state is missing. Only `--force` replaces
results, with backups. Reprocessing can repeat paid requests and overwrite user
edits, so it has to be asked for.

## WhisperX Turbo is the default recognizer

On two recordings, WhisperX Turbo kept more technical terms and disagreed less with
cached GPT text than MLX. Full large-v3 improved the longer recording but was slower
and still introduced name errors. These comparisons had no human reference
transcript and did not separate model weights from runtime, VAD, decoding or
alignment differences.

## Nemotron 3 with automatic speaker counting is the default diarizer

A forced two-speaker setting split a known monologue, and a clustering threshold
tuned for that recording over-split a two-person control. Community-1 and Nemotron
both returned the expected counts without hints; Nemotron ran faster in those
checks and needs no gated download. Forced counts and per-sample thresholds are
therefore not the production design. This was not a controlled speed or accuracy
benchmark.

## Sol models for reconciliation and summaries

On identical cached sources, Sol reconciliation passed validation while Luna failed
twice by removing required uncertainty markers, and Luna's summary of the accepted
transcript missed a substantive correction. On one 69-minute recording, Sol xhigh
summaries cost an estimated $0.15 against $0.48 and $0.54 for Astra medium and
xhigh, and all three kept the main decisions. These are single-sample observations;
the summary default is still open in
[#3](https://github.com/Igx22/scribe/issues/3).

## Reconciliation sees the whole recording

Every reconciliation request carries all sources and all anchors as context, and
output is split into parts only when the answer budget requires it. The plan does
not follow the ten-minute audio upload windows, so names can rest on distant
evidence. Budgets use an offline upper bound of one token per Latin or Cyrillic
character and one per UTF-8 byte of other scripts, which may produce extra parts but
needs no tokenizer assets or additional API requests; every part sends the same
request prefix with its output scope last, so later parts reuse the prompt cache.

## The recording monitor is a foreground loop

`--monitor-dir` watches for size growth and processes finished recordings serially
through the ordinary pipeline. There is no durable queue, background service or
automatic retry; manual processing is the recovery path. The readiness check for
OBS MKV files is a heuristic, not an integrity check.

## Linux x86_64 runs the same CPU pipeline

Linux x86_64 runs the macOS pipeline on the CPU; `mlx` and `all` stay Apple Silicon only, and
CUDA is left to a separate ticket. On Linux pip takes the CPU build of torch from the PyTorch
index, so none of the NVIDIA packages the PyPI build depends on are installed. The diarization
runtime and its identity are per platform, with the macOS identity kept byte-identical, so
diarization checkpoints are separate for macOS and Linux while recognition checkpoints are shared.

## Windows is supported through WSL2, not natively

Windows 11 users run the Linux port inside WSL2, and the native port in the
[Windows port research](../specs/research-windows-port.md) was shelved on 2026-12-13. The Linux
port covers Windows at the cost of one page of [instructions](../USAGE.md#windows-11-through-wsl2),
whereas a native port needs its own launcher and replacements for the pseudo-terminal, file
locking and file publishing.

## The launcher window is an HTML page in the system web view

`./scribe.sh` without arguments opens a window built with pywebview: one HTML page drawn by
the web engine the operating system already has, driven from Python. It was chosen over Qt
(PySide6 measured at 361 MB installed against 13 MB) and over one native dialog per platform,
because the same page and code serve macOS and Linux. The cost is accepted: on Linux pywebview
needs the system GTK and WebKitGTK packages and PyGObject built from source, and only the macOS
path is verified; every system-specific step sits in a `native_`
function with a Linux branch. The window only builds a `scribe.sh` command and starts it in a
console window, so the command line stays the single way a run happens. Measurements and the
Linux assumptions: [launcher GUI research](research-launcher-gui.md).

## The billing source stays out of cache keys and request hashes

Whether a ChatGPT plan or an API key pays for a text request is no part of a stage's cache key
or of the judge's request hash: every stage builds the same request either way, and it is
adapted for the plan only when it is sent, where a string input becomes one user message and
`service_tier` is left out. A stage paid one way is therefore reused when the user pays the other
way, so changing the billing source never repeats finished work. Measurements behind the
adaptation: [ChatGPT plan billing research](research-chatgpt-plan-billing.md).

## A spent plan limit never falls back to the API key

When the ChatGPT plan's limit is reached, Scribe stops the request with a message, keeps the
completed stages and does not send the request with the API key, even when a key is configured.
A silent fallback would spend money the user did not choose to spend; paying per request
instead is an explicit choice in `--setup`. The service's behaviour at the limit comes from
OpenAI's documentation and was not observed:
[ChatGPT plan billing research](research-chatgpt-plan-billing.md#not-measured).

## TDL is a pinned separate program

Telegram videos that need an account are downloaded by TDL, a Go program under AGPL-3.0. Scribe,
under MIT, neither contains nor redistributes it: it downloads one pinned release on first use,
checks it against a SHA-256 in the code and starts it as a child process, also when the user has
TDL installed, because it depends on the text this version prints and logs. The alternatives were a
Go code base in this repository, or Telethon, which makes every user register an application with
Telegram. The facts Scribe relies on: [Telegram video](../specs/telegram-video.md#what-tdl-does).

## The Telegram session lives outside `data/`

A session gives full access to a Telegram account, and a copy of the Scribe folder is meant to be a
working installation, so the session is kept in `~/.config/scribe/telegram`, readable only by its
owner. TDL's own files look the same with and without a sign-in; Scribe therefore writes a marker
there after Telegram has accepted a request, and only the marker counts as signed in.
