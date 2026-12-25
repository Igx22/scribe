# Scribe usage guide

Setup alternatives, runtime behaviour and recovery.
The [README](../README.md) has the quick start, the model tables and every CLI option.

## Setup from GitHub: start here

Scribe needs macOS 14+ on Apple Silicon with ARM64 Python, or Linux on x86_64; Python must be 3.12 or 3.13, because WhisperX does not support 3.14.
On Linux Scribe runs the same pipeline on the CPU; the `mlx` and `all` modes are Apple Silicon only. The diarization runtime needs glibc 2.29 or newer; Scribe was checked with glibc 2.39 and 2.43, on the two Ubuntu setups listed in [Windows 11 through WSL2](#windows-11-through-wsl2).
On Windows 11, run Scribe inside WSL2 as described in [Windows 11 through WSL2](#windows-11-through-wsl2).
The repository holds source code only: setup downloads the Python packages and the model weights.

### 1. Install Python and Git once

Skip this step if you have both. On macOS, with Homebrew:

```bash
brew install python@3.13 git
```

Without Homebrew, install it first with the command from its [official site](https://brew.sh/):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
eval "$(/opt/homebrew/bin/brew shellenv)"
brew install python@3.13 git
```

If Homebrew does not support your macOS, install Python with the [official macOS installer](https://www.python.org/downloads/macos/) and download the repository as a ZIP from GitHub. The remaining steps are the same.

On Linux, install Git and a Python 3.12 or 3.13 that can create virtual environments. On Ubuntu 24.04 the system Python is 3.12:

```bash
sudo apt update
sudo apt install git python3 python3-venv
```

Without `python3-venv`, Python cannot create Scribe's environment. No other system package is needed: setup brings its own FFmpeg when the system has none, and the diarization runtime carries its own libraries. A newer Ubuntu, such as 26.04, ships Python 3.14 and has no 3.12 or 3.13 package. There, leave the system Python alone and install Python 3.13 into your home folder without `sudo`, for example with [uv](https://docs.astral.sh/uv/):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv python install 3.13
```

Install Git with `sudo apt install git` if it is missing; no other system package is needed. uv puts `python3.13` in `~/.local/bin`. Ubuntu adds that folder to `PATH` when you log in, if it exists, so open a new terminal and check that `python3.13 --version` works; otherwise add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc`. `scribe.sh` looks for `python3.13`, `python3.12` and `python3` on `PATH` and passes over any other version. The two uv commands are the ones uv documents; the Linux checks used a Python 3.12 that uv had installed earlier.

### 2. Clone and configure Scribe

```bash
git clone https://github.com/Igx22/scribe.git scribe
cd scribe
cp -n .env.example .env
```

`.env` holds Scribe's settings, and `cp -n` leaves an existing one alone. You do not need to edit it now: setup asks how you pay for OpenAI requests and saves the answer there. If you pay with an API key, setup waits while you put `OPENAI_API_KEY` into `.env` with any text editor, such as `open -e .env` on macOS or `nano .env` on Linux.
Offline recognition needs no payment, but setup needs the internet once.

### 3. Prepare dependencies and models

```bash
./scribe.sh --setup
```

Setup first asks how Scribe pays for the text requests it sends to OpenAI. It asks before the long model download, so that you can answer and leave:

```text
How will Scribe pay for OpenAI text requests?

  1) ChatGPT subscription plan usage (Plus, Pro) - recommended
     Requires Sign in with ChatGPT. Usage: https://chatgpt.com/settings/usage
  2) API credit usage - pay per request
     Billing: https://platform.openai.com/settings/organization/billing/overview
  3) Skip - offline transcripts only

Choice [1]:
```

This is the question on an installation that has nothing to pay with yet. Once there is something, a line under the question names it. Enter keeps an answer that an earlier setup saved; until one is saved, Enter takes answer 1:

| Line | When | Default |
| --- | --- | --- |
| (no line) | No choice is saved and `.env` holds no usable key | `1` |
| `Current: API key` | No choice is saved and `.env` holds a usable key | `1` |
| `Current: ChatGPT plan · a***@example.com` | The plan is chosen; the account is shown while a sign-in is saved | `1` |
| `Current: API key` | The key is chosen | `2` |
| `Current: no payment (offline transcripts only)` | Answer 3 is saved | `3` |

| Answer | What setup does | Line saved in `.env` |
| --- | --- | --- |
| `1` | Opens your browser for Sign in with ChatGPT and waits up to 10 minutes for you to approve access for "Scribe". It then prints the account with its e-mail masked, sends one short test request on the plan and lists the models the account offers. If that request shows that the account cannot use its plan in apps, setup signs out and saves nothing. | `SCRIBE_BILLING=chatgpt-plan` |
| `2` | Asks you to put `OPENAI_API_KEY=...` into `.env` and press Enter, then checks the key with a free request. A missing `.env` is created from `.env.example`. If no key is found or the check fails, setup offers to try again or to skip, and a skip leaves the payment as it was. | `SCRIBE_BILLING=api-key` |
| `3` | Nothing to pay with: OpenAI requests are off, text and audio alike, and you run Scribe with [`--offline`](#fully-offline-mode). | `SCRIBE_BILLING=none` |

- Answer 3, and answer 2 once its key is accepted, also sign out of ChatGPT when a sign-in exists.
- The question comes back on every `./scribe.sh --setup` in a terminal, and Enter keeps the answer saved by an earlier setup. An installation set up before this question existed has no saved answer: it shows `Current: API key` when `.env` holds a key, and Enter takes answer 1, so type `2` to keep paying with the key. With answer 1 and a saved sign-in, setup asks `Keep this account? [Y/n]` and opens no browser when you keep it.
- A sign-in that fails, or gets no answer within the 10 minutes, does not stop setup. Setup still prepares the media tools and the models, ends successfully, and prints as its last lines `WARNING:` with the error and `No choice was saved. Run ./scribe.sh --setup again to choose how to pay.` Run setup again to sign in or to choose another answer. Ctrl+C stops setup at once.
- The question is not asked with `--setup --offline`, or when setup does not run in a terminal, for example from a script. Setup then prints `Skipped the question of how to pay for OpenAI requests; ./scribe.sh --setup in a terminal asks it.` and prepares everything else.

[Payment and configuration](#payment-and-configuration) describes both ways to pay, the sign-in and what each one covers.

Setup then prepares:

- a Python environment in `data/.venv` with the libraries, yt-dlp, its EJS challenge solver and Deno; on Linux, pip takes the CPU build of PyTorch from the PyTorch package index, so no NVIDIA libraries are installed;
- FFmpeg: version 6 or newer from `PATH` or `IMAGEIO_FFMPEG_EXE`, otherwise the bundled wheel. Run setup again if you move or remove that binary;
- **WhisperX Turbo** with English and Russian word-alignment models;
- **Nemotron 3** and its runtime for speaker segmentation, in the build for your platform;
- the libraries of the [launcher window](#the-launcher-window): pywebview, which draws the window with the system web view, about 13 MB on macOS. On Linux they build PyGObject from source and need the system GTK and WebKitGTK packages, a C compiler and `pkg-config`. Without a compiler or `pkg-config` in `PATH`, setup does not attempt the build; in that case, and when the build fails, it prints a warning that names the packages, prepares everything else and still succeeds.

Download sizes are in the [README table](../README.md#install). Setup needs no recording and no Hugging Face token, and answer 3 needs no OpenAI account. A repeat run reuses valid files; `--verify-models` also checks their hashes.

Setup is optional while you are online. Without it:

- the first `./scribe.sh` command, whatever its arguments, creates `data/.venv`, installs the libraries and prepares FFmpeg before it does anything else. The [launcher window](#the-launcher-window) appears only when that has finished;
- the models are downloaded later, by the first run that recognizes locally, in its model preparation step: about 3.4 GB for the default models, with the progress in the console. Until then the launcher window shows the size of that download;
- the cloud stages work only when `.env` already holds `OPENAI_API_KEY`. Signing in with ChatGPT happens only in setup.

Only [`--offline`](#fully-offline-mode) needs setup beforehand: it installs and downloads nothing.

After an update that changes `requirements.txt`, the next online run installs the packages again once. Until then `--offline` stops with `Offline environment is not ready`; run `./scribe.sh --setup` online first. The update that added Linux support is such an update, on macOS too.

For Community-1 in place of Nemotron, run `./scribe.sh --setup --diarization-model community-1`. Its first download needs you to accept the [model conditions](https://huggingface.co/pyannote/speaker-diarization-community-1) and set `HF_TOKEN` in `.env`.

### 4. Transcribe recordings

Run Scribe without arguments to choose a recording, a YouTube link or a Telegram post in the [launcher window](#the-launcher-window), or pass the recordings with `-f` from the project folder:

```bash
./scribe.sh
./scribe.sh -f "recording.mkv"
./scribe.sh -f "first.mkv" -f "second.mkv"
```

A bare name is searched in `./data` of the current directory and in `~/Movies` on macOS or `~/Videos` on Linux. `-f` also takes a path, relative to the current directory:

```bash
./scribe.sh -f "./data/recording.mkv"
./scribe.sh -f "./recording.mkv"
./scribe.sh -f "/absolute/path/recording.mkv"
python3 src/scribe.py -f "recording.mkv"
```

- `-f` accepts MKV, MP4 and WebM, including uppercase extensions.
- If the first audio track is missing or unreadable, Scribe stops before recognition.
- Scribe reports missing inputs and colliding output names.
- A file given twice, or reached through a symlink, is processed once.
- After a successful run the summary opens in the default browser, with the debate judge report when `--judge` is given. A recording that was already complete opens too. A missing report, as with `--offline` or `--transcribe-only`, is not an error; after a failure or Ctrl+C nothing opens. On macOS the reports go to the application that opens web links, so a browser picker such as Velja stays in control; on Linux they open in the desktop's default browser. If they cannot open, Scribe prints their paths.
- A `--youtube` or `--tg-video` run ends with the path of the downloaded video, `Video:`, followed by the path of each report, `Report:`, also when the recording was already complete. After a failed recognition or report only the video is named: it stays for the next run.
- With options but no source, such as `./scribe.sh --force`, Scribe stops with an error. Only `--setup`, `--show-prompt` and `--version` need no source.

## Windows 11 through WSL2

Scribe does not run natively on Windows. On Windows 11 it runs inside WSL2, the Linux environment built into Windows, as the Linux version: the same pipeline, options and outputs, on the CPU.

**What was checked (2026-12-13).** On Ubuntu 26.04 under WSL2 on Windows 11, with Python 3.12 from uv: setup, local and full API runs on two short recordings up to the HTML report, a rerun that reused the checkpoints, and `--youtube` with `--judge`. In a clean Ubuntu 24.04 container on the same machine, with its system Python 3.12: setup and one `--offline` run. Not checked: installing Ubuntu with `wsl --install`, Ubuntu outside WSL2 and other distributions, signing in with ChatGPT, the launcher window, `-f` with a `/mnt/c` path, `--monitor-dir` on a Windows folder, opening a report from an interactive Ubuntu terminal, running out of memory, and the File Explorer paths and disk space behaviour below, which come from Microsoft's documentation. The cookie limitation follows from where yt-dlp looks for browser profiles and was not tried.

**Requirements.**

- Windows 11 on a 64-bit Intel or AMD processor, with hardware virtualization enabled in the firmware.
- Free disk space for Ubuntu and about 7.5 GB for Scribe's `data/` after setup.
- Memory: the largest process peaked at about 2.7 GB on a 1.5-minute recording and about 4.2 GB on 5- and 7-minute ones. Longer recordings were not measured.
- Internet access for setup, and a ChatGPT subscription or an OpenAI API key for anything beyond `--offline`.

### 1. Install WSL2 and Ubuntu

In PowerShell opened as administrator:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart Windows when asked. Ubuntu then starts, or start it from the Start menu, and asks for a new Linux user name and password. Every later command runs in the Ubuntu terminal.

Name the version as above. Without `-d`, WSL installs its default Ubuntu, which can be a newer release: Ubuntu 26.04 ships Python 3.14 with no 3.12 or 3.13 package, and Scribe needs 3.12 or 3.13.

### 2. Install Python and the system packages

Follow the Linux part of [step 1 of the setup](#1-install-python-and-git-once):

- On the Ubuntu 24.04 installed above, the two `apt` commands are enough: its system Python is 3.12.
- On a newer Ubuntu you installed earlier, install Python 3.13 into your home folder with uv, as described there, and leave the system Python alone.

### 3. Clone Scribe into the Linux home folder

```bash
cd ~
git clone https://github.com/Igx22/scribe.git scribe
cd scribe
cp -n .env.example .env
```

Keep the clone in the Linux home folder, such as `~/scribe`, not under `/mnt/c`, as [Microsoft recommends](https://learn.microsoft.com/en-us/windows/wsl/filesystems) for Linux tools. WSL2 reaches the Windows drives through a network file system: the tens of thousands of small files of the Python environment load slowly there, and the file locks and hard links that the cache and video publishing rely on are not guaranteed to behave as on the Linux file system.

### 4. Configure and prepare

Run setup and answer its [payment question](#3-prepare-dependencies-and-models):

```bash
./scribe.sh --setup
```

- **API key.** Setup waits while you put `OPENAI_API_KEY` into `.env`, for example with `nano .env` in a second Ubuntu terminal.
- **ChatGPT subscription.** Setup prints an address that starts with `https://auth.openai.com/` and tries to open a browser. When no browser opens, open that address in your Windows browser and approve access. The browser is then sent to an address that starts with `http://127.0.0.1:1455/auth/callback`, where Scribe listens inside Ubuntu. If the page says that Scribe received the sign-in, you are done. If the browser cannot open that page, copy the whole address from its address bar, paste it into the Ubuntu terminal where setup waits, and press Enter. Setup waits up to 10 minutes. Signing in under WSL2 has not been tried.

