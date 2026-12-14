"""Plain-text views of a saved judgment for the console. Reading only: nothing is written into the cache."""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypedDict, cast

from . import bundle, model, render

DASH = "—"
SECTIONS = ("grades", "totals", "usage")

type Grades = dict[model.Criterion, model.Grade | None]
type GradeRow = tuple[str, model.Weight, str, str, Grades]
"""Issue ID, weight, question, speaker name and grades by criterion."""


class CriterionPoints(TypedDict):
    """One criterion's weighted totals as `--totals` shows and `--compare` compares them."""
    eligible: list[str]
    maximum: int
    points: dict[str, int | None]  # by speaker name


def grade(value: int | None) -> str:
    """A grade that cannot be given is shown as a dash, as in the report."""
    return DASH if value is None else str(value)


def turn_range(value: str) -> tuple[int, int]:
    """N or FIRST-LAST, with or without the TURN prefix."""
    parts = value.upper().replace("TURN", "").split("-")
    try:
        first, last = int(parts[0]), int(parts[-1])
    except ValueError:
        raise ValueError(f"Use --turns N or FIRST-LAST, e.g. 430-445: {value!r}") from None
    model.require(len(parts) <= 2 and 1 <= first <= last, f"Invalid turn range: {value!r}")
    return first, last


def grade_rows(judge: model.Judgment) -> Iterator[GradeRow]:
    """(issue, weight, question, speaker name, grades by axis) in report order, a speaker without a position included."""
    board = render.scoreboard(judge)
    for issue in board["issues"]:
        for speaker, grades in zip(board["speakers"], issue["grades"]):
            yield issue["id"], issue["weight"], issue["question"], speaker["name"], dict(zip(model.AXES, grades))


def grades_text(judge: model.Judgment) -> list[str]:
    """Each issue with its grades by speaker; an agreed issue has none and names its agreement instead."""
    lines: list[str] = []
    current = None
    width = max((len(s["name"]) for s in judge.data["speakers"]), default=0)
    for issue, weight, question, name, grades in grade_rows(judge):
        agreement = judge.agreed_issues.get(issue)
        if issue != current:
            lines.append(f"{issue} (weight {weight}): {question}")
            if agreement:
                lines.append(f"  agreed {agreement['id']}: no grades, outside the totals")
            current = issue
        if not agreement:
            lines.append(f"  {name:<{width}}  " + "  ".join(f"{axis} {grade(grades[axis])}" for axis in model.AXES))
    return lines


def totals(judge: model.Judgment) -> dict[model.Criterion, CriterionPoints]:
    """{axis: {"eligible": [...], "maximum": n, "points": {name: points or None}}} as the report's scoreboard counts them."""
    return {axis["axis"]: {"eligible": axis["eligible"], "maximum": axis["maximum"],
                           "points": {r["name"]: r["points"] for r in axis["results"]}}
            for axis in render.scoreboard(judge)["axes"]}


def totals_text(judge: model.Judgment) -> list[str]:
    lines: list[str] = []
    for axis, total in totals(judge).items():
        points = "  ".join(f"{name} {grade(value)}/{total['maximum']}" for name, value in total["points"].items())
        issues = ", ".join(total["eligible"]) or "none"
        lines.append(f"{axis}  {points}  (issues counted: {issues})")
    return lines


def turns_text(judge: model.Judgment, first: int, last: int) -> list[str]:
    model.require(first <= len(judge.turns), f"The transcript has {len(judge.turns)} turns.")
    lines: list[str] = []
    for n in range(first, min(last, len(judge.turns)) + 1):
        turn = judge.turns[f"TURN{n}"]
        stamp = f" [{turn['start']}–{turn['end']}]" if turn["start"] else ""
        lines += [f"TURN{n}{stamp} {turn['speaker']}", *("  " + line for line in turn["text"].splitlines())]
    return lines


