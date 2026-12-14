"""The --judge stage: order, resume, output protection and the summary link."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import cast
import unittest
from unittest.mock import patch

import core
import openai_api
import recognition
import recording_pipeline
import report_html
import scribe as app
import summarization
from tests import judge_options, parse_options, seed_final, test_judge  # Skips this module too when the judge's packages are absent.
from judge import api, cli

DEBATE = "[00:00–00:02] Alice\nTwo pairs make four.\n\n[00:02–00:04] Bob\nI counted five."
RECEIPT = {"model": "gpt-6.3-astra", "effort": "xhigh", "response_id": "rsp", "service_tier": "default",
           "usage": {"input_tokens": 10, "output_tokens": 20}, "web_search_calls": 0, "web_urls": []}


def analysis():
    data = test_judge.example()
    data["limits"]["notes"] = ["Both speakers gave one number each."]
    return data


class JudgeStageTests(unittest.TestCase):
    def setUp(self):
        for target in (patch.object(report_html, "extract_report_metadata", return_value={"topic": "Counting.", "roles": {}}),
                       patch.object(recognition, "extract_audio", side_effect=AssertionError("audio processing")),
                       patch.dict(os.environ)):
            target.start()
            self.addCleanup(target.stop)
        os.environ.pop(cli.MODEL_ENV, None)
        self.events = []

    def case(self, root, *options):
        source = root / "recording.mkv"
        source.write_bytes(b"fixture")
        args = parse_options(["-f", str(source), "--output-dir", str(root / "data"),
                              "--report-tabs", "1", "--judge", *options])
        args.cache_dir = root / "data/.cache"
        return source, args

    def run_file(self, source, args, judgment=None):
        def summarize(*_, levels):
            self.events.append("summary")
            return {level: "Summary text." for level in levels}

        def research(params, key):
            self.events.append("judge")
            if judgment is not None:
                raise judgment
            return analysis(), RECEIPT

        with patch.object(summarization, "summarize", side_effect=summarize), \
                patch.object(api, "call_once", side_effect=research), contextlib.redirect_stdout(io.StringIO()):
            recording_pipeline.process_file(source, args, openai_api.key_auth("key"))

    def test_judge_follows_the_summaries_and_the_summary_links_its_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args = self.case(Path(tmp))
            transcript = seed_final(source, args, DEBATE)
            self.run_file(source, args)
            self.assertEqual(self.events, ["summary", "judge"])
            log, summary = recording_pipeline.output_paths(source, args.output_dir)
            report = recording_pipeline.judge_report_path(source, args.output_dir)
            self.assertEqual(report.name, "recording.judge.html")
            marker = hashlib.sha256(transcript.encode()).hexdigest()
            self.assertIn(f'<meta name="judge-transcript" content="{marker}">', report.read_text())
            page = summary.read_text()
            self.assertIn('<a class="judge-link" href="recording.judge.html">', page)
            self.assertIn("Debate judge <small>· 1</small>", page)  # The paid request joins the run's usage.
            state = cast(recording_pipeline.OutputState,
                         core.read_json(recording_pipeline.output_state_path(args.cache_dir / core.digest_file(source), log)))
            self.assertEqual((state["judge"]["model"], state["judge"]["effort"]), (api.DEFAULT_MODEL, api.DEFAULT_EFFORT))
            # The saved case is the standalone judge's own: ./judge.sh can render or revise it.
            case = args.cache_dir / core.digest_file(source) / "judge" / state["judge"]["case"]
            with contextlib.redirect_stdout(io.StringIO()):
                cli.execute(judge_options(["render", "--cache", str(case), "--html", str(report)]))
            self.assertTrue(recording_pipeline.completed_pair(source, args))
            self.run_file(source, args)
            self.assertEqual(self.events, ["summary", "judge"])

    def test_a_failed_judgment_keeps_the_pair_and_only_the_judge_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args = self.case(Path(tmp))
            seed_final(source, args, DEBATE)
            log, summary = recording_pipeline.output_paths(source, args.output_dir)
            report = recording_pipeline.judge_report_path(source, args.output_dir)
            with self.assertRaisesRegex(core.AppError, "Debate judge: OpenAI HTTP 500.*log and summary are saved"):
                self.run_file(source, args, ValueError("OpenAI HTTP 500 (no code)."))
            self.assertFalse(report.exists())
            self.assertNotIn('class="judge-link"', summary.read_text())
            self.assertFalse(recording_pipeline.completed_pair(source, args))
            core.atomic_write(log, "Reviewed by hand.")
            before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in (log, summary)]
            self.events.clear()
            self.run_file(source, args)
            self.assertEqual(self.events, ["judge"])
            self.assertEqual(before, [(path.read_bytes(), path.stat().st_mtime_ns) for path in (log, summary)])
            self.assertIn("make four", report.read_text())
            # The link arrives with the next summary rendering, without another judgment.
            _, again = self.case(Path(tmp), "--summary-only")
            again.judge = False
            self.events.clear()
            self.run_file(source, again)
            self.assertNotIn("judge", self.events)
            self.assertIn('<a class="judge-link" href="recording.judge.html">', summary.read_text())

    def test_judge_runs_without_a_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args = self.case(Path(tmp), "--summarize-model", "none")
            seed_final(source, args, DEBATE)
            self.run_file(source, args)
            self.assertEqual(self.events, ["judge"])
            self.assertTrue(recording_pipeline.judge_report_path(source, args.output_dir).is_file())
            self.assertFalse(recording_pipeline.output_paths(source, args.output_dir)[1].exists())

    def test_a_report_on_a_replaced_transcript_is_backed_up_and_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args = self.case(Path(tmp), "--summarize-model", "none")
            seed_final(source, args, DEBATE)
            self.run_file(source, args)
            log, _ = recording_pipeline.output_paths(source, args.output_dir)
            report = recording_pipeline.judge_report_path(source, args.output_dir)
            published = report.read_text()
            state_path = recording_pipeline.output_state_path(args.cache_dir / core.digest_file(source), log)
            state = cast(recording_pipeline.OutputState, core.read_json(state_path))
            state["judge"]["transcript"] = "0" * 64  # As after a run that replaced the transcript.
            core.save_json(state_path, state)
            args.judge = False
            self.events.clear()
            self.run_file(source, args)
            self.assertEqual(self.events, [])
            self.assertFalse(report.exists())
            self.assertEqual([path.read_text() for path in state_path.parent.glob("previous-*.judge.html")], [published])
            self.assertNotIn("judge", cast(recording_pipeline.OutputState, core.read_json(state_path)))

    def test_a_foreign_report_is_preserved_until_forced(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args = self.case(Path(tmp))
            transcript = seed_final(source, args, DEBATE)
            log, summary = recording_pipeline.output_paths(source, args.output_dir)
            report = recording_pipeline.judge_report_path(source, args.output_dir)
            core.atomic_write(report, "My own notes")
            with self.assertRaisesRegex(core.AppError, "not this recording's judge report"):
                self.run_file(source, args)
            self.assertEqual(self.events, ["summary"])
            self.assertEqual(report.read_text(), "My own notes\n")
            self.assertTrue(summary.is_file())
            cache = args.cache_dir / core.digest_file(source)
            state_path = recording_pipeline.output_state_path(cache, log)
            args.force = True
            with patch.object(api, "call_once", return_value=(analysis(), RECEIPT)), contextlib.redirect_stdout(io.StringIO()):
                recording_pipeline.publish_judgment(source, cast(recording_pipeline.FinalTranscript, {"api_only": False}), transcript,
                                                    hashlib.sha256(transcript.encode()).hexdigest(), cache, {}, state_path, args)
            self.assertIn("make four", report.read_text())
            self.assertEqual([path.read_text() for path in state_path.parent.glob("previous-*.judge.html")], ["My own notes\n"])
            with self.assertRaisesRegex(core.AppError, "speaker-labelled"):
                recording_pipeline.publish_judgment(source, cast(recording_pipeline.FinalTranscript, {"api_only": True}), transcript,
                                                    "0" * 64, cache, {}, state_path, args)

    def test_options_are_checked_before_any_processing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, _ = self.case(Path(tmp))
            run = ["-f", str(source), "--output-dir", str(Path(tmp) / "data")]
            with patch.object(core, "load_env"), patch.object(recording_pipeline, "process_files") as process:
                for options in (["--judge", "--offline"], ["--judge-model", "gpt-6.3-astra:low"],
                                ["--judge", "--judge-model", "none"],
                                ["--judge", "--transcription-model", core.ONLINE_MODE]):
                    with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit):
                            app.main(run + options)
                os.environ[cli.MODEL_ENV] = "gpt-6.3-astra:fastest"
                with self.assertRaisesRegex(core.AppError, cli.MODEL_ENV):
                    app.main(run + ["--judge"])
                process.assert_not_called()
                os.environ[cli.MODEL_ENV] = "gpt-6.3-astra:high"
                app.main(run + ["--judge"])
                self.assertEqual(process.call_args.args[1].judge_model, ("gpt-6.3-astra", "high"))
                app.main(run + ["--judge", "--judge-model", "gpt-6.2-sol"])
                self.assertEqual(process.call_args.args[1].judge_model, ("gpt-6.2-sol", "medium"))

    def test_env_file_selects_the_judge_model_below_the_process_environment_and_the_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, _ = self.case(Path(tmp))
            env_file = Path(tmp) / ".env"
            env_file.write_text(f"{cli.MODEL_ENV}=gpt-6-luna:high\n")
            run = ["-f", str(source), "--output-dir", str(Path(tmp) / "data"), "--judge"]
            load_env = core.load_env

            def selected(*options, **environment):
                # load_env fills os.environ, so every run starts from the variables given here.
                with patch.dict(os.environ, environment), patch.object(core, "load_env", lambda: load_env(env_file)), \
                        patch.object(recording_pipeline, "process_files") as process:
                    app.main(run + list(options))
                return process.call_args.args[1].judge_model

            self.assertEqual(selected(), ("gpt-6-luna", "high"))
            self.assertEqual(selected(**{cli.MODEL_ENV: "gpt-6.2-sol:low"}), ("gpt-6.2-sol", "low"))
            self.assertEqual(selected("--judge-model", "gpt-6.3-astra:max", **{cli.MODEL_ENV: "gpt-6.2-sol:low"}),
                             ("gpt-6.3-astra", "max"))

    def test_summary_link_is_relative_and_encoded(self):
        page = report_html.summary_html(Path("a talk.mkv"), {1: "Text."}, transcript="[00:00–00:02] A\nHi.",
                                        judge_report='a "talk".judge.html')
        self.assertIn('<a class="judge-link" href="a%20%22talk%22.judge.html">', page)
        self.assertNotIn("judge-link\"", report_html.summary_html(Path("a talk.mkv"), {1: "Text."}, transcript="Hi."))

    def test_launcher_installs_the_judge_packages_only_for_judge_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            checkout, cwd = root / "app", root / "caller"
            (checkout / "src").mkdir(parents=True)
            cwd.mkdir()
            shutil.copy2(core.APP_DIR / "scribe.sh", checkout / "scribe.sh")
            shutil.copy2(core.SOURCE_DIR / "console_log.py", checkout / "src/console_log.py")
            # The stand-in answers the environment and dependency probes, pip and the application itself.
            python = checkout / "data/.venv/bin/python3"
            python.parent.mkdir(parents=True)
            python.write_text(f"""#!/bin/bash
