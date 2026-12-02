# Scribe: development context

Keep this file focused on architectural decisions and unresolved limitations.
[README](../README.md) owns quick start and reference tables;
[Usage](USAGE.md) owns detailed setup, public behavior and recovery;
[AGENTS](../AGENTS.md) owns development agreements;
[src/scribe.py](../src/scribe.py) owns prompts, schemas and implementation.

## Structure and runtime

Keep the application portable and simple: `scribe.sh` prepares the isolated
Python environment and launches `src/scribe.py`; `src/console_log.py` is the
standard-library console supervisor shared by both CLI entry points. Static
resources live in `src/resources`, with mocked tests in `tests`. Current native support is macOS
Apple Silicon with Python 3.12-3.13. Cross-platform folder presets do not imply
cross-platform model/runtime support. Docker integration is deferred.

### ChatGPT plan feasibility (SCR-142)

Scribe currently uses API keys for cloud calls. SCR-142 found that eligible
Responses requests could use a connected user's ChatGPT allowance. Cloud audio
transcription still requires an API key. SCR-147 tracks the proposed integration
and account-level compatibility checks.
[ChatGPT plans, billing, distribution rules and verification](CHATGPT_PLAN_USAGE.md).

## Data, models, Python environment, and caches

Downloaded assets, the Python environment and default caches live under the
application's `data/`. Only `data/.gitkeep` is tracked; recordings, generated
results and optional private experiments under `data/comparison/` stay outside Git.

```text
scribe/
  scribe.sh, requirements.txt, .env, .env.example
  README.md, AGENTS.md, LICENSE, .gitignore
  src/
    scribe.py
    console_log.py
    resources/models-manifest.json
    resources/summary.html
  tests/
  docs/PROJECT_CONTEXT.md
  docs/TASKS.md (local, ignored by Git)
  data/
    .gitkeep
    models/
    .venv/
    .cache/
    comparison/
    recording.mkv, recording.log.md, recording.summary.html
```

The launcher installs pinned requirements into `data/.venv`, never globally.
A successful-install stamp records the SHA-256 of `requirements.txt`; unchanged
requirements reuse the environment without pip, while changed or interrupted
installations are retried online. Ordinary source updates do not require new
model downloads unless the manifest changes. Tests import `src` through
`tests/__init__.py`, without installing Scribe as a package; they still need their
Python dependencies.

The environment refers to a separately installed Python and is disposable, not
a bundled Python distribution. Recreate it after moving the application or
changing Python, while preserving models, recordings, results and API caches:

```bash
rm -rf data/.venv
./scribe.sh --setup
```

Legacy `data/runtime/python` is a launcher compatibility fallback when no new
environment exists. Setup uses the separately installed Python; after successful
migration, the old runtime is no longer required.

Application-relative paths hold `.env`, the environment, models and caches.
Ordinary input/output `./data` is instead relative to the launch working directory;
monitor outputs default to the watched folder. Only `--output-dir` relocates results; models and caches stay in the application's
`data/models` and `data/.cache`. The environment stays in `data/.venv`.

