"""The read-only console view of a saved judgment, and the concurrent rubric runner."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests import judge_options
from tests import judge_rubric_cases as cases
from tests import test_judge

cli, model, render = test_judge.cli, test_judge.model, test_judge.render


def snapshot(folder):
    return {p.relative_to(folder): (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.rglob("*")}


class ShowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = test_judge.report()
        self.case = self.save("a", self.report)

    def save(self, name, report):
        folder = self.root / name
        folder.mkdir()
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return folder

    def show(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIsNone(cli.execute(judge_options(["show", "--cache", str(self.case), *extra])))
        return out.getvalue()

    def test_default_view_prints_grades_with_a_dash_totals_and_usage(self):
        text = self.show()
        self.assertIn("ISSUE7 (weight 2):", text)
        self.assertRegex(text, r"Alice\s+CORR 4  EVID 2  LOG —")
        self.assertRegex(text, r"Bob\s+CORR 0  EVID 1  LOG —")
        self.assertIn("== usage", text)
        self.assertIn("all runs: input 0", text)

    def test_totals_match_the_report_scoreboard(self):
        board = render.scoreboard(model.Judgment(self.report))
        text = self.show("--totals")
        self.assertNotIn("== grades", text)
        for axis in board["axes"]:
            for result in axis["results"]:
                points = "—" if result["points"] is None else result["points"]
                self.assertIn(f"{result['name']} {points}/{axis['maximum']}", text)
        self.assertIn("CORR  Alice 8/8  Bob 0/8  (issues counted: ISSUE7)", text)

    def test_an_agreed_issue_shows_its_agreement_and_stays_out_of_the_totals(self):
        report = test_judge.report(test_judge.agreed_example())
        self.case = self.save("agreed", report)
        text = self.show("--grades")
        self.assertIn("ISSUE8 (weight 1): Is a pair two?\n  agreed AGR3: no grades, outside the totals\n", text)
        self.assertNotRegex(text.split("ISSUE8")[1], r"Alice|Bob")
        self.assertRegex(text, r"Alice\s+CORR 4  EVID 2  LOG —")
        totals = self.show("--totals")
        board = render.scoreboard(model.Judgment(report))
        for axis in board["axes"]:
            for result in axis["results"]:
                points = "—" if result["points"] is None else result["points"]
                self.assertIn(f"{result['name']} {points}/{axis['maximum']}", totals)
        self.assertIn("CORR  Alice 8/8  Bob 0/8  (issues counted: ISSUE7)", totals)
        self.assertIn("LOG  Alice —/0  Bob —/0  (issues counted: none)", totals)

    def test_turns_by_range(self):
        text = self.show("--turns", "TURN2-3")
        self.assertNotIn("TURN1 ", text)
        self.assertIn("TURN2 [", text)
        self.assertIn("TURN3 UNKNOWN SPEAKER", text)
        self.assertNotIn("== grades", text)

    def test_usage_sums_the_runs(self):
        report = copy.deepcopy(self.report)
        report["runs"] = [{"mode": "research", "model": "m", "effort": "high", "web_urls": [],
                           "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                                     "output_tokens_details": {"reasoning_tokens": 3}}},
                          {"mode": "revise", "model": "m", "effort": "low", "usage": None}]
        self.case = self.save("usage", report)
        text = self.show("--usage")
        self.assertIn("run 1 research: m / high, input 10, cached —, output 5, reasoning 3, total 15", text)
        self.assertIn("run 2 revise: m / low, input —", text)
        self.assertIn("all runs: input 10, cached 0, output 5, reasoning 3, total 15", text)

    def test_compare_lists_only_differences(self):
        other = copy.deepcopy(self.report)
        bob = next(p for p in other["analysis"]["positions"] if p["speaker_id"] == "SPK2")
        bob["scores"]["CORR"]["value"] = 4
        b = self.save("b", other)
        text = self.show("--compare", str(b))
        self.assertIn("ISSUE7 Bob: A CORR 0 EVID 1 LOG — | B CORR 4 EVID 1 LOG —", text)
        self.assertNotIn("ISSUE7 Alice", text)
        self.assertIn("CORR Bob: A 0/8 | B 8/8", text)
        self.assertIn("same", self.show("--compare", str(self.case)))

    def test_writes_nothing_into_the_cache(self):
        before = snapshot(self.case)
        self.show("--grades", "--totals", "--usage", "--turns", "1", "--compare", str(self.case))
        self.assertEqual(snapshot(self.case), before)

    def test_bad_turn_range_and_missing_case(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.parser().parse_args(["show", "--cache", "x", "--turns", "5-2"])
        with self.assertRaisesRegex(ValueError, "transcript has 3 turns"):
            self.show("--turns", "9")
        with self.assertRaisesRegex(ValueError, "No judgment"):
            cli.execute(judge_options(["show", "--cache", str(self.root / "none")]))


class RunnerTests(unittest.TestCase):
    """--only with several prefixes and --jobs, with the paid request replaced by a saved judgment."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = json.dumps(test_judge.report())
        self.calls = []

    def fake_run(self, fail=(), barrier=None):
        def run(name, turns, root, model_spec):
            self.calls.append(name)
            print("first line")
            if barrier:
                barrier.wait(timeout=5)  # Proves the cases run at the same time.
            print("second line")
            if name in fail:
                raise ValueError("bad answer")
            (root / name).mkdir(parents=True)
            (root / name / "report.json").write_text(self.report, encoding="utf-8")
        return run

    def main(self, *argv, **fake):
        out = io.StringIO()
        with patch.object(cases, "run", self.fake_run(**fake)), contextlib.redirect_stdout(out):
            code = cases.main(["--run", str(self.root), *argv])
        return code, out.getvalue()

    def names(self, *prefixes):
        return [name for name, _, _ in cases.CASES if name.startswith(prefixes)]

    def test_only_takes_commas_and_repeats(self):
        self.assertEqual(cases.prefixes(["03,23", " 29 "]), ("03", "23", "29"))
        self.main("--only", "03,23", "--only", "29")
        self.assertEqual(sorted(self.calls), self.names("03", "23", "29"))

    def test_jobs_run_concurrently_and_keep_each_case_together(self):
        selected = self.names("01", "02", "03")
        code, text = self.main("--only", "01,02,03", "--jobs", "3", barrier=threading.Barrier(3))
        self.assertEqual(sorted(self.calls), selected)
        lines = text.splitlines()
        for name in selected:
            first = lines.index(f"{name}: first line")
            self.assertEqual(lines[first + 1], f"{name}: second line")
        self.assertLess(lines.index(f"{selected[0]}: first line"), lines.index(f"{selected[1]}: first line"))

    def test_a_failed_case_keeps_the_others(self):
        first, second = self.names("01", "02")
        code, text = self.main("--only", "01,02", "--jobs", "2", fail=(first,))
        self.assertEqual(code, 1)
        self.assertIn(f"{first}: the judgment was rejected: ValueError: bad answer", text)
        self.assertTrue((self.root / second / "report.json").is_file())
        self.assertIn(f"{second}: ", text.split(f"{first}: the judgment")[1])
        # The run closes with the counts and names the cases to look at.
        self.assertTrue(text.endswith("\n2 cases: 0 match, 1 differ, 1 without a judgment\n"
                                      f"  differ: {second}\n  without a judgment: {first}\n"))

    def test_publish_refuses_only_and_jobs_must_be_positive(self):
        for argv in (["--check", str(self.root), "--publish", "--only", "01"],
                     ["--run", str(self.root), "--jobs", "0"],
                     ["--check", str(self.root), "--only", "zz"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cases.main(argv)


if __name__ == "__main__":
    unittest.main()
