"""Foreground monitor for growing OBS recordings."""
from __future__ import annotations

import math
import os
import platform
import struct
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, NoReturn, TypedDict, cast

import billing
import core
import recording_pipeline

if TYPE_CHECKING:
    import scribe

MONITOR_SETTLE_SECONDS = 30
MONITOR_POLL_SECONDS = 5


class MkvFinalization(TypedDict):
    """What `inspect_obs_mkv` established about a finalized OBS recording."""
    segment_end: int
    audio_codec: str
    size: int


class MonitorEntry(TypedDict):
    """The monitor's observation of one MKV between polls."""
    snapshot: core.SourceSnapshot
    since: float
    grew: bool
    handled: bool
    message: str | None


def _ebml_vint(reader: BinaryIO, *, element_id: bool = False) -> int | None:
    """Read an EBML ID or size without scanning media payloads."""
    first = reader.read(1)
    if not first or first[0] == 0:
        raise ValueError("Missing or invalid EBML integer")
    width = 9 - first[0].bit_length()
    if width > (4 if element_id else 8):
        raise ValueError("Invalid EBML integer width")
    tail = reader.read(width - 1)
    if len(tail) != width - 1:
        raise ValueError("Truncated EBML integer")
    value = int.from_bytes(first + tail, "big")
    if element_id:
        return value
    value &= (1 << (7 * width)) - 1
    return None if value == (1 << (7 * width)) - 1 else value


def _ebml_element(reader: BinaryIO, boundary: int) -> tuple[int | None, int, int | None]:
    element_id = _ebml_vint(reader, element_id=True)
    length = _ebml_vint(reader)
    start = reader.tell()
    end = None if length is None else start + length
    if start > boundary or (end is not None and end > boundary):
        raise ValueError("EBML element extends beyond its container or file")
    return element_id, start, end


def _ebml_children(reader: BinaryIO, end: int) -> Iterator[tuple[int | None, int, int]]:
    # Bound work on malformed inputs; Cluster payloads are skipped with seek().
    count = 0
    while reader.tell() < end:
        count += 1
        if count > 100000:
            raise ValueError("Too many EBML metadata elements")
        element_id, start, child_end = _ebml_element(reader, end)
        if child_end is None:
            raise ValueError("An element still has unknown size")
        yield element_id, start, child_end
        reader.seek(child_end)


def _ebml_value(reader: BinaryIO, start: int, end: int, limit: int) -> bytes:
    if not 0 < end - start <= limit:
        raise ValueError("Invalid EBML metadata length")
    reader.seek(start)
    value = reader.read(end - start)
    if len(value) != end - start:
        raise ValueError("Truncated EBML metadata")
    return value


def inspect_obs_mkv(source: Path) -> MkvFinalization:
    """Inspect OBS-style finalization metadata, not media integrity or writer state."""
    with source.open("rb") as reader:
        size = os.fstat(reader.fileno()).st_size
        element_id, start, header_end = _ebml_element(reader, size)
        if element_id != 0x1A45DFA3 or header_end is None:
            raise ValueError("Missing finite EBML header")
        doc_type = None
        for element_id, start, end in _ebml_children(reader, header_end):
            if element_id == 0x4282:
                doc_type = _ebml_value(reader, start, end, 32)
        if doc_type != b"matroska":
            raise ValueError("EBML document type is not matroska")
        # Global Void/CRC elements may precede the Segment.
        while True:
            element_id, segment_start, segment_end = _ebml_element(reader, size)
            if element_id == 0x18538067:
                break
            if element_id not in (0xEC, 0xBF) or segment_end is None:
                raise ValueError("Missing Matroska Segment")
            reader.seek(segment_end)
        if segment_end is None:
            raise ValueError("Segment size is unknown; OBS finalization has not been established")
        if segment_end != size:
            raise ValueError(f"Segment ends at byte {segment_end:,}, but file size is {size:,}")
        duration, audio_codec, has_cluster = None, None, False
        for element_id, start, end in _ebml_children(reader, segment_end):
            if element_id == 0x1549A966:  # Info
                for field, value_start, value_end in _ebml_children(reader, end):
                    if field == 0x4489:  # Duration, in Segment ticks
                        value = _ebml_value(reader, value_start, value_end, 8)
                        if len(value) not in (4, 8):
                            raise ValueError("Invalid Duration encoding")
                        duration = struct.unpack(">f" if len(value) == 4 else ">d", value)[0]
            elif element_id == 0x1654AE6B:  # Tracks
                for field, track_start, track_end in _ebml_children(reader, end):
                    if field != 0xAE:  # TrackEntry
                        continue
                    track_type, codec = None, None
                    for field, value_start, value_end in _ebml_children(reader, track_end):
                        if field == 0x83:
                            track_type = int.from_bytes(_ebml_value(reader, value_start, value_end, 8), "big")
                        elif field == 0x86:
                            codec = _ebml_value(reader, value_start, value_end, 256).decode("ascii")
                    if track_type == 2 and audio_codec is None:
                        if not codec or not codec.startswith("A_"):
                            raise ValueError("The first audio track has no valid CodecID")
                        audio_codec = codec
            elif element_id == 0x1F43B675:  # Cluster
                has_cluster |= end > start
        if duration is None or not math.isfinite(duration) or duration <= 0:
            raise ValueError("A positive finalized Duration is missing")
        if audio_codec is None:
            raise ValueError("No audio track found")
        if not has_cluster:
            raise ValueError("No nonempty media Cluster found")
    return {"segment_end": segment_end, "audio_codec": audio_codec, "size": size}


