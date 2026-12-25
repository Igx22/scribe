# Scribe glossary

**Recording** is a media file Scribe processes: a local video or audio capture, or
a downloaded YouTube or Telegram video. Its identity is its content, so a renamed or
copied file is the same recording.
_Avoid_: source, input (a source is what one recognizer or diarizer produced; see
**Source view**)

**Telegram post** is one message in a Telegram channel or group, named by its channel and
its number. Scribe downloads the video of exactly one post; the other posts of an album
and the comments under a post are posts of their own.
_Avoid_: message, Telegram video (as names for the post)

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
from a local recording or a YouTube or Telegram video. It embeds the summaries, final transcript,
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

**Launcher window** is the small window in which a person chooses what Scribe processes, a
video file, a YouTube link or the link of a **Telegram post**, and its options before a run.
It only prepares the run: the run itself happens in a console window, the same as one
started from the command line.
_Avoid_: dialog, GUI (as names for it)

**Billing source** is what pays for the text requests Scribe sends to OpenAI: a **ChatGPT plan**
or an **API key**. The person chooses it during setup, and Scribe never changes it on its own.
A person who chooses neither has no billing source: Scribe then sends no request to OpenAI and
only offline transcripts remain.

**ChatGPT plan** is the person's own paid ChatGPT subscription, for example Plus or Pro, used as
a **Billing source** after a **Sign-in**. A request counts against the plan's usage and is not
charged on its own, so reports show what it would cost at API rates and mark it not charged. Scribe can see neither which plan the
person has nor how much of it is left.
_Avoid_: subscription (on its own), package

**API key** is an OpenAI API account used as a **Billing source**: every request is charged at
the model's rates, and reports show an estimated cost. Cloud speech recognition is paid with the
API key whichever billing source pays for text.

**Sign-in** is the approval a person gives in their browser, with their ChatGPT account, that
lets this installation of Scribe spend their **ChatGPT plan**. It lasts until the person signs
out or it expires unused.
_Avoid_: login, authorization (as names for it); for Telegram say **Telegram sign-in**

**Telegram session** is the access to a person's Telegram account that this installation holds
after a Telegram sign-in: the approval given by scanning a QR code with the Telegram app. It
lasts until the person ends it in Telegram.
_Avoid_: Telegram login, Telegram credentials

**Plan limit** is the amount of usage a **ChatGPT plan** allows within a period. When a request
meets it, Scribe stops, keeps every finished stage as a **Checkpoint** and never pays with the
**API key** instead.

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

## Debate judge records

The debate judge turns a conversation into linked records. The report shows each with a numbered ID.
Speakers produce turns; the judge gathers what they argued into issues; on each issue a speaker holds
a position; a position rests on arguments; an argument, taken apart, yields claims; the judge checks
each claim against a source or a derivation. Grades are given to positions and weights to issues.

For example, Alice and Bob argue about which colour helps a candidate win an election. That is the
issue. Alice's position is "red". Her argument is that red is a leader's colour and the last winner wore
a red jacket. One claim inside it is "the last winner wore a red jacket", which the judge checks
against a source.

**Turn** (`TURN1`) is one stretch of speech by one speaker in the **Transcript**.

**Speaker** (`SPK1`) is a participant whose statements the judge assesses.

**Issue** (`ISSUE1`) is a subject of conflict that the judge draws out of the conversation, stated as
one neutral question. It can be broad or quite specific. The speakers' statements that bear on it
become their positions and arguments, and it carries one weight in the comparison. A two-hour
conversation yields a handful of issues, not one per statement. A tracker ticket is written `#N` and
is never called an issue in judge documents.
_Avoid_: topic, question (as names for the record)

**Position** (`POS1`) is one speaker's answer on one issue: an assertion, a denial or an alternative.
The three grades, for correctness, evidence and logic, are given to a position.

**Criterion** (`CORR`, `EVID`, `LOG`) is one of the three measures a position is graded on:
correctness, evidence and logic. Each criterion has its own weighted total, and the three are never
averaged. The method documents call a criterion an axis.
_Avoid_: axis in report texts

**Argument** (`ARG1`) is a reason a speaker gives for a position. It is a container: taken apart, it
yields the claims it relies on.

**Objection** is a reason one speaker gives why another speaker's argument fails. It is recorded with
the argument it attacks. A speaker who only objects has given no answer on the issue, so the objection
earns no grades of its own.

**Claim** (`CLAIM1`) is one checkable statement taken from what a speaker said, with the outcome of
the judge's check: supported, refuted, not established and so on.

**Judge source** (`SRC1`) is what the judge checked a claim against: the transcript, a web page, or
settled common knowledge for which no page was opened.
_Avoid_: source on its own, which names a recognizer's or diarizer's output (see **Source view**)

**Derivation** (`DERIV1`) is a calculation, proof or counterexample the judge worked out itself to
check a claim.

**Evidence group** (`GRP1`) is a set of arguments or sources that share one origin, so that a repeated
point is counted once.

**Agreement** (`AGR1`) is a fact, an argument or an answer to an issue that the speakers explicitly
share: each stated it, or one stated it and the other accepted it. The judge checks it like a claim and
reports what it found, but nobody is graded on it. An issue on which every speaker ends on the same
answer is an agreed issue and stays outside the totals. Silence, a change of topic or an acceptance
"for the sake of argument" is not an agreement.
_Avoid_: consensus, concession (as names for the record)
