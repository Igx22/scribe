"""Public CLI boundaries and reuse of application-owned paths."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import model_setup
import openai_api
import platform
import recognition
import recording_pipeline
import scribe as app


class CliTests(unittest.TestCase):
    def test_removed_options_fail_before_processing_or_model_preparation(self):
        for options in (["--language", "en"], ["--vocabulary", "Example"],
                        ["--models-dir", "models"], ["--cache-dir", "cache"],
                        ["--download-models"]):
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()), \
                    patch.object(core, "load_env"), patch.object(model_setup, "ensure_models") as models, \
                    patch.object(recording_pipeline, "process_files") as process:
                with self.assertRaises(SystemExit) as error:
                    app.main(options)
                self.assertEqual(error.exception.code, 2)
                models.assert_not_called()
                process.assert_not_called()

    def test_default_paths_ignore_the_working_directory_and_use_auto_recognition(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "cwd", return_value=Path(tmp)):
            args = app.build_parser().parse_args([])
        self.assertEqual(args.models_dir, core.APP_DATA / "models")
        self.assertEqual(args.cache_dir, core.APP_DATA / ".cache")
        self.assertEqual(args.language, "auto")
        self.assertEqual(args.vocabulary, "")

    def test_default_cache_reuses_internal_final_across_working_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "application/data"
            source = root / "meeting.mkv"
            source.write_bytes(b"fixture")
            local = {"duration": 1, "words": [], "turns": [
                {"start": 0, "end": 1, "speaker": 1, "text": "Hello."}], "voices": []}
            options = ["-f", str(source), "--offline", "--output-dir", str(root / "out")]
            with patch.object(core, "APP_DATA", data), patch.object(core, "load_env"), \
                    patch.object(platform, "system", return_value="Darwin"), \
                    patch.object(platform, "machine", return_value="arm64"), \
                    patch.object(platform, "mac_ver", return_value=("14.0", (), "")), \
                    patch.object(model_setup, "ensure_models"), patch.object(recognition, "extract_audio") as extract, \
                    patch.object(recognition, "local_recognition", return_value=local) as recognize, \
                    patch.object(openai_api, "api_request", side_effect=AssertionError("Network forbidden")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(app.main(options), 0)
                with patch.object(Path, "cwd", return_value=root / "another-directory"):
                    self.assertEqual(app.main(options), 0)
            extract.assert_called_once()
            recognize.assert_called_once()
            self.assertTrue(list((data / ".cache").glob("*/outputs/*/state.json")))
            self.assertFalse((root / "another-directory/data").exists())
