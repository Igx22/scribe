# Key design decisions

Scribe keeps its key decisions in this one file. Each entry says what was decided
and why; the code and [usage guide](../USAGE.md) say what the application does.
Replace an entry when its decision changes. Terms follow the [glossary](../../GLOSSARY.md).

## Portable application with everything under `data/`

Scribe is a launcher plus one entry point, with no packaging step. The Python
environment, models and caches live under the application's `data/` folder and are
never installed globally, so a copy of the folder is a working installation once
the disposable environment is recreated. Docker integration is deferred.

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
introductions or address/response exchanges across the whole recording. Conflicting
or uncertain evidence leaves the anonymous labels A, B, C. External knowledge is
never used, because a confident wrong name is worse than an anonymous label.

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
evidence. Budgets use a conservative offline size estimate, which may produce extra
parts but needs no tokenizer assets or additional API requests.

## The recording monitor is a foreground loop

`--monitor-dir` watches for size growth and processes finished recordings serially
through the ordinary pipeline. There is no durable queue, background service or
automatic retry; manual processing is the recovery path. The readiness check for
OBS MKV files is a heuristic, not an integrity check.

## A debate judgment owns its evidence separately from its layout

A standalone judgment snapshots the selected transcript, methodology and structured findings so its HTML and section data can be rebuilt offline. Each online run returns one complete analysis. A revision reuses the evidence cutoff, applies only the selected decisions and their dependent interpretations, and replaces the judgment in its cache directory while keeping the one it replaced.

## The debate judge is an opt-in stage with a separate report

`--judge` runs the judge on the internal final transcript and publishes `NAME.judge.html` beside the summary, which links to it. A tab embedded in the summary was rejected: the judge's tables need a wider page, and an embedded copy would go stale after a revision. The judgment is the costliest request, so it never runs by default, its failure never cancels the log or summary, and a completed pair gains a judge report without being rewritten.

## A judge citation missing from the search trace warns and never blocks

The judge compares each cited web URL with the request's search trace by host and path and prints a warning for a miss; the report is published as returned. A blocking check was rejected: the trace records pages under tracking query strings that the model drops from its citations, and one such mismatch withheld a completed research response, the costliest request of a run, on every replay.

## A judge citation names a registered source only up to the URL fragment

The report turns a Markdown citation left by hosted search into a source ID when its URL equals a registered source URL once the fragment is dropped; any other cited page stays a plain link to itself. Matching by host and path, as the search-trace warning does, was rejected: registered sources use the query string as the page identity, and attributing a citation to the wrong source is worse than leaving it unattributed.
