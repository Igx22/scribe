"""Command-line workflows for acquiring, revising and rendering the judgment kept in a cache directory."""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys
from typing import Literal, TypedDict, cast

import billing
import core
import openai_api

from . import api, bundle, model, show

MODEL_ENV = "SCRIBE_JUDGE_MODEL"


class Options(argparse.Namespace):
    """The parsed judge.sh command line. A subcommand sets only its own options; the code reads them in that mode."""
    mode: Literal["research", "revise", "render", "show"]
    cache: Path
    # research
    log: Path
    language: model.Language | None
    assessed_on: date | None
    no_search: bool
    # revise
    edit: list[str]
    instructions: str
    # research and revise
    judge_model: tuple[str, str]
    max_output_tokens: int | None
    # research, revise and render
    html: Path | None
    # show
    grades: bool
    totals: bool
    usage: bool
    turns: tuple[int, int] | None
    compare: Path | None


class ResponseCheckpoint(TypedDict):
    """`.response.json` in a case directory: a paid response kept until its judgment is committed."""
    request_sha256: str
    assessed_on: str
    analysis: object
    receipt: api.Receipt


def parse_model_spec(value: str) -> tuple[str, str]:
    """One MODEL[:EFFORT] value, in the form scribe.sh takes for --summarize-model."""
    try:
        # Scribe's "none" switches reports off; a judgment always needs a model.
        model.require(value.strip().lower() != "none", "A judgment needs a model.")
        return openai_api.parse_model_spec(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Use MODEL[:EFFORT], e.g. {api.DEFAULT_MODEL}:{api.DEFAULT_EFFORT}.") from None


def default_model_spec() -> str:
    """The selection used without --judge-model: SCRIBE_JUDGE_MODEL from the environment or .env, else the built-in."""
    configured = os.getenv(MODEL_ENV)
    return configured if configured is not None else f"{api.DEFAULT_MODEL}:{api.DEFAULT_EFFORT}"


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(prog="judge.sh", description="Research once and render a standalone debate report.")
    modes = app.add_subparsers(dest="mode", required=True)
    research_cmd = modes.add_parser("research", help="Assess a timestamped transcript in one API request.")
    research_cmd.add_argument("--log", type=Path, required=True, metavar="FILE",
                              help="Speaker-labelled Scribe transcript.")
    research_cmd.add_argument("--language", choices=tuple(model.LANGUAGE_SCRIPTS),
                              help="Report language; by default the language of the transcript.")
    research_cmd.add_argument("--assessed-on", type=date.fromisoformat, metavar="YYYY-MM-DD")
    research_cmd.add_argument("--no-search", action="store_true",
                              help="Use only the supplied transcript and derivations.")
    revise_cmd = modes.add_parser("revise", help="Revise selected judgments in one API request with search disabled.")
    revise_cmd.add_argument("--edit", action="append", required=True, metavar="FIELD",
                            help="Repeat to unlock more fields.")
    revise_cmd.add_argument("--instructions", required=True)
    builtin = f"{api.DEFAULT_MODEL}:{api.DEFAULT_EFFORT}"
    for command in (research_cmd, revise_cmd):
        command.add_argument("--judge-model", type=parse_model_spec, metavar="MODEL[:EFFORT]", default=default_model_spec(),
                             help=f"Model and reasoning effort; a bare model uses {openai_api.BARE_MODEL_EFFORT}. "
                                  f"Overrides {MODEL_ENV} from the environment or .env. Built-in default: {builtin}.")
        command.add_argument("--max-output-tokens", type=int,
                             help="Output budget including reasoning; defaults to the model's known limit.")
    render_cmd = modes.add_parser("render", help="Rebuild HTML and section JSON locally.")
    for command in (research_cmd, revise_cmd, render_cmd):
        command.add_argument("--cache", type=Path, required=True, metavar="DIR",
                             help="Case directory: the saved judgment, its views and the judgments it superseded.")
        command.add_argument("--html", type=Path, metavar="FILE",
                             help="Also write the standalone report to this file.")
    show_cmd = modes.add_parser("show", help="Print grades, totals, turns or usage of a saved judgment. Writes nothing.")
    show_cmd.add_argument("--cache", type=Path, required=True, metavar="DIR", help="Case directory holding report.json.")
    show_cmd.add_argument("--grades", action="store_true", help="Grades per issue and speaker; a dash is no grade.")
    show_cmd.add_argument("--totals", action="store_true", help="Weighted points per axis, as the report counts them.")
    show_cmd.add_argument("--usage", action="store_true", help="Returned token usage per run and in total.")
    show_cmd.add_argument("--turns", type=show.turn_range, metavar="N|FIRST-LAST", help="Transcript turns, e.g. 430-445.")
    show_cmd.add_argument("--compare", type=Path, metavar="DIR",
                          help="Another case directory: list the grades and totals that differ.")
    return app


def execute(args: Options, transcript: model.TextSnapshot | None = None) -> Path | None:
    """Run one command. A caller that holds the transcript passes its snapshot; research otherwise reads --log."""
    cache = args.cache
    if args.mode == "show":
        # Read only: no lock, no refresh, nothing written into either case directory.
        print(show.text(args))
        return None
    if args.mode == "research":
        if transcript is None:
            model.require(args.log.is_file(), f"Transcript not found: {args.log}")
            transcript = model.snapshot(args.log.name, args.log.read_bytes().decode("utf-8"))
        bundle.claim(cache)
    elif not bundle.has_master(cache):
        raise ValueError(f"No judgment in {cache}. Run research first.")
    with bundle.cache_lock(cache):
        if args.mode == "render":
            judge = bundle.load(cache)
            bundle.refresh(judge, cache)
        elif args.mode == "research":
            judge = research(args, cast(model.TextSnapshot, transcript))  # research mode set it above
        else:
            judge = revise(args)
        if args.html:
            bundle.export_html(judge, args.html)
    return args.html or cache / "report.html"


def read_checkpoint(path: Path) -> ResponseCheckpoint | None:
    if not os.path.lexists(path):
        return None
    model.require(path.is_file() and not path.is_symlink(), f"Invalid response checkpoint: {path}")
    saved = json.loads(path.read_bytes())
    model.require(isinstance(saved, dict) and {"request_sha256", "assessed_on", "analysis", "receipt"} <= saved.keys(),
                  f"Invalid response checkpoint: {path}")
    return cast(ResponseCheckpoint, saved)  # an object with these keys (required above), as respond saved it


def current_algorithm() -> model.TextSnapshot:
    path = model.ROOT / "prompts" / "algorithm.md"
    return model.snapshot(path.name, path.read_text(encoding="utf-8"))


def request(args: Options, algorithm: model.TextSnapshot, content: api.RequestInput) -> tuple[openai_api.Request, str]:
    engine, effort = args.judge_model
    limit = args.max_output_tokens if args.max_output_tokens is not None else openai_api.model_limits(engine)[1]
    model.require(limit > 0, "The output token limit must be positive.")
    params = api.payload(algorithm["text"], content, engine, effort, limit)
    return params, model.digest(openai_api.compact_json(params))


def respond(args: Options, params: openai_api.Request, request_hash: str, when: str,
            pending: ResponseCheckpoint | None) -> tuple[object, api.Receipt]:
    """One submission per request: a response that completed earlier is replayed instead of bought again."""
    checkpoint = args.cache / bundle.CHECKPOINT
    if pending:
        model.require(pending["request_sha256"] == request_hash,
                      f"{checkpoint} holds the response to a different request. Repeat that command, "
                      "or delete the file to discard the response.")
        print("Reusing completed OpenAI response. API requests: 0.")
        return pending["analysis"], pending["receipt"]
    candidate, receipt = api.call_once(params, billing.resolve())
    # Within a Scribe recording run the paid request joins that run's usage; a replayed response adds none.
    openai_api.record_text_usage({"id": receipt.get("response_id"), "usage": receipt.get("usage"), "status": "completed"},
                                 receipt.get("model"), receipt.get("effort"), receipt.get("service_tier"),
                                 receipt.get("web_search_calls", 0), billing=receipt.get("billing", "api-key"))
    core.save_json(checkpoint, {"request_sha256": request_hash, "assessed_on": when,
                                "analysis": candidate, "receipt": receipt})
    return candidate, receipt


def reuse(args: Options, judge: model.Judgment) -> model.Judgment:
    bundle.refresh(judge, args.cache)
    print("Reused saved judgment. API requests: 0.")
    return judge


def report_usage(receipt: api.Receipt) -> None:
    paid = ", paid by the ChatGPT plan" if receipt.get("billing") == "chatgpt-plan" else ""
    print(f"{receipt['model']} / {receipt['effort']}, web calls: {receipt['web_search_calls']}, "
          f"returned usage: {json.dumps(receipt['usage'])}{paid}")


def report_untraced(sources: list[model.JudgeSource]) -> None:
    """Name the citations the search trace does not confirm; the report is published either way."""
    if sources:
        print(f"WARNING: {len(sources)} web source(s) absent from this request's search trace, compared by host "
              "and path. The report is published as returned:")
        for source in sources:
            print(f"  {source['id']} {source['url']}")


def research(args: Options, source: model.TextSnapshot) -> model.Judgment:
    cache, algorithm = args.cache, current_algorithm()
    if args.html:
        bundle.check_html_target(args.html, source["sha256"])
    existing = bundle.load(cache) if bundle.has_master(cache) else None
    pending = None if existing else read_checkpoint(cache / bundle.CHECKPOINT)
    previous = existing.report if existing else (pending or {})
    when = args.assessed_on.isoformat() if args.assessed_on else previous.get("assessed_on") or date.today().isoformat()
    language = args.language
    if not language:
        language = model.detect_language(source["text"])
        print(f"Report language: {language} (detected from the transcript).")
    params, request_hash = request(args, algorithm, api.research_input(source, language, when, not args.no_search))
    if existing:
        # Revisions append runs, so the investigation that opened the case is always the first one.
        if (existing.report["runs"][0].get("request_sha256") != request_hash
                or existing.report["transcript"] != source or existing.research_method != algorithm):
            raise ValueError(f"{cache} holds a different judgment. Use render or choose a new cache directory.")
        return reuse(args, existing)

    analysis, receipt = respond(args, params, request_hash, when, pending)
    run: model.JudgeRun = {"mode": "research", "request_sha256": request_hash, "algorithm_sha256": algorithm["sha256"],
                           **receipt}
    # Judgment validates the analysis against the report schema.
    judge = model.Judgment(model.make_report(cast(model.Analysis, analysis), source, algorithm, when, [run]))
    model.require(judge.data["header"]["language"] == language, "Report language differs from the request.")
    bundle.commit(judge, cache)
    report_usage(receipt)
    report_untraced(api.untraced_sources(judge, receipt))
    return judge


def revision_request(args: Options, algorithm: model.TextSnapshot,
                     prior: model.Judgment) -> tuple[list[str], openai_api.Request, str]:
    paths = api.edit_paths(prior, args.edit)
    params, request_hash = request(args, algorithm, api.revise_input(prior, paths, args.instructions))
    return paths, params, request_hash


def revise(args: Options) -> model.Judgment:
    cache, algorithm = args.cache, current_algorithm()
    current = bundle.load(cache)
    model.require(args.instructions.strip(), "A revision needs an instruction.")
    if args.html:
        bundle.check_html_target(args.html, current.report["transcript"]["sha256"])
    runs = current.report["runs"]
    last = runs[-1]
    if last.get("mode") == "revise" and last.get("parent_sha256"):
        # The request embeds the judgment it revises, so only the superseded master can show
        # that this command already produced the current one.
        parent = bundle.superseded(cache, len(runs) - 1, last["parent_sha256"])
        if parent and revision_request(args, algorithm, parent)[2] == last.get("request_sha256"):
            return reuse(args, current)

    paths, params, request_hash = revision_request(args, algorithm, current)
    when = current.report["assessed_on"]
    candidate, receipt = respond(args, params, request_hash, when, read_checkpoint(cache / bundle.CHECKPOINT))
    analysis = api.apply_edits(current, candidate, paths)
    run: model.JudgeRun = {"mode": "revise", "request_sha256": request_hash, "algorithm_sha256": algorithm["sha256"],
                           **receipt, "allowed_paths": paths, "instructions": args.instructions,
                           "parent_sha256": bundle.fingerprint(current)}
    judge = model.Judgment(model.make_report(analysis, current.report["transcript"], algorithm, when, [*runs, run],
                                             research_method=current.research_method))
    bundle.commit(judge, cache, parent=current)
    report_usage(receipt)
    return judge


def main() -> int:
    core.load_env()  # Before the parser: .env supplies the model default as well as the billing settings.
    args = parser().parse_args(namespace=Options())
    try:
        if args.mode in ("research", "revise"):
            print(billing.console_line())
            if models := billing.models_line():
                print(models)
        path = execute(args)
    except (ValueError, KeyError, OSError, core.AppError) as exc:
        print(f"judge: {exc}", file=sys.stderr)
        return 1
    if path is not None:
        print(path.resolve())
    return 0
