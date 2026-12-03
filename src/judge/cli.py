"""Command-line workflows for acquiring, revising and rendering a judgment."""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

import core
import openai_api

from . import api, bundle, model


def parser():
    app = argparse.ArgumentParser(prog="judge", description="Research once and render a standalone debate report.")
    modes = app.add_subparsers(dest="mode", required=True)
    research = modes.add_parser("research", help="Assess a timestamped transcript in one API request.")
    research.add_argument("transcript", type=Path)
    research.add_argument("--language", choices=("en", "ru"), required=True)
    research.add_argument("--assessed-on", type=date.fromisoformat, metavar="YYYY-MM-DD")
    research.add_argument("--no-search", action="store_true", help="Use only the supplied transcript and derivations.")
    revise = modes.add_parser("revise", help="Revise selected judgments in one API request with search disabled.")
    revise.add_argument("report", type=Path, help="Case directory or report.json")
    revise.add_argument("--edit", action="append", required=True, metavar="FIELD", help="Repeat to unlock more fields.")
    revise.add_argument("--instructions", required=True)
    for command in (research, revise):
        command.add_argument("--out", type=Path, required=True, help="New case directory; identical requests reuse it.")
        command.add_argument("--model", default=api.DEFAULT_MODEL)
        command.add_argument("--effort", choices=("low", "medium", "high", "xhigh"),
                             default="high" if command is research else "low")
        command.add_argument("--max-output-tokens", type=int,
                             help="Output budget including reasoning; defaults to the model's known limit.")
    render_cmd = modes.add_parser("render", help="Rebuild HTML and section JSON locally.")
    render_cmd.add_argument("report", type=Path, help="Case directory or report.json")
    render_cmd.add_argument("--html", type=Path, help="Export only HTML to a separate filename.")
    return app


def execute(args):
    if args.mode == "render":
        canonical, judge = bundle.load(args.report)
        if args.html:
            bundle.export_html(judge, args.html)
        else:
            bundle.refresh(judge, canonical.parent)
        return args.html or canonical.parent / "report.html"

    with bundle.case_lock(args.out):
        return acquire(args)


def read_checkpoint(path):
    if not os.path.lexists(path):
        return None
    model.require(path.is_file() and not path.is_symlink(), f"Invalid response checkpoint: {path}")
    saved = json.loads(path.read_bytes())
    model.require(isinstance(saved, dict) and {"request_sha256", "assessed_on", "analysis", "receipt"} <= saved.keys(),
                  f"Invalid response checkpoint: {path}")
    return saved


def acquire(args):
    existing = None
    if os.path.lexists(args.out):
        if not args.out.is_dir() or args.out.is_symlink() or not (args.out / "report.json").is_file():
            raise ValueError(f"Choose a new case directory: {args.out}")
        _, existing = bundle.load(args.out)
    checkpoint = args.out.parent / f".{args.out.name}.response.json"
    pending = None if existing else read_checkpoint(checkpoint)
    algorithm_path = model.ROOT / "prompts" / "algorithm.md"
    algorithm = model.snapshot(algorithm_path.name, algorithm_path.read_text(encoding="utf-8"))
    old_runs = []
    if args.mode == "research":
        source = model.snapshot(args.transcript.name, args.transcript.read_bytes().decode("utf-8"))
        previous = existing.report if existing else (pending or {})
        when = args.assessed_on.isoformat() if args.assessed_on else previous.get("assessed_on") or date.today().isoformat()
        content = api.research_input(source, args.language, when, not args.no_search)
        research_method = algorithm
    else:
        _, prior = bundle.load(args.report)
        when = prior.report["assessed_on"]
        source, research_method = prior.report["transcript"], prior.research_method
        old_runs = prior.report["runs"]
        paths = api.edit_paths(prior, args.edit)
        model.require(args.instructions.strip(), "A revision needs an instruction.")
        content = api.revise_input(prior, paths, args.instructions)

    limit = args.max_output_tokens if args.max_output_tokens is not None else openai_api.model_limits(args.model)[1]
    model.require(limit > 0, "The output token limit must be positive.")
    params = api.payload(algorithm["text"], content, args.model, args.effort, limit)
    request_hash = model.digest(openai_api.compact_json(params))
    if existing:
        last = existing.report["runs"][-1]
        if (last.get("request_sha256") != request_hash or existing.report["transcript"] != source
                or existing.research_method != research_method
                or (args.mode == "revise" and existing.report["runs"][:-1] != old_runs)):
            raise ValueError(f"{args.out} holds a different judgment. Use render or choose a new directory.")
        bundle.refresh(existing, args.out)
        print("Reused saved judgment. API requests: 0.")
        return args.out / "report.html"

    if pending:
        model.require(pending["request_sha256"] == request_hash,
                      f"{checkpoint} belongs to a different request. Choose a new case directory.")
        candidate, receipt = pending["analysis"], pending["receipt"]
        print("Reusing completed OpenAI response. API requests: 0.")
    else:
        core.load_env()
        candidate, receipt = api.call_once(params, os.getenv("OPENAI_API_KEY"))
        core.save_json(checkpoint, {"request_sha256": request_hash, "assessed_on": when,
                                    "analysis": candidate, "receipt": receipt})
    analysis = api.apply_edits(prior, candidate, paths) if args.mode == "revise" else candidate
    run = {"mode": args.mode, "request_sha256": request_hash, "algorithm_sha256": algorithm["sha256"], **receipt}
    if args.mode == "revise":
        run.update(allowed_paths=paths, instructions=args.instructions)
    report = model.make_report(analysis, source, algorithm, when, [*old_runs, run], research_method=research_method)
    judge = model.Judgment(report)
    if args.mode == "research":
        model.require(judge.data["header"]["language"] == args.language, "Report language differs from the request.")
        api.check_sources(judge, receipt)
    bundle.publish(judge, args.out)
    checkpoint.unlink()
    print(f"{receipt['model']} / {receipt['effort']}, web calls: {receipt['web_search_calls']}, "
          f"returned usage: {json.dumps(receipt['usage'])}")
    return args.out / "report.html"


def main():
    args = parser().parse_args()
    try:
        path = execute(args)
    except (ValueError, KeyError, OSError, core.AppError) as exc:
        print(f"judge: {exc}", file=sys.stderr)
        return 1
    print(path.resolve())
    return 0
