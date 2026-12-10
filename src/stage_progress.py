"""Timing history and live progress for local processing stages."""
from __future__ import annotations

import hashlib
import math
import os
import platform
import re
import selectors
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from numbers import Real
from pathlib import Path
from types import TracebackType
from typing import IO, Literal, Self, TypedDict, cast

import core


class TimingMachine(TypedDict):
    """The machine part of a timing key; the host name is hashed."""
    host: str
    os: str
    release: str
    arch: str
    processor: str
    cpus: int | None


class TimingKey(TypedDict):
    """What makes timing samples comparable: stage, model identity, machine and runtime."""
    stage: str
    identity: dict[str, object]
    machine: TimingMachine
    threads: dict[str, int]
    python: str
    requirements: str


class TimingSample(TypedDict):
    """One successful stage run: audio seconds processed and wall seconds taken."""
    key: TimingKey
    audio: float
    elapsed: float


class TimingDocument(TypedDict):
    """`timings.json` in the cache directory: the bounded timing history."""
    version: int
    samples: list[TimingSample]


class TimingEstimate(TypedDict):
    """A stage duration forecast from comparable samples, in seconds."""
    seconds: float
    low: float
    high: float
    samples: int
    loading_overhead: float


type ProgressEnding = Literal["Done", "Interrupted", "Failed"]

CURRENT_TIMING: ContextVar[TimingHistory | None] = ContextVar("scribe_timing", default=None)


def timing_key(stage: str, identity: dict[str, object]) -> TimingKey:
    machine: TimingMachine = {"host": hashlib.sha256(platform.node().encode()).hexdigest()[:16],
               "os": platform.system(), "release": platform.release(), "arch": platform.machine(),
               "processor": platform.processor(), "cpus": os.cpu_count()}
    threads = {name: int(os.environ[name]) for name in
               ("OMP_NUM_THREADS", "GGML_N_THREADS", "VECLIB_MAXIMUM_THREADS")
               if os.environ.get(name, "").isdigit() and len(os.environ[name]) < 5}
    try:
        requirements = core.digest_file(core.APP_DIR / "requirements.txt")
    except OSError:
        requirements = "unavailable"
    return {"stage": stage, "identity": identity, "machine": machine, "threads": threads,
            "python": platform.python_version(), "requirements": requirements}


class TimingHistory:
    """Optional bounded timing data. Lock/read/fit/write failures never affect work."""
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def samples(self) -> list[TimingSample]:
        try:
            if self.path.stat().st_size > 2000000:
                return []
            value = core.read_json(self.path, {})
            rows = value.get("samples", []) if isinstance(value, dict) and value.get("version") == 1 else []
            # The filter checks each row: a dict key, finite audio and elapsed in range.
            return cast(list[TimingSample], [row for row in rows if isinstance(row, dict) and isinstance(row.get("key"), dict)
                    and all(type(row.get(k)) in (int, float) and math.isfinite(row[k]) and .001 <= row[k] < 31536000
                            for k in ("audio", "elapsed"))][-200:])
        except (OSError, ValueError, TypeError, AttributeError):
            return []

    def estimate(self, key: TimingKey, duration: float) -> TimingEstimate | None:
        rows = [r for r in self.samples() if r["key"] == key and .25 <= duration / r["audio"] <= 4][-12:]
        if not rows:
            return None
        # Median pairwise slopes separate fixed loading overhead when observations
        # have enough duration spread. Otherwise use a deliberately wide rate fit.
        slopes = [(a["elapsed"] - b["elapsed"]) / (a["audio"] - b["audio"])
                  for i, a in enumerate(rows) for b in rows[:i]
                  if abs(a["audio"] - b["audio"]) > .2 * max(a["audio"], b["audio"])]
        slopes = [s for s in slopes if math.isfinite(s) and s > 0]
        rate = statistics.median(slopes) if slopes else statistics.median(r["elapsed"] / r["audio"] for r in rows)
        overhead = max(0, statistics.median(r["elapsed"] - rate * r["audio"] for r in rows)) if slopes else 0
        expected = max(1, overhead + rate * duration)
        residual = statistics.median(abs(r["elapsed"] - overhead - rate * r["audio"]) for r in rows)
        spread = max(expected * (.5 if len(rows) == 1 else .3), residual * 2)
        return {"seconds": expected, "low": max(1, expected - spread), "high": expected + spread,
                "samples": len(rows), "loading_overhead": overhead}

    def record(self, key: TimingKey, duration: float, elapsed: float) -> None:
        if not (math.isfinite(duration) and math.isfinite(elapsed) and duration > 0 and elapsed > 0):
            return
        try:
            import fcntl
            # Separate from recording locks; concurrent recordings merge samples.
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.with_suffix(".lock").open("a") as lock:
                for attempt in range(21):
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if attempt == 20:
                            return
                        time.sleep(.01)
                rows: list[TimingSample] = self.samples()
                matching = [r for r in rows if r["key"] == key][-11:]
                other = [r for r in rows if r["key"] != key]
                rows = other + matching + [{"key": key, "audio": duration, "elapsed": elapsed}]
                document: TimingDocument = {"version": 1, "samples": rows[-200:]}
                core.save_json(self.path, document)
        except (OSError, ValueError, TypeError):
            pass


def approximate_time(seconds: float) -> str:
    if seconds < 60:
        return f"{max(5, math.ceil(seconds / 5) * 5)} sec"
    return f"{math.ceil(seconds / 60)} min"


