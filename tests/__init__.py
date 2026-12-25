"""Load this portable application's sources without installing the project."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


# The real launcher native_* functions, for tests that run one with every system call replaced.
LAUNCHER_NATIVES: dict[str, Callable[..., Any]] = {}


def isolate_launcher() -> None:
    """No test shows a window, opens a console window or a browser, or exits the test process.

    Every launcher native_* function is replaced before any test runs: a report opens nowhere, the
    window's payment line is a fixed API key line, no Telegram sign-in is saved, and the rest fail
    loudly. A test that exercises one patches it again.
    """
    import launcher

    def refuse(*args, **kwargs):
        raise AssertionError("A test reached a launcher native_* function that it did not replace.")

    for name in dir(launcher):
        if name.startswith("native_"):
            LAUNCHER_NATIVES[name] = getattr(launcher, name)
            setattr(launcher, name, refuse)
    setattr(launcher, "native_open_reports", lambda paths: True)
    setattr(launcher, "native_billing_line", lambda: ("Pays with API key · per request", False))
    setattr(launcher, "native_telegram_line", lambda: launcher.NOT_SIGNED_IN)


isolate_launcher()


# The real billing.setup_dialogue, for the tests of the payment question.
BILLING_SETUP_DIALOGUE: Callable[[], None] = lambda: None


def isolate_billing() -> None:
    """No test reads or writes the real ChatGPT sign-in, or asks the payment question at the terminal that runs it.

    CREDENTIALS points into an empty temporary folder; a test of the sign-in patches it again with a
    folder of its own. --setup asks the question when standard input is a terminal, which it is when
    the tests run from one, so setup_dialogue does nothing; BILLING_SETUP_DIALOGUE keeps the real one.
    """
    global BILLING_SETUP_DIALOGUE
    import atexit
    import shutil
    import tempfile
    import billing

    folder = tempfile.mkdtemp(prefix="scribe-tests-")
    atexit.register(shutil.rmtree, folder, True)
    billing.CREDENTIALS = Path(folder) / "chatgpt.json"
    BILLING_SETUP_DIALOGUE = billing.setup_dialogue
    setattr(billing, "setup_dialogue", lambda: None)


isolate_billing()


# The real telegram_video.download_release, for the test of its network errors.
TELEGRAM_DOWNLOAD_RELEASE: Callable[[str], bytes] = lambda url: b""


def isolate_telegram() -> None:
    """No test reaches the real Telegram session or the user's ~/.tdl, the terminal that runs it, or TDL's release page.

    The session and the TDL program live in an empty temporary folder; TDL's HOME is the session
    folder. A run has no terminal, and downloading TDL fails loudly. A test of the sign-in replaces
    all of them again.
    """
    global TELEGRAM_DOWNLOAD_RELEASE
    import atexit
    import shutil
    import tempfile
    import telegram_video

    def refuse(url):
        raise AssertionError("A test reached TDL's release page.")

    folder = tempfile.mkdtemp(prefix="scribe-tests-")
    atexit.register(shutil.rmtree, folder, True)
    telegram_video.SESSION = Path(folder) / "telegram"
    telegram_video.TDL_FOLDER = Path(folder) / "tdl"
    TELEGRAM_DOWNLOAD_RELEASE = telegram_video.download_release
    setattr(telegram_video, "open_terminal", lambda: None)
    setattr(telegram_video, "download_release", refuse)


isolate_telegram()

if TYPE_CHECKING:
    from judge import cli as judge_cli
    import recording_pipeline
    import scribe


def apple_silicon():
    """Run a test as on macOS 14 with Apple Silicon, whatever the host: the MLX modes exist only there.

    Use it as a decorator on a test of the mlx or all mode, so that the test also passes on Linux.
    """
    import platform
    return patch.multiple(platform, system=lambda: "Darwin", machine=lambda: "arm64",
                          mac_ver=lambda: ("14.0", ("", "", ""), ""))


def parse_options(argv) -> scribe.Options:
    """scribe.sh options parsed as scribe.main parses them."""
    import scribe
    return scribe.build_parser().parse_args(argv, namespace=scribe.Options())


def partial_options(**attrs) -> scribe.Options:
    """Only the options a test exercises; the code under test reads no others."""
    return cast("scribe.Options", SimpleNamespace(**attrs))


def judge_options(argv) -> judge_cli.Options:
    """judge.sh options parsed as the judge's main parses them."""
    from judge import cli
    return cli.parser().parse_args(argv, namespace=cli.Options())


def summary_answers(text):
    def generate(*args, levels):
        return {level: text(level) if callable(text) else text for level in levels}
    return generate


@contextmanager
def runtime_paths(*, cache_dir=None, models_dir=None):
    """Isolate main() tests without exposing filesystem overrides in the CLI."""
    import scribe
    build_parser = scribe.build_parser

    def isolated_parser():
        parser = build_parser()
        if cache_dir is not None:
            parser.set_defaults(cache_dir=cache_dir)
        if models_dir is not None:
            parser.set_defaults(models_dir=models_dir)
        return parser

    with patch.object(scribe, "build_parser", side_effect=isolated_parser):
        yield


def seed_final(source, args, text="Reviewed conversation."):
    """Create a structured cache fixture from test-owned data, never an export."""
    import hashlib
    import core
    import reconciliation
    import recording_pipeline
    import report_html
    signature = core.source_signature(source)
    cache = args.cache_dir / signature["sha256"]
    cache.mkdir(parents=True, exist_ok=True)
    core.open_manifest(cache, signature, source)
    turns = []
    for i, turn in enumerate(report_html.report_turns(text)):
        row = {"start": i * 2, "end": i * 2 + 2, "speaker": i + 1,
               "text": turn["text"], "uncertain": False}
        if turn["speaker"] != "UNKNOWN SPEAKER":
            row["speaker_name"] = turn["speaker"]
        turns.append(row)
    # A minimal final: no recognition sources, only the turns the report renders.
    final = cast("recording_pipeline.FinalTranscript", {"source_name": source.name, "turns": turns, "supplements": [], "duration": len(turns) * 2,
             "provenance": "",
             "api_only": False, "recognizer": "whisperx", "diarizer": "nemotron",
             "status": "complete", "pipeline_complete": True, "source_mode": "gpt-reconciled",
             "sources": {}, "source_reports": []})
    request: recording_pipeline.FinalRequest = {"settings": recording_pipeline.recognition_settings(source, args, signature),
               "selection": {"transcription_model": args.transcription_model}}
    if not args.offline:
        model, effort = reconciliation.reconciliation_model(args)
        request["selection"]["fusion"] = {"model": model, "effort": effort, "version": 4,
            "prompt": hashlib.sha256((reconciliation.FUSION_PROMPT + reconciliation.SINGLE_SOURCE_PROMPT + reconciliation.FULL_CONTEXT_PROMPT).encode()).hexdigest(),
            "planning": reconciliation.reconciliation_policy(model)}
    reference = recording_pipeline.persist_final(cache, request, final)
    log, _ = recording_pipeline.output_paths(source, args.output_dir)
    recording_pipeline.select_final(cache, reference, log, request)
    transcript = recording_pipeline.materialize_final(cache, reference, final, source)
    core.atomic_write(log, transcript)
    core.save_json(recording_pipeline.output_state_path(cache, log), {**request, "final": reference,
                      "pipeline_complete": True, "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest()})
    return transcript


def fixed_anchors(payload):
    """The SOURCE B anchors one reconciliation part request asks the model to return."""
    ids = set(payload["output_scope"]["fixed_anchor_ids"])
    return [a for a in payload["source_b_anchors"] if a["id"] in ids]
