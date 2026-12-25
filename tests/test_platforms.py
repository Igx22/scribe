"""Supported platforms: macOS on Apple Silicon and Linux x86_64, and what each one installs and runs."""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import wave

import core
import launcher
import media_input
import model_setup
import openai_api
import recognition
import recording_pipeline
import scribe as app
from tests import parse_options
import urllib.request

# The macOS Nemotron identity is part of every diarization checkpoint key: changing it orphans them.
MACOS_DIARIZATION_IDENTITY = {
    "engine": "nemotron-3",
    "model_revision": "f667ed73aee57d40cc39428eb768b4fd87a0a29e",
    "model_sha256": "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1",
    "runtime_version": "NeMo-Speech.cpp 0.3.0 macOS ARM64 CPU",
    "runtime_sha256": "2c3a7a719b778daeb14f147e011891f16e4b2ac62388d8b8d8b365cc2eebdf15",
    "device": "cpu",
    "preset": "v3-offline",
    "speaker_count": "auto",
    "adapter_version": 1,
}
MACOS = {"system": "Darwin", "machine": "arm64"}
LINUX = {"system": "Linux", "machine": "x86_64"}


@contextlib.contextmanager
def running_on(system, machine):
    with patch.object(platform, "system", return_value=system), patch.object(platform, "machine", return_value=machine):
        yield


class PlatformIdTests(unittest.TestCase):
    def test_only_apple_silicon_macos_and_x86_64_linux_are_supported(self):
        for system, machine, expected in (("Darwin", "arm64", "macos-arm64"), ("Linux", "x86_64", "linux-x86_64"),
                                          ("Darwin", "x86_64", None), ("Linux", "aarch64", None),
                                          ("Windows", "AMD64", None), ("FreeBSD", "amd64", None)):
            with self.subTest(system=system, machine=machine), running_on(system, machine):
                self.assertEqual(core.platform_id(), expected)


class ManifestTests(unittest.TestCase):
    def test_macos_identity_and_runtime_stay_exactly_as_committed(self):
        with running_on(**MACOS):
            spec = core.model_manifest()["diarization"]
        self.assertEqual(json.dumps(spec["identity"]), json.dumps(MACOS_DIARIZATION_IDENTITY))
        self.assertEqual(core.json_identity(spec["identity"]),
                         "036f935da21d6326529d0bf9a573d2e3e3c88eace968679f4014cfdb94c574eb")
        self.assertNotIn("platforms", spec)
        runtime = spec["runtime"]
        self.assertEqual(runtime["directory"], "diarization/nemo-speech-0.3.0-macos-aarch64-cpu")
        self.assertTrue(all(".dylib" in item["path"] for item in runtime["members"] if item["path"].startswith("lib/lib")))

    def test_linux_gets_its_own_runtime_and_identity_with_the_same_keys(self):
        with running_on(**LINUX):
            spec = core.model_manifest()["diarization"]
        identity = spec["identity"]
        self.assertEqual(list(identity), list(MACOS_DIARIZATION_IDENTITY))
        self.assertEqual(identity["runtime_version"], "NeMo-Speech.cpp 0.3.0 Linux x86_64 CPU")
        self.assertNotEqual(core.json_identity(identity), core.json_identity(MACOS_DIARIZATION_IDENTITY))
        self.assertEqual({k: v for k, v in identity.items() if not k.startswith("runtime_")},
                         {k: v for k, v in MACOS_DIARIZATION_IDENTITY.items() if not k.startswith("runtime_")})
        runtime = spec["runtime"]
        self.assertEqual(runtime["archive_root"], "nemo-speech-0.3.0-linux-x86_64-cpu")
        self.assertEqual(runtime["executable"], "bin/nemo-speech")
        archive = next(item for item in core.model_manifest()["files"] if item["path"] == runtime["archive"])
        self.assertEqual((archive["platform"], archive["sha256"]), ("linux-x86_64", identity["runtime_sha256"]))
        self.assertFalse(any(".dylib" in item["path"] for item in runtime["members"]))

    def test_each_platform_downloads_only_its_own_runtime_archive(self):
        files = [{"path": f"diarization/{name}.tar.gz", "size": 3, "sha256": hashlib.sha256(b"tar").hexdigest(),
                  "url": f"https://example.test/{name}.tar.gz", "group": "nemotron", "platform": name}
                 for name in ("macos-arm64", "linux-x86_64")]
        files.append({"path": "diarization/model.gguf", "size": 3, "sha256": hashlib.sha256(b"tar").hexdigest(),
                      "url": "https://example.test/model.gguf", "group": "nemotron"})
        for system, expected in ((MACOS, "macos-arm64"), (LINUX, "linux-x86_64")):
            with self.subTest(platform=expected), tempfile.TemporaryDirectory() as tmp:
                resources = Path(tmp) / "resources"
                core.save_json(resources / "models-manifest.json", {"files": files})
                downloaded = []

                def download(request, **kwargs):
                    downloaded.append(request.full_url)
                    return io.BytesIO(b"tar")
                with running_on(**system), patch.object(core, "RESOURCE_DIR", resources), \
                        patch.object(urllib.request, "urlopen", side_effect=download), \
                        patch.object(model_setup, "ensure_diarization_runtime"), \
                        contextlib.redirect_stdout(io.StringIO()):
                    model_setup.ensure_models(Path(tmp) / "models", transcription_model="whisperx")
                self.assertEqual(downloaded, [f"https://example.test/{expected}.tar.gz", "https://example.test/model.gguf"])


