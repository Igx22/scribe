"""YouTube Services item contracts using a fixture Scribe and isolated native boundaries."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'macos-register-youtube-service'
URL = 'https://youtu.be/FLoC0dhY4u4'
CAPTURE = '''"$FIXTURE_PYTHON" -c 'import json, sys; open(sys.argv[1], "a").write(json.dumps(sys.argv[2:]) + "\\n")' '''


class ServiceFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='scribe-youtube-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.project = self.base / "проект ' \" $() ; space"
        self.project.mkdir()
        self.home = self.base / 'home'
        self.home.mkdir()
        self.hook = self.project / HOOK.name
        self.assertTrue(HOOK.is_file(), 'YouTube service implementation is missing')
        shutil.copy2(HOOK, self.hook)
        self.calls = self.project / 'calls.jsonl'
        self.alerts = self.base / 'alerts.jsonl'
        self.forgotten = self.base / 'forgotten'
        # Stands in for scribe.sh --ui: records how the window would be opened.
        fixture = '''import json, os, pathlib, sys
p = pathlib.Path(__file__).resolve().parent
with (p / 'calls.jsonl').open('a') as out:
    out.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if os.environ.get('FIXTURE_STATUS', '0') != '0':
    print('ERROR: The launcher window needs pywebview, which is not installed.', file=sys.stderr)
sys.exit(int(os.environ.get('FIXTURE_STATUS', '0')))
'''
        (self.project / 'scribe.sh').write_text(f'#!{sys.executable}\n' + fixture)
        (self.project / 'scribe.sh').chmod(0o755)

    def records(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def boundaries(self):
        return ('native_alert() {\n' + CAPTURE + '"$FIXTURE_ALERTS" "$@"\n}\n'
                'native_forget_options() { touch "$FIXTURE_FORGOTTEN"; }\n')

    def environment(self, **extra):
        return {**os.environ, 'HOME': str(self.home), 'FIXTURE_PYTHON': sys.executable,
                'FIXTURE_ALERTS': str(self.alerts), 'FIXTURE_FORGOTTEN': str(self.forgotten), **extra}

    def run_hook(self, *args, overrides='', **env):
        code = 'source "$1" || exit; shift\n' + self.boundaries() + overrides + '\nmain "$@"'
        return subprocess.run(['/bin/bash', '-c', code, 'fixture', str(self.hook), *map(str, args)], cwd=self.base,
                              env=self.environment(**env), text=True, capture_output=True, timeout=15)

    def assert_no_window(self):
        self.assertEqual(self.records(self.calls), [])


class LaunchTests(ServiceFixture):
    def test_launch_opens_the_window_with_the_link_from_the_project_folder(self):
        result = self.run_hook('--launch', URL)
        self.assertEqual(result.returncode, 0, result.stderr)
        call, = self.records(self.calls)
        self.assertEqual(call['argv'], ['--ui', '--youtube', URL])
        self.assertEqual(call['cwd'], str(self.project))
        self.assertEqual(self.records(self.alerts), [])

    def test_selection_is_trimmed_and_gains_a_missing_scheme(self):
        for text, expected in ((f'  {URL}\n', URL), ('youtu.be/FLoC0dhY4u4', URL),
                               ('www.youtube.com/watch?v=FLoC0dhY4u4', 'https://www.youtube.com/watch?v=FLoC0dhY4u4')):
            with self.subTest(text=text):
                self.calls.unlink(missing_ok=True)
                self.assertEqual(self.run_hook('--launch', text).returncode, 0)
                self.assertEqual(self.records(self.calls)[0]['argv'], ['--ui', '--youtube', expected])

    def test_invalid_selection_shows_a_hint_and_opens_no_window(self):
        for args in [('--launch',), ('--launch', 'some selected words'), ('--launch', 'https://example.com/video'),
                     ('--launch', 'ftp://youtu.be/FLoC0dhY4u4'), ('--launch', URL, URL), ('--launch', 'see ' + URL)]:
            with self.subTest(args=args):
                self.alerts.unlink(missing_ok=True)
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                title, message = self.records(self.alerts)[0]
                self.assertEqual(title, 'Scribe')
                self.assertIn('YouTube video URL', message)
                self.assert_no_window()

    def test_hostile_url_text_stays_one_literal_argument(self):
        hostile = "https://youtu.be/a';touch${IFS}INJECTED;'\"$(touch${IFS}INJECTED)"
        self.assertEqual(self.run_hook('--launch', hostile).returncode, 0)
        self.assertEqual(self.records(self.calls)[0]['argv'], ['--ui', '--youtube', hostile])
        for directory in (self.base, self.project, self.home):
            self.assertFalse((directory / 'INJECTED').exists())

    def test_window_failure_is_shown_with_the_setup_advice(self):
        result = self.run_hook('--launch', URL, FIXTURE_STATUS='2')
        self.assertNotEqual(result.returncode, 0)
        _, message = self.records(self.alerts)[0]
        self.assertIn('exit 2', message)
        self.assertIn('pywebview', message)
        self.assertIn('./scribe.sh --setup', message)

    def test_rejects_unknown_arguments(self):
        for args in [('--unknown',), ('--help', 'extra'), ('--uninstall', 'extra'), ('--run', URL)]:
            with self.subTest(args=args):
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)
                self.assert_no_window()

    def test_help_executes_directly_and_sourcing_has_no_side_effects(self):
        result = subprocess.run([str(self.hook), '--help'], text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ('--uninstall', 'MENU_TITLE', 'data folder'):
            self.assertIn(text, result.stdout)
        result = subprocess.run(['/bin/bash', '-c', 'source "$1"', 'fixture', str(self.hook)], capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assert_no_window()


class RegistrationTests(ServiceFixture):
    def setUp(self):
        super().setUp()
        self.services = self.base / 'Services'
        self.services.mkdir()
        self.unrelated = self.services / 'unrelated.workflow'
        self.unrelated.write_bytes(b'unrelated service')
        self.bundle = self.services / 'Scribe YouTube.workflow'

    def register(self, operation='install_action', overrides=''):
        code = ('source "$1" || exit\n' + self.boundaries()
                + 'native_refresh_services() { :; }; native_services_status() { return 1; }\n'
                + overrides + '\n' + operation + ' "$2"')
        return subprocess.run(['/bin/bash', '-c', code, 'fixture', str(self.hook), str(self.services)],
                              env=self.environment(), text=True, capture_output=True, timeout=15)

    def info(self):
        return plistlib.loads((self.bundle / 'Contents/Info.plist').read_bytes())

    def workflow(self):
        return plistlib.loads((self.bundle / 'Contents/document.wflow').read_bytes())

    def test_install_update_rename_and_uninstall_preserve_unrelated_service(self):
        for title in (None, None, 'Renamed & <Scribe>'):
            if title:
                self.hook.write_text(self.hook.read_text().replace('MENU_TITLE="Scribe"', f'MENU_TITLE="{title}"'))
            result = self.register()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in self.services.iterdir()), ['Scribe YouTube.workflow', 'unrelated.workflow'])
            self.assertEqual(self.info()['CFBundleIdentifier'], 'org.scribe.services.youtube')
            self.assertEqual(self.info()['NSServices'][0]['NSMenuItem']['default'], title or 'Scribe')
            self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')
            self.assert_no_window()
        for _ in range(2):
            result = self.register('uninstall_action')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(self.bundle.exists())
            self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')

    def test_install_and_uninstall_forget_the_choice_the_earlier_dialog_remembered(self):
        for operation in ('install_action', 'uninstall_action'):
            with self.subTest(operation=operation):
                self.forgotten.unlink(missing_ok=True)
                self.assertEqual(self.register(operation).returncode, 0)
                self.assertTrue(self.forgotten.exists())

    def test_workflow_takes_selected_text_from_any_application(self):
        self.assertEqual(self.register().returncode, 0)
        service, = self.info()['NSServices']
        self.assertEqual(service['NSSendTypes'], ['public.utf8-plain-text'])
        self.assertEqual(service['NSMessage'], 'runWorkflowAsService')
        self.assertNotIn('NSRequiredContext', service)
        self.assertNotIn('NSSendFileTypes', service)
        metadata = self.workflow()['workflowMetaData']
        self.assertEqual(metadata['workflowTypeIdentifier'], 'com.apple.Automator.servicesMenu')
        self.assertEqual(metadata['serviceInputTypeIdentifier'], 'com.apple.Automator.text')
        self.assertEqual(metadata['applicationBundleIDsByPath'], {})
        action = self.workflow()['actions'][0]['action']
        self.assertEqual(action['ActionParameters']['inputMethod'], 1)
        self.assertEqual(action['ActionParameters']['shell'], '/bin/bash')

    def test_workflow_transport_launches_the_registered_script_and_reports_a_moved_project(self):
        self.assertEqual(self.register().returncode, 0)
        transport = self.workflow()['actions'][0]['action']['ActionParameters']['COMMAND_STRING']
        captured = self.base / 'captured.jsonl'
        self.hook.write_text('#!/bin/bash\n' + CAPTURE + '"$FIXTURE_CAPTURED" "$@"\n')
        env = self.environment(FIXTURE_CAPTURED=str(captured))
        run = subprocess.run(['/bin/bash', '-c', transport, 'workflow', URL], env=env, text=True, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.records(captured), [['--launch', URL]])
        self.hook.unlink()
        run = subprocess.run(['/bin/bash', '-c', transport, 'workflow', URL], env=env, text=True, capture_output=True, timeout=15)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('Re-register', run.stderr)

    def test_install_prints_where_to_find_and_enable_the_item(self):
        result = self.register()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ('Services > Scribe  [Services: not set yet', 'Keyboard Shortcuts', 'Automation',
                     str(self.project / 'data'), '--uninstall'):
            self.assertIn(text, result.stdout)
        status = self.base / 'services-status.plist'
        key = 'org.scribe.services.youtube - Scribe - runWorkflowAsService'
        for enabled, state in ((True, 'on'), (False, 'OFF')):
            status.write_bytes(plistlib.dumps({'NSServicesStatus': {key: {'presentation_modes': {'ContextMenu': enabled}}}}))
            result = self.register(overrides=f'native_services_status() {{ cat "{status}"; }}')
            self.assertIn(f'Services > Scribe  [Services: {state}]', result.stdout)

    def test_foreign_bundle_and_symlink_are_preserved(self):
        self.bundle.mkdir()
        (self.bundle / 'Contents').mkdir()
        (self.bundle / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.example.other'}))
        for operation in ('install_action', 'uninstall_action'):
            result = self.register(operation)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unowned', result.stderr)
            self.assertEqual(self.info()['CFBundleIdentifier'], 'com.example.other')
        shutil.rmtree(self.bundle)
        target = self.base / 'elsewhere.workflow'
        target.mkdir()
        self.bundle.symlink_to(target)
        result = self.register()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('symlink', result.stderr)
        self.assertTrue(self.bundle.is_symlink())
        self.assertEqual(list(target.iterdir()), [])

    def test_native_refresh_invalidates_cached_services_before_rescan(self):
        pbs = self.base / 'fixture-pbs'
        calls = self.base / 'refresh-calls.jsonl'
        pbs.write_text(f'#!{sys.executable}\nimport json,sys\nwith open({str(calls)!r}, "a") as out: out.write(json.dumps(sys.argv[1:])+"\\n")\n')
        pbs.chmod(0o755)
        self.hook.write_text(self.hook.read_text().replace('/System/Library/CoreServices/pbs', str(pbs)))
        result = subprocess.run(['/bin/bash', '-c', 'source "$1"; native_refresh_services', 'fixture', str(self.hook)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(calls), [['-flush'], ['-update']])


if __name__ == '__main__':
    unittest.main()
