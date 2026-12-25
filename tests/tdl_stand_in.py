"""A stand-in for the TDL program, which the Telegram tests install and start as a real child process.

It prints what TDL v0.20.4 prints and ends the way TDL ends, as far as its source and offline runs
show. The folder "control" beside the test's "config" folder holds plan.json (what to play) and
calls.jsonl (what Scribe did). It never opens a network connection.
"""
import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import termios
import time

HOME = Path(os.environ["HOME"])  # config/telegram
CONTROL = HOME.parent.parent / "control"
SESSION = HOME / ".tdl" / "data" / "default"
LOG = HOME / ".tdl" / "log" / "latest.log"
CHAT = "Alice & Bob: secret chat na~"
# Scribe's name template; TDL measures the first name in bytes and cuts the second to characters.
TEMPLATE = ("{{ .MessageID }}_{{ $name := filenamify .FileName 1000 }}{{ if gt (len $name) 240 }}"
            "{{ filenamify .FileName 60 }}{{ else }}{{ $name }}{{ end }}")

plan = json.loads((CONTROL / "plan.json").read_text())
arguments = sys.argv[1:]


def say(text):
    print(text, flush=True)


def fail(text):
    say(f"\x1b[31mError: callback:\n    main.go:42\n  - {text}\x1b[0m")
    raise SystemExit(1)


def log(message, **fields):
    with LOG.open("a") as file:
        file.write(f"2026-12-25 10:00:00\tINFO\tdl\tdl/iter.go:1\t{message}\t{json.dumps(fields)}\n")


def frame(state, size="1.00 MB"):
    say(f"\x1b[34m{CHAT}\x1b[0m ... {state} [{size} in 190ms; ~ETA: 2s; 21.04 MB/s]\x1b[K")
    say("[####......] [0s; 21.03 MB/s]\x1b[K")


def progress(percent, size):
    frame(f"{percent}% [\x1b[32m####....\x1b[0m]", size)


def record():
    old = os.umask(0)
    os.umask(old)
    with (CONTROL / "calls.jsonl").open("a") as file:
        file.write(json.dumps({"arguments": arguments, "home": str(HOME), "environment": sorted(os.environ), "umask": old,
                               "terminals": [os.isatty(number) for number in range(3)],
                               "own_session": os.getsid(0) == os.getpid(),
                               "marker": (HOME / "signed-in").exists()}) + "\n")


def session():
    try:
        return json.loads(SESSION.read_text())
    except ValueError:
        return {}


def wait_silently():
    """Print nothing until the test lets TDL go on. An interrupt ends TDL with exit code 0, unless it is stubborn."""
    def interrupted(*_):
        (CONTROL / "interrupted").touch()
        if not plan["stubborn"]:
            os._exit(0)

    signal.signal(signal.SIGINT, interrupted)
    (CONTROL / "pid").write_text(str(os.getpid()))
    deadline = time.monotonic() + 30  # should a failed test leave it behind
    while not (CONTROL / "go on").exists() and time.monotonic() < deadline:
        time.sleep(.01)


def interrupt_scribe():
    """Ctrl+C in the terminal reaches Scribe too, here while it waits for TDL."""
    time.sleep(.1)
    os.kill(os.getppid(), signal.SIGINT)


def login():
    SESSION.write_text("{}")  # TDL replaces the old session as soon as it connects
    say("WARN: If data exists in the namespace, data will be overwritten")
    say("Scan QR code with your Telegram app...")
    say("█▀▀▀▀▀█ QR-CODE █▀▀▀▀▀█")
    if plan["login"] == "cancelled":
        interrupt_scribe()
        raise SystemExit(0)
    if plan["login"] == "not scanned":
        raise SystemExit(0)
    if plan["login"] == "silent":
        wait_silently()
    if plan["login"] == "scanned later":
        while not (CONTROL / "scanned").exists():
            time.sleep(.01)
    if plan["password"]:
        settings = termios.tcgetattr(0)
        hidden = termios.tcgetattr(0)
        hidden[3] &= ~(termios.ECHO | termios.ISIG)
        termios.tcsetattr(0, termios.TCSANOW, hidden)
        print("? Enter 2FA Password: ", end="", flush=True)
        answer = sys.stdin.readline().strip()
        say("*" * len(answer))
        if plan["login"] == "killed at the password":
            os.kill(os.getpid(), signal.SIGKILL)  # leaves the terminal without echo
        termios.tcsetattr(0, termios.TCSANOW, settings)
        if answer != plan["password"]:
            fail("2fa auth: invalid password")
    SESSION.write_text(json.dumps({"authorized": True, "lists": 0}))
    say("Login successfully! ID: 42, Username: alice_account")