class LinuxPipelineTests(unittest.TestCase):
    def test_linux_runs_local_recognition_without_a_macos_version_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "meeting.mkv"
            source.write_bytes(b"fixture")
            local = {"duration": 1, "words": [], "turns": [
                {"start": 0, "end": 1, "speaker": 1, "text": "Hello."}], "voices": []}
            with patch.object(core, "APP_DATA", root / "data"), patch.object(core, "load_env"), running_on(**LINUX), \
                    patch.object(platform, "mac_ver", side_effect=AssertionError("Not macOS")), \
                    patch.object(model_setup, "ensure_models"), patch.object(recognition, "extract_audio"), \
                    patch.object(recognition, "local_recognition", return_value=local) as recognize, \
                    patch.object(openai_api, "api_request", side_effect=AssertionError("Network forbidden")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(app.main(["-f", str(source), "--offline", "--output-dir", str(root / "out")]), 0)
            recognize.assert_called_once()
            self.assertTrue((root / "out/meeting.log.md").is_file())

    def test_unsupported_platform_refuses_local_recognition(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "meeting.mkv"
            source.write_bytes(b"fixture")
            with patch.object(core, "APP_DATA", Path(tmp) / "data"), patch.object(core, "load_env"), \
                    running_on("Linux", "aarch64"), patch.object(recording_pipeline, "process_file") as process:
                with self.assertRaisesRegex(core.AppError, "macOS 14\\+ on Apple Silicon .* or Linux x86_64"):
                    app.main(["-f", str(source), "--offline", "--output-dir", tmp])
            process.assert_not_called()

    def test_mlx_modes_are_refused_off_apple_silicon_before_any_model_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "meeting.mkv"
            source.write_bytes(b"fixture")
            for mode in ("mlx", core.ALL_MODE):
                for arguments in (["--setup"], ["--setup", "--offline"], ["-f", str(source)],
                                  ["-f", str(source), "--offline"], ["--youtube", "https://youtu.be/FLoC0dhY4u4"]):
                    with self.subTest(mode=mode, arguments=arguments), running_on(**LINUX), \
                            patch.object(core, "load_env"), \
                            patch.object(model_setup, "ensure_models") as models, \
                            patch.object(media_input, "ensure_media_tools") as media, \
                            patch.object(recording_pipeline, "process_file") as process, \
                            patch.object(recording_pipeline, "process_youtube") as youtube:
                        with self.assertRaisesRegex(core.AppError, f"--transcription-model {mode} needs MLX.*"
                                                    "Available here: whisperx, gpt-transcribe-online, gpt-transcribe\\+whisperx"):
                            app.main([*arguments, "--transcription-model", mode, "--output-dir", tmp])
                        for call in (models, media, process, youtube):
                            call.assert_not_called()

    def test_mlx_modes_still_reach_setup_on_apple_silicon(self):
        for mode in ("mlx", core.ALL_MODE):
            with self.subTest(mode=mode), running_on(**MACOS), patch.object(core, "load_env"), \
                    patch.object(media_input, "ensure_media_tools"), \
                    patch.object(model_setup, "ensure_models") as models, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(app.main(["--setup", "--transcription-model", mode]), 0)
            self.assertEqual(models.call_args.kwargs["transcription_model"], mode)

    def test_bundled_ffmpeg_matches_the_platform_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "imageio_ffmpeg"
            (package / "binaries").mkdir(parents=True)
            (package / "__init__.py").write_text("")
            for name in ("ffmpeg-macos-aarch64-v7.1", "ffmpeg-linux-x86_64-v9.0.2"):
                (package / "binaries" / name).write_text("")
            module = type(sys)("imageio_ffmpeg")
            module.__file__ = str(package / "__init__.py")
            for system, expected in ((MACOS, "ffmpeg-macos-aarch64-v7.1"), (LINUX, "ffmpeg-linux-x86_64-v9.0.2"),
                                     ({"system": "Linux", "machine": "aarch64"}, None)):
                with self.subTest(expected=expected), running_on(**system), \
                        patch.dict(sys.modules, {"imageio_ffmpeg": module}), \
                        patch.object(media_input, "ffmpeg_version", return_value=(7, 1)) as version:
                    found = media_input.bundled_ffmpeg()
                    self.assertEqual(Path(found).name if found else None, expected)
                    if expected is None:
                        version.assert_not_called()

    def test_bare_names_search_videos_on_linux(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cwd, home = root / "launch", root / "home"
            (cwd / "data").mkdir(parents=True); (home / "Videos").mkdir(parents=True); (home / "Movies").mkdir()
            video = home / "Videos/talk.mkv"
            video.touch()
            (home / "Movies/movie.mkv").touch()
            with patch.object(Path, "home", return_value=home), running_on(**LINUX):
                self.assertEqual(app.collect_files(["talk.mkv"], cwd), [video])
                with self.assertRaisesRegex(core.AppError, "Searched: .*/data/movie.mkv, .*/Videos/movie.mkv$"):
                    app.collect_files(["movie.mkv"], cwd)
                (cwd / "data/talk.mkv").touch()
                with self.assertRaisesRegex(core.AppError, "Found in both ./data and ~/Videos"):
                    app.collect_files(["talk.mkv"], cwd)


class FollowUpTests(unittest.TestCase):
    def test_setup_on_an_unsupported_platform_names_the_supported_ones(self):
        with tempfile.TemporaryDirectory() as tmp, running_on("Linux", "aarch64"), \
                patch.object(urllib.request, "urlopen", side_effect=AssertionError("Network forbidden")):
            with self.assertRaisesRegex(core.AppError, "^Local recognition requires macOS 14\\+ on Apple Silicon "
                                        "\\(M1 or newer\\) or Linux x86_64\\.$"):
                model_setup.ensure_models(Path(tmp) / "models")
            model_setup.ensure_models(Path(tmp) / "models", transcription_model=core.ONLINE_MODE)

    def test_summary_only_may_name_an_mlx_mode_on_linux(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "meeting.mkv"
            source.write_bytes(b"fixture")
            for mode in ("mlx", core.ALL_MODE):
                output = io.StringIO()
                with self.subTest(mode=mode), running_on(**LINUX), patch.object(core, "load_env"), \
                        patch.object(core, "APP_DATA", Path(tmp) / "data"), \
                        patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-key"}), contextlib.redirect_stdout(output):
                    args = parse_options(["-f", str(source), "--summary-only", "--transcription-model", mode])
                    recording_pipeline.configure_mode(args)
                    self.assertEqual(args.transcription_model, mode)
                    status = app.main(["-f", str(source), "--summary-only", "--transcription-model", mode,
                                       "--output-dir", str(Path(tmp) / "out")])
                # No cached transcript to summarize: the usual summary-only error, not the MLX refusal.
                self.assertEqual(status, 1)
                self.assertIn("Missing, ambiguous or invalid internal final JSON", output.getvalue())
                self.assertNotIn("needs MLX", output.getvalue())

    def test_help_marks_the_mlx_modes_apple_silicon_only(self):
        text = " ".join(app.build_parser().format_help().split())
        self.assertIn("mlx: local MLX Turbo, Apple Silicon only;", text)
        self.assertIn("all: GPT-Transcribe, WhisperX and MLX followed by GPT reconciliation, Apple Silicon only", text)

    def test_file_dialog_opens_the_platform_video_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for system, folder in ((MACOS, "Movies"), (LINUX, "Videos")):
                with self.subTest(folder=folder), running_on(**system), patch.object(Path, "home", return_value=home):
                    asked = []
                    api = launcher.Api(launcher.initial_state(None, None, home / "data", []))
                    api._attach(lambda: None, lambda directory: asked.append(directory))
                    api.choose_file()
                    (home / folder).mkdir()
                    api.choose_file()
                    self.assertEqual(asked, [str(home), str(home / folder)])

    def test_only_the_torchcodec_import_warning_of_pyannote_is_hidden(self):
        message = ("\ntorchcodec is not installed correctly so built-in audio decoding will fail. Solutions are:\n"
                   "* use audio preloaded in-memory")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            recognition.quiet_torchcodec_warning()
            warnings.warn_explicit(message, UserWarning, "io.py", 48, module="pyannote.audio.core.io")
            warnings.warn_explicit(message, UserWarning, "other.py", 1, module="other.module")
            warnings.warn_explicit("Another pyannote warning", UserWarning, "io.py", 60, module="pyannote.audio.core.io")
            warnings.warn_explicit(message, DeprecationWarning, "io.py", 48, module="pyannote.audio.core.io")
        self.assertEqual([(str(w.message)[:24], w.category) for w in caught],
                         [(message[:24], UserWarning), ("Another pyannote warning", UserWarning),
                          (message[:24], DeprecationWarning)])

    def test_tokenizer_folder_that_cannot_be_made_private_names_the_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nltk"
            (target / "tokenizers").mkdir(parents=True)
            target.chmod(0o755)  # Linux's umask 002 would make it the first folder to fix
            (target / "tokenizers").chmod(0o775)
            with patch.object(Path, "chmod", side_effect=PermissionError(1, "Operation not permitted")), \
                    self.assertRaisesRegex(core.AppError, f"^Cannot remove group and world write permission from "
                                           f"{re.escape(str(target / 'tokenizers'))}: Operation not permitted\\..*chmod go-w"):
                model_setup.private_directories(target, [{"path": "tokenizers/data"}])

    def test_linux_and_macos_share_words_but_not_voices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "meeting.mkv"; source.write_bytes(b"source")
            audio = root / "audio.wav"
            with wave.open(str(audio), "wb") as out:
                out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000); out.writeframes(b"\0\0" * 64000)
            cache = root / "cache"
            words = [{"start": .5, "end": 1., "text": " Hello", "unclear": False}]
            voices = [{"start": 0, "end": 4, "speaker": 1}]
            settings = {}
            for name, system in (("linux", LINUX), ("macos", MACOS)):
                with running_on(**system):
                    args = parse_options(["--offline"])
                    recording_pipeline.configure_mode(args)
                    settings[name] = recording_pipeline.recognition_settings(source, args)
            self.assertEqual(settings["linux"]["diarization"]["runtime_version"], "NeMo-Speech.cpp 0.3.0 Linux x86_64 CPU")
            self.assertEqual(settings["macos"]["diarization"], MACOS_DIARIZATION_IDENTITY)
            self.assertEqual(settings["linux"]["recognizer"], settings["macos"]["recognizer"])
            with running_on(**LINUX), contextlib.redirect_stdout(io.StringIO()):
                with patch.object(recognition, "diarize", return_value=voices) as voice, \
                        patch.object(recognition, "recognize", return_value=words) as recognize:
                    first = recognition.local_recognition(audio, cache, settings["linux"], args)
                    second = recognition.local_recognition(audio, cache, settings["linux"], args)
                voice.assert_called_once_with(audio, args.models_dir, "nemotron"); recognize.assert_called_once()
                self.assertEqual(first, second)
            # The same recording on macOS: new voices from its own runtime, the words of the Linux run.
            with running_on(**MACOS), contextlib.redirect_stdout(io.StringIO()):
                with patch.object(recognition, "diarize", return_value=voices) as voice, \
                        patch.object(recognition, "recognize") as recognize:
                    recognition.local_recognition(audio, cache, settings["macos"], args)
                voice.assert_called_once(); recognize.assert_not_called()


class LauncherScriptTests(unittest.TestCase):
    """scribe.sh under a fake uname, with an environment Python that records pip and never downloads.

    PATH holds only the fixture's commands, so a test decides whether a compiler and pkg-config exist.
    The environment Python runs every -c check in the real interpreter, which reports the fake
    uname's machine, or FAKE_PYTHON_MACHINE when a test sets it.
    """

    def fixture(self, root, system, machine, *, ready=True, build_tools=False):
        checkout = root / "app"
        (checkout / "src").mkdir(parents=True)
        shutil.copy2(core.APP_DIR / "scribe.sh", checkout / "scribe.sh")
        (checkout / "src/scribe.py").write_text('import sys\nprint("READY", *sys.argv[1:])\n')
        (checkout / "src/media_input.py").write_text("")
        for name in ("requirements.txt", "requirements-ffmpeg.txt", "requirements-launcher.txt"):
            (checkout / name).write_text("")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        scripts = {"uname": f'if [ "$1" = -s ]; then echo {system}; else echo {machine}; fi', "sw_vers": "echo 14.0"}
        # No system Python of the right kind: every candidate fails the version check.
        scripts.update({name: "exit 1" for name in ("python3.13", "python3.12", "python3")})
        if build_tools:
            scripts.update({"cc": "exit 0", "pkg-config": "exit 0"})
        for name, script in scripts.items():
            path = bin_dir / name
            path.write_text("#!/bin/bash\n" + script + "\n"); path.chmod(0o755)
        for name in ("dirname", "mkdir"):
            (bin_dir / name).symlink_to(shutil.which(name) or f"/bin/{name}")
        if ready is not None:
            python = checkout / "data/.venv/bin/python3"
            python.parent.mkdir(parents=True)
            # pip prints its arguments and fails for the window only; the window's package is missing.
            python.write_text(f'''#!/bin/bash
if [[ "$3" == -c ]]; then
    [[ "$4" == "import webview" ]] && exit 1
    code="import platform; platform.machine = lambda: '${{FAKE_PYTHON_MACHINE:-{machine}}}'"$'\\n'"$4"
    exec {sys.executable!r} -I -B -c "$code" "${{@:5}}"
elif [[ "$3" == -m && "$4" == pip ]]; then
    echo "PIP ${{*:5}}"
    [[ "$*" == *requirements-launcher.txt* ]] && exit 1
    exit 0
fi
exec {sys.executable!r} "$@"
''')
            python.chmod(0o755)
            if ready:
                (checkout / "data/.venv/.requirements-sha256").write_text(hashlib.sha256(b"").hexdigest())
        env = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        # The console logger starts only when this marker differs from the script's parent, the test.
        env.update(PATH=str(bin_dir), _SCRIBE_CONSOLE_PARENT=str(os.getpid()))
        return checkout, env

    def run_script(self, checkout, env, *arguments):
        return subprocess.run(["/bin/bash", str(checkout / "scribe.sh"), *arguments], cwd=checkout,
                              env=env, capture_output=True, text=True, timeout=30)

    def test_unsupported_platforms_name_both_supported_ones(self):
        for system, machine, wsl in (("Linux", "aarch64", False), ("Darwin", "x86_64", False),
                                     ("MINGW64_NT-10.0-26100", "x86_64", True)):
            with self.subTest(system=system, machine=machine), tempfile.TemporaryDirectory() as tmp:
                checkout, env = self.fixture(Path(tmp), system, machine)
                result = self.run_script(checkout, env, "-f", "talk.mkv")
                self.assertEqual(result.returncode, 2)
                self.assertIn("Scribe runs on macOS 14+ with Apple Silicon (M1 or newer) and on Linux x86_64.", result.stderr)
                self.assertEqual("WSL2" in result.stderr, wsl)
                self.assertNotIn("READY", result.stdout)

    def test_linux_installs_cpu_torch_and_macos_does_not(self):
        for (system, machine), index in ((("Linux", "x86_64"), True), (("Darwin", "arm64"), False)):
            with self.subTest(system=system), tempfile.TemporaryDirectory() as tmp:
                checkout, env = self.fixture(Path(tmp), system, machine, ready=False)
                result = self.run_script(checkout, env, "-f", "talk.mkv")
                self.assertEqual(result.returncode, 0, result.stderr)
                install = next(line for line in result.stdout.splitlines() if line.startswith("PIP") and "requirements.txt" in line)
                self.assertEqual("--extra-index-url https://download.pytorch.org/whl/cpu" in install, index)
                self.assertIn("--only-binary=:all:", install)
                self.assertTrue(result.stdout.rstrip().endswith("READY -f talk.mkv"))

    def test_linux_setup_continues_when_the_window_cannot_be_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64", build_tools=True)
            result = self.run_script(checkout, env, "--setup")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Installing the launcher window", result.stdout)
            self.assertTrue(result.stdout.rstrip().endswith("READY --setup"))
            self.assertIn("Cannot install the launcher window.", result.stderr)
            self.assertIn("libgirepository1.0-dev", result.stderr)
            # pip also fails without a network, not only without the build packages.
            self.assertIn("If those packages are installed, connect to the internet.", result.stderr)
            self.assertIn("Then run ./scribe.sh --setup again.", result.stderr)
            self.assertIn("WARNING: Setup continues without the window", result.stderr)

    def test_linux_setup_skips_a_window_build_that_cannot_start(self):
        for missing in ("cc", "pkg-config"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                checkout, env = self.fixture(Path(tmp), "Linux", "x86_64", build_tools=True)
                (Path(tmp) / "bin" / missing).unlink()
                result = self.run_script(checkout, env, "--setup")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Installing the launcher window", result.stdout)
                self.assertNotIn("requirements-launcher.txt", result.stdout)
                self.assertTrue(result.stdout.rstrip().endswith("READY --setup"))
                self.assertIn("no C compiler (cc or gcc) or no pkg-config in PATH", result.stderr)
                self.assertIn("libgirepository1.0-dev", result.stderr)
                self.assertNotIn("connect to the internet", result.stderr)
                self.assertIn("WARNING: Setup continues without the window", result.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64", build_tools=True)
            (Path(tmp) / "bin/cc").rename(Path(tmp) / "bin/gcc")
            self.assertIn("Installing the launcher window", self.run_script(checkout, env, "--setup").stdout)

    def test_environment_python_of_another_machine_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64", ready=False)
            result = self.run_script(checkout, {**env, "FAKE_PYTHON_MACHINE": "aarch64"}, "-f", "talk.mkv")
            self.assertEqual(result.returncode, 2)
            self.assertIn("data/.venv uses an unsupported Python. Recreate it using Python 3.12–3.13 for x86_64.",
                          result.stderr)
            self.assertNotIn("PIP", result.stdout)

    def test_macos_setup_still_stops_when_the_window_cannot_be_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            # No compiler in PATH: macOS installs prebuilt PyObjC wheels and attempts the install anyway.
            checkout, env = self.fixture(Path(tmp), "Darwin", "arm64")
            result = self.run_script(checkout, env, "--setup")
            self.assertEqual(result.returncode, 2)
            self.assertIn("Installing the launcher window", result.stdout)
            self.assertIn("Cannot install the launcher window. Connect to the internet", result.stderr)
            self.assertNotIn("READY", result.stdout)

    def test_linux_window_needs_its_packages_and_a_graphical_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64")
            for arguments in ((), ("--ui",)):
                with self.subTest(arguments=arguments, display=False):
                    result = self.run_script(checkout, env, *arguments)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("needs a graphical session", result.stderr)
                    self.assertIn("./scribe.sh -f ~/Videos/meeting.mkv", result.stderr)
                    self.assertIn("./scribe.sh --youtube", result.stderr)
                    self.assertIn("./scribe.sh --tg-video", result.stderr)
                    self.assertNotIn("Installing", result.stdout)
                for variable in ("DISPLAY", "WAYLAND_DISPLAY"):
                    for tools in (False, True):
                        with self.subTest(arguments=arguments, display=variable, build_tools=tools):
                            if tools:
                                for name in ("cc", "pkg-config"):
                                    (Path(tmp) / "bin" / name).write_text("#!/bin/bash\nexit 0\n")
                                    (Path(tmp) / "bin" / name).chmod(0o755)
                            result = self.run_script(checkout, {**env, variable: ":0"}, *arguments)
                            self.assertEqual(result.returncode, 2)
                            self.assertEqual("Installing the launcher window" in result.stdout, tools)
                            self.assertIn("libgirepository1.0-dev", result.stderr)
                            self.assertIn("Until then, pass -f FILE, --youtube URL or --tg-video URL", result.stderr)
                            self.assertNotIn("WARNING: Setup continues", result.stderr)
                            self.assertNotIn("READY", result.stdout)
                    for name in ("cc", "pkg-config"):
                        (Path(tmp) / "bin" / name).unlink()

    def test_missing_python_names_the_linux_ways_to_get_one(self):
        for (system, machine), expected, absent in ((("Linux", "x86_64"), "uv python install 3.13", "brew"),
                                                    (("Darwin", "arm64"), "brew install python@3.13", "apt")):
            with self.subTest(system=system), tempfile.TemporaryDirectory() as tmp:
                checkout, env = self.fixture(Path(tmp), system, machine, ready=None)
                result = self.run_script(checkout, env, "--setup")
                self.assertEqual(result.returncode, 2)
                self.assertIn(expected, result.stderr)
                self.assertNotIn(absent, result.stderr)
                if system == "Linux":
                    self.assertIn("On Ubuntu 24.04: sudo apt install python3 python3-venv", result.stderr)
                self.assertFalse((checkout / "data/.venv").exists())

    def test_python_without_venv_is_reported_before_creating_an_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64", ready=None)
            # A Debian-style Python: in the supported range, but `import ensurepip` fails.
            (Path(tmp) / "bin/python3.12").write_text('#!/bin/bash\n[[ "$4" == *ensurepip* ]] && exit 1\nexit 0\n')
            result = self.run_script(checkout, env, "--setup")
            self.assertEqual(result.returncode, 2)
            self.assertIn("cannot create a virtual environment", result.stderr)
            self.assertIn("sudo apt install python3-venv", result.stderr)
            self.assertNotIn("Creating an isolated Python environment", result.stdout)


class CommittedManifestTests(unittest.TestCase):
    def test_platform_runtime_entries_are_complete(self):
        raw = json.loads((core.RESOURCE_DIR / "models-manifest.json").read_text())
        linux = raw["diarization"]["platforms"]["linux-x86_64"]
        archive = next(item for item in raw["files"] if item["path"] == linux["runtime"]["archive"])
        self.assertEqual(archive["sha256"], linux["runtime_sha256"])
        mac = next(item for item in raw["files"] if item["path"] == raw["diarization"]["runtime"]["archive"])
        self.assertEqual(mac["platform"], "macos-arm64")
        for members in (raw["diarization"]["runtime"]["members"], linux["runtime"]["members"]):
            self.assertEqual([item["path"] for item in members], sorted(item["path"] for item in members))
            self.assertIn("bin/nemo-speech", {item["path"] for item in members if item.get("executable")})
        unchanged = copy.deepcopy(raw["diarization"])
        del unchanged["platforms"]
        with running_on(**MACOS):
            self.assertEqual(core.model_manifest()["diarization"], unchanged)


if __name__ == "__main__":
    unittest.main()
