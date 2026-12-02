# Scribe glossary

**Recording** is a media file Scribe processes: a local video or audio capture, or
a downloaded YouTube video. Its identity is its content, so a renamed or copied
file is the same recording.
_Avoid_: source, input (a source is what one recognizer or diarizer produced; see
**Source view**)

**Summary** is a condensed account of the content Scribe extracts from a source.
Its detail level ranges from 1 to 10. **Key points** (1/10) captures the essentials,
while **In depth** (10/10) also covers the reasoning, examples and qualifications.

**Transcript** is the text that AI models produce from the speech in a recording.
Scribe uses the final transcript to generate the recording summary.
It stores that version as structured JSON and exports a readable copy as
`.log.md`. Editing the export leaves the text used by `--summary-only` intact.

**Final transcript** is the **Transcript** Scribe settles on for a **Recording**,
normally after **Text reconciliation**. Summaries and the **Final report** are
built only from it.
_Avoid_: internal final, final JSON

**Export** is a readable file Scribe writes for people: the transcript log and the
**Final report**. Scribe never reads an export back, so editing or deleting one
leaves the **Final transcript** unchanged.

**Completed pair** is a transcript log together with a summary for the same
**Recording** in one output folder. Scribe treats that recording as done and
skips it until reprocessing is requested.

**Final report** is the single, self-contained `.summary.html` file Scribe generates
from a local recording or a YouTube video. It embeds the summaries, final transcript,
available source views and any included YouTube comments. The file contains all
the content, styles and scripts a browser needs to display it offline.

**Automatic speech recognition (ASR)** converts recorded speech into words. WhisperX Turbo is
Scribe’s default recognizer. Combined modes can produce several transcripts of the
same recording for comparison.

**Speaker diarization** identifies when each distinct voice speaks. Scribe labels
the voices A, B, C and so on. It can attach a name later if the conversation gives
enough evidence to identify the speaker.

**Voice/time anchor** ties a passage of the local transcript to a voice and a time
range. For example, if an anchor assigns 00:12–00:18 to voice A, Scribe can correct
the words in that passage while keeping the voice and time range fixed.

**Text reconciliation** is the step where GPT reviews the recognized text
and corrects wording using the available sources. If a passage still fails
validation after retries, Scribe keeps the original wording for that passage.
_Avoid_: fusion

**Source view** shows what an individual recognizer or diarizer produced before
reconciliation. In the HTML report’s **Transcript** menu, you can compare the
final wording with a recognizer’s original text or inspect the voice intervals.

**Checkpoint** is a saved result from a processing stage. For example, if report
generation fails after transcription finishes, Scribe can reuse the saved
transcript on the next run.

**Comment snapshot** is the saved copy of a YouTube video's comments as retrieved
at one moment. The full snapshot holds the whole discussion with replies; the
Top 100 snapshot holds up to 100 top-level comments in YouTube's order.

**Discussion digest** is a **Summary** of a video's comment discussion at one
detail level, organized into themes that cite the comments supporting them.
_Avoid_: comment summary

**Smartest comments** is the selection of the most informative long comments and
replies in a **Comment snapshot**, each presented as a detailed retelling linked
to its original.
_Avoid_: best comments