case " $* " in
    *"import jinja2"*) exit "${{JUDGE_TEST_PROBE:-0}}" ;;
    *" -c "*) exit 0 ;;
    *" -m pip "*) echo "PIP $*"; exit 0 ;;
    *"/src/scribe.py "*) echo "RUN ${{@: -1}}"; exit 0 ;;
esac
exec {shlex.quote(sys.executable)} "$@"
""")
            python.chmod(0o755)
            (checkout / "data/.venv/.requirements-sha256").write_text("stamp\n")

            def run(*options, **env):
                # An empty HOME: the console logger reads the ChatGPT sign-in under it.
                return subprocess.run(["/bin/bash", str(checkout / "scribe.sh"), *options], cwd=cwd,
                                      env={**os.environ, "HOME": str(root / "home"), **env},
                                      capture_output=True, text=True, timeout=30)

            ready = run("--judge")
            self.assertEqual((ready.returncode, ready.stdout), (0, "RUN --judge\n"), ready.stderr)
            missing = run("--judge", JUDGE_TEST_PROBE="1")
            self.assertIn(f"-r {checkout}/src/judge/requirements.txt\n", missing.stdout)
            self.assertTrue(missing.stdout.endswith("RUN --judge\n"), missing.stdout)
            for options in (["--force"], ["--judge", "--offline"]):
                with self.subTest(options=options):
                    self.assertNotIn("PIP", run(*options, JUDGE_TEST_PROBE="1").stdout)


if __name__ == "__main__":
    unittest.main()