def list_chats():
    if plan["chats"] == "silent":
        wait_silently()
    known = session()
    if not known.get("authorized"):
        fail("not authorized. please login first")
    SESSION.write_text(json.dumps({**known, "lists": known["lists"] + 1}))
    say(json.dumps([{"id": 1234567890, "visible_name": "Alice & Bob: secret chat name"}]))


def download():
    say("\x1b[33mRestart download by 'restart' flag\x1b[0m")
    folder = Path(arguments[arguments.index("-d") + 1])
    link = arguments[arguments.index("-u") + 1]
    play, known = plan["download"], session()
    if play == "session ended" or not known.get("authorized"):
        fail("not authorized. please login first")
    if known.get("ends inside the file"):
        play = "fails inside the file: rpc error code 401: SESSION_REVOKED"
    if "/c/" in link and known["lists"] < plan["lists_needed"]:
        fail("failed to get result from 1234567890：get chats: rpc error code 400: CHAT_ID_INVALID")
    if play.startswith("error: "):
        fail(play.removeprefix("error: "))
    say(f"All files will be downloaded to '{folder}' dir")
    if play == "deleted":
        log("Message may be deleted, skipping", message_id=123)
        say("⚠️  1 message(s) were skipped because they were deleted: [1234567890/123]")
        return
    if play == "no media":
        log("Message has no media", message_id=123)
        return
    video = (CONTROL / "video").read_bytes()
    assert arguments[arguments.index("--template") + 1] == TEMPLATE
    name = plan["name"] if len(plan["name"].encode()) <= 240 else plan["name"][:60]
    target = folder / f"{link.rpartition('/')[2]}_{name}"
    partial = target.with_name(target.name + ".tmp")
    partial.write_bytes(video[:5])
    progress("10.0", "4.00 MB")
    if play.startswith("fails inside the file: "):
        partial.rename(target)
        log("Download error", element={"name": CHAT}, error=play.partition(": ")[2])
        signal.signal(signal.SIGINT, lambda *_: os._exit(0))
        while True:
            progress("10.0", "4.00 MB")
            time.sleep(.02)
    if play == "stalled":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        (CONTROL / "pid").write_text(str(os.getpid()))
        while True:
            progress("10.0", "4.00 MB")
            time.sleep(.02)
    if play == "silent":
        wait_silently()
    if play == "grows without readable output":
        (CONTROL / "pid").write_text(str(os.getpid()))
        while not (CONTROL / "go on").exists():
            say("4,00 MiB of 40,00 MiB")
            with partial.open("ab") as file:
                file.write(b"more")
            time.sleep(.01)
    if play == "interrupted":
        def stop(*_):
            partial.unlink()
            (CONTROL / "stopped").touch()
            os._exit(0)
        signal.signal(signal.SIGINT, stop)
        interrupt_scribe()
        time.sleep(30)
    if play == "exits early with the file":
        partial.rename(target)
        return
    if play == "partial file":
        frame("done!", "40.01 MB")
        return
    if play == "killed":
        os.kill(os.getpid(), signal.SIGKILL)
    if play == "unreadable output":
        os.write(1, b"\xff\xfe\x00 100% \x1b[ garbage \r\r" * 50 + b"\n")
    if play == "slow":
        time.sleep(plan["pause"])
    progress("100.0", "40.01 MB")
    partial.write_bytes(video)
    partial.rename(target)
    frame("done!", "40.01 MB")


for name in ("data", "log", "extensions/data"):
    (HOME / ".tdl" / name).mkdir(parents=True, exist_ok=True)
database = os.open(SESSION, os.O_CREAT | os.O_RDWR, 0o777)  # TDL creates its database for everyone
LOG.touch()
record()
try:
    fcntl.flock(database, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    say("Current database is used by another process, please terminate it first")
    raise SystemExit(1) from None
if arguments[:3] == ["login", "-T", "qr"]:
    login()
elif arguments[:2] == ["chat", "ls"]:
    list_chats()
elif arguments[0] == "dl":
    download()
else:
    fail(f"unknown command {arguments}")