class StageProgress:
    """Heartbeat means activity only; callback percentages belong to this stage."""
    def __init__(self, label: str, duration: float, key: TimingKey, history: TimingHistory | None = None) -> None:
        self.label, self.duration, self.key = label, duration, key
        self.history = history if history is not None else CURRENT_TIMING.get()
        self.forecast = self.history.estimate(key, duration) if self.history else None
        self.started = time.monotonic()
        self.phase_started = self.started
        self.phase_name = "Starting"
        self.percent: float | None = None
        self.seen_callback = False
        # (monotonic time, percent) of the last two callbacks.
        self.observations: list[tuple[float, float]] = []
        self.rate: float | None = None
        # (monotonic time of the estimate, seconds remaining then).
        self.live_eta: tuple[float, float] | None = None
        self.last_output = -math.inf
        self.note = ""
        self.completed = False
        self.learn = False
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread: threading.Thread  # started by __enter__

    def __enter__(self) -> Self:
        self.tick(force=True)
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)
        self.thread.start()
        return self

    def heartbeat(self) -> None:
        while not self.stop.wait(1):
            self.tick()

    def phase(self, name: str) -> None:
        with self.lock:
            self.phase_name = name
            self.phase_started = time.monotonic()
            self.percent, self.rate, self.live_eta = None, None, None
            self.observations = []
            self.note = ""
            self.tick(force=True)

    def callback(self, percent: object) -> None:
        if not isinstance(percent, Real) or not math.isfinite(percent):
            return
        with self.lock:
            percent = max(0, min(100, float(percent)))
            if self.percent is not None and percent < self.percent:
                return
            self.seen_callback = True
            now = time.monotonic()
            if self.observations and percent > self.observations[-1][1]:
                before, previous = self.observations[-1]
                rate = (now - before) / (percent - previous)
                if rate > 0:
                    self.rate = rate if self.rate is None else .7 * self.rate + .3 * rate
                    if now - self.phase_started >= 5 and percent >= 5:
                        self.live_eta = (now, max(0, 100 - percent) * self.rate)
            self.observations.append((now, percent))
            self.observations = self.observations[-2:]
            self.percent = percent
            self.tick()

    def runtime_message(self, line: str) -> None:
        with self.lock:
            first = not self.note
            self.note = re.sub(r"[\x00-\x1f\x7f]", " ", core.redacted(line))[:160]
            self.tick(force=first)

    def tick(self, force: bool = False, ending: ProgressEnding | None = None) -> None:
        with self.lock:
            now = time.monotonic()
            interval = 1 if sys.stdout.isatty() else 15
            if not force and now - self.last_output < interval:
                return
            elapsed = max(0, now - self.started)
            spinner = "|/-\\"[int(elapsed) % 4] if not ending else ""
            text = f"  {spinner + ' ' if spinner else ''}{self.label} · {ending or self.phase_name} · elapsed {core.clock(elapsed)}"
            if self.percent is not None and not ending:
                text += (f" · {int(self.percent)}% of stage segments" if self.percent < 100
                         else " · segments processed; awaiting finalization")
            elif ending == "Done" and self.seen_callback:
                text += " · 100% of stage segments"
            if not ending:
                remaining = None
                origin = "history"
                if self.live_eta and (self.percent is None or self.percent < 100):
                    last, estimate = self.live_eta
                    remaining, origin = estimate - (now - last), "observed progress"
                elif self.forecast:
                    remaining = self.forecast["seconds"] - elapsed
                if remaining is None:
                    text += " · remaining unknown (insufficient timing evidence)"
                elif remaining <= 0:
                    text += " · estimate exceeded; remaining unknown"
                else:
                    text += f" · remaining ~{approximate_time(remaining)} ({origin})"
                if self.note:
                    text += " · runtime: " + self.note
            core.console_line(text, refresh=not bool(ending))
            self.last_output = now

    def complete(self, record: bool = True) -> None:
        self.completed, self.learn = True, record

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.stop.set()
        self.thread.join()
        done = kind is None and self.completed
        self.tick(force=True, ending="Done" if done else ("Interrupted" if kind is KeyboardInterrupt else "Failed"))
        if done and self.learn and self.history:
            self.history.record(self.key, self.duration, time.monotonic() - self.started)


def recognition_timing_key(stage: str, backend: Literal["whisperx", "mlx"], language: str,
                           vocabulary: str) -> TimingKey:
    return timing_key(stage, {"recognizer": core.model_manifest()[backend]["identity"], "language": language,
                              "vocabulary_hash": hashlib.sha256(vocabulary.encode()).hexdigest()})


def run_native(command: Sequence[str], *, env: Mapping[str, str],
               progress: StageProgress) -> subprocess.CompletedProcess[str]:
    """Drain diagnostics live with bounded memory; terminate/reap on interruption."""
    process: subprocess.Popen[bytes] | None = None
    tail, pending = b"", b""
    selector = selectors.DefaultSelector()
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, bufsize=0)
        stdout = cast(IO[bytes], process.stdout)  # stdout=PIPE, so never None
        os.set_blocking(stdout.fileno(), False)
        selector.register(stdout, selectors.EVENT_READ)
        while selector.get_map():
            events = selector.select(.5)
            if not events and process.poll() is not None:
                break
            for event, _ in events:
                chunk = os.read(event.fd, 8192)
                if not chunk:
                    selector.unregister(event.fileobj)
                    continue
                tail = (tail + chunk)[-4096:]
                pending += chunk
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    text = line.decode("utf-8", errors="replace").strip()
                    if text:
                        progress.runtime_message(text)
                if len(pending) > 4096:
                    progress.runtime_message(pending[-160:].decode("utf-8", errors="replace"))
                    pending = pending[-160:]
        if pending:
            progress.runtime_message(pending.decode("utf-8", errors="replace"))
        code = process.wait()
        return subprocess.CompletedProcess(command, code, "", tail.decode("utf-8", errors="replace"))
    except BaseException:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    finally:
        selector.close()
        if process is not None and process.stdout is not None:
            process.stdout.close()
