#!/usr/bin/env python3
"""scribe: media → selectable recognition and diarization → log and summary.

Run with ./scribe.sh. This module is the command-line entry point; each feature
lives in a sibling module together with its prompts.
API mode uploads audio; local mode uploads only text if a summary is requested.
Offline mode uses only local recognition and never creates a summary.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
SOURCE_DIR = Path(__file__).resolve().parent
if str(SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(SOURCE_DIR))  # Isolated (-I) launcher imports local helpers explicitly.

import core
import media_input
import model_setup
import openai_api
import reconciliation
import recording_monitor
import recording_pipeline
import summarization

VERSION = "0.3"


class Options(argparse.Namespace):
    """Parsed scribe.sh options as the pipeline sees them once `main` has normalized them.

    Until then argparse leaves `monitor_dir` as True for a bare --monitor-dir and
    `output_dir` as None. Annotations only: a class value would hide the parser default.
    """
    file: list[str]
    youtube: list[str] | None
    cookies_from_browser: str | None
    cookies: Path | None
    input_dir: Path | None
    monitor_dir: Path | None
    transcription_model: str
    diarization_model: str
    output_dir: Path
    language: str
    vocabulary: str
    models_dir: Path
    cache_dir: Path
    text_model_overridden: bool
    summarize_model: tuple[str, str] | None
    report_tabs: list[int]
    judge: bool
    judge_model: tuple[str, str] | None
    force: bool
    transcribe_only: bool
    summary_only: bool
    offline: bool
    setup: bool
    verify_models: bool
    show_prompt: bool
    # Set during processing, never by the parser.
    youtube_metadata: media_input.YouTubeMetadata | None
    monitor_expected_snapshot: core.SourceSnapshot
    _prepared_models: tuple[str, str, str, bool, bool]


def collect_files(file_args: Sequence[str], cwd: Path, input_dir: str | Path | None = None) -> list[Path]:
    """Scan input_dir or cwd/data; explicit -f selection keeps its own search rules."""
    data_dir = cwd / "data"
    if file_args:
        paths = []
        for value in file_args:
            if "/" not in value:
                candidates = [data_dir / value, Path.home() / "Movies" / value]
                matches = list(dict.fromkeys(p.resolve() for p in candidates if p.is_file()))
                if not matches:
                    raise core.AppError(f"File not found: {value}. Searched: "
                                   + ", ".join(str(p) for p in candidates))
                if len(matches) > 1:
                    raise core.AppError(f"Ambiguous filename: {value}. Found in both ./data and ~/Movies. "
                                   "Pass an explicit path with -f: "
                                   + ", ".join(str(p) for p in matches))
                paths.append(matches[0])
            else:
                path = Path(value).expanduser()
                paths.append((path if path.is_absolute() else cwd / path).resolve())
    else:
        scan_dir = Path(input_dir).expanduser() if input_dir is not None else data_dir
        scan_dir = (scan_dir if scan_dir.is_absolute() else cwd / scan_dir).resolve()
        if not scan_dir.is_dir():
            raise core.AppError(f"Input directory not found or not a directory: {scan_dir}. "
                           "Choose an existing folder with --input-dir or a recording with -f.")
        paths = [p.resolve() for p in sorted(scan_dir.iterdir())
                 if p.is_file() and p.suffix.lower() == ".mkv"]
        if not paths:
            raise core.AppError(f"No MKV files found in {scan_dir}. "
                           "Put recordings in this folder or select another --input-dir.")
    unique = list(dict.fromkeys(paths))
    for path in unique:
        if not path.is_file():
            raise core.AppError(f"File not found: {path}")
        extensions = media_input.MEDIA_EXTENSIONS if file_args else {".mkv"}
        if path.suffix.lower() not in extensions:
            expected = "an MKV, MP4 or WebM file" if file_args else "an MKV file"
            raise core.AppError(f"Expected {expected}: {path}")
    return unique


def parse_model_spec(value: str) -> tuple[str, str] | None:
    """Pack a text model and reasoning effort into one CLI value."""
    if value.strip().lower() == "none":
        return None
    try:
        return openai_api.parse_model_spec(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use none or MODEL:EFFORT, e.g. gpt-6.2-sol:xhigh.") from None


def parse_judge_model(value: str) -> tuple[str, str]:
    """Check the form only: the judge owns its default and reads SCRIBE_JUDGE_MODEL itself."""
    try:
        if value.strip().lower() == "none":
            raise ValueError
        return openai_api.parse_model_spec(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use MODEL[:EFFORT], e.g. gpt-6.2-astra:xhigh. Omit --judge to skip the judge.") from None


class TextModelOverride(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: str | Sequence[object] | None, option_string: str | None = None) -> None:
        setattr(namespace, self.dest, values)
        namespace.text_model_overridden = True


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scribe.py",
        allow_abbrev=False,
        description="scribe: media to a speaker-labeled transcript and an OpenAI summary. "
                    "Select --youtube, -f files, --input-dir (default: ./data), or --monitor-dir for OBS. "
                    "Bare -f names search ./data and ~/Movies. "
                    "Outputs default to the monitored folder in monitor mode, otherwise ./data relative to the launch directory.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument("-f", "--file", action="append", default=[],
                        help="MKV, MP4 or WebM filename or explicit path; repeat -f to process multiple files")
    inputs.add_argument("--youtube", action="append", metavar="URL",
                        help="Download one completed YouTube video with audio to the output directory; requires online mode")
    cookies = p.add_mutually_exclusive_group()
    cookies.add_argument("--cookies-from-browser", metavar="BROWSER[:PROFILE]",
                         help="Use the selected browser session if a YouTube download requires sign-in")
    cookies.add_argument("--cookies", type=Path, metavar="FILE",
                         help="Use a Netscape cookie file if a YouTube download requires sign-in")
    inputs.add_argument("--input-dir", type=Path, metavar="DIR",
                        help="Scan MKV files in this directory without subfolders; defaults to ./data; cannot combine with -f")
    inputs.add_argument("--monitor-dir", type=Path, metavar="DIR", nargs="?", const=True,
                        help="Monitor growing MKVs; omit DIR for ~/Movies on macOS or ~/Videos on Linux/Windows; wait for OBS finalization and 30s stability")
    p.add_argument("--transcription-model", choices=(core.ONLINE_MODE, "whisperx", "mlx", core.COMBINED_MODE, core.ALL_MODE),
                   default=core.DEFAULT_TRANSCRIPTION_MODEL,
                   help="All modes use final GPT text reconciliation unless --offline. "
                        "gpt-transcribe-online: API words only; whisperx: local WhisperX Turbo; "
                        "mlx: local MLX Turbo; gpt-transcribe+whisperx: both sources + GPT reconciliation; "
                        "all: GPT-Transcribe, WhisperX and MLX followed by GPT reconciliation")
    p.add_argument("--diarization-model", choices=("nemotron", "community-1"), default="nemotron",
                   help="Local automatic voice model; Community-1 needs gated HF access for download. Ignored for API-only recognition")
    p.add_argument("--output-dir", type=Path, help="Output directory; defaults to the monitor folder in monitor mode, otherwise ./data in the launch directory")
    # Keep backend/cache settings stable; isolated callers may override the namespace.
    p.set_defaults(language="auto", vocabulary="", models_dir=core.APP_DATA / "models",
                   cache_dir=core.APP_DATA / ".cache")
    configured_model = os.getenv("SCRIBE_SUMMARIZE_MODEL")
    p.set_defaults(text_model_overridden=configured_model is not None)
    p.add_argument("--summarize-model", type=parse_model_spec, action=TextModelOverride, metavar="MODEL[:EFFORT]|none",
                   default=configured_model if configured_model is not None else f"{summarization.DEFAULT_SUMMARY_MODEL}:{summarization.DEFAULT_SUMMARY_EFFORT}",
                   help="Recording summary model/effort. An explicit model also overrides final reconciliation, "
                        f"which defaults to {reconciliation.DEFAULT_MODEL}:{reconciliation.DEFAULT_EFFORT}. Local-file header inference uses Sol medium. "
                        "none disables reports; final reconciliation still runs unless --offline")
    p.add_argument("--report-tabs", type=summarization.parse_report_tabs, action=summarization.ReportTabsAction,
                   nargs="+", metavar="LEVEL[,LEVEL]",
                   default=os.getenv("SCRIBE_REPORT_TABS", summarization.DEFAULT_REPORT_TABS),
                   help="HTML summary levels 1–10, e.g. 1,5,10. Every HTML report includes the transcript. "
                        "Overrides SCRIBE_REPORT_TABS from .env; levels keep their order within menus. "
                        "1 brief, 5 expanded, 10 detailed; short sources stay short")
    p.add_argument("--judge", action="store_true",
                   help="Also assess the conversation as a debate and write NAME.judge.html beside the summary: "
                        "one research request with web search. Needs speaker-labelled turns and online mode")
    p.add_argument("--judge-model", type=parse_judge_model, metavar="MODEL[:EFFORT]",
                   help="Debate judge model/effort for --judge; defaults to SCRIBE_JUDGE_MODEL, then the judge's built-in model")
    p.add_argument("--force", action="store_true", help="Process completed pairs again; bypass recognition/API caches")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--transcribe-only", action="store_true", help="Alias for --summarize-model none; final GPT reconciliation still uses the API unless --offline")
    group.add_argument("--summary-only", action="store_true", help="Generate HTML reports from internal final JSON; preserve existing log exports")
    p.add_argument("--offline", action="store_true", help="Force local recognition; no API calls, downloads, HTML reports or --youtube; retain explicit mlx, otherwise use whisperx")
    p.add_argument("--setup", action="store_true",
                   help="Prepare media tools and local models and exit; scribe.sh also prepares data/.venv. No recordings or API key required")
    p.add_argument("--verify-models", action="store_true", help="Verify model SHA-256 hashes as well as sizes")
    p.add_argument("--show-prompt", action="store_true", help="Print the summary prompt and exit")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    core.load_env()
    parser = build_parser()
    args = parser.parse_args(argv, namespace=Options())
    if args.youtube and args.offline:
        parser.error(media_input.YOUTUBE_OFFLINE_ERROR)
    if args.youtube and (len(args.youtube) != 1 or args.setup or args.show_prompt):
        parser.error("--youtube takes exactly one URL and cannot be combined with --setup or --show-prompt.")
    if not args.youtube and (args.cookies is not None or args.cookies_from_browser is not None):
        parser.error("--cookies and --cookies-from-browser require --youtube.")
    video_id = ""  # set below whenever --youtube is given
    if args.youtube:
        try:
            video_id = media_input.youtube_id(args.youtube[0])
        except media_input.MediaError as exc:
            parser.error(str(exc))
    if args.judge_model is not None and not args.judge:
        parser.error("--judge-model requires --judge.")
    if args.judge and args.offline:
        parser.error("--judge requires online mode: the debate judge is an API request.")
    if args.judge and args.transcription_model == core.ONLINE_MODE and not args.summary_only:
        parser.error(f"--judge needs speaker-labelled turns, which {core.ONLINE_MODE} does not produce. "
                     "Choose another --transcription-model.")
    if args.monitor_dir is not None and (args.summary_only or args.force or args.setup or args.show_prompt):
        raise core.AppError("--monitor-dir cannot be combined with --summary-only, --force, --setup, or --show-prompt.")
    if args.show_prompt:
        levels = summarization.summary_levels(args.report_tabs)
        if levels:
            core.say(summarization.summary_batch_prompt(levels))
        else:
            core.say("No summary levels selected. The HTML report embeds the full transcript.")
        return 0
    recording_pipeline.configure_mode(args)
    if args.judge:
        args.judge_model = recording_pipeline.judge_model(args)
    args.models_dir = args.models_dir.expanduser().resolve()
    args.cache_dir = args.cache_dir.expanduser().resolve()
    if args.monitor_dir is True:
        args.monitor_dir = recording_monitor.default_monitor_directory()
    if args.monitor_dir is not None:
        args.monitor_dir = args.monitor_dir.expanduser().resolve()
    default_output = args.monitor_dir if args.monitor_dir is not None else Path.cwd() / "data"
    args.output_dir = (args.output_dir if args.output_dir is not None else default_output).expanduser().resolve()
    if args.summary_only and args.summarize_model is None:
        core.say("Report generation is disabled; nothing to do.")
        return 0
    if args.setup:
        if not args.offline:
            try:
                media_input.ensure_media_tools(core.say)
            except media_input.MediaError as exc:
                raise core.AppError(str(exc)) from None
        model_setup.ensure_models(args.models_dir, args.offline, args.verify_models,
                      transcription_model=args.transcription_model, diarization_model=args.diarization_model)
        core.say("API-only mode needs no local models." if args.transcription_model == core.ONLINE_MODE else "Selected models are ready.")
        return 0
    if args.monitor_dir is not None:
        return recording_monitor.monitor_directory(args)
    if args.youtube:
        return recording_pipeline.process_youtube(video_id, args)
    files = collect_files(args.file, Path.cwd(), args.input_dir)
    return recording_pipeline.process_files(files, args)


if __name__ == "__main__":
    # Isolated (-I) execution omits src from sys.path; the helper has no optional
    # dependencies. Start only at the CLI boundary, never while importing tests.
    import runpy
    try:
        console_log = runpy.run_path(str(SOURCE_DIR / "console_log.py"))
    except (OSError, ImportError) as exc:
        print(f"WARNING: Console file logging unavailable: {exc}", file=sys.stderr)
        console_log = None
    if console_log is not None and not console_log["supervised"]():
        raise SystemExit(console_log["run"]([sys.executable, "-I", "-B", str(SOURCE_DIR / "scribe.py"), *sys.argv[1:]]))
    # System Python delegates dependency preparation to the launcher. Compare
    # prefixes, not resolved executables: venv interpreters can be symlinks.
    managed = {core.APP_DATA / ".venv", core.APP_DATA / "runtime/python", core.APP_DATA / "runtime/venv"}
    if Path(sys.prefix).resolve() not in {path.resolve() for path in managed}:
        os.execv("/bin/bash", ["bash", str(core.APP_DIR / "scribe.sh"), *sys.argv[1:]])
    try:
        raise SystemExit(main())
    except core.AppError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        print("\nInterrupted by the user. Completed output files have been preserved.", file=sys.stderr)
        raise SystemExit(130)
