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
JUDGE = 'Run the debate judge'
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
        self.output = self.home / 'Movies/Scribe'
        self.hook = self.project / HOOK.name
        self.assertTrue(HOOK.is_file(), 'YouTube service implementation is missing')
        shutil.copy2(HOOK, self.hook)
        self.calls = self.project / 'calls.jsonl'
        self.dialogs = self.base / 'dialogs.jsonl'
        self.alerts = self.base / 'alerts.jsonl'
        self.saved = self.base / 'saved-options'
        self.terminal = self.base / 'terminal-command'
        fixture = '''import json, os, pathlib, sys
p = pathlib.Path(__file__).resolve().parent
with (p / 'calls.jsonl').open('a') as out:
    out.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(),
                          'output': pathlib.Path(sys.argv[sys.argv.index('--output-dir') + 1]).is_dir()}) + '\\n')
sys.exit(int(os.environ.get('FIXTURE_STATUS', '0')))
'''
        (self.project / 'scribe.sh').write_text(f'#!{sys.executable}\n' + fixture)
        (self.project / 'scribe.sh').chmod(0o755)

    def records(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def boundaries(self):
        return ('native_browser_ids() { printf "%s" "$FIXTURE_IDS"; }\n'
                'native_choose_options() {\n' + CAPTURE + '"$FIXTURE_DIALOGS" "$@"\n'
                '  if [ -n "${FIXTURE_DIALOG_ERROR-}" ]; then printf "%s\\n" "$FIXTURE_DIALOG_ERROR" >&2; return 1; fi\n'
                '  printf "%s" "${FIXTURE_CHOICE-}"\n}\n'
                'native_alert() {\n' + CAPTURE + '"$FIXTURE_ALERTS" "$@"\n}\n'
                'native_read_options() { cat "$FIXTURE_SAVED" 2>/dev/null; }\n'
                'native_save_options() { printf "%s" "$1" > "$FIXTURE_SAVED"; }\n'
                'native_forget_options() { rm -f "$FIXTURE_SAVED"; }\n'
                'native_terminal_do_script() { printf "%s" "$1" > "$FIXTURE_COMMAND"; }\n')

    def environment(self, **extra):
        return {**os.environ, 'HOME': str(self.home), 'FIXTURE_PYTHON': sys.executable, 'FIXTURE_IDS': '',
                'FIXTURE_DIALOGS': str(self.dialogs), 'FIXTURE_ALERTS': str(self.alerts),
                'FIXTURE_SAVED': str(self.saved), 'FIXTURE_COMMAND': str(self.terminal), **extra}

    def run_hook(self, *args, overrides='', **env):
        code = 'source "$1" || exit; shift\n' + self.boundaries() + overrides + '\nmain "$@"'
        return subprocess.run(['/bin/bash', '-c', code, 'fixture', str(self.hook), *map(str, args)], cwd=self.base,
                              env=self.environment(**env), text=True, capture_output=True, timeout=15)

    def assert_no_run(self):
        self.assertEqual(self.records(self.calls), [])
        self.assertFalse(self.terminal.exists())


class RunnerTests(ServiceFixture):
    def test_run_passes_url_and_output_folder_from_project_directory(self):
        result = self.run_hook('--run', URL)
        self.assertEqual(result.returncode, 0, result.stderr)
        call, = self.records(self.calls)
        self.assertEqual(call['argv'], ['--youtube', URL, '--output-dir', str(self.output)])
        self.assertEqual(call['cwd'], str(self.project))
        self.assertTrue(call['output'], 'the output folder exists before Scribe starts')

    def test_run_passes_the_chosen_options(self):
        result = self.run_hook('--run', URL, '--judge', '--cookies-from-browser', 'chrome:Profile 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.calls)[0]['argv'],
                         ['--youtube', URL, '--output-dir', str(self.output), '--judge', '--cookies-from-browser', 'chrome:Profile 1'])

    def test_selection_is_trimmed_and_gains_a_missing_scheme(self):
        for text, expected in ((f'  {URL}\n', URL), ('youtu.be/FLoC0dhY4u4', URL),
                               ('www.youtube.com/watch?v=FLoC0dhY4u4', 'https://www.youtube.com/watch?v=FLoC0dhY4u4')):
            with self.subTest(text=text):
                self.calls.unlink(missing_ok=True)
                self.assertEqual(self.run_hook('--run', text).returncode, 0)
                self.assertEqual(self.records(self.calls)[0]['argv'][1], expected)

    def test_rejects_invalid_arguments_and_selections(self):
        invalid = [('--run',), ('--run', ''), ('--run', 'https://example.com/watch?v=FLoC0dhY4u4'),
                   ('--run', 'ftp://youtu.be/FLoC0dhY4u4'), ('--run', URL + ' ' + URL), ('--run', 'see ' + URL),
                   ('--run', URL, '--force'), ('--run', URL, '--cookies-from-browser'),
                   ('--run', URL, '--cookies-from-browser', 'chrome', '--judge'), ('--run', '--judge'),
                   ('--unknown',), ('--help', 'extra'), ('--uninstall', 'extra')]
        for args in invalid:
            with self.subTest(args=args):
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)
                self.assert_no_run()

    def test_failure_status_is_preserved_and_reported(self):
        result = self.run_hook('--run', URL, FIXTURE_STATUS='7')
        self.assertEqual(result.returncode, 7)
        self.assertIn('exit 7', result.stderr)

    def test_editable_command_and_output_folder_are_used_on_next_run(self):
        text = self.hook.read_text()
        text = text.replace('OUTPUT_DIR="$HOME/Movies/Scribe"', 'OUTPUT_DIR="$HOME/talks"')
        text = text.replace('--output-dir "$OUTPUT_DIR" "$@"', '--output-dir "$OUTPUT_DIR" --force "$@"')
        self.hook.write_text(text)
        self.assertEqual(self.run_hook('--run', URL, '--judge').returncode, 0)
        self.assertEqual(self.records(self.calls)[0]['argv'],
                         ['--youtube', URL, '--output-dir', str(self.home / 'talks'), '--force', '--judge'])

    def test_help_executes_directly_and_sourcing_has_no_side_effects(self):
        result = subprocess.run([str(self.hook), '--help'], text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ('--uninstall', 'run_youtube', 'OUTPUT_DIR', 'COOKIE_BROWSER'):
            self.assertIn(text, result.stdout)
        result = subprocess.run(['/bin/bash', '-c', 'source "$1"', 'fixture', str(self.hook)], capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assert_no_run()


class LaunchTests(ServiceFixture):
    CHROME = 'Use Chrome cookies if YouTube requires sign-in'

    def terminal_arguments(self):
        """Run the Terminal command against a hook that records its arguments."""
        captured = self.base / 'captured.jsonl'
        captured.unlink(missing_ok=True)
        self.hook.write_text('#!/bin/bash\n' + CAPTURE + '"$FIXTURE_CAPTURED" "$@"\n')
        run = subprocess.run(['/bin/bash', '-c', self.terminal.read_text() + '\nprintf "SHELL RETURNED\\n"'], cwd=self.base,
                             env=self.environment(FIXTURE_CAPTURED=str(captured)), text=True, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('SHELL RETURNED', run.stdout)
        return self.records(captured)[0]

    def test_no_option_chosen_runs_the_plain_command(self):
        result = self.run_hook('--launch', f' {URL} ', FIXTURE_IDS='com.example.editor\ncom.google.Chrome')
        self.assertEqual(result.returncode, 0, result.stderr)
        title, prompt, options, preselected = self.records(self.dialogs)[0]
        self.assertEqual(title, 'Scribe')
        self.assertIn(URL, prompt)
        self.assertEqual(options.splitlines(), [JUDGE, self.CHROME])
        self.assertEqual(preselected, '')
        self.assertEqual(self.saved.read_text(), 'none')
        self.assertEqual(self.records(self.alerts), [])
        self.assertEqual(self.records(self.calls), [], 'the conversion runs in Terminal, not in the service')
        self.assertEqual(self.terminal_arguments(), ['--run', URL])

    def test_chosen_options_reach_terminal_and_are_preselected_next_time(self):
        env = dict(FIXTURE_IDS='com.google.Chrome', FIXTURE_CHOICE=JUDGE + '\n' + self.CHROME)
        self.assertEqual(self.run_hook('--launch', URL, **env).returncode, 0)
        self.assertEqual(self.saved.read_text(), 'judge cookies')
        self.assertEqual(self.run_hook('--launch', URL, **env).returncode, 0)
        self.assertEqual(self.records(self.dialogs)[1][3].splitlines(), [JUDGE, self.CHROME])
        self.assertEqual(self.terminal_arguments(), ['--run', URL, '--judge', '--cookies-from-browser', 'chrome'])

    def test_cookie_browser_prefers_calling_application_then_default_then_installed(self):
        cases = [('org.mozilla.firefox\ncom.google.Chrome\ncom.brave.Browser', 'Firefox', 'firefox'),
                 ('com.example.editor\ncom.brave.Browser\ncom.google.Chrome', 'Brave', 'brave'),
                 ('com.example.editor\ncom.example.picker\ncom.apple.Safari', 'Safari', 'safari')]
        for ids, label, value in cases:
            with self.subTest(ids=ids):
                self.dialogs.unlink(missing_ok=True)
                choice = f'Use {label} cookies if YouTube requires sign-in'
                self.assertEqual(self.run_hook('--launch', URL, FIXTURE_IDS=ids, FIXTURE_CHOICE=choice).returncode, 0)
                self.assertEqual(self.records(self.dialogs)[0][2].splitlines(), [JUDGE, choice])
                self.assertIn(f"--cookies-from-browser {value}", self.terminal.read_text())

    def test_chromium_browser_passes_its_last_used_profile(self):
        chrome = self.home / 'Library/Application Support/Google/Chrome'
        (chrome / 'Profile 1').mkdir(parents=True)
        state = chrome / 'Local State'
        cases = [({'profile': {'last_used': 'Profile 1'}}, 'Chrome (Profile 1)', 'chrome:Profile 1'),
                 ({'profile': {'last_used': 'Default'}}, 'Chrome', 'chrome'),
                 ({'profile': {'last_used': 'Profile 9'}}, 'Chrome', 'chrome'),
                 ({'profile': ['unexpected']}, 'Chrome', 'chrome'), ('not json', 'Chrome', 'chrome')]
        for content, label, value in cases:
            with self.subTest(content=content):
                state.write_text(content if isinstance(content, str) else json.dumps(content))
                self.dialogs.unlink(missing_ok=True)
                choice = f'Use {label} cookies if YouTube requires sign-in'
                self.assertEqual(self.run_hook('--launch', URL, FIXTURE_IDS='com.google.Chrome', FIXTURE_CHOICE=choice).returncode, 0)
                self.assertEqual(self.records(self.dialogs)[0][2].splitlines(), [JUDGE, choice])
                self.assertEqual(self.terminal_arguments(), ['--run', URL, '--cookies-from-browser', value])
                shutil.copy2(HOOK, self.hook)

    def test_configured_cookie_browser_skips_detection(self):
        self.hook.write_text(self.hook.read_text().replace('COOKIE_BROWSER=""', 'COOKIE_BROWSER="brave:Profile 2"'))
        choice = 'Use Brave (Profile 2) cookies if YouTube requires sign-in'
        result = self.run_hook('--launch', URL, FIXTURE_CHOICE=choice, FIXTURE_IDS='com.google.Chrome',
                               overrides='native_browser_ids() { echo "detection must not run" >&2; exit 9; }')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records(self.dialogs)[0][2].splitlines(), [JUDGE, choice])
        self.assertEqual(self.terminal_arguments(), ['--run', URL, '--cookies-from-browser', 'brave:Profile 2'])

    def test_no_supported_browser_offers_only_the_judge_and_keeps_the_cookie_choice(self):
        self.saved.write_text('judge cookies')
        result = self.run_hook('--launch', URL, FIXTURE_IDS='com.example.editor', FIXTURE_CHOICE=JUDGE)
        self.assertEqual(result.returncode, 0, result.stderr)
        _, _, options, preselected = self.records(self.dialogs)[0]
        self.assertEqual((options, preselected), (JUDGE, JUDGE))
        self.assertEqual(self.saved.read_text(), 'judge cookies')
        self.assertEqual(self.terminal_arguments(), ['--run', URL, '--judge'])

    def test_cancel_runs_nothing_and_keeps_the_remembered_choice(self):
        self.saved.write_text('judge')
        result = self.run_hook('--launch', URL, FIXTURE_DIALOG_ERROR='execution error: User canceled. (-128)')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved.read_text(), 'judge')
        self.assertEqual(self.records(self.alerts), [])
        self.assert_no_run()

    def test_dialog_failure_is_shown_and_runs_nothing(self):
        result = self.run_hook('--launch', URL, FIXTURE_DIALOG_ERROR='execution error: no user interaction (-1713)')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('1713', self.records(self.alerts)[0][1])
        self.assert_no_run()

    def test_invalid_selection_shows_a_hint_without_dialog_or_terminal(self):
        for args in [('--launch',), ('--launch', 'some selected words'), ('--launch', 'https://example.com/video'),
                     ('--launch', URL, URL)]:
            with self.subTest(args=args):
                self.alerts.unlink(missing_ok=True)
                result = self.run_hook(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('YouTube video URL', self.records(self.alerts)[0][1])
                self.assertEqual(self.records(self.dialogs), [])
                self.assert_no_run()

    def test_hostile_url_text_stays_one_literal_argument(self):
        hostile = "https://youtu.be/a';touch${IFS}INJECTED;'\"$(touch${IFS}INJECTED)"
        self.assertEqual(self.run_hook('--launch', hostile).returncode, 0)
        self.assertEqual(self.terminal_arguments(), ['--run', hostile])
        for directory in (self.base, self.project, self.home):
            self.assertFalse((directory / 'INJECTED').exists())

    def test_denied_terminal_automation_is_reported(self):
        result = self.run_hook('--launch', URL, overrides='native_terminal_do_script() { echo "Not authorized (-1743)" >&2; return 1; }')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('1743', result.stderr)
        self.assertIn('Automation', self.records(self.alerts)[0][1])
        self.assertEqual(self.records(self.calls), [])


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
            self.assert_no_run()
        self.saved.write_text('judge')
        for _ in range(2):
            result = self.register('uninstall_action')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(self.bundle.exists())
            self.assertFalse(self.saved.exists(), 'the remembered choice goes with the item')
            self.assertEqual(self.unrelated.read_bytes(), b'unrelated service')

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
                     str(self.output), '--uninstall'):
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
