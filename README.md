# scribe

Scribe turns YouTube and Telegram videos and MKV, MP4 or WebM recordings into speaker-labelled transcripts and standalone HTML summaries.
It handles English, Russian and mixed conversations and reads only the first audio track.

## Example report

Open the [example HTML report](https://igx22.github.io/scribe/examples/youtube-report.html) in a browser.

**Local file (MKV supported)** · [Video summary](docs/examples/youtube-report.png)

<p>
  <a href="docs/examples/youtube-report.png"><img src="docs/examples/youtube-report-preview.webp" width="400" align="top" alt="Full video summary for Security by obscurity is dead"></a>
</p>

**YouTube conference recording** · [Summary key points (1/10)](docs/examples/youtube-summary-key-points.png) · [Comment key points (1/10)](docs/examples/youtube-comments-key-points.png) · [Smartest comments](docs/examples/youtube-smartest-comments.png)

<p>
  <a href="docs/examples/youtube-summary-key-points.png"><img src="docs/examples/youtube-summary-key-points-preview.webp" width="400" align="top" alt="Summary · Key points (1/10) for AI Expert WARNS: You're Not Ready For 2027"></a>
</p>

<p>
  <a href="docs/examples/youtube-comments-key-points.png"><img src="docs/examples/youtube-comments-key-points-preview.webp" width="400" align="top" alt="Comments · Key points (1/10) for AI Expert WARNS: You're Not Ready For 2027"></a>
  <a href="docs/examples/youtube-smartest-comments.png"><img src="docs/examples/youtube-smartest-comments-preview.webp" width="400" align="top" alt="Smartest comments on the same video, showing the first two entries and their original-comment buttons"></a>
</p>

**Debate judge (`--judge`, sample)** · [Open the full report](https://igx22.github.io/scribe/examples/judge-rubric/01-bare-arithmetic.html) · [Conversation, verdict and scores](docs/examples/judge-report.png)

This is the "Hello, World!" of debates. The whole conversation is two lines:

> **Alice:** Two plus two equals four.\
> **Bob:** No. Two plus two equals five.

The judge turns them into one question, "What is two plus two in standard arithmetic?", and grades each answer. This is the first of the rubric cases below, judged by `gpt-6.2-sol` at medium effort without web search; the screenshot starts with the transcript the judge received.

<p>
  <a href="docs/examples/judge-report.png"><img src="docs/examples/judge-report-preview.webp" width="400" align="top" alt="Debate judge report for a two-line Alice and Bob dispute about two plus two, showing the transcript the judge received, the verdict and the scores"></a>
</p>

**Debate judge rubric cases** · [48 judged examples](docs/examples/judge-rubric/): tiny disputes with known answers, each with the grades expected, the grades received and the judge's full report.

**Debate judge on a YouTube recording** · [The Full Russell-Copleston Debate on the Existence of God (1948)](https://www.youtube.com/watch?v=gdoVwHesSHk), a 56-minute debate · [Open the full report](https://igx22.github.io/scribe/examples/judge-russell-copleston.html) · [Verdict and total points](docs/examples/judge-russell-copleston.png)

<p>
  <a href="docs/examples/judge-russell-copleston.png"><img src="docs/examples/judge-russell-copleston-preview.webp" width="400" align="top" alt="Debate judge report for the 1948 Russell-Copleston debate on the existence of God, showing the verdict and the total points by criterion"></a>
</p>

This debate was chosen only because it is a famously hard discussion between two strong philosophers. The report is not the author's position on the existence of God and does not take a side. It is here to show what the judge framework does with such a conversation:

- whether it cuts the debate into sensible questions;
- whether the CORR / EVID / LOG axes make the dispute easier to follow or only add noise.

In short, whether the report makes it less work to understand what the two speakers disagree about and to follow their reasoning.

In this example the label of the first voice was changed by hand from `A` to "Father Copleston", as Russell calls him in the recording; the run itself named only Lord Russell.

## Requirements

macOS 14+ on Apple Silicon, or Linux x86_64 on the CPU; Python 3.12–3.13.
On Windows 11, run Scribe inside WSL2: see [Windows 11 through WSL2](docs/USAGE.md#windows-11-through-wsl2).
Linux was checked on Ubuntu 26.04 under WSL2 and in a clean Ubuntu 24.04 container, not on Ubuntu outside WSL2 or on other distributions.
GPT processing is paid with a ChatGPT subscription or an OpenAI API key; `--offline` needs neither.

## Pipeline

1. Select or download a recording.
2. Extract the first audio track.
3. Transcribe it and detect the speakers.
4. Reconcile the text with the GPT API into a clean transcript with speakers.
5. Summarize it with the GPT API at several detail levels.
6. With `--judge`, assess the conversation as a debate in a separate report.

## Quick start

New here? [Install](#install) first.

```bash
# Choose how to pay for OpenAI requests, install dependencies and download the models
./scribe.sh --setup

# Open the Scribe window: choose a video file or paste a YouTube or Telegram link
./scribe.sh

# Or from the command line: summarize a YouTube video
./scribe.sh --youtube "https://www.youtube.com/watch?v=VIDEO_ID"

# Summarize the video of a Telegram post; most videos need a one-time Telegram sign-in
./scribe.sh --tg-video "https://t.me/CHANNEL/123"

# Or only save that video, without processing it
./scribe.sh --tg-video-download "https://t.me/CHANNEL/123"

# Summarize an OBS recording or any other MKV, MP4 or WebM video
./scribe.sh -f ./talk.mp4

# Also write the AI debate judge report
./scribe.sh -f ./talk.mp4 --judge

# Or watch a folder and summarize each OBS recording once it is finished
./scribe.sh --monitor-dir ~/Movies
```

The window has three tabs. **File** picks an MKV, MP4 or WebM video; **YouTube** takes a
link and can use your browser's cookies if YouTube asks to sign in; **Telegram** takes the
link of a post and can only save its video, without processing it. **Run AI judge** adds
the debate judge report. Run starts the ordinary command in a new Terminal window and
prints it where you started the window, so that you can repeat it; the results go to the
`data` folder inside Scribe. A line under **Saves to** names what pays for the run. Details: [the launcher window](docs/USAGE.md#the-launcher-window).

After a successful `-f`, `--youtube` or `--tg-video` run, the report opens in your default browser, with
the debate judge report when you pass `--judge`. This includes a recording that was already
complete. `--monitor-dir` opens no reports.

With `--youtube`:

- Scribe saves the video, transcript and HTML report to `./data` or `--output-dir DIR`. A repeat run reuses the downloaded video.
- The report header shows the video title, publication date and participants.
- The **Comments** menu has:
  - discussion digests and **Smartest comments**, sorted by value to the discussion;
  - **Top 100 YouTube comments** in YouTube's order;
  - **Full comments** with replies, for offline reading.
- If YouTube asks you to sign in, sign in in your browser and add `--cookies-from-browser brave`, or pass a cookie file with `--cookies FILE`.

Details: [YouTube usage guide](docs/USAGE.md#youtube-comments).

Process one recording by name. Scribe looks for it in `./data` and in `~/Movies` on macOS or `~/Videos` on Linux, and saves the results to `./data`:

```bash
./scribe.sh -f "recording.mkv"
```

Process two recordings:

```bash
./scribe.sh -f "first.mkv" -f "second.mkv"
```

Watch `~/my-meetings` for OBS Studio recordings. When an MKV stops growing and passes
the finalization checks, Scribe processes it and saves the results beside it:

```bash
./scribe.sh --monitor-dir ~/my-meetings
```

Watch your system's default video folder:

```bash
./scribe.sh --monitor-dir
```

By default Scribe recognizes speech locally with WhisperX Turbo and Nemotron 3.
Adding the paid GPT-Transcribe API gives slightly better text. It needs an OpenAI API key,
also when a ChatGPT subscription pays for the text requests:

```bash
./scribe.sh --monitor-dir --transcription-model gpt-transcribe+whisperx
```

## Install

On macOS, with [Homebrew](https://brew.sh/) installed:

```bash
brew install python@3.13 git
```

On Ubuntu 24.04 x86_64:

```bash
sudo apt update
sudo apt install git python3 python3-venv
```

A newer Ubuntu ships Python 3.14, which Scribe does not support: see
[Linux setup](docs/USAGE.md#1-install-python-and-git-once). On Windows 11, follow
[Windows 11 through WSL2](docs/USAGE.md#windows-11-through-wsl2). Then:

```bash
git clone https://github.com/Igx22/scribe.git scribe
cd scribe
cp -n .env.example .env
```

Then prepare the environment and the default models. Setup first asks how you pay for the
requests Scribe sends to OpenAI:

```bash
./scribe.sh --setup
```

There are two ways to pay for cloud requests:

- **ChatGPT subscription.** Setup opens your browser for Sign in with ChatGPT, and text
  requests then count against your plan's limits.
- **OpenAI API key.** You put `OPENAI_API_KEY` into `.env` and pay per request.

A third answer skips payment, for `--offline` transcripts only. GPT-Transcribe audio
recognition needs the API key whichever way you pay for text. A sign-in that fails does not
stop setup: the models are still prepared, and setup reports the failure last. Scribe saves the answer in
`.env` and never switches from the subscription to the key on its own.
Details: [payment](docs/USAGE.md#payment-and-configuration).

Setup is optional while you are online and `.env` already holds an API key. Without it, the
first `./scribe.sh` command prepares the same environment before it does anything else, and the
first run that recognizes locally downloads its models; the Scribe window shows the size of
that download. Without setup the cloud stages work only with that API key: signing in with
ChatGPT happens only in setup. [`--offline`](docs/USAGE.md#fully-offline-mode) always needs
setup beforehand.

Setup also installs the libraries of the Scribe window (about 13 MB). An existing installation
gets them the first time it opens the window, which then takes a few seconds longer.
On Linux they need the system GTK and WebKitGTK packages; if they cannot be installed,
setup warns and prepares everything else, and `-f` and `--youtube` work without them.

| Command | Models prepared (approximate download) |
| --- | --- |
| `./scribe.sh --setup` | WhisperX Turbo + Nemotron 3 (**3.38 GB**) |
| `./scribe.sh --setup --transcription-model mlx` | MLX Turbo + Nemotron 3 (**1.73 GB**), Apple Silicon only |
| `./scribe.sh --setup --transcription-model all` | WhisperX Turbo + MLX Turbo + Nemotron 3 (**4.99 GB**), Apple Silicon only |

Models are saved to `data/models`; the sizes exclude Python packages.
On Linux x86_64 the first `./scribe.sh --setup` downloaded about 0.9 GB of Python packages and
3.4 GB of models and left about 7.5 GB under `data/`, the pip cache included.
Setup makes no paid API calls: checking an API key is free, and after a ChatGPT sign-in one
short test request counts against the plan. A repeat run reuses valid downloads.

| Media component | Version | Approximate first-install download on Apple Silicon |
| --- | --- | --- |
| yt-dlp | `2026.10.26` | 3.2 MB |
| YouTube JavaScript support (`yt-dlp-ejs`) | `0.8.0` | 53 KB |
| Deno | `2.9.8` | 38.8 MB |
| FFmpeg | Existing `6+`, or bundled `9.0` from `imageio-ffmpeg` `0.8.1` | 0 MB when reused, otherwise 22.6 MB |
| [TDL](https://github.com/iyear/tdl) | `0.20.4` | 13.8 MB, only with the first Telegram video that needs a sign-in; `--setup` does not download it |

Scribe uses FFmpeg to verify media, merge tracks and extract audio. It does not need ffprobe.
For installation without Homebrew, on Linux and for Community-1 setup, see [the usage guide](docs/USAGE.md#setup-from-github-start-here).

### macOS integration

Two optional scripts add a **Scribe** item to the macOS menus. The item opens the Scribe
window with the file or the link already filled in.
Run a script once after setup to install its item; run it with `--uninstall` to remove it.

| Script | What it adds | Guide |
| --- | --- | --- |
| `./macos-register-finder-hooks` | A Finder Quick Action for one MKV, MP4 or WebM video: right-click it and choose **Quick Actions → Scribe**. | [Finder Quick Action](docs/USAGE.md#finder-quick-action-macos) |
| `./macos-register-youtube-service` | A Services item for any application: select a YouTube video URL, right-click and choose **Services → Scribe**. | [YouTube Services item](docs/USAGE.md#youtube-services-item-macos) |

In the window, choose the debate judge and, for YouTube, the browser cookies, then press Run.
The run opens in a Terminal window, the results go to the `data` folder inside Scribe, and
the reports open in your default browser.
After updating Scribe from a version with the older items, run both scripts again: this
replaces the two earlier Finder items with the single **Scribe** item.
If an item is missing from the menu or macOS does not let it start Terminal, see its guide.

## Outputs

For `meeting.mkv`, Scribe writes these files to `./data`, to the watched folder with `--monitor-dir`, or to `--output-dir DIR`:

| File | Contents |
| --- | --- |
| `meeting.log.md` | Final transcript with speakers |
| `meeting.summary.html` | Report: summary levels, transcript, source views, API usage and estimated cost |
| `meeting.judge.html` | Debate judge report with its own API usage and estimated cost, only with `--judge` |
| `meeting.summary.err` | Errors and recovery warnings, credentials redacted |

- The input recording is never modified. If its content changes during processing, Scribe does not publish and keeps the cached work.
- A recording with a log and a summary is complete and is skipped, even if settings change.
- Stage results are cached in `data/.cache/<source-sha256>/`. A rerun, a rename or a new output folder reuses them.
- The log and HTML are exports: Scribe keeps your manual edits to the log but never reads them back.
- If reconciliation keeps failing on a part, Scribe keeps the raw text for it and marks the result as partial.
- The console starts each online run with one `Billing:` line that names what pays for it, followed
  on a ChatGPT subscription by the models the account offers, and
  ends each recording with one line of the API usage and estimated cost of that run. Requests
  paid by a ChatGPT subscription show what they would cost at API rates, marked not charged.
- Each run writes its console output to `./data/log/`.

```bash
./scribe.sh -f "meeting.mkv" --summary-only          # rebuild the report from the saved transcript
./scribe.sh -f "meeting.mkv" --summary-only --force  # also rerun the report's AI stages
./scribe.sh -f "meeting.mkv" --force                 # reprocess everything
./scribe.sh -f "meeting.mkv" --judge                 # add the debate judge report
```

`--force` backs up previous results and may repeat paid requests. The judge is one paid web-search request and needs speaker labels. If it fails, the log and summary are kept, and a rerun retries only the judge.

Details: [outputs and resume](docs/USAGE.md#outputs-and-completed-recordings) · [cache](docs/USAGE.md#processing-cache-and-exports) · [console logs](docs/USAGE.md#console-logs) · [progress](docs/USAGE.md#progress-and-time-estimates) · [debate judge](docs/USAGE.md#debate-judge-in-the-pipeline).

## Transcription modes

By default WhisperX Turbo recognizes the speech and Nemotron 3 separates the speakers.

| Value | Internet during recognition | Recognition and final log | Local voice labels | Audio uploaded |
| --- | --- | --- | --- | --- |
| `gpt-transcribe-online` | Online | OpenAI GPT-Transcribe, then GPT text reconciliation | No | Yes, extracted audio |
| `whisperx` (default) | Offline | Local WhisperX words/voices, then GPT text reconciliation | Supported names or A, B, C, etc. | No |
| `mlx` (Apple Silicon only) | Offline | Local MLX words/voices, then GPT text reconciliation | Supported names or A, B, C, etc. | No |
| `gpt-transcribe+whisperx` | Online | GPT-Transcribe + WhisperX/voices + GPT text reconciliation | A, B, C, etc.; supported names when available | Yes, extracted audio |
| `all` (Apple Silicon only) | Online | GPT-Transcribe, WhisperX and MLX; GPT reconciles the final log | Supported names or A, B, C, etc. | Yes, extracted audio |

Online and Offline describe recognition once setup is done.
**Every mode in the table also sends the text to GPT for final reconciliation**, even with
`--transcribe-only` or `--summarize-model none`. Local recognizers never upload audio.

For a fully local run after setup:

```bash
./scribe.sh -f "recording.mkv" --offline
```

Offline mode writes only the log. It makes no API calls or downloads and creates no
HTML summary. It uses `whisperx` unless you select `mlx`.
See [mode and fallback details](docs/USAGE.md#transcription-modes).

## Diarization models

`--diarization-model` selects the speaker segmentation model, independently of the recognizer.

| Value | Model | Internet during diarization | Initial model download |
| --- | --- | --- | --- |
| `nemotron` (default) | Nemotron 3 | Offline | Public download; no Hugging Face account or token required |
| `community-1` | pyannote Community-1 | Offline | Hugging Face account, acceptance of model conditions, and `HF_TOKEN` required |

Both models detect the number of voices themselves; Nemotron handles up to eight.
API-only recognition uses no local diarizer.
Scribe names a speaker only when the conversation supports the name; otherwise the speaker
keeps an anonymous label. See [speaker naming](docs/USAGE.md#speaker-names-from-the-conversation).

## Configuration

Set defaults in `.env`:

```dotenv
OPENAI_API_KEY=your-api-key
# SCRIBE_SUMMARIZE_MODEL=gpt-6.2-sol:xhigh
# SCRIBE_JUDGE_MODEL=gpt-6.3-astra:max
SCRIBE_REPORT_TABS=1,3,5,10
```

A CLI option overrides an environment variable, which overrides `.env`, which overrides the built-in default.

`SCRIBE_BILLING` is the answer `./scribe.sh --setup` saves; it has no CLI option.

| `SCRIBE_BILLING` | What pays for OpenAI text requests |
| --- | --- |
| `chatgpt-plan` | Your ChatGPT subscription, after Sign in with ChatGPT in setup. |
| `api-key` | `OPENAI_API_KEY`, per request. |
| `none` | Nothing: neither text requests nor audio are sent. Use `--offline`. |
| not set | `OPENAI_API_KEY` when `.env` holds one, as before; otherwise nothing. |

| Stage | Default model | Changed by |
| --- | --- | --- |
| Final transcript reconciliation | `gpt-6.2-sol:medium` | `--summarize-model`, `SCRIBE_SUMMARIZE_MODEL` |
| Recording summaries | `gpt-6.2-sol:xhigh` | `--summarize-model`, `SCRIBE_SUMMARIZE_MODEL` |
| Local-file topics and participant roles | `gpt-6.2-sol:medium` | — |
| YouTube comment screening | GPT-6 Luna Fast, no reasoning | — |
| YouTube discussion digests and retellings | GPT-6 Luna, `medium` | — |
| Debate judge | `gpt-6.3-astra:max` | `--judge-model`, `SCRIBE_JUDGE_MODEL` |

- A model is written as `MODEL[:EFFORT]`. Effort is `low`, `medium`, `high`, `xhigh` or `max`,
  if the model supports it. A bare model uses `medium`.
- With `--summarize-model none`, Scribe still reconciles the transcript and skips the HTML report.
- `./judge.sh` takes the same `--judge-model` and `SCRIBE_JUDGE_MODEL`. The variable only selects
  the model: the judge runs when you pass `--judge`.

Summaries follow the conversation's predominant language.
See [payment and configuration details](docs/USAGE.md#payment-and-configuration) and
[summary behaviour](docs/USAGE.md#summary-and-reconciliation-model).

## Summary detail

The **Summary** menu offers **Key points** (1), **Overview** (3), **Expanded** (5)
and **In depth** (10). **Transcript** holds the final text and the available source views.

The level sets how much information a summary keeps; reasoning effort is a separate setting.
The lengths below are guides for long discussions, at roughly 400–450 words per page.
Short recordings get short summaries.

| Level | Approximate length for long, information-dense discussions | Word guide |
| --- | --- | --- |
| `1` | Half a page to one page: main points, outcome, decisions, and actions | 200–450 |
| `3` | Roughly 2–3 pages: main discussion threads, decisions, actions, and supporting context | 720–1,350 |
| `5` | Roughly 3–5 pages: key discussion threads, positions, reasoning, alternatives, and constraints | 1,200–2,250 |
| `10` | Up to roughly 10 pages: a detailed, compressed account of every substantive thread | 2,400–4,500 |

Scribe sends the final transcript once and gets every level that is not yet cached
in a single OpenAI request.

An ordinary run skips a completed report. To change its levels without repeating
recognition, use `--summary-only`:

```bash
./scribe.sh -f "meeting.mkv" --summary-only --report-tabs 1 5 10
```

See [report details](docs/USAGE.md#report-tabs-and-summary-detail).

## Options

| Option | Default | Behavior |
| --- | --- | --- |
| `-h`, `--help` | — | Show English help. |
| (no options) | — | Open the Scribe window to choose a file, a YouTube link or a Telegram post and the options. |
| `--ui` | Off | Open the Scribe window. One `-f FILE` or one `--youtube URL` fills in its source; any other option is an error. |
| `-f FILE`, `--file FILE` | — | Process one MKV, MP4 or WebM file. Repeat for several files. A bare name is searched in `./data` and in `~/Movies` on macOS or `~/Videos` on Linux. The reports open in the default browser after a successful run. |
| `--youtube URL` | Off | Download and process one completed video at default quality. The reports open in the default browser after a successful run. Cannot be combined with `-f`, `--monitor-dir` or `--offline`. |
| `--tg-video URL` | Off | Download the video of one Telegram post, public or in a private channel you belong to, and process it like a local recording. The reports open in the default browser after a successful run. Needs a Telegram sign-in in the same cases as `--tg-video-download`. Cannot be combined with `-f`, `--monitor-dir` or `--offline`. See [Telegram videos](docs/USAGE.md#download-one-telegram-video). |
| `--tg-video-download URL` | Off | Save the video of one Telegram post and stop: no transcript, no report, no OpenAI request. Small public videos need no sign-in; for the others Scribe shows a QR code in the terminal once. Accepts only `--output-dir`. See [Telegram videos](docs/USAGE.md#download-one-telegram-video). |
| `--cookies-from-browser BROWSER[:PROFILE]`, `--cookies FILE` | Anonymous | Browser session or Netscape cookie file for YouTube sign-in. Scribe tries anonymously first. |
| `--monitor-dir [DIR]` | Off | Watch a folder for growing OBS MKVs. Process each one after 30 seconds without growth and OBS-style finalization checks. Without DIR: `~/Movies` on macOS, `~/Videos` on Linux. Results go to the watched folder by default. Opens no reports. Cannot be combined with `-f`, `--youtube` or a Telegram option. |
| `--transcription-model gpt-transcribe-online\|whisperx\|mlx\|gpt-transcribe+whisperx\|all` | `whisperx` | Recognizer: API only, WhisperX Turbo, MLX Turbo, GPT + WhisperX, or all three. `mlx` and `all` are Apple Silicon only. Every mode then runs GPT text reconciliation. |
| `--diarization-model nemotron\|community-1` | `nemotron` | Local speaker segmentation model. Downloading Community-1 needs Hugging Face access. Ignored for API-only recognition. |
| `--summarize-model MODEL[:EFFORT]\|none` | `gpt-6.2-sol:xhigh` for summaries | Model and effort for summaries and final reconciliation. `none` disables reports; reconciliation still runs. |
| `--report-tabs LEVEL [LEVEL ...]` | `SCRIBE_REPORT_TABS`, or `1,3,5,10` | Summary levels 1–10 in display order, separated by spaces or commas. Every HTML report also includes Transcript. |
| `--judge` | Off | Also assess the conversation as a debate and write `NAME.judge.html` beside the summary. One research request with web search. Needs speaker-labelled turns and online mode. |
| `--judge-model MODEL[:EFFORT]` | `SCRIBE_JUDGE_MODEL`, or `gpt-6.3-astra:max` | Model and reasoning effort for `--judge`. |
| `--offline` | Off | Recognize locally, with no summaries, API calls or downloads. For a saved YouTube or Telegram video, use `-f`. |
| `--output-dir DIR` | `./data`; with `--monitor-dir`: the watched folder | Folder for transcripts, reports, error files and YouTube and Telegram downloads. |
| `--force` | Off | Reprocess completed recordings and bypass the recognition and API caches. May repeat paid calls. |
| `--transcribe-only` | Off | Write only the log; same as `--summarize-model none`. Reconciliation still runs unless offline. |
| `--summary-only` | Off | Regenerate the HTML from the saved internal transcript, without audio processing or reconciliation. An existing log is kept; a missing one is recreated. |
| `--verify-models` | Off | Check SHA-256 hashes as well as sizes when preparing local models. |
| `--show-prompt` | Off | Print the combined summary prompt for the selected levels and exit. No processing or API calls. |
| `--version` | — | Print the version. |
| `--setup` | Off | Ask how to pay for OpenAI text requests, then prepare the Python environment, media tools and selected models. Needs no recordings. With `--offline`, or outside a terminal, the question is skipped. |

- With options but without `-f`, `--youtube`, `--tg-video`, `--tg-video-download` or `--monitor-dir`, Scribe stops with an error; `--setup`, `--show-prompt` and `--version` need no source.
- `--transcribe-only` and `--summary-only` cannot be combined.
- `--monitor-dir` also cannot be combined with `--force`, `--summary-only`, `--setup` or `--show-prompt`.
- Write long options in full: abbreviations are not accepted.

Monitoring relies on seeing a file grow, so it can miss recordings that are already
finished or very short. Process those with `-f`.
See [monitor behaviour](docs/USAGE.md#monitor-growing-obs-recordings).

## Documentation

- [Usage guide](docs/USAGE.md): installation alternatives, Windows 11 through WSL2, payment, paths, monitoring, retries and configuration.
- [Debate judge](docs/USAGE.md#debate-judge-in-the-pipeline): `./scribe.sh --judge` adds an evidence-linked debate report to a recording; [`./judge.sh`](docs/USAGE.md#standalone-debate-judge) does the same for an existing transcript, revises saved judgments and prints their grades, totals and turns in the console. Its design is in the [specification](docs/specs/ai-debate-judge.md).
- [Glossary](GLOSSARY.md): the terms Scribe uses.
- [Key design decisions](docs/adr/0001-key-design-decisions.md): why the pipeline works the way it does.
- [Debate judge design decisions](docs/adr/0002-debate-judge-decisions.md): why the judge works the way it does.

## License

[MIT](LICENSE). Downloaded models and runtimes have [their own licenses](docs/USAGE.md#license).