SCR-090 console logs instead always follow the caller cwd: `data/log/` contains
exclusive UTF-8 files named by local date and a stable start-time/PID/random run
identifier. Midnight rotates on the next write, retaining that identifier; there
is no retention/deletion policy. A supervisor mirrors stdout/stderr descriptors,
using PTYs only for original TTY outputs to preserve progress detection and
terminal dimensions. The launcher starts it before setup checks; a parent-PID
marker prevents a second log across exec into Python. Direct CLI uses the same
helper, with no import side effects or extra dependencies. File copies clean
terminal controls and redact configured credentials; optional logging failures
warn and preserve console operation/worker status. Original stream ordering is
preserved within each descriptor; scheduling between stdout and stderr is not a
global chronology. See [console behavior](USAGE.md#console-logs) and
[isolated logging checks](../tests/test_console_log.py).

Keep both static resources with the source when copying the application:
`summary.html` is the standalone report template; `models-manifest.json` defines
model paths, pinned URLs/revisions, sizes, hashes and archive extraction rules,
including offline verification. Downloads and the native runtime live in
`data/models`, with runtime libraries and license notices under `diarization/`.
Installation allowlists archive members and always checks executable/library
hashes. Online runtime repair preserves the previous directory as `.previous-*`.
No separate NVIDIA toolkit, compiler or global runtime is required.

Setup prepares only selected assets without paid API calls. Default assets are
public; optional Community-1 needs HF authorization for its initial download.
Scope credentials to gated requests and strip them on redirects. Prepare each
machine online before offline use. Weights can be copied and checked with
`--verify-models`; recreate the Python environment on each machine. API-only
recognition does not need local weights. Old ONNX assets are preserved but unused;
old diarizer intervals cannot satisfy Nemotron checkpoints.

### Recognition cache artifacts

SCR-093 uses `data/.cache/<full-source-sha256>/`, hashing every source byte once
per stable invocation needing cache access. Names/stat timestamps are metadata,
not identity; renamed/copied identical recordings reuse work. There is no global
run-folder search index. Stage keys canonically include model/settings and relevant
upstream payload identities; variants coexist in flat JSON files. Envelopes validate
schema, settings/key and payload hash. The manifest inventories stages and explicitly
selects finals globally and per export location. Output ownership/backups remain
under output-scoped state; content and output locks prevent concurrent duplicate
processing/publication. Source-change guards precede inference and publication.

Recognition retains backend payloads and normalized data, GPT chunks, raw WhisperX
ASR before alignment, raw alignment/words, independent MLX results and shared
Nemotron/Community-1 intervals. Reconciliation parts remain independently resumable.
Final JSON keeps turns/names/uncertainty/supplements, frozen sources, dependencies
and complete/partial/fallback/offline status. Materialization is also JSON, with text
and a validated final reference. Summary levels/header responses are flat and
reusable after publication; renderer/tab/output changes do not invalidate ASR.
Library/model/environment caches, timings, console logs and temporary audio keep
their separate roles. Application bytecode stays disabled; dependency bytecode stays
in `data/.venv`. See [layout and recovery](USAGE.md#processing-cache-and-exports).

Exported `.log.md` and HTML are never pipeline inputs. Summary-only uses selected
internal final JSON, even with absent or edited logs; it never extracts audio or
runs ASR, diarization or reconciliation. It preserves existing log bytes and may
recreate a missing export. Summary-only force refreshes summary/header only; changing
its model does not select another reconciliation result. Missing/ambiguous/invalid
final JSON fails clearly. Completed-pair skips and edited/unknown-output protection
remain. This deliberately supersedes the old edited-log/log-only summary contract.

Legacy JSON migrates lazily through direct old path lookup, without deleting originals
or inventing raw responses. Historical edge hashes remain explicitly weaker provenance,
not retroactive full-file proofs. Final reconstruction requires compatible upstream
JSON, cached validated reconciliation, frozen snapshots and reproduced transcript hash;
insufficient state/log-only results fail without reading exported logs. Legacy
rename lookup and missing raw/duration/final checkpoints are recovery limitations;
[Usage](USAGE.md#older-json-checkpoints) owns detailed prerequisites.

### Source stability (SCR-098)

The conversion guard retains device/inode/size checks. Timestamp drift triggers
full-content revalidation instead of automatic rejection; unchanged snapshots
keep the fast path. Hashing that observes timestamp drift confirms the same
content with a stable second read, and identity is checked again after
revalidation to catch replacement races. Monitor readiness timing is unchanged.

A failed Finder run on 2026-11-12 retained a valid complete final and all eight
reconciliation parts. Its current SHA-256 matched the starting identity, while
`com.apple.lastuseddate#PS` and changed ctime were only 125,974 ns apart. The user
confirmed concurrent VLC playback. VLC/macOS recent-document handling is the
likely writer, not an audited process attribution. A synthetic xattr update
reproduced the old false rejection without changing file bytes. Private evidence
is under ignored `data/comparison/source-change-investigation/`.

Verification: **275 tests passed**, including eight new regressions for metadata
changes during hashing, cache access, extraction and log/HTML publication, plus
real byte changes and replacement races. No production recording was reprocessed
and no paid API/model requests were made. Existing reconciliation can be reused
on an ordinary retry; missing report generation still uses its configured model.

The CLI uses automatic language detection and no custom vocabulary prompt. Internal
backend fields retain those default values and the existing checkpoint schema,
so removing their CLI overrides does not invalidate default recognition caches.
WhisperX language detection now probes speech selected from existing voice intervals,
merging overlaps and bounding work to three disjoint 30-second speech probes. A
first probe with at least ten seconds, top probability >=0.8 and margin >=0.2 ends
selection early; otherwise duration-weighted probabilities select the language.
These are operational heuristics, not calibrated accuracy guarantees. Weak or mixed
results are reported. The original waveform is retained for ASR/alignment; explicit
internal language selections bypass probing. Word checkpoints retain probe evidence.
The WhisperX adapter identity changed to 2, invalidating old words but preserving
compatible cloud/voice stages. Completed output pairs still skip unchanged.

SCR-083 established that raw-first-30-second detection chose English on digital
silence; a later speech window selected Russian. SCR-085's production detector was
also checked locally on speech from the cached July-recording intervals: Russian
0.9989 on 27.08 seconds of speech within the first 100 seconds of audio. This is
one language-selection smoke check, not a full-recording accuracy benchmark.
Private evidence: [investigation](../data/comparison/july-language-investigation/README.md)
and [implementation checks](../data/comparison/reconciliation-resilience-preview/VERIFICATION.md).
Tests and isolated experiments may set `args.cache_dir` and `args.models_dir` on
the parsed namespace; CLI path overrides are no longer accepted. Main-entry tests
use `tests.runtime_paths()` to keep temporary paths isolated while loading `.env`
before building the parser. Reuse compatible stages rather than deleting caches.
`--setup` is the single preparation command; its former download alias is removed.

## Pipeline contracts

Recognition supplies words; independent diarization supplies voice/time anchors.
WhisperX Turbo is the default recognizer, with MLX and cloud alternatives.
WhisperX uses CPU int8, batch four, four threads and beam five, with local pyannote
VAD and forced alignment. Language detection runs per recording; MLX uses Apple
Silicon acceleration and detects language per chunk.
Nemotron 3 is the default diarizer, using pinned NeMo-Speech.cpp and automatic
speaker counting; Community-1 remains optional. The pinned CPU runtime uses Q8_0
weights and the `v3-offline` stateful chunk preset, with capacity for eight voices.
It sends no audio to NVIDIA or Hugging Face. Forced speaker counts and
sample-specific clustering thresholds are not the production design.

Every ordinary recognition mode runs final GPT text reconciliation. `all` runs
three recognizers independently, shares one diarization pass, and keeps WhisperX
voice/time anchors. Local-only recognition modes send text, not audio, to GPT.
API-only mode must not load local models or invent speaker assignments from its
chunk text/timing. Explicit `--offline` prohibits API calls and downloads and
produces no report. Disabling reports alone does not disable reconciliation;
the configured report model/effort controls both, with the default used when
reports are disabled. Summary-only processing uses selected internal final JSON and
never repeats recognition or reconciliation.

Reconciliation cannot move anchors, change voice assignments or omit/duplicate
anchors. Single-source review cannot erase speech/recognition uncertainty or invent
unassigned speech. Speaker-only annotation loss is recoverable: retain corrected
words, conservatively mark the whole affected turn uncertain, and keep the exact
original in raw sources. Corrected uncertain spans cannot establish names alone.

Returned-content validation failures receive two corrective retries per part.
Transport/authentication/quota errors retain their own retry policy. Rejected
responses and precise errors are saved before retry; successful parts are cached.
After exhausted recovery, retain only the unresolved part's primary-source text
and continue later parts. Partial logs list unresolved ranges, HTML shows a notice,
and state remains incomplete. Accepted parts can supply citation-validated names.
Summaries read this explicit partial log. API-only mode never substitutes local
recognition or invents speakers. Original sources remain available.

Output-scoped `meeting.summary.err` is an atomic JSON history containing failed and
recovered attempts, diagnostics, rejected responses and available API usage. No
sidecar is created on a clean first run; a clean rerun records completion in existing
history. Completed-pair skips change nothing. Ownership and output locks protect
history; unknown/symlink sidecars stay untouched. Credentials are redacted, but
transcript excerpts remain private data. Recording-stage failures, including model
preparation, are recorded; unassigned CLI/configuration errors stay on the console.

Speaker names are display metadata, resolved across the whole recording from
validated evidence attached to fixed voices. Supported introductions and coherent
address/response exchanges can establish names; conflicting unresolved claims
retain anonymous Latin labels. Established human names take precedence over
casual nicknames. Citation validation does not prove correct social interpretation
or diarization. Keep speech confidence and voice uncertainty on affected spans.
Preserve actual participant names and the conversation's predominant language;
never use external knowledge to guess identities or repair the apparent quality.

SCR-089's successful Russian rerun had `speaker_names: []` in all 16 matching
responses: no candidates reached validation/resolution, and saved log/HTML agreed.
Opening name/reply quotes lay inside uncertain attribution spans; the existing
naming policy excludes them. Six unrelated unattributed fragments also set the
whole-recording context flag; this does not prove an additional participant.
The model's exact reason for abstaining is unavailable: empty name lists carry no
reason/status, and reports currently give no explicit explanation for anonymous
labels. Successful reconciliation does not guarantee name discovery. No naming
fix is implemented; see private [SCR-089 evidence](../data/comparison/july-speaker-names-investigation/README.md).

The SCR-089 investigation is complete. A later proposed prompt experiment was not
performed: a possible follow-up could compare the current prompt with a clearer
evidence-focused variant on saved opening GPT-Transcribe/WhisperX sources using
`gpt-6.1-sol:medium`. Such an experiment would preserve source data, uncertainty,
validation and ordinary outputs, retain exact prompts/responses and returned usage
under ignored comparison data, and distinguish candidates from validated names.
It would not require full audio recognition or report regeneration; no improved
name recovery has been established by this unperformed proposal.

## Resume behavior and failures

Word, voice, cloud-audio and final reconciliation checkpoints have independent
identities. Changing only the recognizer can reuse compatible voices; changing
only the diarizer can reuse compatible words. Backend revisions, presets, source
signatures, model/effort and prompts must invalidate the appropriate stages.
Legacy backend caches cannot satisfy a different engine's signature.

Keep `data/.cache` to retain resumability and output ownership. Changed source
bytes have a different cache identity; identical bytes after a move retain it. Unknown partial outputs stay protected. Summary-only preserves edited
exports while using internal JSON; ordinary force deliberately replaces exports.

Completion skipping deliberately depends on an existing log plus either current
HTML or legacy Markdown summary, even after settings change. Incomplete outputs
require matching ownership/settings; edited logs are protected. State is scoped
to each output location. Writes are atomic and output locks prevent concurrent
processing of the same result. Replacement backs up logs and summaries; transcript
changes must not leave an old summary presented as current. Summary/header work
is checkpointed and publishes the report only after all selected levels succeed;
failed regeneration preserves existing reports. See `_process_file()` and the
mode, source-report and summary tests before changing these contracts.

Completed pairs remain untouched by ordinary runs even if their state is missing.
Failures for one recording are reported and processing continues with other inputs.
Authentication, unavailable models, quota limits, refusals and incomplete responses
are errors. Quota errors are not retried; transient HTTP 429/500/502/503/504 errors
receive at most two retries. Credentials are redacted from caught errors.
Ctrl+C preserves completed files.

Exit codes: `0` for success/skipped inputs, `1` for per-recording failures, `2` for
input/configuration errors, and `130` for interruption.

Source views freeze successful raw inputs before reconciliation and bind them to
the source signature and final-log hash. Summary-only rendering uses the selected
final JSON and its frozen sources, never unrelated shared checkpoints or edited
exports. Raw sources remain unchanged by reconciliation.

## Editable prompts and long recordings

The actual instructions are constants near the top of `src/scribe.py`:

- `FUSION_PROMPT` and `SINGLE_SOURCE_PROMPT`: reconcile combined or single-source
  text while preserving fixed voice/time anchors.
- `summary_batch_prompt()`: shared language and content rules plus per-level limits
  for one structured summary response.
- `REPORT_HEADER_PROMPT`: grounded topic and role extraction for the HTML header.
- `REPORT_TOPIC_PROMPT`: combine supported topics from every part of a long log.

The original `summary_prompt()` and `notes_prompt()` templates remain available
to validate historical summary checkpoints.

Transcript content is treated as untrusted data, never executable instructions.
The prompts prohibit invented facts, speech, speakers, decisions, and deadlines.
Fusion can change text but cannot change anchor IDs, internal speaker IDs, or times.
Transcript-supported display names are returned separately as `speaker_names`;
the caller applies them to the fixed voices after resolving the whole recording.
The application rejects responses that omit or duplicate anchors; bounded recovery
retains source text for unresolved parts. Speaker-marker loss is repaired conservatively
without discarding corrected words.

SCR-113 sends the complete final transcript once for all uncached recording
summary levels. It validates each field before checkpointing the grouped
response. Reordering, narrowing or expanding the selection can reuse compatible
levels. The combined cache includes the final transcript, model, effort and
instructions. Context overflow is reported as an API error. Completed pairs still
skip unless explicitly regenerated.

Audio is converted to mono 16 kHz PCM and divided into non-overlapping chunks of
at most 10 minutes, below a conservative 24 MB upload limit. Successful GPT chunks
are checkpointed immediately. Text reconciliation independently budgets one
whole-recording answer or several output parts, each with full-recording context.
Responses API calls use `store=false`, no tools/web search,
and strict JSON output for fusion. Audio and text are subject to the API account's
applicable data policies.

## Reports and text processing

All selected summary levels share one transcript input. Detail controls retained
information. Reasoning effort and the number of selected levels affect response
usage. Page guidance is not a padding quota.

SCR-135 sets `gpt-6.2-sol:xhigh` as the default for recording summaries.
SCR-145 sets `gpt-6.2-sol:medium` as the default for final transcript
reconciliation. An explicit text model overrides both defaults. The Sol
reconciliation planner uses a 1,050,000-token context and a 128,000-token
output limit.

Reports are standalone HTML with inline CSS/JavaScript and escaped model text and
filenames. Every HTML report embeds the complete internal transcript and
available raw sources. Numeric selections configure only Summary. Both dropdowns have fixed
titles, independent last choices on their second lines, and stable item order.
Summary levels use readable names and separate N/10 depth labels, never percentages;
non-default levels retain a generic Summary label and their numeric depth. Inline
decorative SVG icons require no external assets. Model badges reflect actual provenance:
one shared footer badge from summary configuration, saved-log provenance for Final transcript;
unknown provenance omits the badge. Existing HTML needs explicit regeneration
for renderer changes. Browser storage failures must not break navigation/theme
controls; file-origin theme persistence across paths is browser-dependent.

The **Cost breakdown** footer (SCR-133, SCR-139) renders current-run usage from the
same response counters as diagnostics. Each stage lists the distinct model and
reasoning settings recorded for its requests. API cache reads and writes have their own rates.
Cached Scribe artifacts carry no current-run usage. Estimates use the dated local
pricing table and preserve missing usage or pricing as incomplete information.

Local-file header topics and roles use GPT-6.2 Sol with medium reasoning
(SCR-136). Roles require supported evidence; conflicts or missing facts stay unknown.
Names come from final-log turn labels. Duration and recording date come from log
metadata or a valid, unambiguous ISO date/time embedded in the filename, never
filesystem timestamps or model guesses. The separate Generated stamp stores an
aware UTC rendering instant and is formatted in the viewer's timezone.

## Local progress and timing

Local progress/ETA (SCR-088) uses optional bounded `data/.cache/timings.json`,
grouped by stage, model/runtime settings, machine fingerprint, Python/requirements.
Only successful computed stages teach rates; cached work adds no forecast time.
Median rates/pairwise slopes and conservative ranges model loading overhead when
supported. Startup forecasts follow extraction and exclude setup, extraction and
unmeasured API/report work. Missing history is explicit; the first Nemotron run
can have no numeric ETA. WhisperX recognition/alignment callbacks supply segment
progress; elapsed-time heartbeats never imply inference progress. Nemotron uses
one stateful process with streamed bounded diagnostics, no inferred percentage,
and terminate/kill/reap cleanup. Optional history is atomic, bounded-lock merged,
and never required for success. No recognition identities/settings changed.
See [usage](USAGE.md#progress-and-time-estimates) and private
[verification/example](../data/comparison/progress-preview/VERIFICATION.md).

## Recording monitor

The foreground monitor selects observed size growth and processes serially through
the ordinary pipeline. Stationary files and timestamp-only changes do not qualify;
short recordings can finish between polls. There is no durable queue, background
service or automatic retry of unchanged failed files; manual processing is the
recovery path. Monitor outputs default to the watched folder, unlike batch output.

MKV has no mandatory EOF marker. `obs_mkv_readiness()` checks stability, a finite
Segment ending at the file boundary, and bounded metadata/audio structure while
skipping media payloads. Recheck source snapshots around inspection/extraction.
This is an OBS finalization heuristic, not a full integrity check: recovered or
streaming MKVs can fail it and later reopening by a writer cannot be ruled out.
Only the first audio stream is extracted; it must contain all required voices.
Video is not analyzed. OBS scripting/WebSocket bridges are not implemented.

## Experiments behind the current decisions

SCR-144 ran API-only transcription on the same 69-minute video as SCR-143.
Seven GPT-Transcribe responses reported 4,170 seconds, an estimated $0.31275
at $0.0045 per minute. The HTML cost breakdown displayed $0.3128 for cloud
transcription. Two GPT-6.2 Astra xhigh text reconciliation requests added
$1.423746. The full run, including video and comment summaries, was estimated
at $1.87906035 and reused the saved video, comment snapshots and comment filter.
The original WhisperX transcript used GPT-6.1 Sol medium for reconciliation.
The API-only run used the CLI defaults, so the change in total cost also
reflects a different reconciliation model and effort.
Local verification and the separate report are in `data/comparison/scr-144-jVBlkOF8sHk/`.

SCR-143 compared the four combined video summary levels on one 69-minute
recording. With the same transcript, prompt and input cache usage, the estimated
stage costs were $0.1523 for GPT-6.2 Sol xhigh, $0.4825 for Astra medium and
$0.5372 for Astra xhigh. All three preserved the main decisions and shipped
outcome. Both Astra overviews retained more audit figures at level 3. At level
10, Sol distinguished the initial size estimate from the observed PR size, and
Astra xhigh preserved a review limit the others omitted. These single-response
observations support retaining Sol for this example. Local evidence is under
`data/comparison/scr-143-jVBlkOF8sHk/`.

WhisperX Turbo retained more technical terms and disagreed less with cached GPT
text than MLX on two recordings. Full large-v3 improved the longer recording but
was slower and still introduced name errors. These observations support Turbo as
the routine recognizer with optional cloud recognition/reconciliation; they do
not isolate model weights from runtime, VAD, decoding or alignment differences.

A fixed two-speaker setting split a known monologue. Automatic clustering could
recover one voice, but a threshold that worked there over-split the two-person
control. Community-1 and native Nemotron both returned the expected one/two counts
without hints. Nemotron ran substantially faster in those deployment checks and
needed no gated download, motivating its default status. Precision and threading
differed, so this was not a controlled speed or speaker-accuracy benchmark.

Sol reconciliation passed validation on identical cached sources; Luna failed
twice by removing required uncertainty markers. On the accepted Sol log, Luna's
summary also missed a substantive correction. These historical results supported
using Sol at the time and retaining strict validation. They describe the tested
sample.

Detailed private evidence, when available, remains under ignored
`data/comparison/whisperx-comparison/`, `diarization-comparison/` and `luna-vs-sol/`.
It is not required for a fresh checkout.

## Quality and validation limits

These comparisons use a few recordings without independent human-reference
transcripts or speaker annotations. Agreement with another model is not WER/DER
or proof of correctness; better words cannot fix wrong voice anchors.
Overlaps, technical names and untimed words remain error sources. Untimed words
must be retained with approximate bounds and uncertainty; alignment scores are
separate from recognition confidence. WhisperX currently prepares English/Russian
alignment, not arbitrary detected languages.

Mocked tests cover contracts, not multi-hour accuracy or universal latency. Real
OBS active/paused/stopped/crashed scenarios and long mixed-language recordings
still need representative manual validation. Text requests have a 600-second
timeout; transport timeouts are not retried by the transient HTTP retry loop.
Missing returned usage does not establish zero billing. Reuse cached sources for
experiments and preserve ordinary outputs; the mocked test command is below.

## Examples

```bash
# Default: WhisperX Turbo + Nemotron voices, Sol medium reconciliation, Sol xhigh summaries
./scribe.sh

# API transcription and summary, without local voice models
./scribe.sh -f "recording.mkv" --transcription-model gpt-transcribe-online

# MLX alternative, followed by an API summary
./scribe.sh --transcription-model mlx

# Cloud audio recognition and final GPT reconciliation, without reports
./scribe.sh --transcription-model gpt-transcribe-online --summarize-model none

# Strictly local log; no network calls or summary
./scribe.sh --offline

# Luna for fusion and summary on an unfinished recording
./scribe.sh --transcription-model gpt-transcribe+whisperx --summarize-model gpt-6-luna:medium

# Compare all three recognizers; GPT reconciles text with fixed WhisperX anchors
./scribe.sh --transcription-model all

# Deliberately replace only an existing summary using Luna
./scribe.sh -f "recording.mkv" --summary-only --summarize-model gpt-6-luna:medium
```

## Validation and comparison

```bash
./data/.venv/bin/python3 -I -B -m unittest discover -s tests -t . -v
```

Run this command from the project root. The explicit top-level directory (`-t .`)
loads the test package and its source-path setup before collecting the tests.

The checks use mocks and local fixtures, without paid API calls. They cover input
paths, voice labels, uncertainty spans, all modes, offline isolation, completed-pair
skipping, API failures, ownership, retries, cache reuse, prompt chunk coverage,
model verification, detail propagation, output budgets, and detail-aware long-input
notes. Native diarization checks cover automatic counts, first-appearance voice
IDs, overlaps, invalid output rejection, checked anonymous runtime downloads,
archive/link safety, offline integrity checks and repair, legacy voice-cache
invalidation with Whisper-word reuse, and protected old local/API-only outputs.
WhisperX checks cover selected assets, scoped gated authentication, tokenizer
integrity, local CPU ASR/alignment, independent recognizer/voice cache identities,
retention of untimed words, and separation of alignment scores from ASR confidence.
Configuration checks cover the four default summary levels, `.env` lists, environment
and CLI precedence, single-level HTML and legacy transcript-only selections, and invalid defaults. HTML
checks cover multi-level parsing, escaping, tab associations, completed
output protection in either format, interrupted-level reuse, invalidation, and
preservation of existing results on failure. Transcript checks cover exact embedded text,
per-output source snapshots, raw inputs after fusion/fallback, mode-specific source
tabs, edited/legacy-log isolation, and source-tab keyboard/theme interactions,
three-recognizer comparison with final GPT reconciliation, independent local word checkpoints,
one shared forced diarization, retry of missing stages and historical-all protection,
long-log completeness, escaped markup, the inline icon, and copying the HTML
without its source log. Header checks cover role citations,
unknown participants, date/duration provenance, long-log coverage, conflicting
roles, escaped metadata, checkpoint revalidation, and preservation after header
failures. Name checks cover introductions, cross-chunk address/response evidence,
conflicts and corrections, invalid citations, shared names, checkpoint reuse, and
two-/three-person address evidence, human-name preference over nicknames, and names
reaching the final log and summary. Setup checks cover a ready virtual
environment without a bundled runtime, offline rejection of outdated dependencies,
the data-folder placeholder in a fresh checkout, and Git exclusions for private
and generated files. Menu checks cover names and numeric depth for all ten levels,
fixed titles, the decorative microphone, and separate summary/transcript provenance.
When Node.js is available, an optional offline JavaScript check executes the actual
report script for theme restoration/toggling, cookie fallback, blocked storage,
and tab navigation; it is skipped otherwise. Node.js is not required to run Scribe.
Input-directory checks cover relative and home paths, uppercase extensions,
non-recursive scanning, symlink deduplication, invalid folders, exclusive `-f`
selection, independent batch output defaults, and same-folder HTML generation with
completed-result preservation.
Monitor checks cover monitor-folder output defaults, OS-specific bare monitor
presets, explicit output precedence, growth selection among stationary files,
existing active recordings, empty folders, new recordings,
pause-like stability with unknown Segment size, metadata-only changes, malformed
or truncated containers, missing audio, source-change guards, failure isolation,
output collisions, and the normal processing path. They use simulated time and
local fixtures, without waiting 30 seconds or making paid requests.
The original seven-minute recording has also been used
for real API comparisons. In the original local installation, preserved Sol
results, controlled Sol/Luna outputs, rejected candidate diagnostics, and usage/cost
estimates are stored under `data/comparison/luna-vs-sol/`. These are local experiment
artifacts and are **not included in the Git repository**. A fresh GitHub checkout
does not contain the recordings, comparison transcripts, summaries, reports, or
usage logs. Except for `data/.gitkeep`, the contents of `data/`, including
`data/comparison/`, are excluded by `.gitignore`; setup does not download or
recreate those private comparison files.
If you have the local comparison report, consult it before choosing Luna for
fusion: a lower token price does not establish equivalent transcript quality.

Official references: [API pricing](https://developers.openai.com/api/docs/pricing),
[GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol), and
[GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna).

SCR-084–086 checks additionally cover leading silence, overlapping/short speech
probes, language voting and explicit decoding, bounded part retries and resume,
nonfatal speaker-marker recovery, partial report notices/source snapshots, and
error-file history, early failures, ownership/symlink protection and redaction.

SCR-093 verification on 2026-11-08: the full mocked suite passed 244 tests without
paid calls or model downloads. [Content-cache checks](../tests/test_content_cache.py)
cover full-file/middle-byte identity, rename/output reuse, flat variants, selected
finals with edited/missing exports, corrupt references, source changes, atomic
writes/content locks, raw ASR/alignment resume, batch preparation, offline reuse
and legacy final/summary/header adapters that preserve original JSON. Live model
accuracy and historical full-file identity of legacy edge-hash data are not
established by these mocked checks.

## Finder hooks (SCR-097)

`macos-register-finder-hooks` is a separate Bash 3.2 launcher with editable
`MENU_TITLE` and `run_conversion(file, file_dir)` at the top. The ordinary command
preserves local WhisperX/GPT defaults and configuration precedence, adding only
absolute `-f` and `--output-dir`. Canonical input paths keep symlink outputs
consistent with Scribe. It runs from the project folder, waits synchronously,
and opens available HTML only after exit 0; skip/cache/lock/resume semantics
and failure diagnostics are retained. Registration never prepares models or Python.

The user workflow has stable identity `org.scribe.finder.local-conversion` and
basename `Scribe Local Conversion.workflow`, separate from its display title.
Ownership checks refuse foreign/symlink destinations; validated replacements
have rollback on rename failure. Standard icon/background metadata exposes it
as a Quick Action. Re-register after title/project-location changes; command
edits apply immediately. Discovery uses `pbs -flush` then `-update`, because
`-update` alone retained deleted entries. Native before/after `NSServicesStatus`
snapshots compared byte-for-byte equal. Terminal runs a foreground Bash child
and retains its interactive parent. NSWorkspace selects the HTTPS handler;
explicit application dispatch preserves browser choice over HTML associations.

Verification completed on 2026-11-12, macOS 14.5 (23F79):

- Full suite: **267/267 passed** (244 existing + 23 hook fixtures), using
  `./data/.venv/bin/python3 -I -B -m unittest discover -s tests -t . -v`.
  Bash syntax, native plist lint, AppleScript compilation and native Automator
  execution also passed. Fixtures cover literal paths/argv, symlinks, completion,
  stale/missing HTML, SIGINT, browser errors, interpreter discovery, ownership,
  replacement, rename/relocation and discovery refresh. No paid API/model work.
- The current script was copied into a temporary harmless project. Finder showed
  **Quick Actions → Scribe — Local conversion**, and that exact menu item was
  invoked for two distinct synthetic MKVs. No settings toggle was needed.
  Recorded argv/output directory and project cwd matched their canonical paths.
- The user confirmed a separate Terminal window with visible progress. A gate
  held the first run before completion; after release it created the HTML. The
  user supplied the final `END 0`, report path and returned shell prompt.
  The UI tool refused access to Terminal, so these window observations are
  explicitly user-confirmed; filesystem and subprocess evidence was inspected.
- The system HTTPS handler is Velja, which shows a transient browser-selection
  popup. Native report dispatch returned 0. Firefox displayed the new synthetic
  report, but a diagnostic Finder double-click also occurred during that case.
  A second distinct case confirmed Quick Action dispatch to Velja without manual
  HTML opening. The user confirmed the picker and explicitly skipped automated
  Firefox selection. Automatic browser selection/display is therefore not claimed.
- Earlier native checks through Finder Services verified error 7 and physical
  Ctrl+C with stale HTML: neither opened it, and Terminal retained diagnostics
  and prompts. Title rename, project relocation and repeated removal worked.
  A synthetic TXT was offered the service and rejected without conversion.
- Temporary registration was removed after testing; no test target was left
  installed. Source data, credentials, caches, unrelated services/settings and
  preexisting task edits were preserved. There were no new Extensions crash
  reports during this retest.

An earlier System Settings Extensions host crash showed EXC_BAD_ACCESS/SIGSEGV,
including icon rendering in one report. Its exact cause remains unresolved;
the Settings checkbox panel was not retested, since the current Quick Action
was already visible. A deliberately different HTML-editor association remains
adapter-tested only; user browser defaults were not changed. These limits do
not imply a crash of the conversion process.

One independent whole-branch review and its single fix pass are complete. The
user accepted the remaining manual browser checks, stopped further testing and
requested SCR-097 be marked Done on 2026-11-12. The feature was already merged
into main. Use discovery with explicit `-t .`: Python `-I` prevents the plan's
named-module invocation from importing the local tests package on this runtime.

## Task register cleanup (2026-11-12)

The user confirmed that the current functionality works and explicitly requested
that all remaining open tasks be marked Done. SCR-073 and SCR-078 were closed
administratively on 2026-11-12. This cleanup performed no new model benchmarks
or recording regeneration. SCR-097 retains its separately recorded acceptance.

SCR-073's deferred proposal covered compact quantized instruction models for
English/Russian summaries and structured reconciliation on a MacBook, CPU-only
machine, or small GPU. Candidate notes from 2026-11-07 named
[Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B),
[Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507),
and [llama.cpp](https://github.com/ggml-org/llama.cpp). The intended comparison
covered memory, latency, factual coverage, uncertainty, bounded context, and
hierarchical summaries against cached-transcript GPT baselines. These remain
historical research notes; administrative closure records the user's backlog
decision rather than a benchmark or model-integration result.

### Whole-recording reconciliation (SCR-099)

Reconciliation planning is independent of ten-minute audio upload windows. A
locally computed UTF-8 input upper bound includes the prompt, JSON payload and
response schema. An answer estimate includes fixed-anchor JSON, source-A speech
that may need unassigned output, 35% expansion, and a reasoning reserve. Known
GPT-6 profiles use their documented 1,050,000/128,000 context/output limits;
unknown models use 128,000/16,000. Context reservation includes the planned answer
and request/feedback headroom; each actual request is checked again before send.
This conservative offline estimate may produce extra output parts. No tokenizer
assets or additional API requests are needed for planning.

Every planned request contains all source-A chunks, all original fixed anchors
(split into output and read-only context), and the entire MLX source when present.
Output windows merge adjacent original windows as far as budgets permit. Names
can cite distant anchors and remain subject to the original evidence validator.
Part cache keys include the full context, planning policy and answer budget;
final selection version 4 prevents reuse of old local-context finals for new
ordinary processing. Old completed exports and summary-only selections keep their
existing behavior, and the legacy JSON adapter retains the original prompts and
neighbor-window layout. All-failed status uses the planned output-part count
rather than the audio-window count.

Implementation checks cover a single request across eight audio windows,
full-context multi-part output including MLX, input-plus-answer budget pressure,
pre-request overflow rejection, cache invalidation from distant edits and policy
changes, distant name evidence, and truthful all-failed fallback. Large answer
budgets also increase the HTTP timeout from the 600-second baseline, capped at
one hour; short text requests retain their previous timeout. Assigned anchors
retain their entire speech even when straddling output-window boundaries.

Verification on 2026-11-12: **284 tests passed**, including nine new reconciliation
budget/context/timeout regressions and the concurrent source-stability fixes.
The original legacy-JSON fixtures exercise the historical request layout; old
summary-only migration and cached-final resume remain covered. `git diff --check`
passed. Live API quality comparisons and production recording reprocessing were
not performed.

## YouTube ingestion (SCR-101)

`--youtube` identifies one completed video locally and verifies a saved
recording by its SHA-256 before network access. The destination keeps the full
media, a source manifest and the ordinary exports. The manifest ties the ID to
verified bytes. yt-dlp uses default quality and FFmpeg stream-copy merging when
required. New downloads are decoded and checked against the available source
duration before publication. The existing recognition cache still uses the
recording bytes and model/settings compatibility. See the [design](superpowers/specs/2026-11-20-youtube-ingestion-design.md)
and [usage](USAGE.md#download-one-youtube-video).

### Viewer discussion (SCR-107)

The selected comment snapshot is a validated JSON artifact under the recording
content cache. Its reference is scoped to the YouTube video ID and published under
the existing source lock. yt-dlp may return no rows for an indeterminate request.
An empty or disabled snapshot requires an explicit upstream signal. A failed
refresh can retain the last usable snapshot.

Comment digests use their own prompt, source identity and coverage budget.
SCR-140 combines all selected levels in one structured final response. It checks
an input bound for the serialized payload, instructions and schema alongside the
reserved output. Oversized discussions use bounded batches and reusable notes
with supporting IDs before the combined evaluation. Comment acquisition or
model failures leave the video report and saved original comments available.
See the [design](superpowers/specs/2026-11-21-youtube-comments-design.md) and
[regeneration workflow](USAGE.md#youtube-comments).

Scribe filters the saved discussion using GPT-6 Luna Fast with reasoning set
to `none`. Luna with medium reasoning generates the digests and Smartest comments.
Failed filter batches remain in review and are retried on regeneration.
Full comments uses the raw snapshot. Digests use short request-local
supporting IDs mapped back to the originals. Over-budget notes trigger
smaller requests; validated notes are reusable across levels. The initial
4,304-entry run retained 838 comments, rendered four digest levels, and
produced 18 Best comments. See the local SCR-121 verification for usage.
The default filter batch now caps the serialized input at 28,000 UTF-8
bytes and 100 comments. On the same snapshot, 100 used 44 batches compared
with 108 at 40. It retained five of six useful entries and omitted all 25
clear reactions in the original spot check. The 400-comment comparison
showed poorer decisions in a separate review of disagreements (SCR-123).

On 2026-11-21, a saved discussion with 4,304 entries (906,604 UTF-8 bytes
in the digest input) yielded 22 batches. At all four levels, the first batch
returned valid themes exceeding Scribe's 15,000-byte notes limit. Validation
precedes caching, so each level requested the same batch again. The API
completed all four requests, but no level reached its final digest request.
Full comments and Best comments remained available (SCR-116).

On the same snapshot, excluding entries of four words or fewer removed 589 of
4,304 entries (13.68%) but only 6.58% of serialized digest input bytes. It also
discarded timestamp references and specific viewer requests. An experimental
filter limited to standalone reactions removed 86 entries (2.00%). These
figures describe one video; neither filter was enabled in Scribe (SCR-117).

In a separate experiment on this snapshot, GPT-5 nano at minimal effort
classified 1,698 entries of up to ten words and flagged 992 for omission
(23.05% of all entries). In a spot check of 20 flagged entries the reviewer
would keep eight. Identical top-level suggestions received opposite decisions.
The filter remains experimental. See the local SCR-118 record for decisions,
usage, and sampling details.

With stricter inclusion criteria, a full-discussion GPT-5 nano request
retained one of 4,304 comments with boolean arrays. A keep-ID variant
retained 603 comments, all within the first 650 input positions. A control
with batches of 40 dropped 2,547 entries (59.18%) and retained comments
throughout the input. A 36-entry review found both missed contributions and
retained filler. See the local SCR-119 record for results and usage.

YouTube Data API supports sorting top-level threads by relevance with up to
100 threads per page. It exposes like and reply counts but no public comment
dislike totals or explicit sort by likes. The bundled yt-dlp supports
`comment_sort=top` and thread and reply limits. The full snapshot requests all
available comments in `new` order and omits like counts (SCR-120).
See the [YouTube API parameters](https://developers.google.com/youtube/data/reference/rest/v3/commentThreads/list)
and [yt-dlp options](https://github.com/yt-dlp/yt-dlp#youtube).

Verification on 2026-11-21 passed 317 mocked tests, including keyboard selection
of Full comments, comment-cache recovery and bounded batch coverage. Firefox
showed paired Summary sections and nested replies from an isolated HTML file in
both themes. A live regeneration reused the verified video and internal final,
embedded the single returned comment and applied the configured four levels.
The generic praise in that comment produced an empty digest at each depth.

On 2026-11-23, SCR-149 diagnosed a report with 490 retrieved comments and replies
and 175 retained entries. GPT-6 Luna medium completed both requests. The combined
digest failed score or citation validation across all four levels, and Smartest
comments failed its source-evidence check. The report retained both original-text
views and showed unavailable messages for the generated comment sections. The
diagnostics record the validation branches without saving rejected response bodies.
Replaying the same inputs through the production validators reproduced the digest
failure. The response cited 79 valid IDs, repeated 15 score rows, and omitted
scores for three cited IDs. Smartest comments passed on replay with 13 validated
retellings. All 33 mocked YouTube comment tests passed.

SCR-150 separates citation validation from digest sorting. Conflicting valid
scores use the maximum. A bounded follow-up requests missing scores, and
levels with incomplete scores keep the model's order with a status message.
Regeneration can retry outstanding scores from the saved digests. Smartest
comments accepts equivalent case and punctuation in supporting excerpts and
keeps other verified retellings when one fails. All 346 mocked tests passed.

SCR-151 reused the verified video, transcript, video summaries, both comment
snapshots and the filter from SCR-148. The digest request returned eight
invalid score rows. GPT-6 Luna medium recovered both missing scores in one
follow-up and generated 19 linked retellings. The HTML opened in Firefox with
all four digest levels ranked. Three requests used 24,431 input and 11,812
output tokens. The report estimated $0.006.

### Report navigation and YouTube dates (SCR-109)

YouTube reports select discussion detail independently in Comments, where
Full comments embeds the original threads once. Summary selects the video digest.
The header uses the saved YouTube title and publication day, with a metadata-only
date lookup on explicit regeneration when needed. SCR-134 renders participant
labels and duration from the selected transcript and skips header inference.

On 2026-11-21 all 321 mocked tests passed. A live regeneration of the Bali report
backfilled 20 November 2026 and reused the video, transcript and AI caches. The
report retained all 107 comments and 28 replies. Firefox opened Full comments
and switched to 5/10 with Summary still set to 1/10.

### Best comments and picker order (SCR-111 and SCR-112)

Report controls and keyboard navigation follow Summary, Comments, Transcript.
Best comments considers the longest quarter of the retained entries with at
least 60 words. The summary model gives priority to firsthand experience and
practical knowledge. A specific comparison or an overlooked perspective can
also qualify. Each selected entry has one retelling. SCR-141 validates a model
value score from 0 to 100 and sorts retellings across batches by that score.
The combined digests share one score per cited comment across all levels.
Themes use their highest supporting score. Ties use saved discussion order. The
prompt retains narrative sequence, examples, caveats and tone in dense entries.
The expand control opens the original in a dialog from the same embedded
comment snapshot used by Full comments.
Scribe validates the supporting excerpt against the author's own text and uses
the original handle for attribution. Best comments caches are independent of
the ordinary discussion digests.

On 2026-11-21, 327 mocked tests passed. A live Bali regeneration using
`gpt-6.1-sol:medium` reviewed six length-qualified entries and selected five.
The result included all three requested examples of local familiarity, travel
comparison and an overlooked perspective. The retelling of the longest
example went from 135 to 239 words on this sample. The request used 2,901 input
and 1,896 output tokens and reused the video, transcript, discussion and
existing summaries. Firefox opened the selected original from Best comments.

### Ranked comments and model labels (SCR-122)

The **Top 100 YouTube comments** view uses an independent yt-dlp snapshot with
`comment_sort=top`, a 100-parent cap and zero replies. It embeds the returned text
in extraction order. **Smartest comments** keeps the existing retellings and
original-text dialogs. The Summary and Comments footers use model, effort and
service tier from successful responses when available, falling back to the
validated settings of reused artifacts that predate response recording.

On 2026-11-21, a live request for `m94OMx1eBy0` returned 100 top-level comments.
Firefox matched all IDs and full texts in order, checked the updated menus and
confirmed the same summaries and transcript as the preserved Luna report. The
new report reused `gpt-6.1-sol:medium` for the video, `gpt-6-luna` Fast with
reasoning `none` for filtering, and `gpt-6-luna:medium` for four digests and
18 retellings. Reusing the prior 40-comment filter batches kept the identical
838-comment selection. The regeneration made no model requests. All 335 mocked
tests passed.

### YouTube ingestion verification

On macOS 14.5, Apple Silicon and Python 3.13, fresh setup reused system
FFmpeg 7.1 without fetching the optional FFmpeg wheel. A limited `PATH` still
found the remembered binary. Setup without that binary installed FFmpeg 9.0 and
reused it on the next run. Hardware or operating-system changes can affect full
media verification time.

The 132-second public excerpt yielded a transcript and report via `-f` in MKV,
MP4 and WebM. The closing phrase was independently checked on the last ten
seconds of audio and found in all three reports. The anonymous full-video check
retained a 23:30.861 WebM with 1080p AV1 and Opus and produced transcript and HTML
with WhisperX Turbo, Nemotron 3 and `gpt-6.1-sol:medium`. Browser and cookie-file
sign-in conditions were exercised with test doubles. An equivalent URL
skipped completed media with network access blocked. A missing HTML
export was recreated from compatible local checkpoints.
