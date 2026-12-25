# Telegram video download

Specification, implemented ([#57](https://github.com/Igx22/scribe/issues/57)–[#62](https://github.com/Igx22/scribe/issues/62)), tracked in [#56](https://github.com/Igx22/scribe/issues/56). The owner accepted it on 2026-12-25 without the remaining live checks; what nobody has tried yet is listed under [Not checked yet](#not-checked-yet).

## Problem Statement

Many talks, interviews and streams are published only on Telegram, some of them in private channels. Scribe can take a YouTube link, but it knows nothing about Telegram. Today the user has to install a separate downloader, learn its commands, sign in there, find the downloaded file and pass it to `./scribe.sh -f`.

The user wants to give Scribe a Telegram link and get either the finished report or just the video file, without installing or operating another program.

## Solution

Scribe gets two new source options. Both take the link of one Telegram post that holds a video.

| Option | What the user gets |
| --- | --- |
| `--tg-video URL` | Scribe downloads the video and processes it like any other recording: transcript, summary, report, and the debate judge when asked. |
| `--tg-video-download URL` | Scribe downloads the video, checks it, prints where it is and stops. There is no recognition, no OpenAI request and no report. |

```bash
./scribe.sh --tg-video "https://t.me/CHANNEL/123"
./scribe.sh --tg-video-download "https://t.me/c/CHANNEL_ID/123"
```

The launcher window offers the same two choices on a new **Telegram** tab beside **File** and **YouTube**: a field for the link and a **Download only** checkbox.

The downloading is done by [TDL](https://github.com/iyear/tdl), an open-source Telegram downloader written in Go. Scribe fetches a pinned TDL release by itself when it first needs it and runs it as a separate program. The user never installs or calls TDL.

Scribe asks the user to sign in to Telegram only when it has to:

1. If this installation is already signed in, Scribe downloads the video with TDL.
2. If it is not signed in and the post is public, Scribe first tries to download the video anonymously from Telegram's public web page.
3. If Telegram no longer accepts the saved sign-in, Scribe goes on as if it were not signed in, so a public post may still need no new one.
4. If the web page does not offer the file, or the post is in a private channel, Scribe explains why it needs a sign-in, shows a QR code in the terminal and then downloads the video. The sign-in is saved, so this happens once.

The user has to know one limit in advance: **a public channel does not guarantee a download without a sign-in.** Telegram's public web page offers only small files. For larger videos it shows "Media is too big", without a link to the file.

<a id="d001"></a>
**D001. How Scribe obtains a Telegram video**

```plantuml
@startuml
actor User
participant Scribe
participant "Telegram\npublic web page" as Web
participant TDL
participant "Telegram API" as API

User -> Scribe : --tg-video URL or\n--tg-video-download URL
group#DBEAFE #EFF6FF Telegram video additions
  Scribe -> Scribe : validate the link, lock the post,\nlook for a verified earlier download
  alt no earlier download
    opt a sign-in is saved
      Scribe -> TDL : download one post
      TDL --> Scribe : video, or the session was rejected
    end
    opt still no file and the post is public
      Scribe -> Web : anonymous request (yt-dlp)
      Web --> Scribe : small video file, or no file
    end
    opt still no file
      opt TDL is not installed
        Scribe -> Scribe : download the pinned TDL release,\ncheck its SHA-256, install it
      end
      opt no other run has signed in meanwhile
        Scribe -> User : explain the access, show the QR code
        User -> API : approve in the Telegram app
        API --> TDL : session, saved for later runs
        Scribe -> TDL : list the chats
        TDL -> API : read the chats
        API --> TDL : access keys of the channels
        TDL --> Scribe : exit code; the list is discarded
      end
      Scribe -> TDL : download one post into a scratch folder
      TDL -> API : read the post and its file
      API --> TDL : video
      TDL --> Scribe : output, log, exit code and file
    end
    Scribe -> Scribe : verify the video, publish it\nto the output folder
  end
end
alt --tg-video
  Scribe -> Scribe : ordinary recording pipeline
  Scribe --> User : transcript and report
else --tg-video-download
  Scribe --> User : file path and the command\nthat processes it later
end
@enduml
```

## User Stories

### Downloading and processing

1. As a Scribe user, I want to pass a Telegram post link with `--tg-video`, so that I get a transcript and a report without handling the file myself.
2. As a Scribe user, I want `--tg-video` to accept the same processing options as `--youtube` (models, report tabs, the judge, transcribe only), so that I do not learn a second set of rules.
3. As a Scribe user, I want the report to open in my browser after a successful `--tg-video` run, so that it behaves like `-f` and `--youtube`.
4. As a Scribe user, I want a failed recognition or report to leave the downloaded video in place, so that I do not download it again.
5. As a Scribe user, I want a repeated `--tg-video` run to skip a recording that is already complete, so that I do not pay twice.

### Downloading only

6. As a Scribe user, I want `--tg-video-download` to stop after saving the video, so that no processing starts when I need only the file.
7. As a Scribe user, I want `--tg-video-download` to work without an OpenAI key, a ChatGPT sign-in or local speech models, so that downloading a video never depends on them.
8. As a Scribe user, I want `--tg-video-download` to print the file path and a ready command for processing it, so that I can continue later by copying one line.
9. As a Scribe user, I want an error when I combine `--tg-video-download` with a processing option such as `--judge`, so that I am not left waiting for a report that will never come.
10. As a Scribe user, I want `--tg-video` to reuse a video I saved earlier with `--tg-video-download`, so that changing my mind does not cost a second download.
11. As a Scribe user, I want to choose the folder with `--output-dir` in both modes, so that videos land where I keep them.

### Public and private channels

12. As a user without a saved Telegram sign-in, I want a small public video to download without signing in, so that I do not grant account access when it is not needed.
13. As a user without a saved Telegram sign-in, I want Scribe to say why a public video needs a sign-in, so that the request does not look arbitrary.
14. As a member of a private channel, I want to download a video from it by its post link, so that private talks can be processed like public ones.
15. As a user who is not a member of a private channel, I want a message saying that my account has no access, so that I know the problem is not in Scribe.
16. As a user who pastes an invitation link instead of a post link, I want a hint about which link is needed and how to copy it, so that I can fix it at once.
17. As a user, I want a link to one post of an album to download exactly that post's video, so that I do not get files I did not ask for.

### Signing in

18. As a first-time user, I want to sign in by scanning a QR code with my phone, so that I do not type a phone number.
19. As a user with two-step verification, I want to enter my Telegram password when Telegram asks for it, so that protected accounts work too.
20. As a user, I want to be told before the QR code appears that the session gives full access to my Telegram account and where it is stored, so that I can decide knowingly.
21. As a signed-in user, I want later runs to go without a sign-in, so that the feature stays convenient.
22. As a user whose session was ended in Telegram, I want Scribe to offer a new sign-in, so that I do not have to repair files by hand.
23. As a user who runs Scribe without a terminal, I want a clear error instead of a hang when a sign-in is needed, so that scripts fail quickly.
24. As a user, I want to know how to sign out, so that I can withdraw the access.

### The TDL program

25. As a user, I want Scribe to fetch TDL itself when it is first needed, so that I do not install anything.
26. As a user who never uses Telegram, I want Scribe never to download TDL, so that setup stays as it is.
27. As a security-minded user, I want Scribe to check the downloaded program against a checksum stored in Scribe's code, so that a replaced file is never run.
28. As a user who already has TDL installed, I want Scribe to leave my copy, its settings and its session alone, so that my own setup is unaffected.
29. As a Linux user, I want both options to work the same as on macOS, so that the documentation applies to me.

### Safety and clarity

30. As a user, I want the session files to be readable only by me, so that another account on the computer cannot take over my Telegram.
31. As a user, I want the QR code, my password, my account name and chat names kept out of Scribe's console logs, so that I can share a log.
32. As a user, I want an interrupted or damaged download never to appear in the output folder as a finished video, so that I can trust what is there.
33. As a user, I want existing files in the output folder never to be overwritten, so that I lose nothing.
34. As a user downloading a large video, I want to see the progress, so that I know the run is alive.
35. As a user starting two Telegram downloads at once, I want the second to wait and say so, so that neither fails.
36. As a user who combines a Telegram option with `--offline`, I want an immediate error, so that offline mode never touches the network.
37. As a user, I want both options described in the usage guide, so that I can find out how they behave without reading the code.

### The launcher window

38. As a user of the launcher window, I want a Telegram tab where I paste a post link, so that I do not have to use the command line.
39. As a user of the launcher window, I want a **Download only** checkbox, so that I can save a video without processing it.
40. As a user who ticked **Download only**, I want the options and notes about processing to switch off, so that I can see that nothing will be transcribed or paid for.
41. As a user of the launcher window, I want to see whether Telegram is signed in before I press Run, so that a QR code in the terminal does not surprise me.
42. As a user who pastes a wrong link, I want the hint in the window itself, so that I can correct it before a terminal opens.

## Implementation Decisions

### Command line

- `--tg-video` and `--tg-video-download` join `-f`, `--youtube` and `--monitor-dir` in the mutually exclusive group of sources. Each takes exactly one URL. Abbreviated options are already disabled, so the common beginning of the two names is not ambiguous.
- `--tg-video` follows the rules of `--youtube` for every processing option. With `--summary-only` it needs an earlier verified download and downloads nothing.
- `--tg-video-download` accepts only `--output-dir`. Any other option set on the command line is an error that names it. Silently ignoring `--judge` would mislead the user. Defaults that come from `.env` are not errors.
- Neither option can be combined with `--offline`, `--setup`, `--show-prompt` or `--ui`. The cookie options remain for YouTube only. The launcher script checks `--offline` before it prepares the environment, as it does for `--youtube`, so it must recognise both new options, also in the `--option=value` form.
- `--tg-video-download` does not print the billing line, resolve a billing source or prepare speech models.

### Links

- Accepted forms, all with `https://t.me/`: `CHANNEL/POST`, `CHANNEL/TOPIC/POST`, `c/ID/POST` and `c/ID/TOPIC/POST`. Extra query parameters such as `single` and `thread` are ignored.
- A link with `comment` is rejected: it points to a video in the discussion under the post, and ignoring the parameter would download a different video.
- Invitation links, links to a channel without a post number and `tg://` links are rejected with an explanation of how to copy a post link in Telegram.
- The identity of a post is its channel and its post number. Channel names are compared without regard to case. The topic number is not part of the identity.

### Obtaining the video

- A new sibling module owns everything about Telegram: link validation, installing TDL, the session, the two download routes and their messages. The entry point and the recording pipeline call it as they call the YouTube code.
- Verification, publishing without overwriting, the per-video lock, the saved record with the file hash, and the reuse of a verified file already exist for YouTube. They are generalised and shared instead of being copied. The on-disk format and names of existing YouTube downloads must not change.
- Telegram records live in `.scribe-telegram` inside the output folder, beside the existing `.scribe-youtube`.
- The published name is the video's title or original file name followed by the post identity in square brackets, cleaned by the same rules as YouTube names.
- TDL writes the original file name into the name of its scratch file, which may have 255 bytes. A name of up to 240 bytes stays whole. A longer one is cut to 60 characters and loses its extension with the rest, so no part of the extension reaches the title. TDL puts `!` in place of characters that file names cannot hold, such as `/` and `:`. Scribe keeps the `!`, because it cannot tell it from one the sender wrote.
- Both options apply the same check as YouTube: a readable MKV, MP4 or WebM file with picture and sound. A video without sound or in another container is reported as unsupported.
- `--tg-video` passes the video to the ordinary pipeline as a local recording. The report has no Telegram link, no post text and no comments in this version.

### Anonymous route

- It uses the Telegram extractor of the yt-dlp version that Scribe already installs, limited to that extractor.
- An empty extractor result means "not available anonymously" and leads to the sign-in. A network error is reported as a network error and never leads to a sign-in request.
- The route is skipped while a saved session works: TDL also handles posts the web page does not offer. After Telegram rejected the session, a public post takes this route like one without a session.

### TDL as a separate program

- Scribe starts the released TDL binary as a child process. It is not forked, vendored, compiled or used as a library. TDL is licensed under AGPL-3.0 and Scribe under MIT; keeping TDL a separate program that Scribe neither contains nor redistributes is meant to keep the two licences apart. This is our reading, not legal advice.
- The version is pinned in the code together with one SHA-256 per supported platform. The first version is `v0.20.4`. The values below are the digests GitHub reported for the release files on 2026-12-25:

  | Platform | Release file | SHA-256 |
  | --- | --- | --- |
  | macOS, Apple Silicon | `tdl_MacOS_arm64.tar.gz` | `7ea79e68c3f46a5dccdbd0356220a3a689cc00d715fbce9dcabde7f18bb99365` |
  | Linux x86_64 | `tdl_Linux_64bit.tar.gz` | `be251adca3ff96c14fd0417f179e9ff119b8073ed3b3c0ac6fe43ec05ebbda77` |

- TDL is downloaded from the project's GitHub release page, about 14 MB, only when a Telegram download needs it. `--setup` does not fetch it. The archive is checked before it is unpacked, only the program file is taken from it, and it is installed under the application's `data/` folder in one atomic step.
- Scribe always uses its own copy, even when TDL is installed on the system. One pinned version means one tested behaviour. This differs from FFmpeg on purpose: Scribe depends on the text TDL prints, which can change between versions.
- TDL runs without an attached terminal, with its question about resuming turned off, for one post, into a new scratch folder. Every attempt starts from the beginning.
- TDL gets only the environment variables it needs. Scribe's own hold API keys, and `TDL_STORAGE` or `TDL_NS` would lead TDL to another session. `TDL_PROXY` is passed on, because TDL ignores the usual proxy variables.
- **The exit code alone does not prove success.** [TDL exits with 0](research-telegram-tdl.md#results-that-cannot-be-taken-at-face-value) for a deleted post, for a post without media and after an interrupt, which can leave an incomplete file under its final name. Success means all of these: exit code 0, no signal from Scribe, a line in the output that reports the end of the transfer, no download error in the log of this run, and exactly one finished file in the scratch folder, which then passes Scribe's check.
- Scribe follows TDL's log while TDL runs. After an error inside the file TDL would wait forever, so Scribe stops it, deletes the scratch folder and names the cause from the log.
- Ctrl+C, SIGTERM and SIGHUP, which a closed terminal window sends, end Scribe only after it has stopped TDL and deleted the scratch folder, in the sign-in and the chat list too. Further signals do not cut this cleanup short. The exit status stays the same as in the rest of Scribe, where SIGTERM and SIGHUP end the run at once, and a run started with `nohup` still ignores SIGHUP. SIGKILL cannot be handled: the next run for the same post deletes the scratch folder that such a run left.
- TDL redraws a coloured progress bar several times a second. Scribe reads the output, shows its own progress lines at its usual interval and never forwards the raw text, because it contains chat names. If the progress cannot be parsed, Scribe reports the elapsed time only.
- TDL reconnects without a time limit, and Scribe ends a download when for 10 minutes neither the number of received bytes in TDL's output has changed nor the file in the scratch folder has grown. A download whose output cannot be parsed is therefore not taken for a stalled one. TDL does not say when Telegram asks to wait, so this message names both possible causes: Telegram may be limiting requests, or the connection may be down.
- Failures are sorted into a short list with one message each: not signed in, no access to the channel, no such channel, post deleted or without a video, no data for 10 minutes, network, disk, anything else. The last message names the location of TDL's own log.
- A photo, a voice recording or another file that is not a video gets the message for a post without a video. Voice recordings (`.m4a`) and photos (`.heic`) can use the container of MP4, so Scribe looks for a video track in it. A video without sound has one and keeps its own message.

### Session

- The session is stored in the user's configuration folder, in its own folder beside the saved ChatGPT sign-in, not under `data/`. A copy of the Scribe folder is meant to be a working installation, and copying it must not hand over a Telegram account.
- TDL keeps its files under the home folder, so Scribe starts it with that private folder as its home. Scribe never reads or changes the user's own `~/.tdl`.
- TDL creates its session file readable by everyone. Scribe therefore creates the folder for the owner only, starts TDL with a restrictive file mask and corrects the permissions after each run.
- TDL's files look the same with and without a sign-in, so Scribe keeps a marker file of its own in the session folder. A session counts as saved only while the marker exists. Scribe removes it before every sign-in, because TDL overwrites the old session as soon as it connects, and when Telegram rejects the session.
- TDL exits with 0 after a cancelled sign-in too. Scribe writes the marker only after a following request, `tdl chat ls`, was accepted. The same request gives TDL the access keys without which it cannot open links to private channels. Scribe discards the list unread and tells the user about it before the QR code appears.
- When TDL cannot find a private channel, Scribe has it list the chats once more and repeats the download once, because the user may have joined the channel after the sign-in. Then it reports that the account has no access.
- The sign-in talks directly to the controlling terminal instead of Scribe's standard output, because Scribe copies its output to a log file. The log receives one line saying that the sign-in succeeded or failed, without the account name.
- The QR code renews itself until the user scans it or presses Ctrl+C, and Scribe says so. Ctrl+C means a cancelled sign-in, whatever TDL's exit code is. Scribe restores the terminal settings after every sign-in, because TDL stopped at the password question leaves the terminal without echo.
- Without a terminal, or in the background, a required sign-in is an error that names the command to run in a terminal.
- If Telegram rejects the saved session, Scribe goes on as if it were not signed in. For a public post it says so and tries the anonymous web page first; only if the page does not offer the video does it ask for a sign-in. For a private post it asks at once. A run asks for at most one sign-in and never tries the web page twice.
- Only one process can use the session at a time, so Scribe takes one lock for the whole session. A second run waits and says so. After the wait it uses the sign-in that the first run saved. The lock is held only while TDL is needed: the public web page, a saved video and the processing of a video do not wait for it. After the web page Scribe takes the lock again and first looks whether another run has signed in meanwhile.

### The launcher window

The owner approved this layout from an interactive mockup on 2026-12-25. The picture shows three states of the Telegram tab: before the first sign-in, with **Download only** ticked, and after Run with an invitation link.

![Mockup of the launcher window with the Telegram tab in three states: not signed in, download only, and a hint about a wrong link](telegram-launcher-tab.png)

- The switch at the top gets a third tab, **Telegram**, after File and YouTube. The window keeps its size, its shared options and its buttons.
- The tab holds, from top to bottom:
  - a link field with the placeholder `https://t.me/CHANNEL/123`. An address without `https://` is accepted, as on the YouTube tab;
  - a checkbox **Download only** with the note "Save the video without a transcript or report". Unlike the other checkboxes, it starts checked each time: the owner asked for this on 2026-12-25, after approving the mockup above;
  - one line about the sign-in: "Signed in to Telegram" or "Not signed in · a QR code may appear in the terminal".
- The sign-in line only tells whether a saved session exists. The window makes no network request, does not start TDL and cannot tell whether the session still works.
- While **Download only** is ticked on the Telegram tab, **Run AI judge** is unticked and disabled, the line about the billing source and the notice about downloading speech models are hidden, and the button **Run** reads **Download**. The other tabs are not affected.
- Run checks the link by the same rules as the command line and shows one hint under the form: "Enter a Telegram post link first.", "This is an invitation. Copy the link of a post instead." or "That doesn't look like a Telegram post link."
- The window still only builds a `scribe.sh` command and starts it in a console window. Without **Download only** the command uses `--tg-video`, with it `--tg-video-download`. The QR code and the password question appear in that console window: showing them in the launcher would make it run TDL and handle the Telegram password itself.
- `--ui` does not take a Telegram link in this version. Only the Finder and Services items fill in a source, and neither offers Telegram.

### Documentation

- The usage guide's section on the launcher window describes the Telegram tab, and README's description of the window names three tabs. The glossary entry **Launcher window** mentions a Telegram link.
- The usage guide gets a section "Download one Telegram video" after the YouTube section. It contains:
  - what each of the two options does, with an example of each, and when to choose which;
  - which links are accepted and how to copy a post link in Telegram;
  - when a sign-in is needed, including the size limit for public channels;
  - the sign-in steps, what the session gives access to, where it is stored and how to sign out: end the session in Telegram's list of devices, where it should appear as Telegram Desktop, then delete the folder;
  - that Telegram watches accounts used through unofficial clients, with a link to [its statement](https://core.telegram.org/api/obtaining_api_id);
  - the known limits and what to do about each error.
- The usage guide's sections on offline mode, outputs and console logs mention the new options where they list sources.
- README gets a quick-start example, two rows in the options table and a TDL row in the table of media components.
- The glossary extends **Recording** to a downloaded Telegram video and adds **Telegram post** and **Telegram session**. The existing term **Sign-in** means the ChatGPT approval only, so the documentation says "Telegram sign-in".
- ADR 0001 gets two entries: TDL as a pinned separate program, and the Telegram session outside `data/`.
- The code map gets an entry for the files that change together.

## Testing Decisions

- A good test here checks what the user can observe: the exit code, the files in the output folder, the messages and whether processing started. It does not check which internal function was called.
- **One seam:** tests call the command-line entry point with real arguments. The outside programs are replaced where Scribe meets them. A small stand-in script takes the place of the TDL binary and is started as a real child process, so the arguments, environment, file permissions, output parsing and exit codes are all exercised. yt-dlp is replaced at its public class, as existing tests do. The step that processes one recording is replaced as in the YouTube tests, so no model or API is used.
- The stand-in TDL plays these cases: success, success without a file, a rejected session, no access, a private link that works only after the chats were listed, a stall, a partial file, a silent wait in each command, a file that grows while the output is unreadable, an endless wait after an error inside the file with an incomplete file under its final name, unreadable output, and exit code 0 after an interrupt. The time limits can be shortened in tests.
- Behaviour to cover:
  - `--tg-video` processes and opens the report; `--tg-video-download` does neither and works with no billing source;
  - each invalid combination of options fails before any network access;
  - each accepted and rejected form of link;
  - the order of the routes: saved session, anonymous, sign-in, also after a rejected session;
  - a kill, a closed terminal window and a repeated Ctrl+C in a download, in the chat list and in the sign-in, checked on Scribe as a process of its own;
  - the reuse of one download by both options, also after the file was renamed, and a new download when the file is damaged;
  - no unfinished file in the output folder and no overwritten file;
  - permissions of the session folder and files;
  - no chat name, account name or QR code in the console log;
  - a wrong checksum: nothing is unpacked or started;
  - an unchanged record format and reuse for YouTube downloads made before this change.
- The launcher window keeps its existing seam: tests send the page's choice to the object the page calls and check the hint or the `scribe.sh` arguments. They cover both Telegram commands, each hint, a choice with both **Download only** and the judge, and the sign-in line with and without a saved session. The page itself is checked in a browser in both themes, on all three tabs.
- The shared test setup must make it impossible for a test to reach the real session, the user's `~/.tdl`, the real terminal or the TDL release page. It already does this for the launcher and the ChatGPT sign-in.
- Prior art: the YouTube download tests in the media input test file, the isolation in the test package's setup, and the console log tests.
- Live checks. They need the owner's Telegram account, so the owner runs them or approves each one. They were planned as the condition for closing the issue; the owner waived the ones still missing on 2026-12-25 and reports problems as they appear in use:
  - the TDL release file starts on macOS after Scribe downloaded it, and on Linux;
  - the first sign-in with a QR code and a two-step verification password, started through `./scribe.sh`;
  - a video from a private channel, a public video that the web page does not offer, and a small public video without a session;
  - one complete `--tg-video` run on a short recording.

## Tickets

The work is split into six tickets under [#56](https://github.com/Igx22/scribe/issues/56). The issues only name the result; the acceptance criteria are here. Every ticket also brings its own tests, usage guide text, README changes and glossary, ADR or code map entries, as described above.

A ticked box is confirmed in the code and by tests, in which a stand-in plays TDL and made-up pages play Telegram's; the launcher page was also checked in a browser. A box that only a live check can prove stays open and says so.

### Share the verified download code: [#57](https://github.com/Igx22/scribe/issues/57)

Blocked by nothing.

- [x] Verification, publishing without overwriting, the per-video lock, the saved record and the reuse of a file can serve a source other than YouTube.
- [x] YouTube downloads made before this change are still reused; their record format and file names are unchanged.
- [x] The existing YouTube tests pass without a change in what they expect.

### `--tg-video-download` without a sign-in: [#58](https://github.com/Igx22/scribe/issues/58)

Blocked by [#57](https://github.com/Igx22/scribe/issues/57).

- [x] A small public video is saved, checked and named by the rules above. Scribe prints its path and the command that processes it.
- [x] The run needs no billing source and no speech models, and sends no OpenAI request.
- [x] A repeated run reuses the file, also after it was renamed.
- [x] Every rejected link and every invalid combination of options fails with its own message before any network access.
- [x] When the web page does not offer the file, or the channel is private, Scribe says that this video needs a Telegram sign-in, which is not supported yet. A network error is reported as a network error. ([#60](https://github.com/Igx22/scribe/issues/60) replaced "is not supported yet" with the sign-in itself; without a terminal the message names the command to run in one.)

### `--tg-video`: [#59](https://github.com/Igx22/scribe/issues/59)

Blocked by [#58](https://github.com/Igx22/scribe/issues/58).

- [x] The video goes through the ordinary pipeline, and the reports open after a successful run.
- [x] The processing options work as they do with `--youtube`, including `--judge` and `--summary-only`.
- [x] A video saved with `--tg-video-download` is not downloaded again.
- [x] A failed recognition or report leaves the video in place.

### Sign-in and download with TDL: [#60](https://github.com/Igx22/scribe/issues/60)

Blocked by [#58](https://github.com/Igx22/scribe/issues/58).

- [x] First, before the rest is built: the pinned TDL release file, downloaded by a program, starts on macOS. If it does not, work stops and the owner decides how to go on.
- [x] TDL is downloaded only when it is needed. With a wrong checksum nothing is unpacked or started.
- [ ] Scribe explains the access, shows the QR code and accepts the two-step verification password. Later runs need no sign-in. Without a terminal, Scribe stops with an error. *Open: confirmed with the stand-in; a scan and a password with the real TDL and Telegram need a live check.*
- [ ] A video from a private channel and a public video that the web page does not offer are downloaded, with progress lines. *Open: confirmed with the stand-in; the real downloads need a live check.*
- [x] With a saved session Scribe uses TDL at once; without one it tries the anonymous route first for a public post.
- [x] Exit code 0 without a finished file is a failure, and Scribe never publishes an unfinished file.
- [x] Only the owner can read the session files. The user's own `~/.tdl` is untouched.
- [x] The console log contains no QR code, password, account name or chat name.

### Failures and parallel runs: [#61](https://github.com/Igx22/scribe/issues/61)

Blocked by [#60](https://github.com/Igx22/scribe/issues/60).

- [x] Each kind of failure listed under "TDL as a separate program" has its own message that says what to do. (The texts by which Scribe tells them apart come from TDL's source and offline runs; what the real service causes is listed under [Not checked yet](#not-checked-yet).)
- [x] When the saved session is no longer authorised, Scribe offers one new sign-in and repeats the download once. (Since the review, a public post tries the web page before the sign-in.)
- [x] A second run waits for the first and says so.
- [x] An interrupted run leaves no scratch files and no lock that blocks the next run.

### Telegram tab in the launcher window: [#62](https://github.com/Igx22/scribe/issues/62)

Blocked by [#59](https://github.com/Igx22/scribe/issues/59) and [#60](https://github.com/Igx22/scribe/issues/60).

- [x] The tab looks and behaves as described under "The launcher window", in both themes, and the window keeps its size.
- [x] Run starts `--tg-video` or, with **Download only**, `--tg-video-download`. The second command never contains `--judge`.
- [x] The File and YouTube tabs work as before.

## Out of Scope

- A sign-in inside the launcher window, a Telegram link in `--ui`, a macOS Services item for Telegram links and folder monitoring.
- Several links in one run, whole channels, whole albums and videos in the comments under a post.
- Post text, publication date, comments and a link back to Telegram in the report.
- Audio messages, round video messages, photos and other files; conversion of other containers such as MOV.
- Uploading, forwarding or any other action in Telegram.
- Several Telegram accounts, a sign-out option, a sign-in by phone number and reuse of a session from another TDL installation.
- A download-only option for YouTube.
- Resuming a partly downloaded file.
- Native Windows. WSL2 uses the Linux version.

## Further Notes

### What was checked on 2026-12-25

These are single observations, not benchmarks:

- TDL 0.20.4, installed from Homebrew on an Apple Silicon Mac, refused to download a public video without a sign-in: `not authorized. please login first`.
- The same version with a saved session downloaded one short public video without an attached terminal. It asked nothing and returned 0. The file passed Scribe's existing video check and was identical, byte for byte, to the file from the public web page.
- Among 51 public posts with videos from a sample of channels, the web page marked 26 as too big. The largest file it did offer was about 13 MB. Telegram publishes no figure that we found.
- The installed yt-dlp found the video in 3 of the 6 checked posts whose page contained a direct link. The anonymous route is therefore a convenience, not a guarantee.
- The macOS release file from GitHub, downloaded and installed by Scribe, matched the pinned checksum and started. In an empty session folder, Scribe's download with it ended with the message for a session that Telegram does not accept, and only the owner could read the session files.
- The owner signed in with a QR code and downloaded a video from a private channel with TDL itself, outside Scribe.
- A sign-in through the controlling terminal works while Scribe copies its output to a log. This was tested on macOS with a stand-in for TDL, not with TDL itself.

### What TDL does

The facts about v0.20.4 that shaped the decisions above, each with its evidence, are in [What TDL v0.20.4 does as a child process](research-telegram-tdl.md).

### Not checked yet

- Linux, including the Linux release file.
- Scribe with a real Telegram session: the sign-in with a QR code and a password, a private channel right after the sign-in, a public video that the web page does not offer, how Telegram lists the session, and what TDL prints when a session was ended, when the account has no access and when Telegram asks to wait.
- One complete `--tg-video` run with a real transcript and report.
- A run started from the real launcher window.

### Alternatives considered

- **A fork of TDL inside this repository** would add a Go code base and its build to maintain, and AGPL code to an MIT repository.
- **TDL as a source dependency** is not possible for a Python project without a Go compiler on every computer: TDL is not a Python package.
- **Telethon**, a maintained Python library under MIT, is the fallback if TDL is abandoned. Each user would have to register an application with Telegram to get an API ID, Scribe would have to implement the sign-in and parallel download itself, and one of its dependencies has no prebuilt package, which conflicts with Scribe's wheels-only installation.
- **yt-dlp alone** covers only small public videos.

### Risks accepted

- Scribe trusts the TDL author's build. The checksum proves that the file has not changed since we pinned it, not that it is harmless.
- According to Telegram, accounts that sign in through unofficial clients are placed under observation, and abuse leads to a ban. Scribe downloads one post per run. Apart from that it only requests the list of the user's chats, after a sign-in and when a private channel cannot be found.