USAGE_FIELDS = (("input", ("input_tokens",)), ("cached", ("input_tokens_details", "cached_tokens")),
                ("output", ("output_tokens",)), ("reasoning", ("output_tokens_details", "reasoning_tokens")),
                ("total", ("total_tokens",)))


def usage_counts(usage: object) -> dict[str, int | None]:
    counts: dict[str, int | None] = {}
    for label, path in USAGE_FIELDS:
        value = usage or {}
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        counts[label] = value if isinstance(value, int) else None
    return counts


def usage_text(judge: model.Judgment) -> list[str]:
    lines: list[str] = []
    total = dict.fromkeys((label for label, _ in USAGE_FIELDS), 0)
    for n, run in enumerate(judge.report["runs"], 1):
        counts = usage_counts(run.get("usage"))
        for label, value in counts.items():
            total[label] += value or 0
        figures = ", ".join(f"{label} {grade(value)}" for label, value in counts.items())
        paid = ", ChatGPT plan" if run.get("billing") == "chatgpt-plan" else ""
        lines.append(f"run {n} {run.get('mode')}: {run.get('model')} / {run.get('effort')}, {figures}{paid}")
    lines.append("all runs: " + ", ".join(f"{label} {value}" for label, value in total.items()))
    return lines


def compare_text(judge: model.Judgment, other: model.Judgment, label: str | Path, other_label: str | Path) -> list[str]:
    """Grades and totals that differ between two judgments. Issues pair by ID and speakers by name."""
    mine = {(issue, name): (question, grades) for issue, _, question, name, grades in grade_rows(judge)}
    theirs = {(issue, name): (question, grades) for issue, _, question, name, grades in grade_rows(other)}
    lines = [f"A = {label}", f"B = {other_label}"]
    for key in [*mine, *(k for k in theirs if k not in mine)]:
        a, b = mine.get(key), theirs.get(key)
        if a and b and a[1] == b[1]:
            continue
        issue, name = key
        side: Callable[[tuple[str, Grades] | None], str] = lambda found: "absent" if not found else " ".join(f"{x} {grade(found[1][x])}" for x in model.AXES)
        lines.append(f"{issue} {name}: A {side(a)} | B {side(b)}")
    questions = {i["id"]: i["question"] for i in judge.data["issues"]}
    for i in other.data["issues"]:
        if i["id"] in questions and questions[i["id"]] != i["question"]:
            lines.append(f"{i['id']} asks different questions: A {questions[i['id']]!r} | B {i['question']!r}")
    a_totals, b_totals = totals(judge), totals(other)
    for axis in model.AXES:
        a, b = a_totals[axis], b_totals[axis]
        for name in [*a["points"], *(n for n in b["points"] if n not in a["points"])]:
            pa, pb = a["points"].get(name), b["points"].get(name)
            if (pa, a["maximum"]) != (pb, b["maximum"]):
                lines.append(f"{axis} {name}: A {grade(pa)}/{a['maximum']} | B {grade(pb)}/{b['maximum']}")
    if len(lines) == 2:
        lines.append("Grades and totals are the same.")
    return lines


def text(args: argparse.Namespace) -> str:
    """The requested views of the case in args.cache; without a selector, grades, totals and usage."""
    judge = bundle.load(args.cache)
    chosen = [name for name in SECTIONS if getattr(args, name)]
    if not chosen and args.turns is None and args.compare is None:
        chosen = list(SECTIONS)
    blocks: list[list[str]] = []
    for name in chosen:
        # Each name in SECTIONS has its `<name>_text` view in this module.
        view = cast(Callable[[model.Judgment], list[str]], globals()[f"{name}_text"])
        blocks.append([f"== {name}", *view(judge)])
    if args.turns is not None:
        blocks.append(["== turns", *turns_text(judge, *args.turns)])
    if args.compare is not None:
        blocks.append(["== compare", *compare_text(judge, bundle.load(args.compare), args.cache, args.compare)])
    return "\n\n".join("\n".join(block) for block in blocks)
