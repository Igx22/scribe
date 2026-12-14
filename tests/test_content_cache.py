"""SCR-093: content identity, internal JSON, stage isolation and safe migration."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, cast
import unittest
from unittest.mock import patch

import core
import model_setup
import openai_api
import platform
import recognition
import reconciliation
import recording_pipeline
import report_html
import summarization
import urllib.error
import urllib.request
from tests import apple_silicon, parse_options, summary_answers, test_all_mode
from tests.test_source_reports import PanelText


class ContentCacheTests(unittest.TestCase):
    def fixture(self, root, *options):
        return test_all_mode.AllModeTests().setup_case(root, *options)

    def run_pipeline(self, source, args, **options):
        return test_all_mode.AllModeTests().run_pipeline(source, args, **options)

    def test_full_file_identity_detects_middle_changes_with_preserved_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'same.mkv'
            source.write_bytes(b'a' * (4 * 1024 * 1024))
            stamp = source.stat()
            first = core.source_signature(source)
            edge = core.legacy_source_signature(source)
            with source.open('r+b') as writer:
                writer.seek(2 * 1024 * 1024); writer.write(b'b')
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertEqual(edge, core.legacy_source_signature(source))
            self.assertNotEqual(first['sha256'], core.source_signature(source)['sha256'])
            self.assertEqual(core.source_signature(source)['sha256'], hashlib.sha256(source.read_bytes()).hexdigest())

    def test_hashing_detects_a_source_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'meeting.mkv'; source.write_bytes(b'first')
            digest = core.digest_file
            def changed(path):
                result = digest(path); path.write_bytes(b'other'); return result
            with patch.object(core, 'digest_file', side_effect=changed), self.assertRaisesRegex(core.AppError, 'changed while hashing'):
                core.source_signature(source)

    def test_hashing_accepts_one_metadata_update_after_verifying_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'meeting.mkv'
            source.write_bytes(b'recording')
            digest = core.digest_file
            changed = False
            def touch_after_hash(path):
                nonlocal changed
                result = digest(path)
                if not changed:
                    changed = True
                    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1_000_000))
                return result
            with patch.object(core, 'digest_file', side_effect=touch_after_hash):
                signature = core.source_signature(source)
            self.assertEqual(signature, {'size': 9, 'sha256': hashlib.sha256(b'recording').hexdigest()})

    @apple_silicon()
    def test_metadata_change_after_hashing_does_not_block_cache_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            signature = core.source_signature
            changed = False
            def touch_after_signature(path):
                nonlocal changed
                result = signature(path)
                if not changed:
                    changed = True
                    path.chmod(0o600)
                return result
            with patch.object(core, 'source_signature', side_effect=touch_after_signature):
                self.run_pipeline(source, args)
            self.assertTrue(recording_pipeline.output_paths(source, args.output_dir)[0].is_file())

    @apple_silicon()
    def test_metadata_update_during_extraction_continues_processing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            extract = test_all_mode.AllModeTests.extract
            def touch_after_extract(path, output):
                extract(path, output)
                os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1_000_000))
            with patch.object(test_all_mode.AllModeTests, 'extract', staticmethod(touch_after_extract)):
                self.run_pipeline(source, args)
            self.assertTrue(recording_pipeline.output_paths(source, args.output_dir)[0].is_file())

    @apple_silicon()
    def test_timestamp_and_ctime_only_updates_do_not_block_log_publication(self):
        for change in ('mtime', 'ctime'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                source, args, cache = self.fixture(Path(tmp), '--transcribe-only')
                before = core.source_snapshot(source)
                materialize = recording_pipeline.materialize_final
                def touch_after_materializing(*values):
                    text = materialize(*values)
                    if change == 'ctime':
                        source.chmod(0o600)
                    else:
                        os.utime(source, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 1_000_000))
                    return text
                with patch.object(recording_pipeline, 'materialize_final', side_effect=touch_after_materializing):
                    self.run_pipeline(source, args)
                after = core.source_snapshot(source)
                self.assertEqual(before[:3], after[:3])
                self.assertNotEqual(before, after)
                if change == 'ctime':
                    self.assertEqual(before[3], after[3])
                self.assertEqual(source.read_bytes(), b'recording')
                self.assertTrue(recording_pipeline.output_paths(source, args.output_dir)[0].is_file())
                saved = recording_pipeline.final_reference(cache, cast(core.Manifest, core.read_json(cache / 'manifest.json'))['selected_final'], required=True)
                self.assertTrue(saved['payload']['pipeline_complete'])

    @apple_silicon()
    def test_metadata_update_during_report_generation_publishes_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp))
            render = report_html.summary_html
            def touch_after_render(*values, **options):
                html = render(*values, **options)
                source.chmod(0o600)
                return html
            with patch.object(report_html, 'summary_html', side_effect=touch_after_render):
                self.run_pipeline(source, args)
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            self.assertEqual(PanelText(report.read_text()).text['panel-transcript'], log.read_text())

    @apple_silicon()
    def test_same_size_content_changes_and_replacements_still_block_exports(self):
        for change in ('content', 'replacement'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                source, args, cache = self.fixture(Path(tmp), '--transcribe-only')
                stamp = source.stat()
                materialize = recording_pipeline.materialize_final
                def change_after_materializing(*values):
                    text = materialize(*values)
                    if change == 'content':
                        source.write_bytes(b'RECORDING')
                    else:
                        replacement = source.with_name('replacement.mkv')
                        replacement.write_bytes(source.read_bytes())
                        replacement.replace(source)
                    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    return text
                with patch.object(recording_pipeline, 'materialize_final', side_effect=change_after_materializing):
                    with self.assertRaisesRegex(core.AppError, 'Source changed during processing'):
                        self.run_pipeline(source, args)
                self.assertFalse(recording_pipeline.output_paths(source, args.output_dir)[0].exists())
                self.assertTrue(list(cache.glob('reconciliation.final-transcript.*.json')))

    @apple_silicon()
    def test_replacement_before_content_rehash_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            materialize, signature = recording_pipeline.materialize_final, core.source_signature
            revalidating = False
            replaced = False
            def trigger_revalidation(*values):
                nonlocal revalidating
                text = materialize(*values)
                source.chmod(0o600)
                revalidating = True
                return text
            def replace_before_hash(path):
                nonlocal replaced
                if revalidating and not replaced:
                    replaced = True
                    replacement = source.with_name('replacement.mkv')
                    replacement.write_bytes(source.read_bytes())
                    replacement.replace(source)
                return signature(path)
            with patch.object(recording_pipeline, 'materialize_final', side_effect=trigger_revalidation), \
                 patch.object(core, 'source_signature', side_effect=replace_before_hash):
                with self.assertRaisesRegex(core.AppError, 'Source changed during processing'):
                    self.run_pipeline(source, args)
            self.assertFalse(recording_pipeline.output_paths(source, args.output_dir)[0].exists())

    @apple_silicon()
    def test_content_change_during_metadata_revalidation_blocks_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            materialize, digest = recording_pipeline.materialize_final, core.digest_file
            revalidating = False
            mutated = False
            def trigger_revalidation(*values):
                nonlocal revalidating
                text = materialize(*values)
                source.chmod(0o600)
                revalidating = True
                return text
            def mutate_after_read(path):
                nonlocal mutated
                result = digest(path)
                if path == source and revalidating and not mutated:
                    mutated = True
                    source.write_bytes(b'RECORDING')
                return result
            with patch.object(recording_pipeline, 'materialize_final', side_effect=trigger_revalidation), \
                 patch.object(core, 'digest_file', side_effect=mutate_after_read):
                with self.assertRaisesRegex(core.AppError, 'Source changed during processing'):
                    self.run_pipeline(source, args)
            self.assertFalse(recording_pipeline.output_paths(source, args.output_dir)[0].exists())

    @apple_silicon()
    def test_same_bytes_rename_date_and_output_change_reuse_final_and_refresh_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = self.fixture(root, '--transcribe-only')
            self.run_pipeline(source, args)
            source = source.rename(root / '2026-11-08 renamed.mkv')
            os.utime(source, None)
            args.output_dir = root / 'elsewhere'
            with patch.object(core, 'digest_file', wraps=core.digest_file) as digest:
                stages = self.run_pipeline(source, args)
            for stage in stages[:5]:
                stage.assert_not_called()
            self.assertEqual(sum(call.args[0] == source for call in digest.call_args_list), 1)
            log, _ = recording_pipeline.output_paths(source, args.output_dir)
            self.assertIn('Source file: ' + source.name, log.read_text())
            self.assertNotIn('Source file: meeting.mkv', log.read_text())
            manifest = cast(core.Manifest, core.read_json(cache / 'manifest.json'))
            self.assertEqual(manifest['filenames'], ['meeting.mkv', source.name])
            self.assertEqual(cache.name, core.digest_file(source))

    @apple_silicon()
    def test_same_filename_different_bytes_have_different_content_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = self.fixture(root, '--transcribe-only')
            self.run_pipeline(source, args)
            other = root / 'other' / source.name; other.parent.mkdir(); other.write_bytes(b'different')
            args.output_dir = root / 'out-other'
            self.run_pipeline(other, args)
            self.assertNotEqual(cache.name, core.digest_file(other))
            self.assertTrue((args.cache_dir / core.digest_file(other) / 'manifest.json').is_file())

    @apple_silicon()
    def test_processing_artifacts_are_flat_json_and_configuration_variants_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = self.fixture(root, '--transcribe-only')
            self.run_pipeline(source, args)
            first = {p.name: p.read_bytes() for p in cache.glob('alignment.*.json')}
            args.output_dir = root / 'changed'; args.vocabulary = 'Alice, Bob'
            _, cloud, words, voice, *_ = self.run_pipeline(source, args)
            cloud.assert_called_once(); voice.assert_not_called(); self.assertEqual(words.call_count, 2)
            for name, data in first.items():
                self.assertEqual((cache / name).read_bytes(), data)
            self.assertEqual(len(list(cache.glob('alignment.whisperx-turbo.*.json'))), 2)
            for path in cache.iterdir():
                if path.is_file():
                    self.assertEqual(path.suffix, '.json')
                    self.assertIsInstance(core.read_json(path), dict)
            self.assertFalse(list(cache.glob('**/sources/*')))
            self.assertTrue(list(cache.glob('materialization.final-transcript.*.json')))
            self.assertFalse(list(cache.glob('materialization.final-transcript.*.md')))
            self.assertFalse(list(cache.glob('**/fusion/*')))
            self.assertFalse(list(cache.glob('**/report-header/*')))
            args.vocabulary = ''; args.output_dir = root / 'original-again'
            for stage in self.run_pipeline(source, args)[:5]:
                stage.assert_not_called()

    @apple_silicon()
    def test_summary_only_uses_internal_json_with_present_edited_deleted_or_moved_exports(self):
        for change in ('present', 'edited', 'deleted', 'moved'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, args, cache = self.fixture(root)
                self.run_pipeline(source, args)
                log, report = recording_pipeline.output_paths(source, args.output_dir)
                original = log.read_text()
                if change == 'edited':
                    log.write_text('USER EDITS MUST NOT ENTER THE PIPELINE\n')
                elif change == 'deleted':
                    log.unlink()
                elif change == 'moved':
                    log.rename(root / 'kept.log.md'); args.output_dir = root / 'new-location'
                args.summary_only = True; args.summarize_model = ('different-summary-model', 'high')
                stages = self.run_pipeline(source, args)
                for stage in stages[:5]:
                    stage.assert_not_called()
                summary = stages[5]
                summary.assert_called_once()
                self.assertTrue(all(call.args[0] == original for call in summary.call_args_list))
                current_log, report = recording_pipeline.output_paths(source, args.output_dir)
                self.assertEqual(PanelText(report.read_text()).text['panel-transcript'], original)
                if change == 'edited':
                    self.assertIn('USER EDITS', current_log.read_text())
                else:
                    self.assertEqual(current_log.read_text(), original)

    @apple_silicon()
    def test_summary_model_and_force_preserve_the_selected_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = self.fixture(root)
            self.run_pipeline(source, args)
            original_output = args.output_dir
            identity = recording_pipeline.output_state_path(cache, recording_pipeline.output_paths(source, original_output)[0]).parent.name
            original_ref = cast(core.Manifest, core.read_json(cache / 'manifest.json'))['selected_finals'][identity]
            args.output_dir = root / 'other-final'; args.summarize_model = ('other-model', 'high')
            self.run_pipeline(source, args)
            args.output_dir = original_output; args.summary_only = True; args.force = True
            stages = self.run_pipeline(source, args)
            for stage in stages[:5]: stage.assert_not_called()
            stages[5].assert_called_once()
            self.assertEqual(cast(core.Manifest, core.read_json(cache / 'manifest.json'))['selected_finals'][identity], original_ref)
            saved = recording_pipeline.final_reference(cache, original_ref, required=True)
            self.assertEqual(saved['settings']['request']['selection']['fusion']['model'], reconciliation.DEFAULT_MODEL)

    @apple_silicon()
    def test_export_alone_missing_invalid_and_ambiguous_internal_results_fail_without_inference(self):
        for problem in ('export-only', 'missing', 'corrupt', 'ambiguous', 'manifest'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as tmp:
                source, args, cache = self.fixture(Path(tmp))
                if problem != 'export-only':
                    self.run_pipeline(source, args)
                    manifest = cast(core.Manifest, core.read_json(cache / 'manifest.json'))
                    ref = manifest['selected_final']
                    if problem == 'missing': (cache / ref['file']).unlink()
                    elif problem == 'corrupt':
                        saved = cast(recording_pipeline.FinalArtifact, core.read_json(cache / ref['file'])); saved['payload']['turns'][0]['text'] = 'tampered'
                        core.save_json(cache / ref['file'], saved)
                    elif problem == 'ambiguous':
                        manifest['selected_finals'] = {}; manifest['selected_final'] = cast(core.ArtifactRef, [ref, ref])  # malformed on purpose
                        core.save_json(cache / 'manifest.json', manifest)
                    else: (cache / 'manifest.json').write_text('{broken')
                else:
                    core.atomic_write(recording_pipeline.output_paths(source, args.output_dir)[0], 'Export only')
                args.summary_only = True
                with patch.object(recognition, 'extract_audio') as extract, patch.object(reconciliation, 'fuse_transcripts') as fusion, \
                     patch.object(recognition, 'local_recognition') as local, patch.object(recognition, 'transcribe_gpt') as cloud:
                    with self.assertRaisesRegex(core.AppError, 'internal final JSON|manifest'):
                        recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
                for stage in (extract, fusion, local, cloud): stage.assert_not_called()

    @apple_silicon()
    def test_materialization_rebuilds_without_inference_and_summary_levels_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, cache = self.fixture(Path(tmp))
            self.run_pipeline(source, args)
            paths = list(cache.glob('materialization.final-transcript.*.json'))
            original = paths[0].read_bytes(); paths[0].unlink()
            args.summary_only = True
            stages = self.run_pipeline(source, args)
            for stage in stages: stage.assert_not_called()
            self.assertEqual(paths[0].read_bytes(), original)

    @apple_silicon()
    def test_corrupt_word_artifact_recomputes_only_affected_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = self.fixture(root, '--transcribe-only')
            self.run_pipeline(source, args)
            next(cache.glob('alignment.whisperx-turbo.*.json')).write_text('{broken')
            manifest = cast(core.Manifest, core.read_json(cache / 'manifest.json')); manifest['requests'] = {}
            core.save_json(cache / 'manifest.json', manifest)
            args.output_dir = root / 'repair'
            _, cloud, words, voice, *_ = self.run_pipeline(source, args)
            cloud.assert_not_called(); voice.assert_not_called()
            self.assertEqual([call.args[-1] for call in words.call_args_list], ['whisperx'])

    @apple_silicon()
    def test_content_lock_blocks_duplicate_work_in_other_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, cache = self.fixture(Path(tmp), '--transcribe-only')
            lock_dir = args.cache_dir / 'locks'; lock_dir.mkdir(parents=True)
            with (lock_dir / ('source-' + core.digest_file(source) + '.lock')).open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(recognition, 'extract_audio') as extract, self.assertRaisesRegex(core.AppError, 'recording content'):
                    recording_pipeline.process_file(source, args, openai_api.key_auth('fixture-key'))
                extract.assert_not_called()
            self.run_pipeline(source, args)
            self.assertIsNotNone(cast(core.Manifest, core.read_json(cache / 'manifest.json'))['selected_final'])

    def test_interrupted_atomic_artifact_write_preserves_previous_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            core.save_artifact(cache, 'recognition.test', {'model': 'test'}, {'text': 'before'})
            path = next(cache.glob('*.json')); before = path.read_bytes()
            with patch.object(os, 'replace', side_effect=OSError('interrupted')), self.assertRaises(OSError):
                core.save_artifact(cache, 'recognition.test', {'model': 'test'}, {'text': 'after'})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(cache.iterdir()), [path])

    @apple_silicon()
    def test_source_changed_during_extraction_stops_before_any_recognition(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            stamp = source.stat()
            def changed(*unused):
                source.write_bytes(b'different')
                os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            with patch.object(recognition, 'extract_audio', side_effect=changed), patch.object(recognition, 'transcribe_gpt') as cloud, \
                 patch.object(recognition, 'local_recognition') as local, self.assertRaisesRegex(core.AppError, 'changed during audio extraction'):
                recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
            cloud.assert_not_called(); local.assert_not_called()

    @apple_silicon()
    def test_edited_lone_export_and_unknown_or_symlink_outputs_remain_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, _ = self.fixture(Path(tmp), '--transcribe-only')
            self.run_pipeline(source, args)
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            log.write_text('Edited export')
            with patch.object(recognition, 'extract_audio') as extract, self.assertRaisesRegex(core.AppError, 'edited'):
                recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
            extract.assert_not_called(); self.assertEqual(log.read_text(), 'Edited export')
            target = source.parent / 'private'; target.write_text('keep')
            log.unlink(); log.symlink_to(target); args.force = True
            with self.assertRaisesRegex(core.AppError, 'symlink'): recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
            self.assertEqual(target.read_text(), 'keep')


class LegacyCacheTests(unittest.TestCase):
    def fixture(self: unittest.TestCase, root):  # LegacySummaryCacheTests borrows it
        source = root / 'meeting.mkv'; source.write_bytes(b'legacy-recording')
        args = parse_options(['--summary-only', '--report-tabs', '1,transcript', '--output-dir', str(root / 'out')])
        args.cache_dir = root / 'cache'
        old = args.cache_dir / hashlib.sha256(str(source).encode()).hexdigest()[:16]
        settings = recording_pipeline.recognition_settings(source, args,
            cast(core.SourceSignature, core.legacy_source_signature(source)))  # legacy settings on purpose
        words = cast(list[recognition.Word], [dict(start=.2, end=1., text='Original words.', unclear=False)])
        voices: list[recognition.VoiceInterval] = [dict(start=0., end=2., speaker=1)]
        local = cast(recognition.LocalRecognition, dict(duration=2., words=words, voices=voices, turns=recognition.assign_speakers(words, voices)))
        selection: recording_pipeline.RequestSelection = {'transcription_model': 'whisperx', 'fusion': {'model': 'gpt-6.3-astra', 'effort': 'xhigh',
            'version': 3, 'prompt': hashlib.sha256((reconciliation.FUSION_PROMPT + reconciliation.SINGLE_SOURCE_PROMPT).encode()).hexdigest()}}
        reply = json.dumps(dict(turns=[dict(id=0, text='Corrected words.')], unassigned_text='', speaker_names=[]))
        # Build actual historical requests, rather than labelling the current
        # planner's artifacts as legacy JSON after its request policy changes.
        for _, _, _, _, _, payload in reconciliation.reconciliation_inputs(reconciliation.transcript_chunks(local['turns']), local['turns'], None, []):
            old_request = {'payload': payload, 'model': selection['fusion']['model'],
                           'effort': selection['fusion']['effort'], 'prompt': reconciliation.SINGLE_SOURCE_PROMPT}
            identity = hashlib.sha256(json.dumps(old_request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            core.save_json(old / 'fusion' / (identity + '.json'), json.loads(reply))
        token = core.CURRENT_LEGACY.set(cast(core.LegacyContext, {'directory': old}))
        try:
            final = recording_pipeline.reconcile_final(source, args, openai_api.key_auth('key'), old, selection, local, None, cache_only=True)
        finally:
            core.CURRENT_LEGACY.reset(token)
        for path in old.glob('reconciliation.part-*.json'):
            saved = cast(dict[str, Any], core.read_json(path))  # raw JSON of a reconciliation part checkpoint
            old_settings = {k: v for k, v in saved['settings'].items() if k != 'validator'}
            signature = hashlib.sha256(json.dumps(old_settings, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            core.save_json(old / 'fusion' / (signature + '.json'), saved['payload']['result']); path.unlink()
        core.save_json(old / 'words-stage.json', {'settings': {k: v for k, v in settings.items() if k != 'diarization'},
                                                'duration': 2., 'words': words})
        core.save_json(old / 'voices-stage.json', {'settings': {k: settings[k] for k in ('source', 'models', 'diarization')},
                                                 'intervals': voices})
        text = recording_pipeline.render_final(source, final)
        log, _ = recording_pipeline.output_paths(source, args.output_dir)
        core.save_json(recording_pipeline.output_state_path(old, log), {'settings': settings, 'selection': selection, 'pipeline_complete': True,
            'transcript_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'source_reports': {'version': 1, 'source': settings['source'], 'transcript_sha256': hashlib.sha256(text.encode()).hexdigest(),
                               'reports': recording_pipeline.final_sources(source, final)}})
        core.atomic_write(log, 'MANUAL EXPORT EDITS')
        return source, args, old, text

    def test_compatible_legacy_json_reconstructs_final_without_calls_and_preserves_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, old, expected = self.fixture(Path(tmp))
            originals = {p: p.read_bytes() for p in old.rglob('*.json')}
            with patch.object(recognition, 'extract_audio') as extract, patch.object(openai_api, 'api_request') as api, \
                 patch.object(reconciliation, 'fuse_transcripts') as fusion, patch.object(recognition, 'local_recognition') as local, \
                 patch.object(summarization, 'summarize', side_effect=summary_answers('Summary')), \
                 patch.object(report_html, 'extract_report_metadata', return_value={'topic': '', 'roles': {}}):
                recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
            extract.assert_not_called(); api.assert_not_called(); fusion.assert_not_called(); local.assert_not_called()
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            self.assertEqual(log.read_text(), 'MANUAL EXPORT EDITS\n')
            self.assertEqual(PanelText(report.read_text()).text['panel-transcript'], expected)
            for path, data in originals.items(): self.assertEqual(path.read_bytes(), data)
            cache = args.cache_dir / core.digest_file(source)
            saved = cast(recording_pipeline.FinalArtifact, core.read_json(next(cache.glob('reconciliation.final-transcript.*.json'))))
            self.assertEqual(saved['provenance']['origin'], 'legacy-json')
            self.assertIn('not a historical full-file hash', cast(core.LegacyProvenance, saved['provenance'])['historical_source_identity'])
            self.assertTrue(all(cast(core.LegacyProvenance, cast(core.Artifact, core.read_json(p))['provenance'])['raw_payload'] == 'unavailable'
                                for p in cache.glob('alignment.*.json')))
            self.assertFalse(list(cache.glob('recognition.whisperx-turbo.*.json')))

    def test_missing_legacy_parts_or_inconsistent_snapshot_fail_without_importing_export(self):
        for missing in ('part', 'words', 'snapshot'):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                source, args, old, _ = self.fixture(Path(tmp))
                if missing == 'part': next((old / 'fusion').glob('*.json')).unlink()
                elif missing == 'words': (old / 'words-stage.json').unlink()
                else:
                    path = recording_pipeline.output_state_path(old, recording_pipeline.output_paths(source, args.output_dir)[0])
                    state = cast(recording_pipeline.PreviousOutputState, core.read_json(path)); state['source_reports']['reports'][0]['text'] = 'unrelated source'
                    core.save_json(path, state)
                with patch.object(recognition, 'extract_audio') as extract, patch.object(openai_api, 'api_request') as api, \
                     self.assertRaisesRegex(core.AppError, 'Legacy JSON|Legacy reconciliation'):
                    recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
                extract.assert_not_called(); api.assert_not_called()
                self.assertEqual(recording_pipeline.output_paths(source, args.output_dir)[0].read_text(), 'MANUAL EXPORT EDITS\n')


class WhisperXRawCacheTests(unittest.TestCase):
    def test_asr_survives_alignment_failure_and_alignment_rebuild_needs_no_inference(self):
        import copy
        import sys
        import wave
        import numpy as np
        from tests import test_whisperx
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'meeting.mkv'; source.write_bytes(b'recording')
            wav = root / 'audio.wav'
            with wave.open(str(wav), 'wb') as writer:
                writer.setnchannels(1); writer.setsampwidth(2); writer.setframerate(16000)
                writer.writeframes(b'\xcc\x0c' * 32000)
            args = parse_options(['--offline']); recording_pipeline.configure_mode(args); args.language = 'en'
            settings = recording_pipeline.recognition_settings(source, args); cache = root / 'cache'
            aligned = {'segments': [{'start': np.float64(0), 'end': np.float64(2), 'words': [
                {'word': 'Hello', 'start': np.float64(.1), 'end': np.float64(.5), 'score': np.float32(.5)}]}]}
            modules, loader, align_loader, align = test_whisperx.WhisperXTests().fake_whisperx(aligned=aligned)
            align.side_effect = core.AppError('alignment unavailable')
            voices = [dict(start=0., end=2., speaker=1)]
            with patch.dict(sys.modules, modules), patch.object(recognition, 'diarize', return_value=voices) as diarize:
                with self.assertRaisesRegex(core.AppError, 'alignment unavailable'):
                    recognition.local_recognition(wav, cache, settings, args)
                raw = next(cache.glob('recognition.whisperx-turbo.*.json'))
                before = raw.read_bytes()
                self.assertTrue(list(cache.glob('diarization.nemotron-3.*.json')))
                self.assertFalse(list(cache.glob('alignment.*.json')))
                align.side_effect = None
                loader.reset_mock(); align_loader.reset_mock(); diarize.reset_mock()
                result = recognition.local_recognition(wav, cache, settings, args)
                loader.assert_not_called(); diarize.assert_not_called(); align_loader.assert_called_once()
                self.assertEqual(raw.read_bytes(), before)
                self.assertEqual(result['words'][0]['text'], ' Hello')
                self.assertTrue(list(cache.glob('alignment.whisperx-turbo.raw.*.json')))
                normalized = [p for p in cache.glob('alignment.whisperx-turbo.*.json') if '.raw.' not in p.name][0]
                normalized.unlink()
                align_loader.reset_mock(); align.reset_mock(); loader.reset_mock()
                recognition.local_recognition(wav, cache, settings, args)
                loader.assert_not_called(); align_loader.assert_not_called(); align.assert_not_called()
                manifest = copy.deepcopy(core.model_manifest())
                manifest['whisperx']['identity']['alignment_revisions']['en'] = 'new-aligner-revision'  # ty: ignore[invalid-assignment]  # a dict in the manifest; identity values are typed object
                with patch.object(core, 'model_manifest', return_value=manifest):
                    changed = recording_pipeline.recognition_settings(source, args)
                    recognition.local_recognition(wav, cache, changed, args)
                loader.assert_not_called(); align_loader.assert_called_once(); diarize.assert_not_called()
                self.assertEqual(raw.read_bytes(), before)
                self.assertEqual(len(list(cache.glob('recognition.whisperx-turbo.*.json'))), 1)

    @apple_silicon()
    def test_offline_final_reuses_without_models_network_or_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, cache = test_all_mode.AllModeTests().setup_case(root, '--offline')
            test_all_mode.AllModeTests().run_pipeline(source, args)
            args.output_dir = root / 'offline-again'
            with patch.object(urllib.request, 'urlopen', side_effect=AssertionError('network forbidden')):
                stages = test_all_mode.AllModeTests().run_pipeline(source, args)
            for stage in stages: stage.assert_not_called()
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            self.assertTrue(log.is_file()); self.assertFalse(report.exists())
            ref = cast(core.Manifest, core.read_json(cache / 'manifest.json'))['selected_final']
            saved = recording_pipeline.final_reference(cache, ref)
            assert saved is not None
            self.assertEqual(saved['payload']['status'], 'offline')


class LegacySummaryCacheTests(unittest.TestCase):
    fixture = LegacyCacheTests.fixture
    def test_pending_summary_and_validated_header_migrate_without_text_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, args, old, expected = self.fixture(Path(tmp))
            args.summarize_model = (reconciliation.DEFAULT_MODEL, reconciliation.DEFAULT_EFFORT)
            args.text_model_overridden = True
            output = recording_pipeline.output_state_path(old, recording_pipeline.output_paths(source, args.output_dir)[0]).parent
            core.save_json(output / 'summary-pending.json', {'settings': {
                'model': reconciliation.DEFAULT_MODEL, 'effort': reconciliation.DEFAULT_EFFORT,
                'transcript': hashlib.sha256(expected.encode()).hexdigest(),
                'prompt': hashlib.sha256(summarization.SUMMARIZATION_PROMPT.encode()).hexdigest(),
                'notes_prompt': hashlib.sha256(summarization.PART_NOTES_PROMPT.encode()).hexdigest()},
                'answers': {'1': 'Previously completed summary.'}})
            result = {'topic': 'Conversation review', 'topic_evidence': [{'turn_id': 0, 'quote': 'Corrected words.'}],
                      'participant_roles': []}
            scratch = old / 'fixture-header'
            report_html.extract_report_metadata(expected, openai_api.key_auth('key'), report_html.REPORT_HEADER_MODEL, report_html.REPORT_HEADER_EFFORT, scratch,
                                        call=lambda *a, **k: json.dumps(result))
            for path in scratch.glob('*.json'):
                saved = cast(core.Artifact, core.read_json(path))
                signature = hashlib.sha256(json.dumps(saved['settings'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                core.save_json(output / 'report-header' / (signature + '.json'), {'signature': signature, 'result': result})
                path.unlink()
            scratch.rmdir()
            originals = {p: p.read_bytes() for p in old.rglob('*.json')}
            with patch.object(openai_api, 'api_request') as api, patch.object(summarization, 'summarize') as summary:
                recording_pipeline.process_file(source, args, openai_api.key_auth('key'))
            api.assert_not_called(); summary.assert_not_called()
            report = recording_pipeline.output_paths(source, args.output_dir)[1].read_text()
            self.assertIn('Previously completed summary.', report)
            self.assertIn('Conversation review', report)
            for path, data in originals.items(): self.assertEqual(path.read_bytes(), data)


class BatchPreparationTests(unittest.TestCase):
    @apple_silicon()
    def test_cached_first_recording_does_not_skip_preparation_for_next_uncached_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, args, _ = test_all_mode.AllModeTests().setup_case(root, '--offline')
            test_all_mode.AllModeTests().run_pipeline(source, args)
            other = root / 'other.mkv'; other.write_bytes(b'uncached recording')
            local = {'duration': 1, 'words': [], 'voices': [],
                     'turns': [dict(start=0, end=1, speaker=1, text='Local words.')]}
            with patch.object(platform, 'system', return_value='Darwin'), \
                 patch.object(platform, 'machine', return_value='arm64'), \
                 patch.object(platform, 'mac_ver', return_value=('14.0', (), '')), \
                 patch.object(recognition, 'extract_audio') as extract, patch.object(model_setup, 'ensure_models') as prepare, \
                 patch.object(recognition, 'local_recognition', return_value=local):
                self.assertEqual(recording_pipeline.process_files([source, other], args), 0)
            prepare.assert_called_once(); extract.assert_called_once()
            self.assertEqual(extract.call_args.args[0], other)