def monitor_snapshot(source: Path) -> core.SourceSnapshot:
    stat = source.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def obs_mkv_readiness(source: Path, stable_seconds: float,
                      expected_snapshot: core.SourceSnapshot) -> tuple[bool, str]:
    """Require observed stability plus finite, bounded OBS-style MKV metadata."""
    if stable_seconds < MONITOR_SETTLE_SECONDS:
        return False, f"Waiting for stability: {stable_seconds:.0f}/{MONITOR_SETTLE_SECONDS} seconds"
    try:
        if monitor_snapshot(source) != expected_snapshot:
            return False, "File changed before the metadata check; waiting again"
        details = inspect_obs_mkv(source)
        if monitor_snapshot(source) != expected_snapshot:
            return False, "File changed during the metadata check; waiting again"
    except (OSError, ValueError) as exc:
        return False, f"Not ready: {exc}"
    return True, (f"Stable for {stable_seconds:.0f}s; finite Segment ends at byte {details['segment_end']:,} "
                  f"and matches file size; metadata bounds, Duration, media Cluster, "
                  f"and first audio track ({details['audio_codec']}) checked")


def default_monitor_directory() -> Path:
    """Conventional video-folder presets, not redirected/localized folder discovery."""
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Movies"
    if system == "Linux":
        return Path.home() / "Videos"
    raise core.AppError(f"No video-folder preset for {system}. Specify --monitor-dir DIR explicitly.")


