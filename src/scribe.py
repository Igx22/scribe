#!/usr/bin/env python3
"""scribe: media → selectable recognition and diarization → log and summary.

Run with ./scribe.sh. This module is the command-line entry point; each feature
lives in a sibling module together with its prompts. Without arguments, or with
--ui, it opens the launcher window instead.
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

import billing
import core
import launcher
import media_input
import model_setup
import openai_api
import reconciliation
import recording_monitor
import recording_pipeline
import summarization
import telegram_video

VERSION = "0.3"


class Options(argparse.Namespace):
    """Parsed scribe.sh options as the pipeline sees them once `main` has normalized them.

    Until then argparse leaves `monitor_dir` as True for a bare --monitor-dir and
    `output_dir` as None. Annotations only: a class value would hide the parser default.
    """
    file: list[str]
    youtube: list[str] | None
    tg_video: list[str] | None
    tg_video_download: list[str] | None
    cookies_from_browser: str | None
    cookies: Path | None
    monitor_dir: Path | None
    ui: bool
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


def collect_files(file_args: Sequence[str], cwd: Path) -> list[Path]:
    """Resolve -f values: a bare name is searched in cwd/data and the video folder, a path is relative to cwd.

    The video folder is ~/Movies on macOS and ~/Videos on Linux, the folder --monitor-dir watches by default.
    """
    data_dir = cwd / "data"
    paths = []
    for value in file_args:
        if "/" not in value:
            videos = recording_monitor.default_monitor_directory()
            candidates = [data_dir / value, videos / value]
            matches = list(dict.fromkeys(p.resolve() for p in candidates if p.is_file()))
            if not matches:
                raise core.AppError(f"File not found: {value}. Searched: "
                               + ", ".join(str(p) for p in candidates))
            if len(matches) > 1:
                raise core.AppError(f"Ambiguous filename: {value}. Found in both ./data and ~/{videos.name}. "
                               "Pass an explicit path with -f: "
                               + ", ".join(str(p) for p in matches))
            paths.append(matches[0])
        else:
            path = Path(value).expanduser()
            paths.append((path if path.is_absolute() else cwd / path).resolve())
    unique = list(dict.fromkeys(paths))
    for path in unique:
        if not path.is_file():
            raise core.AppError(f"File not found: {path}")
        if path.suffix.lower() not in media_input.MEDIA_EXTENSIONS:
            raise core.AppError(f"Expected an MKV, MP4 or WebM file: {path}")
    return unique


def launcher_file(value: str, cwd: Path) -> str:
    """The file --ui fills in: found by the -f rules, else the path as given; the window shows any problem."""
    try:
        return str(collect_files([value], cwd)[0])
    except core.AppError:
        path = Path(value).expanduser()
        return str(path if path.is_absolute() else cwd / path)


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
        raise argparse.ArgumentTypeError("Use MODEL[:EFFORT], e.g. gpt-6.3-astra:max. Omit --judge to skip the judge.") from None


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
                    "Select --youtube, --tg-video, -f files, or --monitor-dir for OBS; --tg-video-download only saves a video. "
                    "Without arguments, or with --ui, a window chooses the source and the options. "
                    "Bare -f names search ./data and ~/Movies on macOS or ~/Videos on Linux. "
                    "Outputs default to the monitored folder in monitor mode, otherwise ./data relative to the launch directory. "
                    "After a successful -f, --youtube or --tg-video run the reports open in the default browser.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument("-f", "--file", action="append", default=[],
                        help="MKV, MP4 or WebM filename or explicit path; repeat -f to process multiple files")
    inputs.add_argument("--youtube", action="append", metavar="URL",
                        help="Download one completed YouTube video with audio to the output directory; requires online mode")
    inputs.add_argument("--tg-video", action="append", metavar="URL",
                        help="Download the video of one Telegram post to the output directory and process it; requires online mode")
    inputs.add_argument("--tg-video-download", action="append", metavar="URL",
                        help="Save the video of one Telegram post to the output directory and stop: no transcript, no report "
                             "and no OpenAI request. Accepts only --output-dir; requires online mode")
    cookies = p.add_mutually_exclusive_group()
    cookies.add_argument("--cookies-from-browser", metavar="BROWSER[:PROFILE]",
                         help="Use the selected browser session if a YouTube download requires sign-in")
    cookies.add_argument("--cookies", type=Path, metavar="FILE",
                         help="Use a Netscape cookie file if a YouTube download requires sign-in")
    inputs.add_argument("--monitor-dir", type=Path, metavar="DIR", nargs="?", const=True,
                        help="Monitor growing MKVs; omit DIR for ~/Movies on macOS or ~/Videos on Linux; wait for OBS finalization and 30s stability")
    p.add_argument("--ui", action="store_true",
                   help="Open the launcher window, as running without arguments does; one -f FILE or one --youtube URL "
                        "fills in its source, and no other option is accepted")
    p.add_argument("--transcription-model", choices=(core.ONLINE_MODE, "whisperx", "mlx", core.COMBINED_MODE, core.ALL_MODE),
                   default=core.DEFAULT_TRANSCRIPTION_MODEL,
                   help="All modes use final GPT text reconciliation unless --offline. "
                        "gpt-transcribe-online: API words only; whisperx: local WhisperX Turbo; "
                        "mlx: local MLX Turbo, Apple Silicon only; gpt-transcribe+whisperx: both sources + GPT reconciliation; "
                        "all: GPT-Transcribe, WhisperX and MLX followed by GPT reconciliation, Apple Silicon only")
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
    p.add_argument("--offline", action="store_true", help="Force local recognition; no API calls, downloads, HTML reports, --youtube, --tg-video or --tg-video-download; retain explicit mlx, otherwise use whisperx")
    p.add_argument("--setup", action="store_true",
                   help="Ask how to pay for OpenAI text requests (ChatGPT plan or API key), prepare media tools and "
                        "local models, and exit; scribe.sh also prepares data/.venv. No recordings required; "
                        "with --offline, or outside a terminal, the payment question is skipped")
    p.add_argument("--verify-models", action="store_true", help="Verify model SHA-256 hashes as well as sizes")
    p.add_argument("--show-prompt", action="store_true", help="Print the summary prompt and exit")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def open_launcher(parser: argparse.ArgumentParser, args: Options) -> int:
    """--ui, or no arguments at all: the window chooses everything but the filled-in source."""
    defaults = vars(parser.parse_args([], namespace=Options()))
    others = [name for name, value in vars(args).items()
              if name not in ("ui", "file", "youtube") and value != defaults.get(name)]
    if others or len(args.file) + len(args.youtube or []) > 1:
        parser.error("--ui takes at most one -f FILE or one --youtube URL and no other option; "
                     "choose the rest in the window.")
    file = launcher_file(args.file[0], Path.cwd()) if args.file else None
    return launcher.run(file=file, url=args.youtube[0] if args.youtube else None)


def output_directory(args: Options) -> Path:
    """--output-dir, or the monitored folder, or ./data in the launch directory."""
    default = args.monitor_dir if args.monitor_dir is not None else Path.cwd() / "data"
    return (args.output_dir if args.output_dir is not None else default).expanduser().resolve()


def telegram_post(parser: argparse.ArgumentParser, option: str, urls: Sequence[str]) -> telegram_video.TelegramPost:
    """The post named by the one URL of a Telegram option."""
    if len(urls) != 1:
        parser.error(f"{option} takes exactly one URL.")
    try:
        return telegram_video.telegram_post(urls[0])
    except media_input.MediaError as exc:
        parser.error(str(exc))


def download_telegram_video(parser: argparse.ArgumentParser, args: Options, argv: Sequence[str]) -> int:
    """--tg-video-download: save one video and stop. No billing source, model or processing option takes part."""
    if args.offline:
        parser.error(telegram_video.OFFLINE_ERROR)
    # Read from argv: an option set to its default value is an error too, a default from .env is not.
    # Abbreviations are disabled, so an option appears there under its full name.
    given = dict.fromkeys(word.partition("=")[0] for word in argv if word.startswith("--"))
    others = [option for option in given if option not in ("--tg-video-download", "--output-dir")]
    if others:
        parser.error("--tg-video-download only saves the video: it accepts --output-dir and cannot be combined with "
                     f"{', '.join(others)}.")
    post = telegram_post(parser, "--tg-video-download", args.tg_video_download or [])
    return telegram_video.download_only(post, output_directory(args))


def main(argv: Sequence[str] | None = None) -> int:
    core.load_env()
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    args = parser.parse_args(argv, namespace=Options())
    if args.ui or not argv:
        return open_launcher(parser, args)
    if args.tg_video_download:
        return download_telegram_video(parser, args, argv)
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
    if args.tg_video and args.offline:
        parser.error(telegram_video.OFFLINE_ERROR)
    if args.tg_video and (args.setup or args.show_prompt):
        parser.error("--tg-video cannot be combined with --setup or --show-prompt.")
    post = telegram_post(parser, "--tg-video", args.tg_video) if args.tg_video else None
    if args.judge_model is not None and not args.judge:
        parser.error("--judge-model requires --judge.")
    if args.judge and args.offline:
        parser.error("--judge requires online mode: the debate judge is an API request.")
    if args.judge and args.transcription_model == core.ONLINE_MODE and not args.summary_only:
        parser.error(f"--judge needs speaker-labelled turns, which {core.ONLINE_MODE} does not produce. "
                     "Choose another --transcription-model.")
    if args.monitor_dir is not None and (args.summary_only or args.force or args.setup or args.show_prompt):
        raise core.AppError("--monitor-dir cannot be combined with --summary-only, --force, --setup, or --show-prompt.")
    if not (args.file or args.youtube or post or args.monitor_dir is not None or args.setup or args.show_prompt):
        parser.error("Choose a source with -f FILE, --youtube URL, --tg-video URL, --tg-video-download URL or --monitor-dir [DIR], "
                     "or run ./scribe.sh without arguments to choose one in a window.")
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
    args.output_dir = output_directory(args)
    if args.summary_only and args.summarize_model is None:
        core.say("Report generation is disabled; nothing to do.")
        return 0
    if args.setup:
        # Asked before the long model download, so the user can answer and leave. A failed sign-in
        # does not stop the download; it is repeated after it.
        payment_error = None
        if not args.offline and sys.stdin is not None and sys.stdin.isatty():
            try:
                billing.setup_dialogue()
            except core.AppError as exc:
                payment_error = exc
        else:
            core.say("Skipped the question of how to pay for OpenAI requests; "
                     "./scribe.sh --setup in a terminal asks it.")
        if not args.offline:
            try:
                media_input.ensure_media_tools(core.say)
            except media_input.MediaError as exc:
                raise core.AppError(str(exc)) from None
        model_setup.ensure_models(args.models_dir, args.offline, args.verify_models,
                      transcription_model=args.transcription_model, diarization_model=args.diarization_model)
        core.say("API-only mode needs no local models." if args.transcription_model == core.ONLINE_MODE else "Selected models are ready.")
        if payment_error is not None:
            print(f"WARNING: {payment_error}\n{billing.UNCHANGED}", file=sys.stderr)
        return 0
    if args.monitor_dir is not None:
        return recording_monitor.monitor_directory(args)
    if args.youtube:
        return recording_pipeline.process_youtube(video_id, args)
    if post is not None:
        return recording_pipeline.process_telegram(post, args)
    files = collect_files(args.file, Path.cwd())
    result = recording_pipeline.process_files(files, args)
    if result == 0:
        recording_pipeline.open_reports(files, args)
    return result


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
