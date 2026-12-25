"""Git-checkout setup, reusable venvs, and generated-file exclusions."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import billing
import core
import media_input
import model_setup
import recording_pipeline
import scribe as app
import telegram_video
import urllib.error
import urllib.request
from tests import runtime_paths


def setUpModule():
    """The console logger reads the ChatGPT sign-in under HOME to redact its tokens: give every run an empty one."""
    home = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(home.cleanup)
    environment = patch.dict(os.environ, {"HOME": home.name})
    environment.start()
    unittest.addModuleCleanup(environment.stop)


class SetupTests(unittest.TestCase):
    def test_setup_prepares_models_without_recordings_or_an_api_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            models = Path(temporary) / "models"
            for option, offline in (("--setup", False), ("--setup", True)):
                with self.subTest(option=option, offline=offline), \
                        runtime_paths(models_dir=models), \
                        patch.object(core, "load_env"), patch.dict(os.environ, {}, clear=True), \
                        patch.object(media_input, "ensure_media_tools") as media, \
                        patch.object(model_setup, "ensure_models") as prepare, \
                        patch.object(recording_pipeline, "process_file") as process, \
                        patch.object(urllib.request, "urlopen", side_effect=AssertionError("Network forbidden")):
                    arguments = [option]
                    if offline:
                        arguments.append("--offline")
                    self.assertEqual(app.main(arguments), 0)
                    prepare.assert_called_once_with(models.resolve(), offline, False, transcription_model="whisperx", diarization_model="nemotron")
                    self.assertEqual(media.call_count, 0 if offline else 1)
                    process.assert_not_called()

    def test_setup_asks_how_to_pay_first_and_only_in_a_terminal_online(self):
        for offline, terminal, asked in ((False, True, True), (False, False, False), (True, True, False)):
            with self.subTest(offline=offline, terminal=terminal), tempfile.TemporaryDirectory() as temporary, \
                    runtime_paths(models_dir=Path(temporary)), \
                    patch.object(core, "load_env"), patch.dict(os.environ, {}, clear=True), \
                    patch.object(sys, "stdin", io.StringIO()), patch.object(sys.stdin, "isatty", return_value=terminal), \
                    patch.object(billing, "setup_dialogue") as dialogue, \
                    patch.object(media_input, "ensure_media_tools") as media, \
                    patch.object(model_setup, "ensure_models") as prepare, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                order = Mock()
                order.attach_mock(dialogue, "dialogue")
                order.attach_mock(media, "media")
                order.attach_mock(prepare, "models")
                self.assertEqual(app.main(["--setup", *(["--offline"] if offline else [])]), 0)
                self.assertEqual([name for name, _, _ in order.mock_calls][:2],
                                 ["dialogue", "media"] if asked else ["models"] if offline else ["media", "models"])
                skipped = ("Skipped the question of how to pay for OpenAI requests; "
                           "./scribe.sh --setup in a terminal asks it.\n")
                self.assertEqual(skipped in output.getvalue(), not asked)

    def test_a_failed_sign_in_still_prepares_the_models_and_is_reported_last(self):
        for failure, stops in ((core.AppError("No sign-in arrived within 10 minutes. Run ./scribe.sh --setup to try again."),
                                False), (KeyboardInterrupt(), True)):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as temporary, \
                    runtime_paths(models_dir=Path(temporary)), \
                    patch.object(core, "load_env"), patch.dict(os.environ, {}, clear=True), \
                    patch.object(sys, "stdin", io.StringIO()), patch.object(sys.stdin, "isatty", return_value=True), \
                    patch.object(billing, "setup_dialogue", side_effect=failure), \
                    patch.object(media_input, "ensure_media_tools") as media, \
                    patch.object(model_setup, "ensure_models") as prepare, \
                    contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()) as errors:
                if stops:
                    with self.assertRaises(KeyboardInterrupt):
                        app.main(["--setup"])
                    media.assert_not_called()
                    prepare.assert_not_called()
                    continue
                self.assertEqual(app.main(["--setup"]), 0)
                media.assert_called_once()
                prepare.assert_called_once()
                self.assertTrue(output.getvalue().endswith("Selected models are ready.\n"))
                self.assertEqual(errors.getvalue(), f"WARNING: {failure}\n"
                                 "No choice was saved. Run ./scribe.sh --setup again to choose how to pay.\n")

    def test_setup_help_names_the_payment_question(self):
        help_text = " ".join(app.build_parser().format_help().split())
        self.assertIn("Ask how to pay for OpenAI text requests (ChatGPT plan or API key)", help_text)
        self.assertNotIn("API key required", help_text)

    def test_missing_download_size_counts_what_the_next_run_would_download(self):
        def item(group, size, **extra):
            return {"group": group, "path": f"{group}/{size}.bin", "url": "https://example.test/", "size": size,
                    "sha256": "", **extra}
        archive = item("nemotron", 40, download_size=30)
        files = [item("whisperx", 1000), item("whisperx", 200), archive, item("mlx", 5000), item("community-1", 7),
                 item("nemotron", 50, platform="macos-arm64"), item("nemotron", 60, platform="linux-x86_64")]
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(core, "model_manifest", return_value={"files": files}), \
                patch.object(core, "require_platform", return_value="linux-x86_64"), \
                patch.object(urllib.request, "urlopen", side_effect=AssertionError("Network forbidden")):
            models = Path(temporary)
            size = model_setup.missing_download_size
            # The selected groups, this platform's runtime, and an archive by its own size.
            self.assertEqual(size(models), 1000 + 200 + 30 + 60)
            self.assertEqual(size(models, transcription_model="mlx"), 5000 + 30 + 60)
            self.assertEqual(size(models, transcription_model="all", diarization_model="community-1"), 1000 + 200 + 5000 + 7)
            self.assertEqual(size(models, transcription_model=core.ONLINE_MODE), 0)
            for entry in files:
                path = models / entry["path"]
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"x" * entry["size"])
            self.assertEqual(size(models), 0)
            (models / files[1]["path"]).write_bytes(b"partial")
            (models / archive["path"]).unlink()
            self.assertEqual(size(models), 200 + 30)

    def test_ready_venv_runs_without_a_bundled_python_or_pip_and_stale_one_is_rejected_offline(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "src").mkdir()
            (root / "src/scribe.py").write_text('import os\nprint("READY " + os.getcwd())\n')
            requirements = root / "requirements.txt"
            requirements.write_text("")
            launcher = root / "scribe.sh"
            shutil.copy2(core.APP_DIR / "scribe.sh", launcher)
            shutil.copy2(core.SOURCE_DIR / "console_log.py", root / "src/console_log.py")
            environment = root / "data/.venv"
            subprocess.run([sys._base_executable, "-I", "-B", "-m", "venv", "--without-pip", "--symlinks",  # ty: ignore[missing-attribute]  # CPython private, absent from typeshed
                            str(environment)], check=True, capture_output=True)
            (environment / ".requirements-sha256").write_text(hashlib.sha256(requirements.read_bytes()).hexdigest())
            cwd = root / "elsewhere"
            cwd.mkdir()
            result = subprocess.run(["/bin/bash", str(launcher), "--offline"], cwd=cwd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "READY " + str(cwd.resolve()))
            self.assertFalse((root / "data/runtime").exists())
            requirements.write_text("package-not-installed\n")
            result = subprocess.run(["/bin/bash", str(launcher), "--offline"], cwd=cwd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("READY", result.stdout)
            self.assertNotIn("Installing", result.stdout + result.stderr)
            self.assertEqual(len(list((cwd / "data/log").glob("*.log"))), 2)
            self.assertFalse((root / "data/log").exists())

    def test_launcher_window_packages_install_only_for_the_window_or_setup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "src").mkdir()
            (root / "src/scribe.py").write_text('import sys\nprint("READY", *sys.argv[1:])\n')
            requirements = root / "requirements.txt"
            requirements.write_text("")
            # Without pip in the environment an installation attempt fails at once, with no network use.
            (root / "requirements-launcher.txt").write_text("pywebview==6.2.1\n")
            launcher = root / "scribe.sh"
            shutil.copy2(core.APP_DIR / "scribe.sh", launcher)
            shutil.copy2(core.SOURCE_DIR / "console_log.py", root / "src/console_log.py")
            environment = root / "data/.venv"
            subprocess.run([sys._base_executable, "-I", "-B", "-m", "venv", "--without-pip", "--symlinks",  # ty: ignore[missing-attribute]  # CPython private, absent from typeshed
                            str(environment)], check=True, capture_output=True)
            (environment / ".requirements-sha256").write_text(hashlib.sha256(requirements.read_bytes()).hexdigest())

            # On Linux the window needs a graphical session, which DISPLAY stands for, and a compiler
            # and pkg-config before scribe.sh attempts the build.
            tools = root / "tools"
            tools.mkdir()
            for name in ("cc", "pkg-config"):
                (tools / name).write_text("#!/bin/sh\nexit 0\n")
                (tools / name).chmod(0o755)
            env = {**os.environ, "DISPLAY": ":0", "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}

            def run(*arguments):
                return subprocess.run(["/bin/bash", str(launcher), *arguments], cwd=root, env=env,
                                      capture_output=True, text=True)

            result = run("-f", "talk.mkv")
            self.assertEqual((result.returncode, result.stdout.strip()), (0, "READY -f talk.mkv"))
            self.assertNotIn("launcher window", result.stdout + result.stderr)
            for arguments in ((), ("--ui", "--youtube", "https://youtu.be/FLoC0dhY4u4")):
                with self.subTest(arguments=arguments):
                    result = run(*arguments)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("Installing the launcher window", result.stdout)
                    self.assertIn("./scribe.sh --setup", result.stderr)
                    self.assertNotIn("READY", result.stdout)
            result = run("--ui", "--offline")
            self.assertEqual(result.returncode, 2)
            self.assertIn("Run ./scribe.sh --setup online first", result.stderr)
            self.assertNotIn("Installing", result.stdout)
            result = run("--setup", "--offline")
            self.assertEqual((result.returncode, result.stdout.strip()), (0, "READY --setup --offline"))
            site = subprocess.run([str(environment / "bin/python3"), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                  check=True, capture_output=True, text=True).stdout.strip()
            Path(site, "webview.py").write_text("")
            for arguments in ((), ("--ui",)):
                with self.subTest(installed=arguments):
                    result = run(*arguments)
                    self.assertEqual((result.returncode, result.stdout.strip()), (0, " ".join(("READY", *arguments))))

    def test_telegram_download_is_checked_before_anything_is_installed_for_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "src").mkdir()
            (root / "src/scribe.py").write_text('import sys\nprint("READY", *sys.argv[1:])\n')
            requirements = root / "requirements.txt"
            requirements.write_text("")
            launcher = root / "scribe.sh"
            shutil.copy2(core.APP_DIR / "scribe.sh", launcher)
            shutil.copy2(core.SOURCE_DIR / "console_log.py", root / "src/console_log.py")

            def run(*arguments):
                return subprocess.run(["/bin/bash", str(launcher), *arguments], cwd=root, capture_output=True, text=True)

            url = "https://t.me/CHANNEL/123"
            # No environment exists yet: the offline check comes before its preparation.
            for option in (("--tg-video-download", url), (f"--tg-video-download={url}",),
                           ("--tg-video", url), (f"--tg-video={url}",)):
                with self.subTest(option=option):
                    result = run("--offline", *option)
                    self.assertEqual((result.returncode, result.stdout), (2, ""))
                    self.assertIn(telegram_video.OFFLINE_ERROR, result.stderr)
            self.assertFalse((root / "data/.venv").exists())

            environment = root / "data/.venv"
            subprocess.run([sys._base_executable, "-I", "-B", "-m", "venv", "--without-pip", "--symlinks",  # ty: ignore[missing-attribute]  # CPython private, absent from typeshed
                            str(environment)], check=True, capture_output=True)
            (environment / ".requirements-sha256").write_text(hashlib.sha256(requirements.read_bytes()).hexdigest())
            # scribe.py rejects these options; the packages they would need are not installed first.
            for source, option in (("--tg-video-download", "--judge"), ("--tg-video-download", "--setup"),
                                   ("--tg-video-download", "--ui"), ("--tg-video", "--setup"), ("--tg-video", "--ui")):
                with self.subTest(source=source, option=option):
                    result = run(source, url, option)
                    self.assertEqual((result.returncode, result.stdout.strip()), (0, f"READY {source} {url} {option}"))
            # --tg-video accepts the judge, so its packages are prepared; this environment has no pip to install them.
            result = run("--tg-video", url, "--judge")
            self.assertIn("Installing debate judge dependencies", result.stdout)
            self.assertNotIn("READY", result.stdout)

    @unittest.skipUnless(shutil.which("git"), "Git is needed to verify Git exclusions")
    def test_git_excludes_private_and_generated_files_but_keeps_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copy2(core.APP_DIR / ".gitignore", root / ".gitignore")
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            for name in (".env", "data/.venv/lib/dependency.py", "data/models/weights.safetensors",
                         "data/.cache/stage.json", "data/recording.mkv", "data/comparison/usage.json",
                         "data/notes.txt", "data/.env", "data/.gitkeep.copy", "data/log/session.log",
                         "nested/data/log/session.log", "exports/video.MP4", "exports/video.webm",
                         "exports/.scribe-youtube/id.json", "exports/.scribe-telegram/id.json", "exports/meeting.summary.html"):
                self.assertEqual(subprocess.run(["git", "check-ignore", "-q", name], cwd=root).returncode, 0, name)
            for name in (".env.example", "requirements.txt", "scribe.sh", "src/scribe.py",
                         "src/resources/models-manifest.json", "src/resources/summary.html", "tests/test_setup.py",
                         "data/.gitkeep"):
                self.assertEqual(subprocess.run(["git", "check-ignore", "-q", name], cwd=root).returncode, 1, name)

    @unittest.skipUnless(shutil.which("git"), "Git is needed to verify fresh checkout contents")
    def test_checkout_contains_data_before_any_launch_but_no_private_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo, checkout = root / "repo", root / "checkout"
            repo.mkdir(); checkout.mkdir()
            shutil.copy2(core.APP_DIR / ".gitignore", repo / ".gitignore")
            (repo / "data").mkdir()
            shutil.copy2(core.APP_DIR / "data/.gitkeep", repo / "data/.gitkeep")
            for name in ("recording.mkv", "notes.txt", "models/model.bin", ".cache/stage.json"):
                path = repo / "data" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"private fixture")
            subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
            subprocess.run(["git", "add", "--all"], cwd=repo, check=True, capture_output=True)
            tracked = subprocess.run(["git", "ls-files"], cwd=repo, check=True, capture_output=True, text=True)
            self.assertEqual(tracked.stdout.splitlines(), [".gitignore", "data/.gitkeep"])
            subprocess.run(["git", "checkout-index", "--all", "--prefix", str(checkout) + os.sep],
                           cwd=repo, check=True, capture_output=True)
            self.assertTrue((checkout / "data").is_dir())
            self.assertEqual([path.name for path in (checkout / "data").iterdir()], [".gitkeep"])


if __name__ == "__main__":
    unittest.main()