def monitor_directory(args: scribe.Options) -> NoReturn:
    """Watch size growth, then process a stable finalized candidate once per version."""
    # scribe.main calls this only when --monitor-dir is set.
    directory = cast(Path, args.monitor_dir).expanduser().resolve()
    if not directory.is_dir():
        raise core.AppError(f"Input directory not found or not a directory: {directory}")
    observed: dict[Path, MonitorEntry] = {}
    try:
        for path in directory.iterdir():
            if path.is_file() and path.suffix.lower() == ".mkv":
                source = path.resolve()
                try:
                    observed[source] = {"snapshot": monitor_snapshot(source), "since": time.monotonic(),
                                        "grew": False, "handled": False, "message": None}
                except FileNotFoundError:
                    pass
    except OSError as exc:
        raise core.AppError(f"Cannot establish the monitor's startup file list: {exc}") from exc
    core.say(f"Monitoring MKV recordings in: {directory}")
    core.say(f"Output directory: {args.output_dir}")
    core.say(f"Polling every {MONITOR_POLL_SECONDS}s; requiring {MONITOR_SETTLE_SECONDS}s of observed stability.")
    core.say(f"Tracking initial sizes of {len(observed)} MKV file(s). Stationary files are ignored until size growth is observed.")
    core.say("Files already being recorded can qualify. New files also require observed growth between polls.")
    core.say("Completed output pairs are skipped. Stop with Ctrl+C.")
    core.say("Readiness is an OBS finalization heuristic, not a full media-integrity check.")
    recording_pipeline.say_billing(args)
    folder_error: str | None = None
    while True:
        try:
            sources = list(dict.fromkeys(path.resolve() for path in sorted(directory.iterdir())
                           if path.is_file() and path.suffix.lower() == ".mkv"))
            folder_error = None
        except OSError as exc:
            message = f"Cannot scan input directory; will retry: {exc}"
            if message != folder_error:
                core.say(message)
                folder_error = message
            # Preserve observations until the directory can be read again, but
            # restart stability timing because its contents were not observable.
            for entry in observed.values():
                entry["since"] = time.monotonic()
            time.sleep(MONITOR_POLL_SECONDS)
            continue
        destinations: dict[Path, list[Path]] = {}
        for source in sources:
            destinations.setdefault(recording_pipeline.output_paths(source, args.output_dir)[0], []).append(source)
        observed = {path: entry for path, entry in observed.items() if path in sources}
        for source in sources:
            try:
                snapshot = monitor_snapshot(source)
                now = time.monotonic()
                entry: MonitorEntry | None = observed.get(source)
                if entry is None or entry["snapshot"][:2] != snapshot[:2] or snapshot[2] < entry["snapshot"][2]:
                    entry = {"snapshot": snapshot, "since": now, "grew": False, "handled": False, "message": None}
                    observed[source] = entry
                    core.say(f"Observed MKV: {source} ({snapshot[2]:,} bytes); waiting for size growth.")
                elif entry["snapshot"] != snapshot:
                    previous_size = entry["snapshot"][2]
                    if snapshot[2] > previous_size:
                        entry["grew"] = True
                        entry["handled"] = False
                        core.say(f"\nGrowth detected: {source}\n  Size: {previous_size:,} -> {snapshot[2]:,} bytes "
                            f"(+{snapshot[2] - previous_size:,}; {snapshot[2] / 1048576:.2f} MiB)")
                    elif entry["grew"]:
                        core.say(f"  {source.name}: metadata changed; restarting the stability timer.")
                    entry.update(snapshot=snapshot, since=now, message=None)
                if not entry["grew"]:
                    continue
                if entry["handled"]:
                    continue
                collisions = destinations[recording_pipeline.output_paths(source, args.output_dir)[0]]
                if len(collisions) > 1:
                    message = "Waiting: colliding output names: " + ", ".join(str(path) for path in collisions)
                elif recording_pipeline.completed_pair(source, args):
                    core.say(f"Skipping {source.name}: the log and a summary (.md or .html) already exist.")
                    entry["handled"] = True
                    continue
                else:
                    ready, message = obs_mkv_readiness(source, now - entry["since"], snapshot)
                    if ready:
                        core.say(f"Ready MKV: {source}\n  Size: {snapshot[2]:,} bytes ({snapshot[2] / 1048576:.2f} MiB)"
                            f"\n  Criteria: {message}\n  Starting normal Scribe processing...")
                        # Reuse normal mode selection, output protection, caches,
                        # model preparation, and error reporting.
                        args.monitor_expected_snapshot = snapshot
                        try:
                            result = recording_pipeline.process_files([source], args)
                        except (core.AppError, OSError, RuntimeError, ValueError, ImportError) as exc:
                            key = billing.api_key()
                            core.say("ERROR: " + core.redacted(str(exc).replace(key, "[key redacted]") if key else str(exc)))
                            result = 1
                        entry["handled"] = True
                        core.say(f"Monitor: {'processing failed' if result else 'processing finished'} for {source.name}.")
                        if result:
                            core.say("This unchanged file will not be retried automatically; use an ordinary -f run to retry it.")
                        continue
                if message != entry["message"]:
                    core.say(f"  {source.name}: {message}")
                    entry["message"] = message
            except OSError as exc:
                # A recorder can rename or remove a file between listing and stat.
                core.say(f"Cannot inspect {source.name}; will check again: {exc}")
                observed.pop(source, None)
        time.sleep(MONITOR_POLL_SECONDS)
