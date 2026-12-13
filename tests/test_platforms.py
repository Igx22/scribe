"""Supported platforms: macOS on Apple Silicon and Linux x86_64, and what each one installs and runs."""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import core
import media_input
import model_setup
import openai_api
import recognition
import recording_pipeline
import scribe as app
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


class LauncherScriptTests(unittest.TestCase):
    """scribe.sh under a fake uname, with a fake environment Python that records pip and never downloads."""

    def fixture(self, root, system, machine, *, ready=True):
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
        for name, script in scripts.items():
            path = bin_dir / name
            path.write_text("#!/bin/bash\n" + script + "\n"); path.chmod(0o755)
        if ready is not None:
            python = checkout / "data/.venv/bin/python3"
            python.parent.mkdir(parents=True)
            # -c checks pass except `import webview`; pip prints its arguments and fails for the window only.
            python.write_text(f'''#!/bin/bash
if [[ "$3" == -c ]]; then
    [[ "$4" == "import webview" ]] && exit 1
    exit 0
elif [[ "$3" == -m && "$4" == pip ]]; then
    echo "PIP ${{*:5}}"
    [[ "$*" == *requirements-launcher.txt* ]] && exit 1
    exit 0
fi
exec {sys.executable!r} "$@"
''')
            python.chmod(0o755)
            if ready:
                (checkout / "data/.venv/.requirements-sha256").write_text("fixture")
        env = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        # The console logger starts only when this marker differs from the script's parent, the test.
        env.update(PATH=f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin", _SCRIBE_CONSOLE_PARENT=str(os.getpid()))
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
            checkout, env = self.fixture(Path(tmp), "Linux", "x86_64")
            result = self.run_script(checkout, env, "--setup")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Installing the launcher window", result.stdout)
            self.assertTrue(result.stdout.rstrip().endswith("READY --setup"))
            self.assertIn("libgirepository1.0-dev", result.stderr)
            self.assertIn("Then run ./scribe.sh --setup again.", result.stderr)
            self.assertIn("WARNING: Setup continues without the window", result.stderr)

    def test_macos_setup_still_stops_when_the_window_cannot_be_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, env = self.fixture(Path(tmp), "Darwin", "arm64")
            result = self.run_script(checkout, env, "--setup")
            self.assertEqual(result.returncode, 2)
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
                    self.assertNotIn("Installing", result.stdout)
                for variable in ("DISPLAY", "WAYLAND_DISPLAY"):
                    with self.subTest(arguments=arguments, display=variable):
                        result = self.run_script(checkout, {**env, variable: ":0"}, *arguments)
                        self.assertEqual(result.returncode, 2)
                        self.assertIn("Installing the launcher window", result.stdout)
                        self.assertIn("libgirepository1.0-dev", result.stderr)
                        self.assertIn("pass -f FILE or --youtube URL", result.stderr)
                        self.assertNotIn("READY", result.stdout)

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