Setup keeps the environment and the models in `data/` inside the clone; their sizes on Linux are in the [README](../README.md#install). If the launcher window's libraries cannot be installed, setup warns and prepares everything else: the command line does not need the window.

### 5. Process a recording from the Windows disk

The Windows drives appear inside Ubuntu under `/mnt`, so a recording does not need to be copied. With your Windows user name in place of `Alice`:

```bash
./scribe.sh -f "/mnt/c/Users/Alice/Videos/meeting.mkv"
./scribe.sh --youtube "https://youtu.be/VIDEO_ID"
```

The results go to `./data` inside the clone, on the Linux file system, or to `--output-dir DIR`. A bare name given to `-f` is searched in `./data` and in the Linux `~/Videos`, not in the Windows **Videos** folder.

### 6. Open the report

When Python finds no browser inside Ubuntu, as in a session over SSH, Scribe prints `Open this report in your browser:` with the path of each report and finishes normally. Open the file from Windows: in the Ubuntu terminal, `explorer.exe .` in `~/scribe/data` opens that folder in File Explorer, and the address `\\wsl$\Ubuntu-24.04\home\<Linux user>\scribe\data` reaches it as well ([Microsoft's guide](https://learn.microsoft.com/en-us/windows/wsl/filesystems)).

### 7. Memory limit

By default WSL2 gives Linux half of the computer's memory. If that is not enough for a long recording, raise the limit in `%UserProfile%\.wslconfig` in Windows, for example:

```ini
[wsl2]
memory=8GB
```

The value is an example, not a measured requirement. Run `wsl --shutdown` in PowerShell and open Ubuntu again for the change to apply ([Microsoft's settings reference](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)).

### Limitations under WSL2

- CPU only: the graphics card is not used.
- The `mlx` and `all` modes are Apple Silicon only.
- There is no Finder Quick Action or Services item: they are macOS features, and nothing replaces them in Windows.
- Use the command line: the [launcher window](#the-launcher-window) has not been run on Linux or in WSL2.
- `--cookies-from-browser` cannot read the browsers installed in Windows: yt-dlp inside WSL2 does not see their profiles. For a video that requires sign-in, export a [cookie file](#download-one-youtube-video) from the Windows browser and pass it, for example `--cookies /mnt/c/Users/Alice/Downloads/cookies.txt`.
- `--monitor-dir` on a Windows folder, such as `/mnt/c/Users/Alice/Videos` where OBS for Windows records, writes the results beside the recordings on the Windows disk unless you add `--output-dir ~/scribe/data`. The monitor checks file sizes and needs no file system notifications, so it is expected to work there, but this was not tried.
- Deleting files inside WSL2 frees space in Linux, but the virtual disk file that holds Ubuntu on the Windows drive may not shrink by itself. See Microsoft's [How to manage WSL disk space](https://learn.microsoft.com/en-us/windows/wsl/disk-space).

## The launcher window

`./scribe.sh` without arguments opens a small window instead of processing anything:

- **File** opens the system file dialog for an MKV, MP4 or WebM video.
- **YouTube** takes a video link; an address without `https://`, such as `youtu.be/VIDEO_ID`, is accepted. **Use browser cookies if sign-in is required** adds [`--cookies-from-browser`](#download-one-youtube-video) with the browser chosen in the list. The list holds the installed browsers Scribe can read cookies from, your default browser first, and a Chromium-family browser carries the profile of its last used window.
- **Telegram** takes the [link of a post](#download-one-telegram-video) that holds a video; `t.me/CHANNEL/123` without `https://` is accepted.
  - **Download only**, ticked each time the window opens, saves the video without a transcript or report: the command uses `--tg-video-download` instead of `--tg-video`. Untick it to process the video. While it is ticked, **Run AI judge** is off, the lines about the payment and the speech models are hidden, and **Run** reads **Download**. The other tabs are not affected.
  - The line below tells whether a [Telegram sign-in](#sign-in-to-telegram) is saved: `Signed in to Telegram` or `Not signed in · a QR code may appear in the terminal`. It comes from a local file, with no network request, so it does not tell whether Telegram still accepts the sign-in. The QR code and the password question appear in the console window, not here.
- **Run AI judge** adds [`--judge`](#debate-judge-in-the-pipeline).
- **Saves to** shows the `data` folder inside Scribe: every run from the window saves there.
- The line under it names what pays for the run's OpenAI requests. It has three states:
  - `Pays with ChatGPT plan · a***@example.com`, with the e-mail of the sign-in masked, or `Pays with ChatGPT plan` alone when the sign-in carries no e-mail;
  - `Pays with API key · per request`;
  - `Payment is not set up · run ./scribe.sh --setup`, in the warning colour. Run is not blocked: the run itself reports what it cannot do.

  The window only shows the line. It offers no choice and no sign-in: both stay in [`./scribe.sh --setup`](#3-prepare-dependencies-and-models), and a run from the window uses the saved choice. The line comes from the saved settings alone, with no network request, so it does not tell whether the sign-in still works or the key is valid.

While the default models are not yet in `data/models`, a line under the form gives the size of their download, for example `The first run downloads about 3.4 GB of speech models.` The run started from the window downloads them in its console window before recognition; [`./scribe.sh --setup`](#3-prepare-dependencies-and-models) does it ahead of time.

All checkboxes start unchecked each time; the window remembers nothing. **Run** checks the choice and shows a hint under the form when a file is missing or not a video, or the link does not name one YouTube video or Telegram post. Otherwise the window closes and a new Terminal window runs the ordinary command from the Scribe folder, for example:

```bash
cd ~/scribe && ~/scribe/scribe.sh --youtube https://youtu.be/VIDEO_ID --judge --output-dir ~/scribe/data
```

The terminal you started the window from prints this command, so you can repeat or edit the run there. **Cancel**, Escape or the close button ends without a run. The reports open in the default browser when the run succeeds, as after any `-f`, `--youtube` or `--tg-video` run; **Download only** opens none.

`--ui` opens the same window with its source filled in: `./scribe.sh --ui -f FILE` on the File tab, `./scribe.sh --ui --youtube URL` on the YouTube tab. The Finder and Services items use it. It does not take a Telegram link. `--ui` accepts one source and no other option, so the window has no second, hidden set of settings. A filled-in value is not checked beforehand: the window opens with it and shows the same hint Run would.

The window's libraries come with `./scribe.sh --setup`. An installation without them, made before the window existed or by a run without `--setup`, installs them, with internet access, the first time the window opens. If they cannot be installed, Scribe asks you to run `./scribe.sh --setup` with internet access and processes nothing; `-f`, `--youtube` and the Telegram options keep working without the window.

On the first Run, macOS asks to let Scribe, or the application that started it, control Terminal: allow it. If it was denied, allow **Terminal** under **System Settings → Privacy & Security → Automation**, or run the printed command yourself.

On Linux the window is not verified. It needs a graphical session and the system packages that setup names when the window's libraries fail to install. Without a graphical session, as over SSH, `./scribe.sh` without arguments or with `--ui` opens no window and prints how to pass a source with `-f` or `--youtube`.

## Download one YouTube video

Pass the watch or share URL of one completed video:

```bash
./scribe.sh --youtube "https://www.youtube.com/watch?v=VIDEO_ID"
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --output-dir ~/Movies/talks
```

- A watch link with a playlist selects only that video. Playlist-only links, several URLs and live or upcoming streams are rejected.
- The video, the transcript and the report share the output folder. If yt-dlp downloads picture and sound separately, FFmpeg merges them without re-encoding.
- Scribe records the source and the verified file hash in `.scribe-youtube` inside the output folder. Keep it beside the media so that a repeat run reuses the download. An interrupted download is never reused.
- A completed video is skipped. A missing report resumes from the saved stages, and a failed report leaves the verified video in place.
- After a successful run the report opens in the default browser, also for a video that was already complete; with `--judge`, the debate judge report opens with it. The report links to the video, and its header shows the YouTube title and publication date; `--summary-only` can look up a missing date without downloading again.
- For a saved video with no API calls or downloads, use `./scribe.sh -f ./saved-video.webm --offline`.

Scribe always tries anonymously first. If YouTube asks you to sign in, sign in in your browser with an account that can view the video, then pass one cookie source:

```bash
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies-from-browser brave
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies-from-browser "brave:Profile 1"
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --cookies ./cookies.txt
```

- On macOS, allow the request to read the browser session. If access is denied, check the browser profile or use a cookie file.
- A cookie file must be in Netscape format and hold a current YouTube session. Scribe does not modify it. [Cookie format and export details](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp).
- An HTTP 403 or a network error alone never makes Scribe read cookies.
- If extraction reports a tool error, run `./scribe.sh --setup` to check the JavaScript and media tools.

### YouTube comments

A YouTube report has three menus: **Summary**, **Comments** and **Transcript**. **Comments** contains:

| View | Contents | Model requests |
| --- | --- | --- |
| Discussion digests | One digest per configured summary level | Yes |
| **Smartest comments** | Retellings of the most substantive long comments | Yes |
| **Top 100 YouTube comments** | Up to 100 top-level comments in YouTube's "top" order, in full | No |
| **Full comments** | The whole saved discussion, with replies in their threads | No |

How the digests are made:

1. yt-dlp retrieves the comments and replies; no YouTube Data API key is needed. A partial snapshot is labelled with its capture time and counts.
2. GPT-6 Luna Fast, with reasoning set to `none`, selects the substantive comments: specific claims, examples and objections. A batch that fails, or a comment too large to screen, is kept and marked as unfiltered.
3. GPT-6 Luna with `medium` reasoning writes all digest levels in one request, whatever the `--summarize-model`. A very long discussion is first condensed into evidence-linked notes.
4. Each cited comment gets a value score from 0 to 100 for usefulness, reasoning, concrete detail and demonstrated knowledge. Themes are ordered by score. A level with missing scores keeps the model's order and says so.

**Smartest comments** picks from the longest quarter of the retained comments and replies, at least 60 words each. The model favours firsthand experience, practical familiarity, specific comparisons and perspectives the video overlooks. Each entry is a retelling with the author's name, and the expand icon beside it opens the full original. A retelling whose evidence does not match the comment's own words is skipped. A short discussion can produce an empty list.

To add comments to an existing report or change its levels, regenerate it:

```bash
./scribe.sh --youtube "https://youtu.be/VIDEO_ID" --summary-only --report-tabs 1 3 5 10
```

- Regeneration reuses the cached snapshots, filter batches and digests, and requests only what is missing or invalid.
- `--summary-only --force` recomputes the filter, the digests and Smartest comments from the saved snapshot.
- An ordinary `--force` also tries to refresh the snapshots from YouTube and can fall back to the last usable one.
- If a digest fails, the report still shows the original discussion and the digests that succeeded. The next regeneration retries the rest.

## Download one Telegram video

Pass the link of one post that holds a video. `--tg-video` downloads the video and processes it; `--tg-video-download` only saves it:

```bash
./scribe.sh --tg-video "https://t.me/CHANNEL/123"
./scribe.sh --tg-video-download "https://t.me/CHANNEL/123" --output-dir ~/Movies/talks
```

Choose `--tg-video` for a transcript and a report, and `--tg-video-download` when you need the file itself or want to decide about processing later. Nothing is downloaded twice: with the same output folder, `--tg-video` reuses a video saved with `--tg-video-download`, and the other way round.

`--tg-video` treats the video as a local recording:

- It takes the processing options of an `-f` or `--youtube` run, including [`--judge`](#debate-judge-in-the-pipeline), `--transcribe-only` and `--force`. `--summary-only` works from an earlier download and its saved transcript and downloads nothing. `--offline`, `--setup`, `--show-prompt`, `--ui` and the YouTube cookie options are errors.
- The video, the transcript and the report share the output folder. The report has no link to Telegram, no post text and no comments.
- A completed recording is skipped. A failed recognition or report leaves the verified video in place, and the next run continues from it.
- After a successful run the report opens in the default browser, also for a recording that was already complete; with `--judge`, the debate judge report opens with it.

`--tg-video-download` saves the video, checks it and stops. It needs no billing source and no speech models, sends no OpenAI request and opens nothing. At the end it prints the path of the file and the `./scribe.sh -f` command that processes it.

It accepts only `--output-dir`. Any other option, such as `--judge` or `--offline`, is an error that names the option. Settings in `.env` are not.

Both options save the video by the same rules:

- Without `--output-dir`, the video goes to `./data` in the launch directory.
- The file name is the text of the post or, after a Telegram sign-in, the original name of the file, shortened if it is long, followed by the channel and the post number: `Talk title [channel-123].mp4`. Existing files are never overwritten. A `!` in an original name can stand for a character that file names cannot hold, such as `/` or `:`.
- Scribe records the link and the verified file hash in `.scribe-telegram` inside the output folder. A repeat run reuses the video, also after you rename it, as long as the name still ends with `[channel-123]` and the file stays in the folder. A damaged or interrupted download is never reused. `Ctrl+C`, a closed terminal window or a `kill` during a download with a Telegram sign-in also stops TDL and deletes the unfinished file.
- The file must be a readable MKV, MP4 or WebM video with picture and sound. A video without sound is rejected.

**Which links work.** To copy a link in Telegram, open the menu of the post that holds the video and choose **Copy Link** or **Copy Post Link**. Scribe accepts:

| Link | Post |
| --- | --- |
| `https://t.me/CHANNEL/123` | In a public channel |
| `https://t.me/CHANNEL/TOPIC/123` | In a topic of a public group |
| `https://t.me/c/CHANNEL_ID/123`, `https://t.me/c/CHANNEL_ID/TOPIC/123` | In a private channel or group you belong to; [needs a sign-in](#sign-in-to-telegram) |

- For a post of an album, Scribe downloads only the video of the linked post.
- Invitation links, links to a channel without a post number and `tg://` links are rejected. So are links with `?comment=`, which point to a video in the discussion under the post.

### Sign in to Telegram

Without a saved sign-in, Scribe first tries to download a public video anonymously from Telegram's public web page. **A public channel does not guarantee that this works.** The page offers only small files: the largest seen in a sample of public posts was about 13 MB, and Telegram publishes no limit. Larger videos, some small ones and everything in a private channel need a Telegram sign-in. Scribe asks for it only then, and once: later runs use the saved session at once.

Run the command in a terminal. Scribe says why it needs the sign-in and shows a QR code:

1. In Telegram on your phone, open **Settings → Devices → Link Desktop Device** and scan the code. The code renews itself until you scan it. `Ctrl+C` cancels.
2. If your account has two-step verification, type your Telegram password in the terminal when asked. After a wrong password, run the command again.
3. Scribe checks the session, saves it and downloads the video.

A run without a terminal, for example from a script or in the background, does not wait. It stops with an error that contains the command to run in a terminal.

If you ended the session in Telegram, the next download says that Telegram no longer accepts the saved sign-in and goes on as if you had never signed in. A public video is first tried on the public web page, and Scribe asks for a new sign-in only if the page does not offer it. For a private channel it asks at once. A run asks for at most one sign-in.

Only one run at a time can use the sign-in. A second run says that it is waiting, continues when the first has finished signing in and downloading, and needs no sign-in of its own if the first one saved it. Small public videos downloaded without a sign-in, videos saved earlier and the processing of a video do not wait.

What you agree to:

- **Full access.** The session can do everything your Telegram account can. Scribe uses it only to download the videos you name.
- **The list of your chats.** After the sign-in, and again when it cannot find a private channel, Scribe has TDL request the list of your chats. TDL needs it to open links to private channels, and keeps identifiers and access keys of the chats in the session folder. Scribe discards the list itself: it never shows, logs or reads it.
- **Unofficial client.** Telegram [puts accounts used through unofficial clients under observation](https://core.telegram.org/api/obtaining_api_id) and bans them for abuse.

**Where the session is.** In `~/.config/scribe/telegram`, outside the Scribe folder, so a copy of the Scribe folder does not contain it. Only your user account can read the folder. Do not copy or share it: whoever holds it can use your Telegram account.

**How to sign out.** End the session in Telegram under **Settings → Devices**, then delete `~/.config/scribe/telegram`. According to its source, TDL registers as Telegram Desktop, so look for that name and the date of the sign-in, not for Scribe. Deleting only the folder leaves the session open in Telegram.

**TDL.** Telegram videos that need a sign-in are downloaded by [TDL](https://github.com/iyear/tdl), a separate open-source program. Scribe downloads the pinned version 0.20.4 from its GitHub release page when it is first needed, about 14 MB, compares it with a checksum stored in Scribe's code and keeps it in `data/tdl`. If you have TDL yourself, Scribe leaves your copy, its settings and its `~/.tdl` alone. TDL ignores the usual proxy variables: behind a proxy, set `TDL_PROXY`, for example `TDL_PROXY=socks5://localhost:1080`.

| Message | What to do |
| --- | --- |
| Downloading the video needs a Telegram sign-in, and this run has no terminal | Run the printed command in a terminal. Later runs then need no terminal. |
| The Telegram sign-in did not succeed | Run the command again. If you typed a password, check it. |
| Telegram no longer accepts the saved sign-in | Nothing if the run goes on with the public web page. Otherwise scan the new QR code. If the run ended with this message, run the command again in a terminal and sign in. |
| Your Telegram account has no access to the channel of this post | Open the link in Telegram with the same account. Join the channel, then run the command again. |
| This post was deleted or holds no video | Open the link in Telegram and copy the link of the post that holds the video. |
| No data arrived from Telegram for 10 minutes | Telegram may be limiting your requests, or the connection may be down. Check the network and try again later. |
| Telegram knows no channel with the name in this link | Copy the link of the post in Telegram again. The channel may have been renamed or deleted. |
| Another Scribe run is using the Telegram session. Waiting until it ends | Nothing: this run continues by itself. If the other run shows a QR code, scan it or cancel it with `Ctrl+C`. |
| Another program is using the Telegram session | Wait a minute and run the command again. If the message repeats, end the leftover `tdl` process from Scribe's `data/tdl` folder. |
| Could not write the Telegram download | Free disk space, or choose a folder you can write to with `--output-dir`. |
| The connection to Telegram failed | Check the network, and whether `https://t.me` opens in your browser, then run the command again. |
| Telegram's web server answered with HTTP … | Try again later. |
| The downloaded TDL file does not match the checksum | Run the command again. If the message repeats, do not download TDL by hand into Scribe's folder; report the problem. |
| TDL … did not download a complete video | Run the command again. If the message repeats, look for the cause in the log file it names. That file can contain chat names. |
| The completed Telegram download must contain readable video and audio | Run the command again. If the message repeats, the video has no sound or an unsupported format. |

## Finder Quick Action (macOS)

After the normal setup, register the action from the project folder:

```bash
./macos-register-finder-hooks
./macos-register-finder-hooks --help
```

Registration installs `~/Library/Services/Scribe File.workflow` for the current user. It needs an existing Python 3 and no administrator access, and it never runs setup, downloads a model or calls an API. Registering again updates Scribe's own workflow. If something else sits at that path, registration refuses to overwrite it. After installing, it prints where the item appears, whether it is turned on in the Quick Actions menu, and where in System Settings to turn it on or allow Terminal.

To use it, select one MKV, MP4 or WebM video in Finder, right-click and choose **Quick Actions → Scribe**. The [launcher window](#the-launcher-window) opens on the File tab with that file filled in; choose the options and press **Run**. The run starts in a Terminal window from the project folder, the log and the reports go to the `data` folder inside Scribe, and the reports open in your default browser.

- A folder or a multiple selection gets a message and opens nothing. Another single file opens the window, which shows that Scribe takes MKV, MP4 or WebM files.
- If the window cannot open, for example because the environment is not set up, a message shows the error and suggests `./scribe.sh --setup`. The first click after an update may take a few seconds while Scribe installs the window's libraries.
- Earlier versions installed two Quick Actions, with and without the judge, that ran the conversion themselves. Registering or removing the action also removes them; until you do, they stay in the menu.

To change the menu title, edit `MENU_TITLE` at the top of `macos-register-finder-hooks` and register again. Register again after moving the project as well.

### Finder permissions and troubleshooting

- **The action is disabled or missing.** On macOS 14 Sonoma, enable it under **System Settings → Privacy & Security → Extensions → Finder**. If it is not listed, register again from the current project location, then log out and back in if it still does not appear. Finder may also show the action under **Finder → Services**.
- **Not authorized to send Apple events to Terminal (-1743).** Open **System Settings → Privacy & Security → Automation**, expand the requesting application (Finder, Automator, WorkflowServiceRunner or Python, as macOS names it) and allow **Terminal** under it. Until then the run does not start; the command it would run is in the message. [Apple's Automation instructions](https://support.apple.com/en-au/guide/mac-help/mchl07817563/mac).
- **The project was moved or removed.** The workflow reports its missing target. Register again from the new location.

Remove the action, and the two items of earlier versions; other services stay untouched:

```bash
./macos-register-finder-hooks --uninstall
```

## YouTube Services item (macOS)

After the normal setup, register the item from the project folder:

```bash
./macos-register-youtube-service
./macos-register-youtube-service --help
```

Registration installs `~/Library/Services/Scribe YouTube.workflow` for the current user, under the same rules as the [Finder Quick Action](#finder-quick-action-macos): no administrator access, no setup, download or API call, and nothing else at that path is overwritten.

To use it, select a YouTube video URL in any application, right-click and choose **Services → Scribe**. The application menu lists it under **Services** as well. An address without `https://`, such as `youtu.be/VIDEO_ID`, is accepted; any other selection gets a message and opens nothing.

The [launcher window](#the-launcher-window) opens on the YouTube tab with the link filled in. Choose the debate judge and, for a video that requires sign-in, the browser whose cookies Scribe may use, then press **Run**. The run starts in a Terminal window; the video, the log and the reports go to the `data` folder inside Scribe, and the reports open in your default browser.

- The browser list starts with your default browser. Earlier versions preferred the browser you called the item from; the window cannot know it, so pick another browser in the list when needed.
- If the window cannot open, a message shows the error and suggests `./scribe.sh --setup`.
- Earlier versions asked for the options in a dialog of their own and saved to `~/Movies/Scribe`. Registering or removing the item also forgets the choice that dialog remembered.

To change the menu title, edit `MENU_TITLE` at the top of `macos-register-youtube-service` and register again. Register again after moving the project as well.

- **The item is missing.** Turn it on under **System Settings → Keyboard → Keyboard Shortcuts → Services → Text**, where you can also give it a keyboard shortcut. Then quit and reopen the application.
- **Not authorized to send Apple events to Terminal (-1743).** Allow **Terminal** for the requesting application under **System Settings → Privacy & Security → Automation**.

Remove the item; other services stay untouched:

```bash
./macos-register-youtube-service --uninstall
```

## Monitor growing OBS recordings

Start Scribe before or during an OBS recording:

```bash
./scribe.sh --monitor-dir
./scribe.sh --monitor-dir ~/Movies --output-dir ./reports
```

- Without a path, Scribe watches `~/Movies` on macOS and `~/Videos` on Linux. The folder must already exist.
- Scribe stays in the foreground and checks `.mkv` files every five seconds, ignoring subfolders. Results go beside the recordings unless you set `--output-dir`.
- A file qualifies only after Scribe has seen it grow; a recording already in progress at startup counts. Scribe then waits for 30 seconds without growth and checks that the MKV looks finalized by OBS.
- This is a heuristic. Scribe can miss finished copies, which never grow while it watches, and very short recordings. Process those with `-f`.
- Files are processed one at a time with the usual completion skipping, caches and output protection.
- A failed file is not retried while it stays unchanged; retry it with `-f`. There is no saved queue: after a restart, a file must grow again to qualify.
- Monitoring itself makes no API calls; processing may. With `--offline`, Scribe writes local logs only.
- The monitor prints the [`Billing:` line](#console-logs) once, when it starts, and every recording it processes is paid the same way. With a ChatGPT subscription it spends your plan's limits in the background, with nobody at the screen, for as long as it runs. When the [plan limit is reached](#usage-and-the-plan-limit), the requests of the recording being processed stop with `ChatGPT plan limit reached` and nothing is paid with the API key instead. The monitor does not retry a failed recording: process it with `-f` later.
- Stop with Ctrl+C. Completed outputs stay. Monitoring opens no reports.
- `--monitor-dir` cannot be combined with `-f`, `--youtube`, `--tg-video`, `--tg-video-download`, `--force`, `--summary-only`, `--setup` or `--show-prompt`.

## Outputs and completed recordings

For `meeting.mkv`, Scribe writes plain-text `meeting.log.md` and standalone `meeting.summary.html`. They go to `--output-dir`; without it, to `./data` in the launch directory, or to the watched folder with `--monitor-dir`. With reports disabled, only the log is written. [`--tg-video-download`](#download-one-telegram-video) writes only the video.

**Completed recordings.** A log plus an HTML summary, or a legacy Markdown summary, counts as complete. Scribe skips it with no API calls and no changes, even if the source or the settings have changed. With `--judge`, a recording is complete once `meeting.judge.html` exists as well; see [the debate judge in the pipeline](#debate-judge-in-the-pipeline). A log without a summary resumes only if the cached source, the settings and the output ownership match.

**Rebuilding.**

```bash
./scribe.sh -f "recording.mkv" --force
./scribe.sh -f "recording.mkv" --summary-only --force
```

- `--force` replaces the log and the report, backs up the previous results and may repeat paid requests.
- `--summary-only` regenerates the report from the saved internal transcript, with no extraction, recognition, diarization or reconciliation. It keeps an existing log and recreates a missing one.
- `--summary-only --force` also reruns the summary and header requests.

**Error file.** Errors and recovery warnings go to `meeting.summary.err`, also when a run fails before writing anything or has reports disabled.

- It is UTF-8 JSON with the stages, affected parts and time ranges, models, rejected responses and returned usage. Credentials are redacted, but it can contain private transcript excerpts.
- Each attempt is kept with its status: `running`, `complete`, `partial`, `failed` or `interrupted`. A later success adds its own entry and keeps the earlier errors.
- A clean run creates no error file. An error file Scribe does not recognize, or a symlink, is never overwritten, even with `--force`.
- Errors that occur before a recording starts, such as bad options, appear only in the console.

### Source stability during conversion

Opening a recording in a player can change its timestamps without changing its content. That alone does not cancel a running conversion: Scribe rechecks the full SHA-256 and continues if the content is the same. If the file was replaced, resized or changed, or cannot be verified, Scribe does not publish the results. The cached stages stay, and a retry without `--force` reuses them.

## Processing cache and exports

Scribe keeps each stage's result in `data/.cache/<source-sha256>/`, whatever the `--output-dir`. The key is the SHA-256 of **every byte** of the recording. A renamed or copied recording, or a new output folder, reuses the cache; any change in content gets a new one.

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
  outputs/<output-id>/
    state.json
    previous-<time>.log.md
    previous-<time>.summary.html
    previous-<time>.judge.html
  judge/<id>/
    report.json
    report.html
    sections/*.json
    revisions/NNNN-<digest>.json
    .response.json
    .judge.lock
```

- Each file is one stage result. The `<stage-key>` identifies the settings and the inputs, so results for different settings coexist.
- GPT-Transcribe chunks and reconciliation parts resume one by one, and a failure in a later stage keeps the earlier results.
- `manifest.json` records which final transcript each output folder uses. A new folder gets the latest one. If the reference is missing, invalid or ambiguous, Scribe reports an error and does not guess.
- Summary levels stay cached, so changing the tabs, their order or the HTML template makes no new model call.
- `outputs/<output-id>/` belongs to one output folder. `state.json` records what the files there were made from: the settings, the transcript, the summary model and the judge case. The `previous-*` files are backups of a log, summary or judge report that a run replaced.
- `judge/<id>/` is a debate judgment and appears only after a `--judge` run, one per transcript, judge model, effort and judging algorithm. It is an ordinary judge cache: the [standalone judge](#standalone-debate-judge) section describes its files and can revise or re-render it. `revisions/` appears after `./judge.sh revise`, and `.response.json` exists only while a response waits for publication.

**Exported `.log.md` files are never pipeline inputs.** Editing, moving or deleting a log does not change the internal transcript, so a report can differ from a log you edited. `--summary-only` leaves an existing log alone, and a log alone is not enough for it. Ordinary processing does not overwrite outputs that you edited or that it does not recognize; `--force` backs up what it replaces. Symlink outputs are never replaced, even with `--force`.

`meeting.judge.html` is an export too, rendered from its case. If you delete it, the next `--judge` run writes it again with no API request. Change the judgment in the case, not in the HTML: a later export of the same case replaces the file without a backup.

**What each run recomputes.**

| Run | Recomputes |
| --- | --- |
| Ordinary rerun of an unfinished recording | Missing stages only |
| `--summary-only` | Missing summary levels and header results; nothing upstream |
| `--summary-only --force` | All summary and header requests; the selected final transcript is kept |
| `--force` | Recognition, reconciliation and summaries |
| `--offline` | Local recognition only: no reconciliation and no HTML |
| `--judge` | The judgment, unless its case already exists; `--force` does not repeat a saved judgment of an unchanged transcript |

**Locks and damaged files.**

- Two runs cannot process the same recording or publish to the same output at once. The second one fails with a clear message; retry when the first has finished.
- `--summary-only` never runs upstream models to repair a missing final transcript.
- A corrupt `manifest.json` is an error. Keep it and the cache, then repair its references or rerun from a clean cache.

### Older JSON checkpoints

Caches written by older versions are converted when they are used; the original files stay.

- Scribe finds an old cache by the recording's current path, so a renamed recording may need its original path.
- Compatible old results are reused without repeating model work. Scribe records them as weaker provenance: old checkpoints were tied to the path, size and timestamps, not to the full content hash.
- `--summary-only` accepts an old result only if every piece needed to rebuild and verify the final transcript is present. Otherwise it names what is missing; finish with ordinary processing.
- An old log alone cannot be migrated. Scribe never reads an exported log to fill in missing text.

## Console logs

Every run copies its stdout and stderr to a file under `data/log/` in the directory you launch from, whatever the input folder or `--output-dir`.

```text
data/log/2026-11-08_143500-123456_4101_a1b2c3d4.log
data/log/2026-11-08_151000-234567_4150_b2c3d4e5.log
data/log/2026-11-08_151005-345678_4162_c3d4e5f6.log
```

- Each run has its own file, named by the local date, start time, PID and a random suffix. A run that crosses midnight continues in a new file for the new date.
- Scribe never overwrites, deletes or compresses these files.
- The file holds what the console shows, with ANSI codes removed and progress updates on separate lines.
- A [Telegram sign-in](#sign-in-to-telegram) uses the terminal directly. The file gets only its outcome: no QR code, password or account name. Chat names are neither shown nor logged.
- A run that is not `--offline` and has a recording to process starts with one line that names what pays for its OpenAI requests, in the console and in the log:

  ```text
  Billing: ChatGPT plan · a***@example.com
  Billing: ChatGPT plan · a***@example.com; GPT-Transcribe audio: API key
  Billing: ChatGPT plan · a***@example.com; GPT-Transcribe audio needs OPENAI_API_KEY
  Billing: API key · pay per request
  Billing: not set up · run ./scribe.sh --setup
  ```

  The second and third forms appear in the modes that send audio to GPT-Transcribe: the second when `.env` holds a usable key, the third when it holds none, so that cloud recognition cannot run. The e-mail is masked to its first character and its domain, so the full address is not in the log; a sign-in that carries no e-mail shows `Billing: ChatGPT plan` without an account. `--monitor-dir` prints the line once at its start, and `./judge.sh` prints it for `research` and `revise`. `--tg-video-download` processes nothing and prints no such line. The line comes from the saved settings alone, with no network request. Details: [payment](#payment-and-configuration).
- When a ChatGPT subscription pays, a second line follows with the models the account offers at that moment, the same list setup prints:

  ```text
  Models for this account: gpt-6.3-astra, gpt-6.2-sol, gpt-6-luna
  ```

  A model missing from the list cannot be used on the plan; choose another with `--summarize-model` or `--judge-model`. Reading the list is one short request to OpenAI that calls no model. Scribe waits up to 10 seconds for it and goes on without the line when the list cannot be read. An API key gets no such line.
- Known credentials and recognizable API tokens are redacted, and so are the tokens of a ChatGPT sign-in. A log can still contain private file names and conversation excerpts. Git ignores the folder.
- Logging is best-effort. If the file cannot be written, Scribe warns on stderr and continues with the same exit status. The launcher needs any Python 3.9+ for logging; without one it warns and continues.

## Progress and time estimates

Before recognition, Scribe prints the recording's duration, the local stages it will compute or reuse and, once it has timing history, an approximate time range for local processing. The range excludes extraction, model setup, API calls and reports, so it is not the time for the whole run.

- **WhisperX** reports recognition and word alignment separately. A percentage is the share of that stage, not of the pipeline. Done/100% appears only after the stage has passed its checks.
- **Nemotron** shows elapsed time and no percentage: its runtime has no verified progress counter. A heartbeat means the process is running, not that more audio was processed.
- **Remaining time** starts from history and follows the observed WhisperX speed. If a stage overruns its estimate without progress, the remaining time becomes unknown.
- A stage prints a line about every 15 seconds, and at once when its phase changes and when it ends; a terminal and redirected output get the same lines.

**OpenAI text requests**, including the judge, print a line every 15 seconds with the elapsed time, input, output and reasoning tokens, and the number of web tool calls.

- `~` marks a local estimate, used until the server reports real counts.
- `no data for` is the time since the last stream event.
- `not reported` means the server omitted the number. `last reported` marks an earlier count when the final response omits it.
- The final line prints the API totals. Reasoning tokens are part of output tokens.

Timing history lives in `data/.cache/timings.json` and stores no paths, transcript text or credentials. The ranges are heuristics: system load, speech density and cold starts shift them. Deleting the file resets the estimates and nothing else.

## Transcription modes

The default is `--transcription-model whisperx --diarization-model nemotron`; the [README table](../README.md#transcription-modes) lists the five values. `mlx` and `all` need Apple Silicon: on Linux Scribe refuses them, also with `--setup`, before loading any model, and names the modes available there. `--summary-only` runs no recognizer, so it accepts them on Linux as well. Online and Offline there describe recognition only: summaries and report headers also use the text API. For a run with no network requests, use `--offline`. The three modes that upload audio need `OPENAI_API_KEY`, also when a ChatGPT subscription [pays for the text requests](#payment-and-configuration).

**Reconciliation.** Every mode except `--offline` ends with GPT text reconciliation, also with `--summarize-model none` or `--transcribe-only`. The summary is made from the reconciled log.

- `whisperx` and `mlx` send only text to GPT, never audio. With a single source, the review cannot discard speech or invent unassigned speech.
- `gpt-transcribe-online` keeps the GPT-Transcribe chunk timing and unknown speakers. It loads no local models and assigns no voice labels.
- `gpt-transcribe+whisperx` combines the GPT-Transcribe text with WhisperX word and time anchors and the diarizer's voice IDs. Only the extracted audio is uploaded, never the video.
- `all` runs GPT-Transcribe, WhisperX Turbo and MLX Turbo once each, with one shared diarization pass. GPT reconciles the cloud and WhisperX text, with MLX as additional evidence. All three source texts stay available as source views in the report.

**When something fails.**

- **Cloud recognition in a combined mode.** Scribe reconciles the local text and reports a local fallback. A retry reuses the local stages and retries the cloud part.
- **A local recognizer.** Scribe reports an error and keeps the completed stages for a retry.
- **API-only recognition.** Scribe reports the error and does not fall back to local recognition.
- **A reconciliation part with invalid JSON or failed anchor or speech validation.** Scribe retries that part at most twice, with the specific error as feedback. Transport, authentication and quota errors follow their own retry policy.
- **A part that stays unresolved.** Scribe keeps its original source text and continues with the later parts. The log lists the unresolved time ranges and the HTML shows an incomplete-reconciliation notice. The run can still produce summaries and exit successfully.
- **Lost speaker-uncertainty marks.** Scribe marks the whole corrected turn uncertain, without another API call. The precise original spans remain in the raw sources.

A fallback log with a successful report counts as complete on the next run. Use `--force` to reprocess it.

**Language.**

- WhisperX picks one language per recording from up to three 30-second speech probes; it does not switch per utterance. Weak or conflicting evidence is reported.
- Alignment models are prepared for English and Russian. For other languages choose `mlx` on Apple Silicon, which detects the language per chunk, or `gpt-transcribe-online`.
- A word without precise alignment is kept with approximate times and a speaker-uncertainty mark.

### Whole-recording reconciliation

Every reconciliation request carries the whole recording. If the estimated input and answer fit the model's limits, Scribe sends one request. Otherwise it asks for the answer in several parts, each with the full recording as context. Voice IDs and timestamps stay fixed. The console prints the part count and the budgets.

| Models | Context limit | Output limit |
| --- | --- | --- |
| GPT-6.2 Astra and Sol, GPT-6.1 Sol and Terra, GPT-6 Sol, Astra and Luna | 1,050,000 tokens | 128,000 tokens |
| Any other model name | 128,000 tokens | 16,000 tokens |

Sizes are estimated conservatively, so Scribe can choose more parts than strictly needed. If the recording cannot fit even then, Scribe reports the problem and keeps the source text. It never truncates a recording silently.

## Diarization models

`--diarization-model` selects the voice model independently of the recognizer; the [README table](../README.md#diarization-models) lists both models. Both run locally and find the number of voices themselves; Nemotron handles up to eight. After setup, neither needs the network or a token. API-only recognition ignores the option.

## Speaker names from the conversation

In online modes with local voice labels, GPT reconciliation can name speakers from introductions or clear named exchanges, with no separate API request.

- A name needs quoted evidence. Ambiguous or conflicting claims leave the anonymous label, and a human name takes precedence over a nickname. These checks cannot guarantee a correct interpretation.
- In a recording with exactly two voices, a name can also come from one speaker referring to the other in the third person, such as "I reject Alice's claim that the budget is fixed", when the other speaker did say what is attributed. A name from an introduction or a named exchange takes precedence over such a reference.
- A person who is only mentioned gets no label, and a name never comes from the file name, the video title or outside knowledge.
- A confirmed name keeps its original language and script and applies throughout the log and the summaries.
- Unnamed voices keep their letters and unassigned speech stays unknown. Voices that share a name show their letter as well, such as `Alice (A)`.
- Offline logs, failed-reconciliation fallback logs and API-only mode get no names.
- Existing outputs are not renamed, and `--summary-only` discovers no names.

## Summary and reconciliation model

```bash
./scribe.sh --summarize-model gpt-6.2-sol:xhigh
./scribe.sh --summarize-model gpt-6-luna:medium
./scribe.sh --summarize-model none
```

The value is `MODEL[:EFFORT]` or `none`. Effort is `low`, `medium`, `high`, `xhigh` or `max`, and the model must support it. A bare model ID uses `medium`.

| Stage | Default | Follows `--summarize-model` |
| --- | --- | --- |
| Recording summaries | `gpt-6.2-sol:xhigh` | Yes |
| Final reconciliation | `gpt-6.2-sol:medium` | Yes |
| Local-file topics and participant roles | `gpt-6.2-sol:medium` | No |
| YouTube comment sections | GPT-6 Luna, `medium` | No |

`none` disables reports; reconciliation still runs with its default model. Only `--offline` avoids every model call.

A summary follows the predominant language of the conversation: English for mostly English speech, Russian for mostly Russian. If neither predominates, it may use both. It distinguishes decisions from proposals and open questions, and includes owners and deadlines only when the conversation states them.

## Report tabs and summary detail

Detail levels run from 1 to 10; the defaults are 1, 3, 5 and 10. Level 1 keeps the essentials, and higher levels keep more discussion, reasoning, alternatives and technical nuance. The level is neither a percentage of the text nor the model's reasoning effort. The lengths in the [README table](../README.md#summary-detail) are guides, not quotas: a short conversation stays short even at level 10.

**Menus.** **Summary** names levels 1, 3, 5 and 10 **Key points**, **Overview**, **Expanded** and **In depth**, and shows the selection below its title, for example `Overview · 3/10`. Other levels show `Summary · N/10`. **Transcript** shows `Final version` or the selected source. Every report includes the full final transcript, plus the source transcripts and speaker segmentation the run produced.

**Requests.** One request sends the full final transcript and asks for every level that is not cached. A recording too long for the model's context fails with the API error, and the saved transcript stays. `--show-prompt` prints the instructions for the selected levels. `--summary-only` regenerates an existing report without audio processing or reconciliation:

```bash
./scribe.sh -f "recording.mkv" --summary-only
```

**Cost footer.** The footer shows the API input and output tokens and the estimated USD cost of the run that exported the HTML. **Cost breakdown** lists them by stage, with each stage's models and reasoning efforts. A stage that searched the web adds the fee of its search calls to its estimate and names it.

The console ends each recording with the same totals on one line, the judge's request included:

```text
  API usage: 12 requests · 90,754 input · 35,775 output tokens · 24 web searches · ≈ $4.861 est.
```

A run that reused every checkpoint prints `API usage: no new requests.`; `--offline` prints no line. A run that failed after paid requests still prints what they used.

Requests paid by a ChatGPT subscription are not charged per request. The footer, the cost breakdown and the console line still price them, exactly as the same usage would be priced with the API key, and mark that amount `at API rates` and `not charged`; in the HTML the amounts are in italics beside a **not charged** tag. The dollar estimate covers only the requests paid with the API key, and a run with both names the plan's amount beside it without adding it:

```text
  API usage: 3 requests · 12,255 input · 7,056 output tokens · ChatGPT plan · ≈ $0.095 at API rates, not charged
  API usage: 4 requests · 12,255 input · 7,056 output tokens · 384 s of audio · ≈ $0.029 est. · 3 requests on ChatGPT plan: ≈ $0.095 at API rates, not charged
```

- The estimate covers reconciliation, summaries, report metadata, YouTube comments and cloud transcription. GPT-Transcribe is priced by audio duration; text by model, service tier, context length and prompt caching.
- A reused checkpoint costs nothing new, so a `--summary-only` report has no **Transcript reconciliation** row.
- Missing usage or prices leave the estimate partial or unavailable. The footer shows the date of the bundled rates.

## Fully offline mode

```bash
./scribe.sh -f "recording.mkv" --offline
```

- `--offline` overrides the transcription and summary selections. It uses `whisperx` unless you selected `mlx`.
- It writes only the log, with no reconciliation, summary or downloads. No audio or text goes to OpenAI.
- `data/.venv` and the selected models must already be in place; otherwise Scribe stops with an error. Run `./scribe.sh --setup` online once beforehand.
- `--offline --summary-only` is rejected. So are `--youtube`, `--tg-video` and `--tg-video-download`, which need the network: pass a saved video with `-f`.

A local recognizer alone is not offline. `--transcription-model mlx` still sends the text to the API for reconciliation and the summary, and `--summarize-model none` removes only the summary. Use `--offline` to keep the text on your machine.

## Payment and configuration

Scribe's cloud stages are requests to OpenAI, and there are two ways to pay for them. [`./scribe.sh --setup`](#3-prepare-dependencies-and-models) asks which one you use:

- **ChatGPT subscription.** You sign in with ChatGPT once, in setup. Scribe's text requests then count against the limits of your plan and are not billed per request.
- **OpenAI API key.** Each request is billed to your OpenAI API account at the model's rates. A ChatGPT subscription does not cover requests sent with a key.

Setup saves the answer as one line in `.env`, `SCRIBE_BILLING`. Every later run uses it, whether it starts from the command line, the [launcher window](#the-launcher-window), a Finder or Services item or [`--monitor-dir`](#monitor-growing-obs-recordings).

| `SCRIBE_BILLING` | Text requests | GPT-Transcribe audio recognition |
| --- | --- | --- |
| `chatgpt-plan` | The ChatGPT plan of the signed-in account | `OPENAI_API_KEY` |
| `api-key` | `OPENAI_API_KEY` | `OPENAI_API_KEY` |
| `none` | Not sent | Not sent |
| not set | `OPENAI_API_KEY` when `.env` holds one, so an installation made before this choice existed keeps working; otherwise not sent | `OPENAI_API_KEY` |

- **Text requests** are reconciliation, summaries, the report's topics and participants, YouTube comment processing and the debate judge, from `./scribe.sh --judge` and from `./judge.sh`.
- **GPT-Transcribe needs the API key whichever way you pay for text**: the plan takes no audio. The modes `gpt-transcribe-online`, `gpt-transcribe+whisperx` and `all` upload the audio with `OPENAI_API_KEY`, billed to your API account. With `none` nothing pays, so no audio is uploaded even when `.env` still holds a key. Without a key, and with `none`, cloud recognition fails as described under [transcription modes](#transcription-modes). A plan run without a key says so at its start: its `Billing:` line ends with `GPT-Transcribe audio needs OPENAI_API_KEY`.
- **Nothing to pay.** Local recognition, speaker detection and [`--offline`](#fully-offline-mode) send nothing to OpenAI, and skipping a completed recording sends nothing either.
- **Nothing to pay with.** `--summary-only` and the debate judge stop with `No payment method is set up for OpenAI requests. Run ./scribe.sh --setup to choose one, or use --offline for a local transcript.` An ordinary run still recognizes locally and saves the log without reconciliation; its summary then fails with the same message.
- The process environment overrides `.env`, as for every setting: `SCRIBE_BILLING=api-key ./scribe.sh -f "recording.mkv"` pays for one run with the key. A value other than the three counts as not set.
- A run names what pays in a [`Billing:` line](#console-logs) at its start, and the [launcher window](#the-launcher-window) shows the same in one line.

### Sign in with ChatGPT

Answer 1 in setup signs in. The steps between Scribe, your browser and OpenAI are drawn in the [sign-in sequence diagram](adr/research-chatgpt-plan-billing.md#d001).

1. Setup prints an address that starts with `https://auth.openai.com/` and opens it in your browser. Sign in to ChatGPT there and approve access for "Scribe". Your password is typed only in the browser and never reaches Scribe.
2. The browser is sent back to `http://127.0.0.1:1455/auth/callback`, an address on your own computer where setup listens for up to 10 minutes. When the browser cannot reach it, as under [WSL2](#4-configure-and-prepare) or over SSH, copy the address from the browser's address bar, paste it into the terminal and press Enter. Setup takes only the answer to this sign-in. Any other request to that address is refused, and a pasted address that is not this sign-in's, such as one from an earlier attempt, gets `That is not the sign-in address. Paste the whole address that starts with http://127.0.0.1:1455/auth/callback`; in both cases the wait goes on.
3. Setup verifies OpenAI's answer, saves the sign-in to the [credentials file](#the-credentials-file) and reports:

```text
Signed in as a***@example.com.
Checking plan usage... OK (gpt-6-luna answered).
Models for this account: gpt-6.3-astra, gpt-6.2-sol, gpt-6-luna
Scribe cannot read your plan type or remaining limits: https://chatgpt.com/settings/usage
Text requests, including --monitor-dir and Finder actions, now use your ChatGPT plan.
GPT-Transcribe audio recognition still needs OPENAI_API_KEY.
Saved SCRIBE_BILLING=chatgpt-plan in /path/to/scribe/.env
```

- `Checking plan usage` is one short request to `gpt-6-luna`, and it counts against your plan. If it fails, setup prints `failed.` with the first sentence of the error.
  - When the error is that the account cannot use its plan in apps, no later request could succeed. Setup signs out, saves nothing and prints `No choice was saved. Run ./scribe.sh --setup again to choose how to pay.`
  - After any other failure, such as a network problem or a reached plan limit, setup still saves the choice, because the plan itself can pay. Read the reason before you rely on it.
- The model list is what the account offers. If it lacks a default model of a stage, setup prints a warning that names the model, the stage and the way out: `choose another with --summarize-model` for `gpt-6.2-sol` ([summaries and reconciliation](#summary-and-reconciliation-model)), `choose another with --judge-model` for `gpt-6.3-astra` (the debate judge), and `those requests will fail` for `gpt-6-luna` (YouTube comment filtering), which no option replaces.
- Scribe learns the account's e-mail and its model list. It cannot read the plan type or the remaining limits, so it shows neither. A sign-in that carries no e-mail is reported as `Signed in.` and shown without an account.
- If another program uses port 1455, the sign-in fails with a message that says so; close that program and run setup again.
- A sign-in that fails leaves the payment as it was, and setup goes on to prepare the media tools and the models, as described under [Prepare dependencies and models](#3-prepare-dependencies-and-models).
- On a repeat setup with a saved sign-in, setup prints the account and asks `Keep this account? [Y/n]`. Keeping it opens no browser; answering `n` signs out and signs in again, which is how you change the account.

### The credentials file

The sign-in is kept in `~/.config/scribe/chatgpt.json`: in your home folder, outside the Scribe folder and outside `.env`.

- **What it holds.** The access token, the refresh token and the ID token of the sign-in; when they were received and how long the access token lasts; the permissions granted; the account's identifier and e-mail; and two registration values, the client ID that OpenAI issued and an installation ID that Scribe generated. It holds no password.
- **Who can read it.** Only its owner: Scribe writes the file with mode `0600` and creates its folder with mode `0700`. Treat it like a password, since whoever holds the tokens can send requests on your plan. `chatgpt.json.lock` beside it lets two Scribe processes, such as the monitor and a manual run, take turns when they renew the sign-in.
- **How long a sign-in lasts.** The access token lasts one hour. Before a request, when less than five minutes of it remain, Scribe exchanges the refresh token for a new pair, so a run longer than an hour keeps working. OpenAI documents the refresh token as valid for 30 days, renewed by each such exchange: a sign-in that no run has renewed for 30 days expires. This period is OpenAI's documentation, not something Scribe measured. An online run checks the sign-in at its start, before recognition. It stops there with `No ChatGPT sign-in is saved. Run ./scribe.sh --setup to sign in.` when the file holds none, and with `ChatGPT sign-in expired. Run ./scribe.sh --setup to sign in again.` when the sign-in can no longer be renewed. When that first renewal fails only because OpenAI cannot be reached or answers with an error, the run goes on and renews again at its first text request.
- **A refused request.** When OpenAI answers a plan request with HTTP 401, Scribe renews the sign-in once, whatever its saved expiry says, and sends the request once more. Only a second refusal ends with `ChatGPT sign-in was not accepted. Run ./scribe.sh --setup to sign in again.`
- **Do not copy it.** The refresh token is single-use: every renewal replaces it. All copies of Scribe that one user runs on one computer share this file safely. A copy of the file on another machine, in a container or under another user account is a second holder of the same token: whichever side renews second presents a token that was already used. OpenAI documents such a token as unusable; Scribe then deletes its tokens and asks you to sign in again. Sign in separately wherever you run Scribe.
- **Signing out.** Choose answer 3 in setup, answer 2 with a key that is accepted, or answer 1 and decline to keep the account. Scribe asks OpenAI to revoke the refresh token, deletes the tokens from the file and prints `Signed out of ChatGPT.` If OpenAI does not confirm, it adds `OpenAI did not confirm the sign-out. To be sure, disconnect Scribe in your ChatGPT settings.` The file then keeps only the two registration values, which the next sign-in reuses. You can also disconnect Scribe in your ChatGPT settings at any time. Scribe's requests are then expected to be refused, and a run asks you to sign in again in setup; this path was not tried. Deleting the file removes the sign-in from this computer only and revokes nothing at OpenAI.
- Scribe never prints the tokens. As a safeguard, error messages, the error files and the [console logs](#console-logs) redact them as they redact the API key.

### Usage and the plan limit

- **Where to see usage.** Scribe cannot read how much of your plan is left. See and manage it at `https://chatgpt.com/settings/usage`. The report footer and the console show the tokens of plan requests and what they would cost at API rates, marked not charged.
- **How much a report uses is not known.** Nobody has yet run a whole recording or a full-size debate judge request on a plan, so there is no figure for how many reports a plan covers. What was and was not measured is in the [ChatGPT plan billing research](adr/research-chatgpt-plan-billing.md).
- **When the plan limit is reached**, the request stops, without a retry, with:

  ```text
  ChatGPT plan limit reached. Manage usage: https://chatgpt.com/settings/usage. Completed stages are saved; run the same command again later. To pay per request instead, choose the API key in ./scribe.sh --setup.
  ```

  The stages completed before it stay in the [cache](#processing-cache-and-exports). To continue, run the same command again once your plan allows it; the rerun reuses them. To continue at once, choose the API key in setup and run the same command: a stage is reused whichever way it was paid for.
- **Scribe never switches to the API key on its own**, also when `.env` holds one: that would spend money you did not choose to spend. The reason is recorded in the [design decisions](adr/0001-key-design-decisions.md#a-spent-plan-limit-never-falls-back-to-the-api-key).
- An account that may not use its plan in apps gets `This ChatGPT account cannot use its plan in apps. Choose the API key in ./scribe.sh --setup.` The pipeline's text stages retry a plan that is unavailable for a moment, as they retry other temporary errors.
- Reaching the limit was not tried against the real service. The handling above follows the error codes OpenAI documents.

### Settings in `.env`

`.env` in the Scribe folder holds the settings. Copy `.env.example` to `.env`, or let setup create it. Keep the real `.env` private. Scribe parses it as data and never executes it.

```text
OPENAI_API_KEY=your-api-key
# SCRIBE_BILLING=chatgpt-plan
# SCRIBE_SUMMARIZE_MODEL=gpt-6.2-sol:xhigh
# SCRIBE_JUDGE_MODEL=gpt-6.3-astra:max
SCRIBE_REPORT_TABS=1,3,5,10
```

The precedence is CLI option, process environment, `.env`, then the built-in default.

| Variable | Supplies | Notes |
| --- | --- | --- |
| `OPENAI_API_KEY` | The API key | Pays for text requests with `SCRIBE_BILLING=api-key`, or with no `SCRIBE_BILLING` line, and for GPT-Transcribe unless `SCRIBE_BILLING=none`. A placeholder such as `your-api-key` counts as no key. |
| `SCRIBE_BILLING` | The [billing source](#payment-and-configuration): `chatgpt-plan`, `api-key` or `none` | Written by setup; it has no CLI option. Setup replaces the first line that sets it, a commented-out one included, or appends one, and leaves the rest of the file as it was. |
| `SCRIBE_SUMMARIZE_MODEL` | `--summarize-model` | Leave it unset to get the built-in model of each stage. |
| `SCRIBE_JUDGE_MODEL` | `--judge-model` of `./scribe.sh` and of the [standalone debate judge](#standalone-debate-judge) | Selects the model only. The judge runs when `--judge` is given. |
| `SCRIBE_REPORT_TABS` | `--report-tabs` | Levels separated by commas or spaces, for example `"1, 5, 10"`. A single value gives one Summary level beside Transcript. |

- Invalid configured tabs are an error unless a valid CLI value overrides them.
- The legacy `transcript` token is still accepted. Alone, it gives a report with just the Transcript menu.
- No billing source is needed to skip completed recordings or to run offline.
- Requests paid with the API key are billed to your OpenAI API account, and a ChatGPT subscription does not cover them. Requests paid with the ChatGPT plan count against that plan's limits and are not billed to the API account.

## Debate judge in the pipeline

`--judge` adds a debate assessment to a recording. Besides the log and the summary, Scribe writes `meeting.judge.html`: the same evidence-linked report the [standalone judge](#standalone-debate-judge) produces. It is a separate page because its score tables need more width than the summary. The summary gets a **Debate judge** link next to its menus.

```bash
./scribe.sh -f "meeting.mkv" --judge
./scribe.sh -f "meeting.mkv" --judge --judge-model gpt-6.3-astra:high
```

**What runs.** The judge reads the internal final transcript, the text the summary uses, and never an edited `.log.md`. It is one Responses API request with the hosted search tool, sent after the summary stages and before the summary is written. On a long recording at the default `xhigh` effort it can take many minutes. Its tokens and estimated cost, with the fee of its web searches, appear as **Debate judge** in the summary's cost breakdown. The judge report ends with the [same figures](#standalone-debate-judge) for the judgment alone.

**Requirements.** The judge needs speaker-labelled turns and a [billing source](#payment-and-configuration), so `--judge` is rejected with `--transcription-model gpt-transcribe-online` and with `--offline`. Its two Python packages are installed on the first `--judge` run, or ahead of time with `./scribe.sh --setup --judge`.

**Model.** `--judge-model MODEL[:EFFORT]`, then `SCRIBE_JUDGE_MODEL`, then the built-in `gpt-6.3-astra:max`. A bare model ID uses `medium`. `--summarize-model` does not affect the judge.

**Failure and retry.** A failed judgment does not cancel the other results. Scribe saves the log and the summary without the link, records the error in `meeting.summary.err` and reports the recording as failed. Repeat the same command to retry: only the judge runs.

**Completed recordings.** On a recording that already has its log and summary, `--judge` adds `meeting.judge.html` and changes neither file. Run `--summary-only` afterwards to add the link to the summary, or pass `--summary-only --judge` to do both in one run. A recording with all three files is skipped, even when the judging method has changed since that report was written.

**Protection.** If `meeting.judge.html` exists and is not this recording's judge report, the judge stops and leaves it in place; `--force` replaces it and keeps a backup. When the transcript is replaced, the report on the previous transcript is backed up and removed, so a stale judgment never sits beside a new log. `--force` on an unchanged transcript reuses the saved judgment.

**Working on the judgment afterwards.** Each run prints its case directory, `data/.cache/<source-sha256>/judge/<id>/`. There is one case per transcript, model, effort and judging algorithm, so repeating a run costs nothing and a different model gets its own judgment. Pass the directory to the standalone commands to revise or re-render the published report:

```bash
./judge.sh revise --cache "data/.cache/<source-sha256>/judge/<id>" --html "data/meeting.judge.html" \
  --edit verdict.lead --instructions "Summarize the existing ruling in two sentences."
```

For a report language other than the detected one, an excerpt, or research without web search, run `./judge.sh research` on the log.

## Standalone debate judge

`./judge.sh` turns an existing speaker-labelled transcript into an evidence-linked debate report, with no transcription or audio processing. It saves its research as JSON in a cache directory, and rendering rebuilds the HTML from that cache offline. The [rubric case examples](examples/judge-rubric/) show what it produces for tiny disputes with known answers, next to the grades each case expects.

The launcher uses the Python environment prepared by `./scribe.sh --setup` and installs the two judge dependencies on its first run. Without the speech models, any Python 3.12 or 3.13 environment with [src/judge/requirements.txt](../src/judge/requirements.txt) installed can run `python3 src/judge` with the same arguments.

```bash
./judge.sh research --log talk.log.md --cache data/judgments/talk --html data/judgments/review.html
./judge.sh render --cache data/judgments/talk --html data/judgments/review.html
./judge.sh revise --cache data/judgments/talk --edit verdict.lead \
  --instructions "Summarize the existing ruling in two sentences."
```

| Command | What it does | API use |
| --- | --- | --- |
| `research` | Judges the `--log` transcript and saves a complete case in `--cache`. | One Responses API request, paid by the [billing source](#payment-and-configuration); the hosted search tool can consult several sources inside it. `--no-search` confines the investigation to the supplied evidence and to settled common knowledge, which the report labels as facts no source was consulted for. |
| `revise` | Rewrites the selected fields of the case in `--cache`. Keeps the original evidence cutoff and the judgment it replaced. | One request with search disabled. |
| `render` | Regenerates the section files and `report.html` from the case in `--cache`. | None. Works with the transcript file removed and no billing source set up. |
| `show` | Prints parts of the case in `--cache` as plain text and writes nothing. | None. |

**Reading a judgment in the console.** `show` prints grades, weighted totals and token usage by default. Selectors limit or extend the output:

- `--grades`: grades per issue and speaker; a dash is a grade that cannot be given, as in the report. An issue the speakers agreed on prints `agreed` with its agreement ID in place of grades.
- `--totals`: weighted points per axis, counted by the same code as the report's scoreboard.
- `--usage`: the returned token usage of each run and of all runs together.
- `--turns 430-445` (or `--turns 12`): those transcript turns with their timestamps and speakers.
- `--compare DIR`: the grades and totals that differ from another case. Issues pair by ID and speakers by name, so the command also names an issue ID that asks different questions in the two cases.

```bash
./judge.sh show --cache data/judgments/talk --turns 430-445
./judge.sh show --cache data/comparison/judge-rubric/new/03-valid-from-false-premise \
  --compare data/comparison/judge-rubric/old/03-valid-from-false-premise
```

**Input.** The judge accepts Scribe's timestamped, speaker-labelled transcript export. To judge an excerpt, select complete turns, keep their original timestamps and put an `Excerpt:` line describing the selection in the transcript header. The report then numbers citations within the excerpt and labels the recording's duration separately.

**Output.** Every command takes `--cache DIR` and rebuilds `report.html` inside it. `--html FILE` also writes the same self-contained report to a file of your choice; an existing file is replaced only when it is an earlier report on the same transcript. `research` starts a new directory or continues its own case, and refuses a directory that holds other files. Relative paths are resolved from the caller's directory.

**Instructions.** Both online commands send one instruction document, [algorithm.md](../src/judge/prompts/algorithm.md), and the [response schema](../src/judge/report.schema.json), and get back one complete analysis object. The [framework](specs/judge-framework-2.3.md) is a reference document for people.

**Web sources.** `research` compares each cited web URL with the request's search trace by host and path. A source it does not find there is listed in a console warning and marked in red in the report's source table; the report is published all the same, so check such a link yourself. In the report text, a citation of a registered source becomes its `SRC` ID when the two URLs are equal up to the `#fragment`. A citation of any other page stays a plain link to that page.

**Language.** Reports are written in English or Russian.

- `research` picks the language whose script, Latin for English or Cyrillic for Russian, holds at least 51% of the letters spoken in the turns, and prints its choice.
- When neither script reaches 51%, it stops before calling the API and asks for `--language en` or `--language ru`.
- An explicit `--language` overrides detection, for example for a Russian report on an English debate.
- Detection reads the script only: a transcript in another Latin-script language is treated as English, and one in another Cyrillic-script language as Russian.
- `render` and `revise` use the language saved in the case.

`--assessed-on YYYY-MM-DD` sets the research cutoff. The default is the local date of the first run.

**Model.** Both online commands take `--judge-model MODEL[:EFFORT]`, the same option as in `./scribe.sh`:

```bash
./judge.sh research --log talk.log.md --cache data/judgments/talk --judge-model gpt-6.3-astra:max
./judge.sh revise --cache data/judgments/talk --edit verdict.lead --instructions "Shorten." --judge-model gpt-6.3-astra:low
```

- The default for both commands is `gpt-6.3-astra:max`. The precedence is `--judge-model`, `SCRIBE_JUDGE_MODEL` in the process environment, the same variable in `.env`, then the default. `none` is an error: the judge always needs a model.
- For a cheaper editorial pass, give `revise` a lower effort, for example `--judge-model gpt-6.3-astra:low`.
- `--max-output-tokens` defaults to the model's output limit. If a limit truncates the response, the run fails before publication.

**Repeating a command.**

- Repeating `research` on its cache reuses the saved result, also after revisions: the revised judgment stays in place. Repeating the latest `revise` command reuses its result too.
- The model and effort are part of each request. `research` with another selection on an existing cache stops and reports a different judgment; `revise` with another selection requests a new revision.
- Cases researched with an earlier default need its selection to repeat: `--judge-model gpt-6.2-astra:xhigh`, or `gpt-6.2-astra:high` for older cases. To reuse a revision made with an earlier default, pass the selection that revision recorded, for example `--judge-model gpt-6.2-astra:low`.
- A different transcript or research request needs a new cache directory. `render` and `revise` work on any case.

**Recovery.** If local validation or rendering fails after a complete API response, the judge keeps the response in `.response.json` inside the cache. Repeating the same command replays validation and rendering with no new request, and successful publication removes the file. While it exists, a different online command on that cache stops before calling the API. To request a fresh answer after an attribution or source error, delete `.response.json` and repeat the command, or use a new cache directory.

**Cost.** The report ends with an **API usage** block for the judgment alone: the requests saved in the case, which are the research and every revision. No other Scribe stage is counted.

- The first line gives the requests, the input and output tokens, the web searches and the estimated USD total. **Cost breakdown** opens one row per request with its model and reasoning effort, the tokens written to and read from the prompt cache, the reasoning tokens and the web search calls.
- The estimate is made when the report is rendered, from the usage each response returned and the rates in [api-pricing.json](../src/resources/api-pricing.json). The block names the date the rates were checked. Rendering a case again after the rates change gives the estimate at the new rates.
- A web search has a fee per call, and what it read is billed as input tokens. Every search call the response lists is counted.
- A request paid by a ChatGPT subscription is priced as an API-key request with the same usage would be, in italics, marked **not charged** and **at API rates**; the column then reads **At API rates** when the plan paid every request. The estimated total covers the requests paid with the API key only: a judgment with both names the plan's amount beside that total and never adds it. A plan request on a model without an API rate shows **ChatGPT plan** with the tag.
- A request whose model or service tier has no rate, or that returned no usage, shows **Unavailable**, and the total becomes a partial estimate. A request that failed before its answer was saved is not in the case and not in the block.

**Revision scope.** Repeat `--edit` to select more fields.

- Select `heading`, `verdict`, `scores`, `agreed`, `questions`, `claims`, `arguments`, `sources`, `derivations`, `limits` or `resolution` to revise their editable prose.
- Use a specific field such as `verdict.lead`, `CLAIM3.limitation`, `ARG2.reply` or `ISSUE1.would_resolve` for a narrow change. `--edit agreed` or an agreement ID such as `--edit AGR1` opens only the judge's finding on agreements.
- Source findings, claim verification statuses, quotations, identifiers and weights are frozen, and so are an agreement's kind, wording, speakers, turns and status.
- To reconsider a position score against the existing evidence, name it explicitly, for example `--edit POS1.scores.CORR`. This also opens the issue ruling, that axis's interpretation, the verdict and the coverage notes. Totals are recalculated locally. A position on an agreed issue has no grade to reconsider.
- A question that needs new evidence belongs in a new research case, and so does deciding again whether something was agreed.

**Revision history.** A revision replaces `report.json`. The judgment it replaced stays in `revisions/` as `NNNN-<digest>.json`, where `NNNN` counts the runs that judgment contains, so `0001-…` is the original research. To return to an earlier judgment, copy its file over `report.json` and run `render`. Without the kept file, a repeated `revise` command requests a new revision.

**Files.**

- `report.json` is the editable master: the analysis, the transcript, the algorithm, their SHA-256 digests, the assessment date and the run history with API receipts. To make a manual correction survive renders, edit this file.
- The fourteen `sections/*.json` files are views derived from the master.
- The HTML includes every turn of the supplied transcript with the cited turns and quoted words marked, clickable record IDs and all the styles it needs to open locally. It names the methodology version; the methodology text stays in `report.json`.
- `.judge.lock` serializes commands that use the same cache.
- The report shell, labels, section templates and styles live under [src/judge](../src/judge).
- Keep the cache private, like the original transcript.

## Command-line options

The [README option table](../README.md#options) lists every option.
`--transcribe-only` and `--summary-only` cannot be combined. Long options must be written in full.
There is no option for signing in or out of ChatGPT and none for the billing source: `--setup` asks, and `SCRIBE_BILLING` [holds the answer](#payment-and-configuration).

Exit codes: `0` for success or skipped inputs, `1` when a recording failed, `2` for input or configuration errors, and `130` after an interruption.

For the reasons behind the design, see the [key design decisions](adr/0001-key-design-decisions.md) and the [debate judge design decisions](adr/0002-debate-judge-decisions.md).

## License

Scribe's source code is licensed under the MIT License; see [LICENSE](../LICENSE).
Third-party libraries and downloaded models retain their respective licenses.
Nemotron 3 weights use [OpenMDW-1.1](https://huggingface.co/nvidia/Nemotron-3-Diarization);
the [NeMo-Speech.cpp runtime](https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.3.0)
includes Apache-2.0 code and bundled third-party notices retained during setup.
[TDL](https://github.com/iyear/tdl), a separate program downloaded only for Telegram videos that
need a sign-in, is licensed under AGPL-3.0.
The judge report embeds three [Tabler Icons](https://tabler.io/icons) under the
[MIT License](../src/judge/sections/scores/icons/LICENSE).
