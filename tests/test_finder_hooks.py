"""Finder Quick Action contracts using synthetic files and isolated native boundaries."""
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'macos-register-finder-hooks'
CAPTURE = '''"$FIXTURE_PYTHON" -c 'import json, sys; open(sys.argv[1], "a").write(json.dumps(sys.argv[2:]) + "\\n")' '''


class HookFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='scribe-finder-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.project = self.base / "проект ' \" $() ; space"
        self.project.mkdir()
        self.hook = self.project / HOOK.name
        self.assertTrue(HOOK.is_file(), 'Finder hook implementation is missing')
        shutil.copy2(HOOK, self.hook)
        self.source = self.base / "запись ' \" $(touch INJECTED); [a].MKV"
        self.source.write_bytes(b'synthetic MKV')
        self.calls = self.project / 'calls.jsonl'
        self.alerts = self.base / 'alerts.jsonl'
        # Stands in for scribe.sh --ui: records how the window would be opened.
        fixture = '''import json, os, pathlib, sys
p = pathlib.Path(__file__).resolve().parent
with (p / 'calls.jsonl').open('a') as out:
    out.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
print('Starting the window')
if os.environ.get('FIXTURE_STATUS', '0') != '0':
    print('ERROR: The launcher window needs pywebview, which is not installed.', file=sys.stderr)
sys.exit(int(os.environ.get('FIXTURE_STATUS', '0')))
'''
        (self.project / 'scribe.sh').write_text(f'#!{sys.executable}\n' + fixture)
        (self.project / 'scribe.sh').chmod(0o755)

    def records(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def boundaries(self):
        return 'native_alert() {\n' + CAPTURE + '"$FIXTURE_ALERTS" "$@"\n}\n'

    def command(self, args, overrides=''):
        return ['/bin/bash', '-c', 'source "$1" || exit; shift\n' + self.boundaries() + overrides + '\nmain "$@"',
                'fixture', str(self.hook), *map(str, args)]

    def environment(self, **extra):
        return {**os.environ, 'FIXTURE_PYTHON': sys.executable, 'FIXTURE_ALERTS': str(self.alerts), **extra}

    def run_hook(self, *args, overrides='', **env):
        return subprocess.run(self.command(args, overrides), cwd=self.base, env=self.environment(**env),
                              text=True, capture_output=True, timeout=15)

    def assert_no_window(self):
        self.assertEqual(self.records(self.calls), [])


class LaunchTests(HookFixture):
    def test_launch_opens_the_window_with_the_file_from_the_project_folder(self):
        result = self.run_hook('--launch', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        call, = self.records(self.calls)
        self.assertEqual(call['argv'], ['--ui', '-f', str(self.source)])
        self.assertEqual(call['cwd'], str(self.project))
        self.assertEqual(self.records(self.alerts), [])
        for directory in (self.base, self.project):
            self.assertFalse((directory / 'INJECTED').exists())

    def test_relative_source_and_symlink_resolve_to_the_canonical_file(self):
        target_dir = self.base / 'target'
        target_dir.mkdir()
        target = target_dir / 'real.mp4'
        target.write_bytes(b'x')
        (self.base / 'alias.mp4').symlink_to(target)
        result = self.run_hook('--launch', './alias.mp4')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.calls)[0]['argv'], ['--ui', '-f', str(target)])

    def test_any_single_file_reaches_the_window_which_checks_its_type(self):
        other = self.base / 'notes.txt'
        other.write_text('not a video')
        result = self.run_hook('--launch', other)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.calls)[0]['argv'], ['--ui', '-f', str(other)])

    def test_invalid_selection_shows_an_alert_and_opens_no_window(self):
        for args in [('--launch',), ('--launch', self.source, self.source), ('--launch', self.base / 'missing.mkv'),
                     ('--launch', self.base)]:
            with self.subTest(args=args):
                self.alerts.unlink(missing_ok=True)
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                title, message = self.records(self.alerts)[0]
                self.assertEqual(title, 'Scribe')
                self.assertIn('MKV, MP4 or WebM', message)
                self.assert_no_window()

    def test_window_failure_is_shown_with_the_setup_advice(self):
        result = self.run_hook('--launch', self.source, FIXTURE_STATUS='2')
        self.assertNotEqual(result.returncode, 0)
        _, message = self.records(self.alerts)[0]
        self.assertIn('exit 2', message)
        self.assertIn('pywebview', message)
        self.assertIn('./scribe.sh --setup', message)

    def test_cancel_in_the_window_is_quiet(self):
        result = self.run_hook('--launch', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.alerts), [])
        self.assertNotIn('Starting the window', result.stdout)

    def test_rejects_unknown_arguments(self):
        for args in [('--unknown',), ('--help', 'extra'), ('--uninstall', 'extra'), ('--run', self.source),
                     ('--launch-judge', self.source)]:
            with self.subTest(args=args):
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)
                self.assert_no_window()

    def test_help_executes_directly_and_sourcing_has_no_side_effects(self):
        result = subprocess.run([str(self.hook), '--help'], text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ('--uninstall', 'MENU_TITLE', 'MKV, MP4 or WebM'):
            self.assertIn(text, result.stdout)
        result = subprocess.run(['/bin/bash', '-c', 'source "$1"', 'fixture', str(self.hook)], capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assert_no_window()


class RegistrationTests(HookFixture):
    def setUp(self):
        super().setUp()
        self.services = self.base / 'Services'
        self.services.mkdir()
        self.unrelated = self.services / 'unrelated.workflow'
        self.unrelated.write_bytes(b'unrelated service')
        self.bundle = self.services / 'Scribe File.workflow'
        self.retired = {self.services / 'Scribe Local Conversion.workflow': 'org.scribe.finder.local-conversion',
                        self.services / 'Scribe Local Conversion and Judge.workflow': 'org.scribe.finder.local-conversion-judge'}

    def register(self, operation='install_action', overrides='', env=None):
        code = ('source "$1" || exit; native_refresh_services() { :; }; native_services_status() { return 1; }; '
                + overrides + '\n' + operation + ' "$2"')
        return subprocess.run(['/bin/bash', '-c', code, 'fixture', str(self.hook), str(self.services)],
                              env=env or self.environment(), text=True, capture_output=True, timeout=15)

    def info(self, bundle=None):
        return plistlib.loads(((bundle or self.bundle) / 'Contents/Info.plist').read_bytes())

    def workflow(self):
        return plistlib.loads((self.bundle / 'Contents/document.wflow').read_bytes())

    def transport(self):
        return self.workflow()['actions'][0]['action']['ActionParameters']['COMMAND_STRING']

    def plant_retired(self):
        for bundle, identity in self.retired.items():
            (bundle / 'Contents').mkdir(parents=True)
            (bundle / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identity}))

    def test_install_update_rename_and_uninstall_preserve_unrelated_service(self):
        for title in (None, None, 'Renamed & <Scribe>'):
            if title:
                self.hook.write_text(self.hook.read_text().replace('MENU_TITLE="Scribe"', f'MENU_TITLE="{title}"'))
            result = self.register()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in self.services.iterdir()), ['Scribe File.workflow', 'unrelated.workflow'])
            self.assertEqual(self.info()['CFBundleIdentifier'], 'org.scribe.finder.file')
            self.assertEqual(self.info()['NSServices'][0]['NSMenuItem']['default'], title or 'Scribe')
            self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')
            self.assert_no_window()
        for _ in range(2):
            result = self.register('uninstall_action')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(self.bundle.exists())
            self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')

    def test_install_and_uninstall_remove_the_two_actions_of_earlier_versions(self):
        for operation in ('install_action', 'uninstall_action'):
            with self.subTest(operation=operation):
                self.plant_retired()
                result = self.register(operation)
                self.assertEqual(result.returncode, 0, result.stderr)
                for bundle in self.retired:
                    self.assertFalse(bundle.exists())
                    self.assertIn(str(bundle), result.stdout)
                self.assertEqual(self.bundle.exists(), operation == 'install_action')
                self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')

    def test_foreign_bundle_under_a_retired_name_stays_and_blocks_nothing(self):
        foreign = next(iter(self.retired))
        (foreign / 'Contents').mkdir(parents=True)
        (foreign / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.example.other'}))
        result = self.register()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.info(foreign)['CFBundleIdentifier'], 'com.example.other')
        self.assertTrue(self.bundle.exists())

    def status_override(self, data):
        path = self.base / 'services-status.plist'
        path.write_bytes(data)
        return 'native_services_status() { cat ' + shlex.quote(str(path)) + '; }'

    def test_install_prints_where_to_find_and_enable_the_action(self):
        result = self.register()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ('Quick Actions', 'MKV, MP4 or WebM', 'Scribe  [Quick Actions: not set yet', str(self.project / 'data'),
                     'Extensions', 'Automation', 'Relaunch', '--uninstall'):
            self.assertIn(text, result.stdout)

    def test_install_reports_the_quick_actions_state(self):
        key = 'org.scribe.finder.file - Scribe - runWorkflowAsService'
        for enabled, state in ((True, 'on'), (False, 'OFF')):
            with self.subTest(enabled=enabled):
                status = {'NSServicesStatus': {key: {'presentation_modes': {'ContextMenu': enabled}}}}
                result = self.register(overrides=self.status_override(plistlib.dumps(status)))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'Scribe  [Quick Actions: {state}]', result.stdout)
        for data in (b'not a plist', plistlib.dumps({'NSServicesStatus': ['unexpected']})):
            with self.subTest(data=data[:20]):
                result = self.register(overrides=self.status_override(data))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('not set yet', result.stdout)

    def test_native_refresh_invalidates_cached_services_before_rescan(self):
        pbs = self.base / 'fixture-pbs'
        calls = self.base / 'refresh-calls.jsonl'
        pbs.write_text(f'#!{sys.executable}\nimport json,sys\nwith open({str(calls)!r}, "a") as out: out.write(json.dumps(sys.argv[1:])+"\\n")\n')
        pbs.chmod(0o755)
        self.hook.write_text(self.hook.read_text().replace('/System/Library/CoreServices/pbs', str(pbs)))
        result = subprocess.run(['/bin/bash', '-c', 'source "$1"; native_refresh_services', 'fixture', str(self.hook)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(calls), [['-flush'], ['-update']])

    def test_workflow_advertises_finder_quick_action(self):
        self.assertEqual(self.register().returncode, 0)
        service, = self.info()['NSServices']
        metadata = self.workflow()['workflowMetaData']
        self.assertTrue(service.get('NSIconName'))
        self.assertEqual(service.get('NSBackgroundColorName'), 'background')
        self.assertEqual(service['NSRequiredContext'], {'NSApplicationIdentifier': 'com.apple.finder'})
        self.assertEqual(metadata['presentationMode'], 15)
        self.assertEqual(metadata['inputTypeIdentifier'], 'com.apple.Automator.fileSystemObject')
        self.assertEqual(metadata['applicationBundleIDsByPath'], {'/System/Library/CoreServices/Finder.app': 'com.apple.finder'})

    def test_workflow_round_trip_and_relocation(self):
        for moved in (False, True):
            if moved:
                dest = self.base / "moved ' \" ; $() проект"
                self.project.rename(dest)
                self.project = dest
                self.hook = dest / HOOK.name
            result = self.register()
            self.assertEqual(result.returncode, 0, result.stderr)
            transport = self.transport()
            # Replace the target only after serializing; execute the actual shell transport.
            original = self.hook.read_bytes()
            self.hook.write_text('#!/bin/bash\n"' + sys.executable + '" -c \'import json,sys;print(json.dumps(sys.argv[1:]))\' "$@"\n')
            run = subprocess.run(['/bin/bash', '-c', transport, 'workflow', str(self.source)], capture_output=True, text=True)
            self.hook.write_bytes(original)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), ['--launch', str(self.source)])
            self.assert_no_window()

    def test_missing_installed_target_reports_reregistration(self):
        self.assertEqual(self.register().returncode, 0)
        transport = self.transport()
        self.hook.unlink()
        result = subprocess.run(['/bin/bash', '-c', transport, 'workflow', str(self.source)], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('register', result.stderr.lower())
        self.assertIn(str(self.project), result.stderr)
        self.assert_no_window()

    def test_foreign_bundle_and_symlink_are_preserved(self):
        self.bundle.mkdir()
        foreign = self.bundle / 'foreign'
        foreign.write_bytes(b'foreign')
        for operation in ('install_action', 'uninstall_action'):
            result = self.register(operation)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(foreign.read_bytes(), b'foreign')
        shutil.rmtree(self.bundle)
        target = self.base / 'foreign directory'
        target.mkdir()
        (target / 'marker').write_bytes(b'protected')
        self.bundle.symlink_to(target, target_is_directory=True)
        for operation in ('install_action', 'uninstall_action'):
            result = self.register(operation)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(self.bundle.is_symlink())
            self.assertEqual((target / 'marker').read_bytes(), b'protected')
        self.assert_no_window()

    def test_refused_install_keeps_the_retired_actions(self):
        self.plant_retired()
        self.bundle.mkdir()
        result = self.register()
        self.assertNotEqual(result.returncode, 0)
        for bundle in self.retired:
            self.assertTrue(bundle.exists())

    def test_unwritable_destination_fails_without_writes(self):
        self.services.chmod(0o555)
        self.addCleanup(self.services.chmod, 0o755)
        result = self.register()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.bundle.exists())
        self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')
        self.assert_no_window()

    def test_invalid_replacement_keeps_previous_owned_workflow(self):
        self.assertEqual(self.register().returncode, 0)
        def snapshot():
            return {str(p.relative_to(self.services)): p.read_bytes() for p in self.services.rglob('*') if p.is_file()}
        before = snapshot()
        result = self.register(overrides="MENU_TITLE=$'bad\\001title'")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(snapshot(), before)
        self.assert_no_window()

    def test_prepared_runtime_with_minimal_path_and_missing_python(self):
        minimal = self.base / 'minimal-bin'
        minimal.mkdir()
        for command in ('dirname', 'basename'):
            (minimal / command).symlink_to('/usr/bin/' + command)
        runtime = self.project / 'data/.venv/bin/python3'
        runtime.parent.mkdir(parents=True)
        runtime.symlink_to(sys.executable)
        env = dict(self.environment(), PATH=str(minimal))
        result = self.register(env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        runtime.unlink()
        # Model a host with no absolute fallback interpreter installed.
        text = self.hook.read_text()
        for command in ('/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3'):
            text = text.replace(command, str(self.base / 'absent-python'))
        self.hook.write_text(text)
        result = self.register(env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Python 3', result.stderr)
        self.assert_no_window()


if __name__ == '__main__':
    unittest.main()
