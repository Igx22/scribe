# Scribe usage guide

Detailed setup, runtime behaviour and recovery instructions.
For the first run, model tables and all CLI options, see the [README](../README.md).

## Setup from GitHub: start here

Scribe requires macOS 14+ on Apple Silicon (M1 or newer) and an installed ARM64
Python 3.12 or 3.13 (WhisperX does not support 3.14). The Git repository contains source code and setup
instructions, **not a downloaded Python distribution or model weights**.

### 1. Install Python and Git once

If a suitable Python and Git are already installed, skip this step. With Homebrew:

```bash
brew install python@3.13 git
```

If Homebrew is missing, install it using the command from its
[official site](https://brew.sh/), then load its Apple Silicon shell environment:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
eval "$(/opt/homebrew/bin/brew shellenv)"
brew install python@3.13 git
```

Follow the installer's prompts, including Apple's Command Line Tools if requested.
Homebrew has its own supported macOS versions; if it does not support your macOS,
install Python 3.12–3.13 using the [official macOS installer](https://www.python.org/downloads/macos/)
and use GitHub's Download ZIP option if Git is unavailable. The remaining setup is
the same. [Python formula details](https://formulae.brew.sh/formula/python@3.13).

### 2. Clone and configure Scribe

Clone the Scribe repository. For a downloaded ZIP, extract it and change into
its directory instead.

```bash
git clone https://github.com/Igx22/scribe.git scribe
cd scribe
cp -n .env.example .env
open -e .env
```

Set `OPENAI_API_KEY` in `.env` and save it for API recognition, reconciliation, or summaries.
Do not copy `.env.example` over an existing configured `.env`. Fully offline
recognition needs no API key; online downloads are still needed to prepare it once.

### 3. Prepare dependencies and models

Default setup prepares:

- Python environment in `data/.venv` with required libraries, yt-dlp, its EJS
  challenge solver and Deno.
- An existing FFmpeg 6 or newer from `PATH` or `IMAGEIO_FFMPEG_EXE`, or the
  bundled FFmpeg wheel when a compatible binary is unavailable. Setup remembers
  a compatible system binary for launches with a limited `PATH`. Run setup
  again if that binary is moved or removed.
- **WhisperX Turbo**, English and Russian word-alignment models, and tokenizer data.
- **Nemotron 3** and its native runtime for speaker segmentation.

Download sizes are in the [README table](../README.md#install). Models go into `data/models`; sizes exclude Python packages. GPT stays online.
Default setup requires no recording or API/Hugging Face credentials and makes
no paid API calls.

To replace Nemotron with Community-1, use
`./scribe.sh --setup --diarization-model community-1`. First download requires
accepting the [model conditions](https://huggingface.co/pyannote/speaker-diarization-community-1)
and `HF_TOKEN` in `.env`.

Repeated setup reuses valid files; `--verify-models` checks hashes.
Prepare selected models online before using `--offline`.

### 4. Transcribe recordings

Open Terminal in the Scribe project folder (the folder containing `scribe.sh`).
The checkout already includes a `data` subfolder. Put your MKV files there, for example
`scribe/data/recording.mkv`, then run:

```bash
./scribe.sh
./scribe.sh -f "recording.mkv"
./scribe.sh -f "first.mkv" -f "second.mkv"
```

After setup, fully local recognition is available with `./scribe.sh --offline`.
There is no need to ship or commit a separate Python installation in `data/runtime`.

Without `-f`, Scribe scans `--input-dir DIR`, or `./data` in the Terminal's current
working directory when that option is omitted. Scanning is non-recursive. When
you run from the project folder, the default is the project's `data` subfolder.
To process all MKV recordings in `~/Movies` and save their logs and HTML reports
in the same folder:

```bash
./scribe.sh --input-dir ~/Movies --output-dir ~/Movies
```

`--input-dir` and `--output-dir` are independent: changing the input folder alone
still saves results in `./data`. Both accept absolute paths, relative paths from
the Terminal working directory, and `~` home paths. `--input-dir` selects a batch
and cannot be combined with `-f`, which selects individual recordings. Generated
logs and reports are ignored when scanning for MKV files. Existing completed
recordings are skipped as described below. This is a one-time scan, not a folder
watcher; wait until recording has finished before running it.

You can also select a recording by its explicit path:

```bash
./scribe.sh -f "./data/recording.mkv"
./scribe.sh -f "./recording.mkv"
./scribe.sh -f "/absolute/path/recording.mkv"
python3 src/scribe.py -f "recording.mkv"
```

An explicit relative path is relative to the Terminal working directory. The
launcher preserves that directory. `-f` accepts MKV, MP4 and WebM, including
uppercase extensions. FFmpeg extracts the first audio track directly from the
selected file. A missing or unreadable first track stops before recognition.
Missing inputs, empty input directories, and output-name collisions are reported.
Repeated references or symlinks to the same resolved file are processed once.

## Download one YouTube video

After setup, pass one completed video's watch or share URL.

```bash
./scribe.sh --youtube "https://www.youtube.com/watch?v=VIDEO_ID"
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --output-dir ~/Movies/talks
```

A watch link with a playlist selects only the referenced video. Playlist-only
links, multiple URLs and active or upcoming streams are rejected. Cookie flags
apply only to this input. For local processing without API calls or downloads,
use `./scribe.sh -f ./saved-video.webm --offline`.

Scribe keeps picture and sound in the downloaded container. When yt-dlp selects
separate tracks at its default quality, FFmpeg merges them by copying the
streams. Scribe shows transfer statistics when available and elapsed time during
long merges. Setup manages the downloader and runtime independently of your shell
`PATH`.

The media and ordinary exports share the selected output folder. A title and
video ID identify the media file. Scribe records source details and the verified
file hash in the output folder’s `.scribe-youtube` directory. Keep that directory
alongside the media for repeat downloads. A completed pair skips processing and a
missing export resumes through Scribe's ordinary checkpoints. A failed report
leaves the verified source in place. Interrupted downloads are ineligible for
reuse. A new report opens in the default browser and links to the video.
The **Date** field shows the YouTube publication date when available. Scribe
stores it in the source metadata. Explicit `--summary-only` regeneration can
look up a missing date for a verified video without downloading it again.
The header uses the saved YouTube title, falling back to the local media
filename stem when the title is unavailable. It takes the participant roster
and duration from the saved transcript and makes no header inference requests.

Scribe tries anonymously even when credentials are supplied. When YouTube
indicates that sign-in is required, sign in with the account that can view the
video. On macOS, grant any requested permission to read the browser session.

```bash
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies-from-browser brave
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies-from-browser "brave:Profile 1"
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies ./cookies.txt
```

Use one cookie source. The file must use Netscape format and contain a current
YouTube session. Scribe leaves it untouched. If the session expired, sign in
again or refresh the export. For denied browser or Keychain access, check the
selected browser profile or use a cookie file. An HTTP 403 or network error
alone does not trigger any cookie access. Run `./scribe.sh --setup` to check the
JavaScript and media tools if extraction reports a tool error. [Cookie format and export details](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp).

### YouTube comments

Scribe uses yt-dlp to retrieve available comments and replies in newest-first
order. YouTube reports order the controls as **Summary → Comments → Transcript**.
The **Comments** menu independently selects a discussion digest from the
configured levels. **Top 100 YouTube comments** uses a separate yt-dlp request
with `comment_sort=top` to retrieve up to 100 public top-level comments. The
standalone HTML shows their full original text in the returned order. This
view needs no YouTube Data API key or model requests. **Full comments** opens
the original discussion, including replies in their threads. A partial snapshot
is labeled with its capture time and retrieved counts.

After saving the original discussion, Scribe sends comments to GPT-6 Luna Fast
with reasoning set to `none`. Each batch contains at most 100 comments and
28,000 UTF-8 bytes of serialized input, including the title and reply context.
The filter selects specific claims,
examples, objections, and other substantive material for the digest. The
comment sections use GPT-6 Luna with `medium` reasoning, independently of
`--summarize-model`. Scribe requests all selected digest levels in one
structured response. It estimates the input using the serialized comments,
instructions and response schema, and reserves room for output and reasoning.
If the input exceeds the model budget, Scribe processes bounded comment batches
into evidence-linked notes before one final digest request. Compatible notes
and complete digest responses are reused. The report shows how many comments
were retained for review. Failed batches and comments that exceed the input budget on their own
are kept for review and marked as unfiltered. The original snapshot supplies
the complete **Full comments** view.

The digests share a 0–100 value score per cited comment across all levels.
The score reflects practical usefulness, reasoning, concrete detail and
demonstrated knowledge. Scribe checks the digest text and citations separately
from the score table. Conflicting valid scores for a comment use the higher
score. One follow-up request scores the cited comments whose scores are missing.
Themes with complete scores are ordered by their highest-valued supporting
comment when their level has complete coverage. Supporting IDs use the same
order. Tied scores use the saved discussion order. A level with missing scores
shows the themes in the model's order with a status message. Report regeneration
reuses validated digests and retries any outstanding scores.

**Smartest comments** appears above **Top 100 YouTube comments** when summary
levels are enabled. Scribe takes the longest quarter of retained comments and replies
and applies a 60-word minimum. GPT-6 Luna checks topic
relevance and favors firsthand experience and practical familiarity. Specific
comparisons and well-developed perspectives the video overlooks can also qualify.
Each selected entry has its own detailed retelling and author attribution.
Long entries can retain their sequence, concrete details, caveats and tone.
Retellings use the same 0–100 rubric and are ordered by value across batches.
Tied entries follow the saved discussion order.
Evidence is matched against the cited comment's own words. Case, punctuation
and spacing can differ. A retelling with unsupported evidence is skipped
individually.
Use the expand icon beside an entry to read the full original in the report.
Close it with **Close** or **Esc**. Short discussions can yield an empty
selection. Smartest comments results are cached with the
candidate text, video context, model, effort and prompt.

The **Summary** menu footer shows the model and reasoning effort that produced
its video summaries. The **Comments** footer reports filter and summary settings
separately, including the filter's service tier. Reused results use their saved
response metadata when available. The two original-text panels carry no model
labels.

The full and Top 100 snapshots are cached separately by source content and
YouTube video ID. Ordinary runs skip existing completed pairs. To add comments
to an existing report or change its detail levels, regenerate it from its saved
internal transcript.

```bash
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --summary-only --report-tabs 1 3 5 10
```

Regeneration uses cached snapshots and requests any missing or invalid snapshot
from YouTube. `--summary-only --force` recomputes the comment filter, discussion
digests and Smartest comments from the full snapshot.
Successful filter batches are reusable on ordinary regeneration. For long
discussions, the digest reuses notes and splits batches if their notes exceed
the size budget. An ordinary `--force` run attempts to refresh the snapshots
alongside its normal reprocessing. A failed refresh can reuse the last usable
snapshot. If a digest fails, the report shows the original discussion and any
successful digests. A requested regeneration retries missing digests.

## Finder Quick Action (macOS)

Prepare Scribe using the normal setup above, then register this user's action
from the project folder:

```bash
./macos-register-finder-hooks
./macos-register-finder-hooks --help
```

Registration needs an existing Python 3, tries the prepared `data/.venv`, the
legacy `data/runtime/python`, and installed Python commands/standard locations.
It never runs setup, downloads a model, or calls an API. No administrator access
is needed. It installs `~/Library/Services/Scribe Local Conversion.workflow`.
Repeated registration updates that one owned workflow and preserves other services.
A foreign bundle or symlink at that path is refused rather than overwritten.

Select **one existing MKV** in Finder, then right-click and choose **Quick Actions
→ Scribe — Local conversion**.
Enable a hidden action in Finder extensions as described below. The workflow
receives files broadly: runtime validation rejects folders, non-MKV files and
multiple selections explicitly; `.MKV` is accepted. MKV-only menu visibility is
not promised.

The editable title and command are together near the beginning of
`macos-register-finder-hooks`:

```bash
MENU_TITLE="Scribe — Local conversion"

run_conversion() {
    local file="$1"
    local file_dir="$2"
    "$PROJECT_DIR/scribe.sh" -f "$file" --output-dir "$file_dir"
}
```

Command changes apply to the next invocation. Re-register after changing the
title or moving the project. The installed workflow delegates to the project
script and does not contain a second copy of the conversion command. Keep the
normal output naming when editing the function so it can locate the report.

The ordinary command uses local WhisperX recognition and its normal diarization,
then GPT text reconciliation and HTML summaries. "Local conversion" describes
recognition; text processing still uses the API. The hook adds neither `--offline`
nor `--force`, and normal CLI → environment → `.env` → built-in precedence applies.
An explicit configured transcription mode still takes precedence over the default.

A separate Terminal window runs the command in the project folder, so console
logs go to the project's `data/log/`. Absolute, canonical input paths keep symlink
outputs consistent with Scribe. For `recording.mkv`, the launcher requests
`recording.log.md` and `recording.summary.html` beside the recording.
Terminal returns to its interactive shell after success, failure or Ctrl+C.
It retains the visible diagnostics without changing Terminal's global preferences.

The launcher waits for command completion. Exit 0 opens the available HTML,
including a normal completed-pair skip. A nonzero exit or interruption does not
open an old report. A legacy Markdown-only completion or any other success without
HTML prints the expected path and returns a launcher error. Existing caching,
locks, resume, partial-result and error-history rules are unchanged; there are
no automatic retries. The HTTPS handler is resolved through macOS NSWorkspace,
and the report is explicitly opened with that application, independently of an
HTML editor association. Lookup/open failures leave the report path visible and
do not repeat conversion. A browser selector such as Velja remains in control.

### Finder permissions and troubleshooting

On macOS 14 Sonoma, enable a disabled action under **System Settings → Privacy &
Security → Extensions → Finder**. If it is absent, re-run registration from the
current project location; log out and back in if service discovery remains stale. Registration and removal
rebuild the discovery cache without changing your service-enable preferences.
Finder may also expose the action through **Finder → Services**. If your default
browser is a picker such as Velja, choose a browser in its popup to view the
report; Scribe preserves that choice rather than forcing a browser.

If Finder reports **Not authorized to send Apple events to Terminal (-1743)**,
open **System Settings → Privacy & Security → Automation**. Expand the requesting
application (Finder, Automator or WorkflowServiceRunner, as shown by macOS) and
allow **Terminal** under it. If macOS asks whether that application may control
Terminal, choose Allow. This is permission for the workflow's host to control
Terminal. [Apple's Automation instructions](https://support.apple.com/en-au/guide/mac-help/mchl07817563/mac).
The launcher reports a denial through Automator without starting conversion.

If the project was moved or removed, the workflow reports its missing target;
register again from the new location. If the browser cannot open, use the printed
report path. Registration reports missing Python without trying to prepare it.

Remove only the owned action, leaving unrelated services untouched:

```bash
./macos-register-finder-hooks --uninstall
```

## Monitor growing OBS recordings

Start Scribe before or during an OBS recording:

```bash
./scribe.sh --monitor-dir
./scribe.sh --monitor-dir ~/Movies --output-dir ./reports
```

Without a path, Scribe watches `~/Movies` on macOS. The folder must already exist;
use an explicit path for custom locations. Monitoring stays in the foreground,
checks `.mkv` files every five seconds, and ignores subfolders. Logs and reports
are saved beside recordings unless `--output-dir` is supplied.

A file qualifies only after observed size growth, including recordings already
in progress at startup. Scribe then waits for 30 seconds of stability and checks
for OBS-style MKV finalization before processing. This is a readiness heuristic,
not a universal completion or corruption check. Stationary files, completed copies
and very short recordings can be missed; process them manually with `-f`.

Files are processed one at a time with normal completion skipping, caches and
output protection. An unchanged failed file is not retried automatically; use
`-f` to retry. There is no persistent queue, and restarting requires fresh observed
growth. Monitoring itself makes no API calls; normal processing may. `--offline`
produces local logs only.

Stop with Ctrl+C; completed outputs are preserved. Monitor mode cannot be combined
with `-f`, `--input-dir`, `--force`, `--summary-only`, setup or prompt-preview options.

## Outputs and completed recordings

For `meeting.mkv`, outputs are plain-text `meeting.log.md` and standalone
`meeting.summary.html`. Use `--output-dir DIR` to choose their destination; it does
not enable monitoring. Without this option, results go to `./data` in the launch
directory, or to the watched folder when `--monitor-dir` is used. With reports
disabled, only the log is written.

Errors and recovery warnings also produce `meeting.summary.err`, including failures
before a log/report is written and runs with reports disabled. This UTF-8 JSON file
records stages, affected parts/time ranges, models/effort, rejected responses and
available returned usage, with API/Hugging Face credentials redacted. It can contain
private transcript excerpts. It preserves separate attempts with `running`,
`complete`, `partial`, `failed` or `interrupted` status. A later successful run adds
its own status; historical errors remain. Clean runs create no new error file, and
skipped completed pairs leave existing history untouched. Unknown or symlink error
files are protected even with `--force`. Global CLI/configuration errors without
a started recording are reported in the console.

A log plus HTML or legacy Markdown summary counts as complete: processing skips
it without API calls or changes to those outputs, even after source/settings
change. Ordinary resume of a lone log requires matching cached source/settings
and ownership. With `--judge`, a recording is complete once `meeting.judge.html`
exists as well; see [the debate judge in the pipeline](#debate-judge-in-the-pipeline).

`--force` replaces the log and report, backs up previous results, and may repeat
paid requests. `--summary-only` preserves an existing log export and regenerates
the report from the selected internal final JSON, without extraction, recognition,
diarization or reconciliation. The log export is optional; missing exports can be
recreated from internal JSON. Add `--force` to bypass only summary/header reuse:

```bash
./scribe.sh -f "recording.mkv" --force
./scribe.sh -f "recording.mkv" --summary-only --force
```

### Source stability during conversion

Opening a recording in a player can update macOS last-used metadata and its
`ctime` without changing the recording bytes. An `mtime` or `ctime` change alone
does not cancel a running conversion: Scribe rechecks the full SHA-256 against
the original source identity. File replacement, size changes, changed content,
or a source that cannot be verified safely still stop publication. If metadata
changes during hashing, a matching stable second read is required.

Cached stages and final JSON are retained after a rejection. An ordinary retry
without `--force` reuses matching completed stages/finals; any still-missing
summaries may require their normal text API calls. Source-stability checks do
not add processing retries or weaken output ownership protection.

## Processing cache and exports

The application stores processing artifacts in
`data/.cache/<source-sha256>/`, independently of `--output-dir`. SHA-256 covers
**every byte** of the original recording, once per stable recording invocation
that needs cache access. Filename, size and timestamps do not determine this key.
Identical bytes reuse the directory after renaming, copying or changing output
folders. Changing bytes in the middle of a file changes the key even if its name,
size and mtime stay unchanged. Completed-pair skipping still happens first and
leaves existing outputs untouched, without hashing or model calls.

Processing artifacts are flat JSON files. Readable filenames identify recognition
and its backend, alignment, diarization, reconciliation parts/final transcript,
materialization, summary levels and header responses; deterministic suffixes
identify settings and upstream payloads. Configuration variants coexist. For example:

```text
data/.cache/<source-sha256>/
  manifest.json
  recognition.gpt-transcribe.part-0001.<stage-key>.json
  recognition.whisperx-turbo.<stage-key>.json
  alignment.whisperx-turbo.raw.<stage-key>.json
  alignment.whisperx-turbo.<stage-key>.json
  recognition.mlx-turbo.<stage-key>.json
  diarization.nemotron-3.<stage-key>.json
  reconciliation.part-0001.<stage-key>.json
  reconciliation.final-transcript.<stage-key>.json
  materialization.final-transcript.<stage-key>.json
  summary.combined.<stage-key>.json
  summary.header.<stage-key>.json
```

Only selected backends run. `all` keeps independent GPT, WhisperX and MLX results
with one shared diarization. Successful GPT chunks and reconciliation parts resume
individually. Raw WhisperX recognition is saved before alignment; raw alignment
and normalized words are separate, so downstream failures do not discard upstream
work. JSON includes available backend payloads, language evidence, timestamps,
uncertainty and returned API usage. Models, library caches, environments, timing
history, console logs, output ownership/backup directories and locks retain their
existing locations. Temporary audio is disposable and normally removed.

`manifest.json` records source identity, filenames/dates, stage/payload identities
and explicitly selected final references. An output location retains its selected
final; a new location uses the manifest's explicitly selected latest final. Changing
only the summary model/effort in `--summary-only` does not select another
reconciliation variant. Missing, invalid or ambiguous final references produce a
clear error; the application does not guess a final from arbitrary artifacts.

The internal final JSON retains structured turns, validated display names,
supplements, provenance and complete/partial/fallback/offline status. Its separate
materialization JSON holds export-ready text and a validated final reference;
it can be rebuilt without a model call. Reports read this internal data and frozen
source payloads. Rendering refreshes filename-dependent display metadata after a
rename. A reused artifact is not a new model inference.

**Exported `.log.md` files are never pipeline inputs.** Editing, moving or deleting
one does not change the internal transcript. Summary-only uses internal JSON when
an export is present, absent or edited; existing log bytes and timestamps are
preserved. Its report transcript may therefore differ from a manually edited log.
Manual edits are not automatically imported. A log alone is not sufficient for
`--summary-only`. Preserve manual edits separately. Ordinary processing still
protects edited/unknown outputs; deliberately use ordinary `--force` to reprocess
and back up replaced exports. Symlink outputs are protected even with force.

Summary levels and header parts retain reusable checkpoints after publication,
so changing tabs, order or the HTML template can reuse compatible model results.
A request for uncached summary levels validates and saves the whole response
together. Older compatible per-level summaries are still reusable.
Summary-only `--force` refreshes summary/header calls and preserves the
selected internal final. Ordinary `--force` deliberately bypasses recognition,
reconciliation and summary reuse. Offline mode remains local, produces no HTML
and does not reconcile text. Partial/fallback JSON remains available for summaries;
an ordinary retry reuses successful upstream stages and reconciliation parts.

Artifacts and manifest updates use atomic replacement. Output locks prevent
concurrent publication to the same destination; a content lock also prevents
duplicate processing through different output directories. A busy recording fails
clearly; retry after the other invocation finishes. Missing or corrupt stage
artifacts are recomputed only by a mode allowed to run that stage. Summary-only
never repairs a missing final by running upstream models. A corrupt manifest is
an explicit recovery error: preserve it and the original cache before repairing
its references or performing a deliberate ordinary rerun from a clean cache.

### Older JSON checkpoints

Migration is lazy and preserves original files. Scribe checks the old path-keyed
cache directly for the current source path; it does not maintain a global index
or scan dated run folders. Matching old words, voices, GPT chunks, reconciliation
parts and pending summary/header JSON are adapted when used. Layout changes alone
do not require repeating compatible model work. Old edge-hash/size/mtime checks
are recorded as weaker historical provenance: today's full-file hash is **not**
proof that an older response processed exactly those bytes. Missing raw responses
remain explicitly unavailable; they are never fabricated.

A legacy final can be reconstructed only from compatible word/voice or GPT
checkpoints, all required valid reconciliation parts, matching output state and
frozen source snapshots, and a reproduced final-transcript hash. No exported log
is read to supply missing text. Missing duration, mismatched snapshots or missing
reconciliation parts produce a prerequisite error in summary-only. Use ordinary
processing to finish missing stages; preserve the old cache and any manual exports.
Renamed legacy inputs may need their original source path for this direct lookup.
Old state/log-only results without sufficient JSON cannot be migrated into a
validated internal final automatically.

## Console logs

Every CLI invocation mirrors emitted stdout and stderr to UTF-8 files under
`<launch-working-directory>/data/log/`. This includes launcher/setup messages,
help/version output, CLI errors, Python warnings/tracebacks and console messages
from dependencies or subprocesses. Output intentionally captured or suppressed
by Scribe is not exposed. Output still appears live on its original console
stream. Terminal progress and its refresh frequency are preserved; file copies
remove ANSI controls and separate carriage-return updates into readable lines.

For example, three launches on November 8 create three separate files:

```text
data/log/2026-11-08_143500-123456_4101_a1b2c3d4.log
data/log/2026-11-08_151000-234567_4150_b2c3d4e5.log
data/log/2026-11-08_151005-345678_4162_c3d4e5f6.log
```

The first component is the local date; the remainder identifies one invocation
using its start time, PID and random suffix. Concurrent launches stay separate.
If a run spans midnight, its next logged output starts a new date's file with
the same run identifier. Existing files are never overwritten; a name collision
adds a numeric suffix. Logs are flushed during output and at orderly shutdown.
There is no automatic deletion, retention limit or compression.

This folder always follows the directory from which you launch Scribe, for both
`scribe.sh` and direct `python3 src/scribe.py` execution. It is independent of
the application checkout, models/caches, input/monitor folder and `--output-dir`.
The launcher and the Python application share one invocation log. Importing
Scribe as a module creates no console log.

Console files are separate from recording transcripts (`meeting.log.md`) and
processing histories (`meeting.summary.err`). Known configured credentials and
recognizable API tokens are redacted in file copies, but logs may still contain
private filenames and conversation excerpts. Generated console-log folders are
excluded from this repository's Git tracking.

File logging is optional: an unavailable/unwritable directory or a disk-write
failure produces a warning on the original stderr and processing continues with
its original exit status. Launcher logging needs an available Python 3.9+ for
the standard-library helper; if none is available, it warns and continues the
usual setup checks. No extra logging package, model verbosity or paid call is
introduced.

## Progress and time estimates

After audio extraction and before recognition, Scribe reports the recording's
duration, the local stages to compute/reuse, and an approximate local-processing
time range when matching timing history exists. Cached stages add no computation
time. With `all`, the forecast includes both recognizers and one diarization pass.
An estimate for only some known stages is explicitly labelled as such. Extraction,
model setup/verification, API recognition/reconciliation and reports are excluded;
this is not a whole-pipeline completion time.

WhisperX has separate recognition and word-alignment callbacks. Their percentages
describe processed segments of that stage, not the recording's total pipeline.
Loading, speech/language detection and finalization have named phases and elapsed
time. A final callback does not immediately mean success: Done/100% appears only
after the corresponding operation returns and its stage checks finish.

Nemotron keeps one stateful run. Its output is drained live with bounded failure
diagnostics; the display shows runtime messages, an activity indicator and elapsed
time. A heartbeat means the process is running, not proof that more audio was
processed. No numeric Nemotron percentage is inferred from elapsed time or log text.

Remaining time starts from comparable local history and can update from observed
WhisperX callback speed, with smoothing and coarse rounding. If the estimate is
exceeded without new progress, remaining time becomes unknown instead of negative.
TTY output refreshes one line; redirected output emits occasional lines (about every
15 seconds) plus phase changes and completion/failure messages.

OpenAI text requests, including judge research and revisions, print a console
line every 15 seconds, starting while the client waits for HTTP headers. Each line
shows elapsed time, input and output tokens, reasoning tokens, and the number of
web tool calls observed. Search, open-page and find actions are counted once per
call. When visible text arrives, the console also shows its approximate output
rate. A "no data for" interval measures time since the last stream event.

API usage counters take precedence as soon as the server sends them. While they
are pending, `~` marks local estimates using four UTF-8 bytes per token for the
submitted request or the visible output. Search results added by the server can
increase the final input count. Reasoning activity can appear before its token
count. The final line prints available API totals, including cached input and
cache writes when reported. Reasoning tokens are included in output tokens.
`not reported` means the server omitted the number. `last reported` marks an
earlier count when the final response omits it. A reported zero prints as `0`.
The HTTP timeout bounds silence between events.

History is optional `data/.cache/timings.json`: at most 200 numeric timing/configuration
samples, with 12 per stage/configuration. Keys distinguish machine, model/runtime,
language/compute settings, Python and requirements. No recording paths, transcript
text or credentials are stored. Estimates use nearby recording durations, robust
rates and, when duration variation supports it, a fitted fixed loading overhead.
Ranges are heuristics, not calibrated completion guarantees; system load, speech
density, cold loading and configuration changes affect them. Cache hits, failed
and interrupted operations do not teach a full-stage speed. Successfully completed
sub-stages can still teach their own timings if a later stage fails.

On the first comparable run, Scribe explicitly reports missing history. WhisperX
can form a live ETA after enough callback progress. Nemotron's first run may have
no numeric ETA because its pinned runtime has no verified progress counter; its
first successful timing enables later history-based estimates. Corrupt/unwritable
history is ignored, and lock contention cannot fail transcription. Deleting only
the timing file resets forecasts without changing recognition checkpoints.
Display/timing changes do not invalidate recognition caches or alter existing
completed-output skipping.

## Transcription modes

The default combination is `--transcription-model whisperx --diarization-model nemotron`.
`--transcription-model` accepts the five values in the
[README table](../README.md#transcription-modes).

Online/Offline describes recognition after model setup. Initial model downloads
need internet access; summaries and report headers also use the text API unless
report generation is disabled. Use `--offline` for a run without network requests.

`all` runs GPT-Transcribe Online, WhisperX Turbo and MLX Turbo once each,
sequentially, with one shared diarization pass. GPT then reconciles the cloud and
WhisperX text, with MLX as additional comparison evidence, while preserving fixed
WhisperX voice/time anchors. The final reconciled log supplies summaries. All
three original texts and the shared diarization remain available as source views.

Every non-offline mode runs final GPT text reconciliation, including when reports
are disabled with `--summarize-model none` or `--transcribe-only`. WhisperX/MLX-only
recognition sends only text to GPT, never audio; one-source review preserves
uncertain speech instead of treating duplicated text as independent evidence.
API-only mode reviews GPT-Transcribe text but keeps chunk timing and unknown
speakers; it does not load local models or invent voice labels. `--offline` is the
explicit exception: no GPT calls, reconciliation or automatic name discovery.

WhisperX and MLX have independent word checkpoints in `all`, so repeated runs
or new output folders can reuse both without alternating one shared cache.
Compatible single-model word checkpoints remain reusable. `--force` reruns
all three recognizers and one diarization pass. A failed cloud stage leaves both
local sources and a clearly reported local fallback; without a completed report
pair, retrying reuses local stages and retries the missing cloud result. A failed
local recognizer reports an error, preserving completed stage caches for retry.
As with other modes, a completed log/report pair still skips on the next launch.
`--offline` retains its existing priority: with `all`, it selects only WhisperX,
disables summaries and makes no cloud requests.

The default `whisperx` uses CPU int8, batch four, four threads and beam five,
with local pyannote VAD and forced word alignment. English, Russian and mixed
speech are supported; auto language detection runs per recording. The language
is selected from up to three 30-second speech probes using the already
computed diarization intervals. Leading silence is excluded from the probes;
recognition and alignment still use the original full waveform/time coordinates.
A confident first probe can finish selection early; otherwise a duration-weighted
vote chooses the language and conflicting/weak evidence is reported. This is a
recording-wide language choice, not per-utterance language switching. Short speech
uses available samples; no non-silent speech skips recognition. Probe spans and
language probabilities are kept in the word checkpoint. Alignment
assets are prepared for English and Russian; choose `mlx` or API-only recognition
for other languages. MLX uses Apple Silicon acceleration and per-chunk detection.
WhisperX alignment scores are not ASR confidence; low-confidence speech is marked
from source-segment recognition scores. Words without precise alignment are
retained with approximate neighboring bounds and speaker-uncertainty markers.

In combined mode, GPT-Transcribe runs first and WhisperX supplies local word/time
anchors, using the selected diarizer's fixed voice IDs. Text reconciliation combines
these sources; the MKV container/video itself is never uploaded. The summary is
made from the final log. If cloud audio recognition fails, GPT text reconciliation
is still attempted using the local text. Reconciliation tolerates differences in
language, fragmentation and source structure. Invalid returned JSON or anchor/speech
validation gets at most two corrective retries for that part, with specific error
feedback. Transport/authentication/quota errors keep their existing retry policy;
they do not receive content-correction retries. Accepted parts are checkpointed.
If a part remains unresolved, its original primary-source text is retained and
later parts continue. The log lists unresolved part time ranges and the HTML shows
an incomplete-reconciliation notice. Such runs can still produce summaries and
exit successfully, but their state remains incomplete. An API-only failure
is reported without falling back to local recognition.

Speaker-uncertainty annotation loss is repaired without another API call by
conservatively marking the entire corrected turn uncertain; the precise original
spans remain in raw sources. Structural checks still protect voice/time anchors,
and single-source review cannot discard speech or invent unassigned speech.
Summary-only rendering preserves incomplete notices without repeating reconciliation.

### Whole-recording reconciliation

GPT receives the entire recording's source text, fixed voice/time anchors, and
any MLX comparison text in every reconciliation request. Scribe uses one request
when the estimated input and complete answer fit the selected model's context
and output budgets. Otherwise it returns several output parts while keeping
the full recording as context in each request. Each part may return only its
assigned anchors and unassigned speech; voice IDs and timestamps stay fixed.

The planner counts UTF-8 bytes as a conservative input-token upper bound and
estimates answer size with expansion and reasoning reserves. It needs no extra
API calls or tokenizer downloads. GPT-6.2 Astra/Sol, GPT-6.1 Sol/Terra, and
GPT-6 Sol/Astra/Luna profiles use a 1,050,000-token context and 128,000-token output limit; unknown
model names use conservative 128,000/16,000 budgets. Estimates can select more
parts than an exact tokenizer would. The console prints the chosen part count
and budgets. If full context or a fixed output window cannot fit, Scribe reports
the problem and retains source text instead of silently truncating the recording.

New reconciliation requests have separate cache identities, including their
planning policy and output budgets. Original recognition checkpoints remain
reusable. Successful output parts are checkpointed normally. Existing completed
exports keep the standard skip behavior; `--summary-only` still uses the selected
internal final JSON without repeating reconciliation. Historical JSON migration
retains the original request format.

WhisperX recognizes speech locally. On a fresh ordinary run, Scribe sends the
recognized text to `gpt-6.2-sol:medium` for final reconciliation by default.
Recording summaries use `gpt-6.2-sol:xhigh` by default.
`--summarize-model none` disables reports and still runs final reconciliation.
Use `--offline` to disable every cloud request. A fallback log plus a successful
report still counts as a completed pair on the next run; it is not silently
replaced. Existing completed reports retain their previous final text until
explicitly reprocessed. `--summary-only` uses the internal final JSON and does not add
reconciliation or import edited export text.

## Diarization models

`--diarization-model` selects the voice model independently of the recognizer;
the [README table](../README.md#diarization-models) lists both models.

Both models run locally and determine the number of voices automatically;
Nemotron supports up to eight voices. No exact/minimum/maximum count hints are
supplied. After setup, neither model needs network access or a token for inference.
API-only recognition ignores this option and does not load or prepare local
recognition/voice models.

## Speaker names from the conversation

In non-offline modes with local voice anchors, GPT reconciliation can identify
speakers from supported introductions or clear named exchanges, without a separate
API request. It checks quoted evidence and resolves names across the recording;
ambiguous or conflicting claims retain anonymous labels. Supported human names
take precedence over nicknames. These checks cannot guarantee correct interpretation
or diarization.

Confirmed names retain their original language and script and apply throughout
the final log and summaries; internal voice IDs and timestamps stay unchanged.
Unnamed voices keep letters, unassigned speech stays unknown, and shared names
include the voice label, such as `Alice (A)`. Offline and failed-reconciliation
fallback logs keep anonymous labels; accepted parts of a partial reconciliation
can establish names using the normal evidence checks. API-only mode cannot assign speaker names.
Existing outputs are not renamed automatically, and `--summary-only` preserves
the internal final and existing log export without discovering names.

## Summary and reconciliation model

Choose the text model and reasoning effort:

```bash
./scribe.sh --summarize-model gpt-6.2-sol:xhigh
./scribe.sh --summarize-model gpt-6-luna:medium
./scribe.sh --summarize-model none
```

Format: `MODEL[:EFFORT]` or `none`. A bare model ID uses `medium`. Supported effort
values are `low`, `medium`, `high`, `xhigh`, and `max`; the chosen API model must
support the requested effort. The built-in summary default is `gpt-6.2-sol:xhigh`.

An explicit selection controls recording summaries and final reconciliation.
Reconciliation defaults to `gpt-6.2-sol:medium`. Local-file topics and
evidence-backed participant roles use `gpt-6.2-sol:medium` with their own
checkpoint identity. YouTube comment sections use Luna with
medium reasoning. `none` disables reports and uses the default reconciliation
model and effort. Use `--offline` to avoid all text-model and cloud-audio calls.

The summary follows the predominant language of the conversation: mostly English
speech produces an English summary; mostly Russian speech produces a Russian one.
If neither language clearly predominates, both may be used as appropriate to the
topics. Names and technical terms can retain their original language. Intermediate
notes preserve the source languages and their approximate proportions. Application
headings do not determine the summary language. Recognition detects the language
automatically; summaries are not forced into English.

Summaries distinguish decisions from proposals and open questions, and include
owners and deadlines only when explicitly present.

## Report tabs and summary detail

Summary detail ranges from 1 to 10; the default levels are 1, 3, 5 and 10.
Every HTML report includes the full final transcript and available source views.
The report's **Summary** menu names these levels **Key points**, **Overview**,
**Expanded** and **In depth**, with the selected name and depth (for example,
`Overview · 3/10`) below the fixed menu title. Other configured levels show
`Summary · N/10`. Depth describes retained information, not a percentage of the
original text. The **Transcript** menu has a decorative outline microphone and
shows `Final version` or the selected source below its title; source transcripts
and speaker segmentation remain available when included. Both menus remember
their own selection while the report stays open. The Summary model badge applies
to all its levels; transcript badges retain their separate provenance.

The report footer shows API input and output tokens and estimated USD cost for
the run that exported the HTML. Expand **Cost breakdown** for usage and cost by
stage. The **Model / reasoning** column lists each distinct model and reasoning
effort used in that stage. Text requests use the API response values when
available and fall back to the request settings. Cloud transcription shows
its model with reasoning marked as inapplicable.
The estimate includes recorded reconciliation, summary, report metadata,
YouTube comment and cloud transcription responses. GPT-Transcribe is priced by
the returned audio duration. Text pricing accounts for the model, service tier,
context length, and prompt cache reads and writes. Output counts include reasoning.
Reused Scribe checkpoints carry no new cost. The **Transcript reconciliation**
row appears when the run records a new reconciliation response. Regenerating
the HTML with `--summary-only` reuses the selected transcript and omits that row.
Missing usage or prices leave the estimate partial or unavailable. The footer
shows the date of the bundled rates.

Level 1 captures the essentials, while higher levels retain more discussion,
reasoning, alternatives and technical nuance. Detail controls coverage independently
of the model's reasoning effort. The [README table](../README.md#summary-detail)
gives approximate lengths for long, information-dense discussions, assuming
roughly 400-450 words per page.

These lengths are guides, not minimum quotas: short conversations stay short even
at level 10, without padding or invented background. A single request sends the
full final transcript and asks for all uncached levels as separate fields.
Every field must be present, nonempty and within its word ceiling. The response
budget respects the selected model's output limit. Recordings that exceed the
model's context fail with the API error and retain the saved transcript.
Selecting fewer levels can reduce the response budget. Use `--show-prompt` to
preview the combined instructions for the selected levels.
Use `--summary-only` to regenerate an existing HTML report without repeating audio
processing or reconciliation; the internal final and existing log export are preserved.

```bash
./scribe.sh -f "recording.mkv" --summary-only
```

## Fully offline mode

```bash
./scribe.sh --offline
./scribe.sh -f "recording.mkv" --offline
```

`--offline` takes priority over transcription and summary selections. It retains an explicit
`mlx` selection and otherwise uses `whisperx`, disables summary generation and reconciliation, and prohibits model
downloads. No audio or text is sent to OpenAI. There is no local LLM summary.
The prepared `data/.venv` and the selected local models must already be present; missing
or outdated dependencies produce an error instead of a network bootstrap. Run
`./scribe.sh --setup` online once before offline use. `--offline --summary-only` is
rejected because offline mode does not generate summaries.

`--transcription-model mlx` by itself can still send the final text for
the default API summary. Add `--summarize-model none`, or use `--offline`, for a
local log without cloud text processing.

## API key and configuration

Copy `.env.example` to `.env` and set `OPENAI_API_KEY`. Do not share the real
`.env` file. Environment variables take priority over `.env`; the file is parsed
as data and never executed.

```text
OPENAI_API_KEY=your-api-key
# SCRIBE_SUMMARIZE_MODEL=gpt-6.2-sol:xhigh
# SCRIBE_JUDGE_MODEL=gpt-6.2-astra:xhigh
SCRIBE_REPORT_TABS=1,3,5,10
```

`SCRIBE_SUMMARIZE_MODEL` supplies an override for `--summarize-model`.
Comment out an existing local setting and unset the environment variable to use
the built-in model for each stage.
`SCRIBE_JUDGE_MODEL` does the same for `--judge-model` and for `--model` of the
[standalone debate judge](#standalone-debate-judge). It selects the judge's model
only; the judge runs when `--judge` is given.
`SCRIBE_REPORT_TABS` supplies the default numeric levels for `--report-tabs`.
It accepts commas or spaces, for example `SCRIBE_REPORT_TABS="1, 5, 10"`.
`.env.example` and the built-in fallback both use `1,3,5,10`.
A single value such as `SCRIBE_REPORT_TABS=5` selects one Summary level alongside
Transcript. Existing mixed lists may still contain the legacy `transcript`
token. An existing configuration with only that token still produces an HTML
report with just the Transcript menu.
The precedence is explicit CLI option, process environment, `.env`, then built-in
fallback. Invalid configured tabs produce an error unless a valid CLI value
overrides them. No API key is required to skip completed pairs or run offline.
API requests consume the account's API credits/billing; do not infer available
API balance from a ChatGPT subscription. See the account's API Billing page.

## Debate judge in the pipeline

`--judge` adds a debate assessment to a recording. Besides `meeting.log.md` and `meeting.summary.html`, Scribe writes `meeting.judge.html`: the same evidence-linked report the [standalone judge](#standalone-debate-judge) produces. It stays a separate page because its score tables need more width than the summary. The summary gets a **Debate judge** link next to the Summary and Transcript menus.

```bash
./scribe.sh -f "meeting.mkv" --judge
./scribe.sh -f "meeting.mkv" --judge --judge-model gpt-6.2-astra:high
```

**What runs.** The judge reads the internal final transcript, the same text the summary uses, never an edited `.log.md`. It is one Responses API request with the hosted search tool, sent after the summary stages and before the summary is written. On a long recording at the default `xhigh` effort it can take many minutes. The report language is detected from the transcript as described for the standalone judge. The request's tokens and estimated cost appear as **Debate judge** in the summary's cost breakdown; search tool fees are not part of that estimate.

**Requirements.** The judge needs speaker-labelled turns, so `--judge` is rejected with `--transcription-model gpt-transcribe-online`, and with `--offline`, which makes no API calls. Its two Python packages are installed on the first `--judge` run; `./scribe.sh --setup --judge` installs them ahead of time.

**Model.** `--judge-model MODEL[:EFFORT]` selects the model, then `SCRIBE_JUDGE_MODEL`, then the built-in `gpt-6.2-astra:xhigh`. A bare model ID uses `medium`. `--summarize-model` does not affect the judge.

**Failure and retry.** A failed judgment does not cancel the other results. Scribe saves the log and the summary without the link, records the error in `meeting.summary.err` and reports the recording as failed. Repeat the same command to retry: only the judge runs. A complete API response that failed local validation is kept and replayed without another request, as in the standalone judge.

**Completed recordings.** `--judge` on a recording that already has its log and summary adds `meeting.judge.html` from the transcript selected for those outputs and changes neither file. Run `--summary-only` afterwards to add the link to the summary. A recording with all three files is skipped. `--summary-only --judge` regenerates the summary and adds the judgment in one run.

**Protection.** An existing `meeting.judge.html` that is not this recording's judge report stops the judge and is left in place. `--force` replaces it and keeps a backup beside the other backups of that output. When the transcript is replaced, the report on the previous transcript is backed up and removed, so a stale judgment never sits beside a new log. `--force` on an unchanged transcript reuses the saved judgment.

**Working on the judgment afterwards.** Each run prints its case directory, `data/.cache/<source-sha256>/judge/<id>/`. There is one case per transcript, model, effort and judging algorithm, so repeating a run costs nothing and a different model gets its own judgment. Pass the directory to the standalone commands to revise or re-render the published report:

```bash
./judge.sh revise --cache "data/.cache/<source-sha256>/judge/<id>" --html "data/meeting.judge.html" \
  --edit verdict.lead --instructions "Summarize the existing ruling in two sentences."
```

For a report language other than the detected one, an excerpt, or research without web search, run `./judge.sh research` on the log.

## Standalone debate judge

`./judge.sh` turns an existing speaker-labelled transcript into an evidence-linked debate report. It runs independently of transcription and audio processing. The judge saves its research as JSON in a cache directory. Local rendering rebuilds the HTML and section data offline.

The launcher uses the Python environment prepared by `./scribe.sh --setup` and installs the two judge dependencies on its first run. Relative paths are resolved from the caller's directory. A separate Python 3.12 or 3.13 environment with [src/judge/requirements.txt](../src/judge/requirements.txt) installed can run `python3 src/judge` with the same arguments, without the speech models.

The judge accepts Scribe's timestamped, speaker-labelled transcript export. It keeps the raw text, overlapping turns, unknown voices and recognition markers in the case.

For a selection of complete turns, keep the original timestamps and put an `Excerpt:` line describing the selection in the transcript header. The report then shows the number of supplied turns, labels the recording's duration separately, and numbers citations within the excerpt.

```bash
./judge.sh research --log talk.log.md --cache data/judgments/talk --html data/judgments/review.html
./judge.sh render --cache data/judgments/talk --html data/judgments/review.html
./judge.sh revise --cache data/judgments/talk --edit verdict.lead \
  --instructions "Summarize the existing ruling in two sentences."
```

| Command | Inputs and result | API use |
| --- | --- | --- |
| `research` | `--log` transcript, report language and [response schema](../src/judge/report.schema.json). Saves a complete case in `--cache`. | One Responses API submission. The hosted search tool can consult multiple sources inside it. `--no-search` confines the investigation to supplied evidence. |
| `revise` | The case in `--cache`, its findings, cited turns and allowed changes. Replaces the judgment in that cache, with the original evidence cutoff and an extended run history, and keeps the judgment it replaced. | One submission with search disabled. Requires a complete JSON answer and applies the selected fields locally. |
| `render` | The case in `--cache`. Regenerates all section files and `report.html`. | Zero requests. Works with the original transcript file removed and the API key unset. |

Every command takes `--cache DIR` and rebuilds `report.html` inside it. `--html FILE` also writes the same self-contained report to a file of your choice. An existing file is replaced only when it is an earlier report on the same transcript. `research` starts a new directory or continues its own case. It refuses an existing directory that holds other files.

Both online commands send one Markdown instruction document, [algorithm.md](../src/judge/prompts/algorithm.md). The API receives the response schema separately and returns one complete analysis object. `framework.md` and `check.md` are human reference documents. Earlier cases can be rendered locally or revised using their saved findings. Archived methodology text stays local during revision.

Reports are written in English or Russian. `research` takes the language from the transcript: the one whose script, Latin for English or Cyrillic for Russian, holds at least 51% of the letters spoken in the turns. Speaker labels, timestamps and recognition markers are not counted. The command prints its choice. When neither script reaches 51%, it stops before calling the API and asks for `--language en` or `--language ru`. An explicit `--language` overrides detection, for example for a Russian report on an English debate. Any other value is an error. Detection reads the script only, so a transcript in another Latin-script language is treated as English and one in another Cyrillic-script language as Russian. `render` and `revise` use the language saved in the case. `--assessed-on YYYY-MM-DD` supplies the research cutoff. By default it uses the local date on the first run.

**Model.** Both online commands take `--model MODEL[:EFFORT]`, the form `./scribe.sh` uses for `--summarize-model`:

```bash
./judge.sh research --log talk.log.md --cache data/judgments/talk --model gpt-6.2-astra:xhigh
./judge.sh revise --cache data/judgments/talk --edit verdict.lead --instructions "Shorten." --model gpt-6.2-astra:low
```

A bare model ID uses `medium`. Supported effort values are `low`, `medium`, `high`, `xhigh`, and `max`; the chosen API model must support the requested effort. The judge always needs a model, so `none` is an error. The built-in default for both commands is `gpt-6.2-astra:xhigh`. `SCRIBE_JUDGE_MODEL` in the process environment or `.env` supplies one selection for both commands. Pass a lower effort to `revise`, for example `--model gpt-6.2-astra:low`, for a cheaper editorial pass. The precedence is `--model`, process environment, `.env`, then the built-in default. An invalid configured value is an error unless a valid `--model` overrides it. `--max-output-tokens` defaults to the model profile's output limit. A model or context limit that truncates the single response fails the run before publication.

The model and effort are part of each request. A case researched with another selection reports a different judgment when `research` is repeated on its cache. This includes cases made with the earlier research default of `high`: repeat them with `--model gpt-6.2-astra:high`. A repeated `revise` command with another selection requests a new revision. To reuse a revision made with the earlier default, pass `--model gpt-6.2-astra:low`. `render` and `revise` work on any case.

Repeating the research command on its cache reuses the saved result. This also holds after revisions, and the revised judgment stays in place. Repeating the latest `revise` command reuses its result too. A different transcript or research request requires a new cache directory.

If local validation or rendering fails after a complete API response, the judge keeps it in `.response.json` inside the cache. Repeating the same command replays validation and rendering locally. Successful publication removes the checkpoint. While it exists, a different online command on that cache stops before calling the API. To request a fresh model answer after an attribution or source error, delete `.response.json` and repeat the command, or use a new cache directory.

**Revision scope.** Repeat `--edit` to select more fields. Select `heading`, `verdict`, `scores`, `questions`, `claims`, `arguments`, `sources`, `derivations`, `limits` or `resolution` to revise their editable prose. Use a specific field such as `verdict.lead`, `CLAIM3.limitation`, `ARG2.reply` or `ISSUE1.would_resolve` for a narrow change. Source findings, claim verification statuses, quotations, identifiers and weights are frozen. Reconsider a position score against the existing evidence explicitly with, for example, `--edit POS1.scores.CORR`. This also opens the issue ruling, that axis's interpretation, verdict and coverage notes so their prose can reflect the score. Python recalculates each common comparison set, denominator and total. A question requiring new evidence belongs in a new research case.

**Revision history.** A revision replaces `report.json`. The judgment it replaced stays in `revisions/` as `NNNN-<digest>.json`. `NNNN` counts the runs that judgment contains, so `0001-…` is the original research. To return to an earlier judgment, copy its file over `report.json` and run `render`. Recognizing a repeated `revise` command depends on the kept file. Without it the same command requests a new revision.

**Files.** `report.json` is the editable master. Its `analysis` object follows the model response schema. The outer envelope stores the transcript, the algorithm used by the latest run, their SHA-256 digests, the assessment date and the run history. When a revision uses a different algorithm, `research_method` preserves the initial method for local reference. API receipts include model, effort, returned usage and search activity. Keep the cache private along with the original transcript. The twelve `sections/*.json` files are views derived from the master with shared references resolved. Edit the master to retain a manual correction across renders. The HTML includes the cited turns, clickable record IDs, the methodology and all styles it needs to open locally. `.judge.lock` serializes commands that use the same cache. The report shell, English and Russian labels, section templates, and styles live under [src/judge](../src/judge). The renderer preserves their fixed order and table columns across runs.

## Command-line options

The [README option table](../README.md#options) lists every option.
`--transcribe-only` and `--summary-only` are mutually exclusive.
Long options must be written in full. Language detection is automatic. Models
and caches use the application's `data/models` and `data/.cache` folders.

Exit codes: `0` for success or skipped inputs, `1` when a recording failed, `2` for
input or configuration errors, and `130` after an interruption.

For the reasons behind the design, see the
[key design decisions](adr/0001-key-design-decisions.md).

## License

Scribe's source code is licensed under the MIT License; see [LICENSE](../LICENSE).
Third-party libraries and downloaded models retain their respective licenses.
Nemotron 3 weights use [OpenMDW-1.1](https://huggingface.co/nvidia/Nemotron-3-Diarization);
the [NeMo-Speech.cpp runtime](https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.3.0)
includes Apache-2.0 code and bundled third-party notices retained during setup.
