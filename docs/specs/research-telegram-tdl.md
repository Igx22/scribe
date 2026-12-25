# What TDL v0.20.4 does as a child process

Research behind the decisions in [Telegram video download](telegram-video.md), made on 2026-12-25. Scribe depends on the text this version of [TDL](https://github.com/iyear/tdl) prints and logs, so check these facts again before changing the pinned version.

Each fact carries its evidence:

- **[S]**: read in the source code at tag v0.20.4 and in the libraries it uses.
- **[M]**: measured offline on macOS, Apple Silicon, without a Telegram server: with a build of that source, or with its download code over a simulated Telegram.
- **[U]**: unverified. It is an assumption, or needs Telegram's servers.

None of these facts has been seen with the real service, and the offline runs did not use the release file. What was observed with real programs is under "What was checked" in the specification. Linux behaviour is known from the source only.

## Results that cannot be taken at face value

- After an error inside the file, TDL does not end. It logs the error, renames the unfinished file to its final name and redraws a frozen progress bar forever. Measured for a full disk (as a file size limit), an ended session, an expired file reference and exhausted retries. [S][M]
- An interrupt (SIGINT) then ends TDL with exit code 0 and leaves the incomplete file under its final name. [M]
- SIGINT ends an ordinary download and the QR sign-in with exit code 0 and no message. [S][M]
- A deleted post and a post without media end with exit code 0 and no file. [S][M]
- A photo or any other document is downloaded like a video. [S]
- An incomplete MP4 whose index is at the front may pass a check that reads only the metadata. [U]

## Command line and environment

- `--restart` never asks about an earlier download and starts from the beginning. `--continue` does not ask either, but relies on progress saved in the database, not on the folder, and would skip a post it once finished. [S]
- `-u` splits its value at commas, so TDL must get a link rebuilt by Scribe. A `comment` parameter is followed into the discussion under the post. Without `--group`, a link to an album gives one post. [S]
- With the default `--reconnect-timeout` of 5 minutes, counted from the last successful connect and not from the interruption, one lost connection later in a download ends it. `0` means no limit; TDL is then silent for as long as there is no network. [S]
- Every flag can be set through a `TDL_` variable. `TDL_STORAGE` and `TDL_NS` select another session. `TDL_PROXY` is the only proxy setting: the usual proxy variables are ignored. [S]
- Everything, errors included, goes to standard output. Only a crash of the program writes to standard error, with exit code 2. [M]

## File names

- The name comes from a Go template. `filenamify` replaces `<>:"/\|?*`, control characters and leading dots with `!`, and cuts to a number of characters, 100 by default, that includes the extension, so a long name loses it. [S][M]
- A name without `filenamify` can leave the target folder through `../`. [M]
- Go templates have `len`, which counts the bytes of a text, `if` and `gt`. The template Scribe uses gave the expected names in Go's own template engine with a simplified `filenamify`. [M] TDL itself has not run it. [U]
- While it is written, the file carries `.tmp` after its full name. TDL creates it empty and does not reserve the full size. [S] That it grows steadily during a real download is expected. [U]
- A video without a name gets Telegram's number of the file and an extension derived from its type, or `.unknown`. [S][M]
- A name longer than the 255 bytes of a file name ends TDL with `create file: … file name too long`. [S] macOS accepted 100 characters of 4 bytes each. [M] Linux is expected to refuse them. [U]

## Progress

- On a pipe, TDL redraws two lines every 100 ms with terminal codes, also when nothing arrives. Output is therefore no sign of progress; only a changed number of bytes is. `NO_COLOR` and `TERM=dumb` do not remove the codes. [M]
- The first 30 columns hold the name of the chat. The second line is the overall bar. [M]
- Sizes use powers of 1024. `100.0%` appears before the end; only `done!` says that all bytes were written. [S][M]

```
Alice & Bob: a rather long ch~ ... 10.0% [........] [4.00 MB in 190ms; ~ETA: 2s; 21.04 MB/s]
[####.............................................] [0s; 21.03 MB/s]
Alice & Bob: a rather long ch~ ... done! [40.01 MB in 1.886s; 21.18 MB/s]
```

## Failures

The cause is on the last lines of a multi-line text that starts with `Error: `. Errors of Telegram read `rpc error code NNN: TYPE`.

| Case | Exit code | Text to look for | Evidence |
| --- | --- | --- | --- |
| No session, or one Telegram ended | 1 | `not authorized. please login first` | [S] |
| The session ends on another path | 1 | `rpc error code 401`, `AUTH_KEY_DUPLICATED` | [S] |
| The session ends inside the file | none, waits | log: `Download error` with `rpc error code 401` | [M] |
| Unknown channel name | 1 | `USERNAME_NOT_OCCUPIED`; `USERNAME_INVALID`, `validate domain` | [M]; [S] |
| Private channel: no access, wrong number or no access key yet | 1 | `failed to get result from` | [M] |
| Access to a known channel lost | 1 | `CHANNEL_PRIVATE`, `CHANNEL_INVALID` | [U] |
| Deleted post | 0, no file | log: `Message may be deleted, skipping` | [M] |
| Deleted post with nothing older in the channel | 1 | `get single message` without `rpc error` | [M] |
| Service message | 1 | `invalid message` and its number | [M] |
| Post without media | 0, no file | log: `Message has no media` | [M] |
| Telegram asks to wait | none, waits | nothing: TDL is silent for the full time, without an upper limit | [S][M] |
| No network at the start | 1 after the time limit | `dial failed`, `dial tcp`; `i/o timeout`, `network is unreachable` | [M]; [U] |
| Disk full inside the file | none, waits | log: `Download error` with `no space left on device` | path [M], text [U] |
| No permission, or disk full, when the file is created | 1 | `create file:`, `create dir` | [S] |
| Another process uses the session | 1 after 1 s | `Current database is used by another process` | [M] |

The log, `.tdl/log/latest.log` in TDL's home folder, is written without a delay. TDL starts a new file at 10 MB. [S]

## Session and sign-in

- A link to a private channel needs the channel's access key from TDL's database. A new sign-in has none; `tdl chat ls` stores them. [S] That such a link really fails without it in this version is unverified. [U]
- The database, `.tdl/data/default`, is created with mode 755 unless the file mask forbids it, and exists also after a failed sign-in or a download without a session. It does not show whether a session exists. [M]
- A sign-in replaces the old session as soon as TDL connects, before the code is scanned. [S]
- The QR code renews itself, and the wait for the scan has no limit. [S]
- The password question works only when standard input and output are the terminal: without a terminal on input it fails, with captured output it waits forever. One wrong password ends the sign-in with exit code 1. [S][M]
- A SIGINT sent with `kill` is ignored at the password question until a line is entered. A TDL killed there leaves the terminal without echo and without Ctrl+C. [M]
- TDL introduces itself to Telegram as Telegram Desktop on Windows. [S] How the list of devices shows it is unverified. [U]
- The lock on the database is released by the operating system when TDL ends in any way. [S][M]

## Signals

| Signal | Download | QR sign-in |
| --- | --- | --- |
| SIGINT | exit code 0, the `.tmp` file is deleted [M] | exit code 0 [M] |
| SIGTERM | killed, the `.tmp` file stays [M] | killed [M] |

TDL handles only SIGINT. [S] A TDL with a session of its own gets no signal when Scribe's terminal window closes.
