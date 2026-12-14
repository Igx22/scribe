"""Three independent recognizers, one diarizer, isolated caches and final GPT reconciliation."""
import hashlib
import io
import copy
from pathlib import Path
import tempfile
from typing import Any, cast
import unittest
from unittest.mock import patch
import wave

import core
import openai_api
import model_setup
import recognition
import reconciliation
import recording_pipeline
import report_html
import summarization
import urllib.error
import urllib.request
from tests import apple_silicon, parse_options, summary_answers
from tests.test_source_reports import PanelText
from tests.test_summary_html import Elements


class AllModeTests(unittest.TestCase):
    def setup_case(self, root, *extra):
        source = root / 'meeting.mkv'
        source.write_bytes(b'recording')
        args = parse_options(['--transcription-model', 'all',
            '--output-dir', str(root / 'out'), '--report-tabs', '1,3,5,10,transcript', *extra])
        args.cache_dir = root / 'cache'
        cache = args.cache_dir / core.digest_file(source)
        return source, args, cache

    @staticmethod
    def extract(source, output):
        with wave.open(str(output), 'wb') as writer:
            writer.setnchannels(1); writer.setsampwidth(2); writer.setframerate(16000)
            writer.writeframes(b'\0\0' * 64000)

    @staticmethod
    def words(backend):
        return [{'start': .25, 'end': 1.5, 'text': f'{backend.upper()}_ORIGINAL words.', 'unclear': False}]

    def run_pipeline(self, source, args, *, fail_cloud=False, fail_mlx=False):
        def recognize(audio, models, language, vocabulary, backend, **kwargs):
            if fail_mlx and backend == 'mlx':
                raise core.AppError('MLX unavailable')
            return self.words(backend)
        voices = [{'start': 0., 'end': 4., 'speaker': 1}]
        with patch.object(recognition, 'extract_audio', side_effect=self.extract) as extract, \
             patch.object(recognition, 'gpt_audio_request', side_effect=core.AppError('API unavailable') if fail_cloud else None,
                          return_value={'text': 'GPT_ORIGINAL words.'}) as cloud, \
             patch.object(recognition, 'recognize', side_effect=recognize) as asr, \
             patch.object(recognition, 'diarize', return_value=voices) as diarize, \
             patch.object(reconciliation, 'fuse_transcripts', side_effect=lambda chunks, turns, *a, **k: (turns, [])) as fuse, \
             patch.object(summarization, 'summarize', side_effect=summary_answers(lambda detail: f'Summary {detail}')) as summarize, \
             patch.object(report_html, 'extract_report_metadata', return_value={'topic': 'Recognition comparison', 'roles': {}}):
            recording_pipeline.process_file(source, args, openai_api.key_auth('fixture-key'))
        return extract, cloud, asr, diarize, fuse, summarize

    @apple_silicon()
    def test_all_runs_three_recognizers_once_uses_one_diarization_and_embeds_every_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, cache = self.setup_case(Path(tmp))
            extract, cloud, asr, diarize, fuse, summarize = self.run_pipeline(source, args)
            extract.assert_called_once(); cloud.assert_called_once(); diarize.assert_called_once(); fuse.assert_called_once()
            self.assertEqual([call.args[-1] for call in asr.call_args_list], ['whisperx', 'mlx'])
            summarize.assert_called_once()
            self.assertTrue(all('WHISPERX_ORIGINAL' in c.args[0] and 'MLX_ORIGINAL' not in c.args[0]
                                and 'GPT_ORIGINAL' not in c.args[0] for c in summarize.call_args_list))
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            panels = PanelText(report.read_text()).text
            self.assertEqual(panels['panel-transcript'], log.read_text())
            for identifier, text in [('gpt', 'GPT_ORIGINAL'), ('whisperx', 'WHISPERX_ORIGINAL'), ('mlx', 'MLX_ORIGINAL')]:
                self.assertIn(text, panels['panel-source-' + identifier])
            self.assertIn('Detected voices: 1', panels['panel-source-diarization'])
            self.assertEqual(len([a for _, a in Elements(report.read_text()).elements if a.get('role') == 'tab']), 9)
            for backend in ('whisperx', 'mlx'):
                stage = recognition.backend_stage(backend)
                saved = cast(dict[str, Any], core.read_json(next(cache.glob(stage + '.*.json'))))  # raw JSON of either word stage
                settings = saved['settings'].get('recognition', saved['settings'])
                self.assertEqual(settings['recognizer']['backend'], backend)
            before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (log, report)]
            extract, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
            for stage in (extract, cloud, asr, diarize):
                stage.assert_not_called()
            self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in (log, report)])

    @apple_silicon()
    def test_force_reruns_three_recognizers_but_diarizes_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.setup_case(Path(tmp))
            self.run_pipeline(source, args)
            args.force = True
            _, cloud, asr, diarize, fuse, _ = self.run_pipeline(source, args)
            cloud.assert_called_once(); diarize.assert_called_once(); fuse.assert_called_once()
            self.assertEqual([c.args[-1] for c in asr.call_args_list], ['whisperx', 'mlx'])

    @apple_silicon()
    def test_summary_only_keeps_all_sources_without_running_any_recognizer(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.setup_case(Path(tmp))
            self.run_pipeline(source, args)
            _, report = recording_pipeline.output_paths(source, args.output_dir)
            original = PanelText(report.read_text()).text
            args.summary_only = True
            args.transcription_model = 'whisperx'
            extract, cloud, asr, diarize, fuse, summary = self.run_pipeline(source, args)
            for stage in (extract, cloud, asr, diarize, fuse):
                stage.assert_not_called()
            self.assertEqual(summary.call_count, 0)
            self.assertEqual(PanelText(report.read_text()).text, original)

    @apple_silicon()
    def test_changed_mlx_identity_invalidates_only_mlx_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.setup_case(Path(tmp), '--transcribe-only')
            self.run_pipeline(source, args)
            args.output_dir = Path(tmp) / 'new-revision'
            manifest = copy.deepcopy(core.model_manifest())
            manifest['mlx']['identity']['adapter_version'] += 1  # ty: ignore[unsupported-operator]  # an int in the manifest; identity values are typed object
            with patch.object(core, 'model_manifest', return_value=manifest):
                _, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
            cloud.assert_not_called(); diarize.assert_not_called()
            self.assertEqual([c.args[-1] for c in asr.call_args_list], ['mlx'])

    @apple_silicon()
    def test_pre_speech_detection_whisperx_cache_invalidates_only_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.setup_case(Path(tmp), '--transcribe-only')
            legacy = copy.deepcopy(core.model_manifest())
            legacy['whisperx']['identity']['adapter_version'] = 1
            with patch.object(core, 'model_manifest', return_value=legacy):
                self.run_pipeline(source, args)
            args.output_dir = Path(tmp) / 'speech-detection'
            _, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
            cloud.assert_not_called(); diarize.assert_not_called()
            self.assertEqual([c.args[-1] for c in asr.call_args_list], ['whisperx'])

    @apple_silicon()
    def test_both_word_caches_resume_independently_in_new_output_and_single_model_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, _ = self.setup_case(root, '--transcribe-only')
            self.run_pipeline(source, args)
            for mode in ('all', 'whisperx', 'mlx'):
                args.transcription_model = mode
                args.output_dir = root / mode
                extract, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
                self.assertEqual(extract.call_count, 0 if mode == "all" else 1)
                cloud.assert_not_called(); asr.assert_not_called(); diarize.assert_not_called()

    @apple_silicon()
    def test_all_reuses_a_single_model_artifact_without_overwriting_it(self):
        for backend in ('whisperx', 'mlx'):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, args, cache = self.setup_case(root, '--transcribe-only')
                args.transcription_model = backend
                self.run_pipeline(source, args)
                path = next(cache.glob(recognition.backend_stage(backend) + '.*.json'))
                old = path.read_bytes()
                args.transcription_model = 'all'; args.output_dir = root / 'all'
                _, _, asr, diarize, *_ = self.run_pipeline(source, args)
                self.assertEqual([c.args[-1] for c in asr.call_args_list], ['mlx' if backend == 'whisperx' else 'whisperx'])
                diarize.assert_not_called()
                self.assertEqual(path.read_bytes(), old)

    @apple_silicon()
    def test_failed_cloud_retains_both_local_views_and_retries_only_missing_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, cache = self.setup_case(Path(tmp), '--transcribe-only')
            self.run_pipeline(source, args, fail_cloud=True)
            log, _ = recording_pipeline.output_paths(source, args.output_dir)
            state_path = recording_pipeline.output_state_path(cache, log)
            state = cast(recording_pipeline.OutputState, core.read_json(state_path))
            self.assertFalse(state['pipeline_complete'])
            self.assertEqual(state['source_mode'], 'gpt-reconciled')
            final = recording_pipeline.final_reference(cache, state['final'], required=True)['payload']
            self.assertEqual([r['id'] for r in recording_pipeline.final_sources(source, final)],
                             ['whisperx', 'mlx', 'diarization'])
            _, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
            cloud.assert_called_once(); asr.assert_not_called(); diarize.assert_not_called()
            self.assertTrue(cast(recording_pipeline.OutputState, core.read_json(state_path))['pipeline_complete'])

    @apple_silicon()
    def test_failed_mlx_resumes_cached_gpt_whisperx_and_voice_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.setup_case(Path(tmp), '--transcribe-only')
            with self.assertRaisesRegex(core.AppError, 'MLX unavailable'):
                self.run_pipeline(source, args, fail_mlx=True)
            _, cloud, asr, diarize, *_ = self.run_pipeline(source, args)
            cloud.assert_not_called(); diarize.assert_not_called()
            self.assertEqual([c.args[-1] for c in asr.call_args_list], ['mlx'])

    @apple_silicon()
    def test_old_all_mode_log_is_protected_from_new_comparison_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, cache = self.setup_case(Path(tmp), '--transcribe-only')
            log, _ = recording_pipeline.output_paths(source, args.output_dir)
            core.atomic_write(log, 'Historical reconciled log')
            settings = recording_pipeline.recognition_settings(source, args)
            settings.pop('additional_recognizers'); settings.pop('recognizer')
            core.save_json(recording_pipeline.output_state_path(cache, log), {'settings': settings,
                'selection': {'transcription_model': 'all'}, 'pipeline_complete': True})
            with self.assertRaisesRegex(core.AppError, 'settings changed'):
                self.run_pipeline(source, args)

    def test_all_setup_prepares_both_asr_models_and_only_the_selected_diarizer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = [{'group': group, 'path': group, 'url': 'https://example.test/' + group,
                      'size': len(group), 'sha256': hashlib.sha256(group.encode()).hexdigest()}
                     for group in ['whisperx', 'mlx', 'nemotron', 'community-1']]
            manifest = {'files': files}
            downloaded = []
            def download(request, **kwargs):
                group = request.full_url.rsplit('/', 1)[-1]
                downloaded.append(group)
                return io.BytesIO(group.encode())
            with patch.object(core, 'model_manifest', return_value=manifest), \
                 patch.object(urllib.request, 'urlopen', side_effect=download):
                model_setup.ensure_models(root, transcription_model='all')
            self.assertEqual(set(downloaded), {'whisperx', 'mlx', 'nemotron'})
