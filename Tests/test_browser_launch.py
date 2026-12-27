from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import browser_launch


class ChromeLaunchTests(unittest.TestCase):
    def arguments(self, *args):
        # Source only the argument builder; never start the installed browser.
        body = 'source "$1"; shift; image_collector_chrome_arguments "$@"; printf "%s\\0" "${task_chrome_args[@]}"'
        data = subprocess.check_output(['/bin/bash', '-c', body, 'fixture', str(ENGINE / 'chrome-launcher.sh'), *args])
        return data.decode().rstrip('\0').split('\0')

    def test_default_features_and_profile_arguments_are_preserved(self):
        args = self.arguments('--disable-features=Alpha,Beta', '--enable-features=Gamma',
                              '--user-data-dir=/tmp/profile with spaces', '--mute-audio', '--remote-debugging-pipe')
        self.assertEqual(args, ['--enable-features=Gamma', '--user-data-dir=/tmp/profile with spaces',
                                '--mute-audio', '--remote-debugging-pipe', '--disable-features=Alpha,Beta,MacAppCodeSignClone'])

    def test_multiple_feature_switches_merge_without_replacing_defaults(self):
        self.assertEqual(self.arguments('--disable-features=Alpha', '--disable-features=Beta'),
                         ['--disable-features=Alpha,Beta,MacAppCodeSignClone'])

    def test_empty_and_existing_clone_feature_do_not_duplicate_it(self):
        self.assertEqual(self.arguments('--disable-features=', '--disable-features=MacAppCodeSignClone,Alpha'),
                         ['--disable-features=MacAppCodeSignClone,Alpha'])

    def test_metacharacters_remain_literal_arguments(self):
        value = '--literal=$(false); `false` 日本語'
        self.assertEqual(self.arguments(value), [value, '--disable-features=MacAppCodeSignClone'])
        self.assertTrue(os.access(ENGINE / 'chrome-launcher.sh', os.X_OK))

    @contextmanager
    def fake_api(self):
        calls = []
        def launch(*args, **options):
            calls.append((args, options))
            return 'context'
        chromium = SimpleNamespace(launch_persistent_context=launch)
        @contextmanager
        def factory():
            yield SimpleNamespace(chromium=chromium)
        api = SimpleNamespace(sync_playwright=factory)
        with patch.object(browser_launch, 'import_module', return_value=api), patch.object(browser_launch.sys, 'platform', 'darwin'):
            yield api, chromium, factory, launch, calls

    def test_dedicated_chrome_uses_launcher_and_preserves_options(self):
        with self.fake_api() as (api, chromium, factory, launch, calls):
            options = {'channel': 'chrome', 'args': ['--start-maximized', '--mute-audio'], 'no_viewport': True}
            with browser_launch.dedicated_chrome_launch():
                with api.sync_playwright() as playwright:
                    self.assertEqual(playwright.chromium.launch_persistent_context('/tmp/profile', **options), 'context')
                self.assertIs(chromium.launch_persistent_context, launch)
            self.assertIs(api.sync_playwright, factory)
            self.assertEqual(calls, [(('/tmp/profile',), {**options, 'executable_path': str(ENGINE / 'chrome-launcher.sh'),
                                                          'chromium_sandbox': True})])
            self.assertNotIn('chromium_sandbox', options)
            self.assertNotIn('executable_path', options)

    def test_saved_chrome_bounds_remove_only_forced_maximization(self):
        with tempfile.TemporaryDirectory() as directory, self.fake_api() as (api, _, _, _, calls):
            preferences = Path(directory) / 'Default' / 'Preferences'
            preferences.parent.mkdir()
            preferences.write_text(json.dumps({'browser': {'window_placement': {
                'left': -100, 'top': 80, 'right': 900, 'bottom': 800, 'maximized': False}}}))
            options = {'channel': 'chrome', 'args': ['--start-maximized', '--mute-audio'], 'no_viewport': True}
            with browser_launch.dedicated_chrome_launch(), api.sync_playwright() as playwright:
                playwright.chromium.launch_persistent_context(directory, **options)
                playwright.chromium.launch_persistent_context(user_data_dir=directory, **options)
            self.assertEqual([call[1]['args'] for call in calls], [['--mute-audio'], ['--mute-audio']])
            self.assertTrue(all(call[1]['no_viewport'] for call in calls))
            self.assertTrue(all(call[1]['chromium_sandbox'] is True for call in calls))
            self.assertEqual(options['args'], ['--start-maximized', '--mute-audio'])

    def test_headless_opt_in_overrides_upstream_visible_window_options(self):
        with self.fake_api() as (api, _, _, _, calls):
            options = {'channel': 'chrome', 'headless': False, 'no_viewport': True,
                       'args': ['--start-maximized', '--mute-audio'], 'locale': 'ja-JP'}
            with browser_launch.dedicated_chrome_launch(headless=True), api.sync_playwright() as playwright:
                playwright.chromium.launch_persistent_context('/tmp/profile', **options)
            launched = calls[0][1]
            self.assertTrue(launched['headless'])
            self.assertTrue(launched['chromium_sandbox'])
            self.assertFalse(launched['no_viewport'])
            self.assertEqual(launched['viewport'], {'width': 1440, 'height': 900})
            self.assertEqual(launched['args'], ['--mute-audio'])
            self.assertEqual(launched['locale'], 'ja-JP')
            self.assertEqual(options['args'], ['--start-maximized', '--mute-audio'])
            self.assertFalse(options['headless'])
            self.assertTrue(options['no_viewport'])

    def test_manual_auth_opt_in_wraps_only_its_dedicated_headless_context(self):
        with self.fake_api() as (api, _, _, launch, calls):
            with patch('browser_session.BrowserSession', return_value='session') as session:
                with browser_launch.dedicated_chrome_launch(headless=True, manual_auth=True), api.sync_playwright() as playwright:
                    self.assertEqual(playwright.chromium.launch_persistent_context('/tmp/profile', channel='chrome'), 'session')
                self.assertIs(session.call_args.args[0], launch)
                self.assertEqual(session.call_args.args[1], ('/tmp/profile',))
                self.assertTrue(session.call_args.args[2]['headless'])
                self.assertTrue(session.call_args.args[2]['chromium_sandbox'])
                self.assertEqual(calls, [])

    def test_missing_or_unusable_placement_keeps_first_launch_maximized(self):
        with tempfile.TemporaryDirectory() as directory, self.fake_api() as (api, _, _, _, calls):
            preferences = Path(directory) / 'Default' / 'Preferences'
            preferences.parent.mkdir()
            fixtures = [None, '{', 'null', '{}', '{"browser": null}',
                        json.dumps({'browser': {'window_placement': {
                            'left': 10, 'top': 10, 'right': 0, 'bottom': 0}}}),
                        json.dumps({'browser': {'window_placement': {
                            'left': '0', 'top': 0, 'right': 900, 'bottom': 700}}})]
            with browser_launch.dedicated_chrome_launch(), api.sync_playwright() as playwright:
                for fixture in fixtures:
                    if fixture is not None:
                        preferences.write_text(fixture)
                    playwright.chromium.launch_persistent_context(directory, channel='chrome',
                        args=['--start-maximized', '--mute-audio'], no_viewport=True)
            self.assertTrue(all(call[1]['args'] == ['--start-maximized', '--mute-audio'] for call in calls))

    def test_hidden_window_mode_uses_headed_process_and_takes_priority_over_headless(self):
        with self.fake_api() as (api, _, _, launch, calls):
            with patch('browser_session.HiddenBrowserSession', return_value='hidden-session') as session:
                with browser_launch.dedicated_chrome_launch(headless=True, manual_auth=True, hidden=True), api.sync_playwright() as playwright:
                    result = playwright.chromium.launch_persistent_context('/tmp/profile', channel='chrome', headless=True,
                        no_viewport=True, args=['--start-maximized', '--mute-audio'])
                self.assertEqual(result, 'hidden-session')
                self.assertIs(session.call_args.args[0], launch)
                options = session.call_args.args[2]
                self.assertFalse(options['headless'])
                self.assertTrue(options['chromium_sandbox'])
                self.assertFalse(options['no_viewport'])
                self.assertEqual(options['viewport'], {'width': 1440, 'height': 900})
                self.assertEqual(options['args'], ['--mute-audio'])
                self.assertEqual(calls, [])

    def test_other_channels_and_explicit_executable_are_untouched(self):
        with self.fake_api() as (api, _, _, _, calls):
            with browser_launch.dedicated_chrome_launch(), api.sync_playwright() as playwright:
                playwright.chromium.launch_persistent_context('/tmp/one', channel='chromium')
                playwright.chromium.launch_persistent_context('/tmp/two', channel='chrome', executable_path='/tmp/explicit')
            self.assertEqual(calls[0][1], {'channel': 'chromium'})
            self.assertEqual(calls[1][1]['executable_path'], '/tmp/explicit')
            self.assertNotIn('chromium_sandbox', calls[1][1])

    def test_windowless_mode_takes_priority_and_preserves_sandbox_and_viewport(self):
        with self.fake_api() as (api, _, _, launch, calls):
            with patch('windowless_browser.WindowlessBrowserSession', return_value='windowless') as session:
                with browser_launch.dedicated_chrome_launch(headless=True, hidden=True, windowless=True), api.sync_playwright() as playwright:
                    result = playwright.chromium.launch_persistent_context('/tmp/owned-profile', channel='chrome',
                        args=['--start-maximized', '--mute-audio'], no_viewport=True)
            self.assertEqual(result, 'windowless')
            self.assertIs(session.call_args.args[0], launch)
            self.assertTrue(session.call_args.args[2]['chromium_sandbox'])
            self.assertFalse(session.call_args.args[2]['headless'])
            self.assertEqual(session.call_args.args[2]['viewport'], {'width': 1440, 'height': 900})
            self.assertEqual(session.call_args.args[2]['args'], ['--mute-audio'])
            self.assertEqual(calls, [])

    def test_factory_and_launch_restore_after_failure(self):
        with self.fake_api() as (api, chromium, factory, launch, _):
            with self.assertRaisesRegex(RuntimeError, 'fixture'):
                with browser_launch.dedicated_chrome_launch(), api.sync_playwright():
                    raise RuntimeError('fixture')
            self.assertIs(api.sync_playwright, factory)
            self.assertIs(chromium.launch_persistent_context, launch)


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_CHROME_WINDOW') == '1',
                     'opt-in visible Chrome window check on macOS')
class ChromeWindowPersistenceTests(unittest.TestCase):
    def test_resize_survives_context_close_and_relaunch(self):
        # Use only a disposable profile and blank tabs; no searches or user data.
        from playwright import sync_api
        with tempfile.TemporaryDirectory() as directory, browser_launch.dedicated_chrome_launch():
            with sync_api.sync_playwright() as playwright:
                options = dict(channel='chrome', headless=False, no_viewport=True,
                               args=['--start-maximized', '--mute-audio'])
                context = playwright.chromium.launch_persistent_context(directory, **options)
                try:
                    page = context.pages[0]
                    session = context.new_cdp_session(page)
                    window = session.send('Browser.getWindowForTarget')['windowId']
                    session.send('Browser.setWindowBounds', {'windowId': window, 'bounds': {'windowState': 'normal'}})
                    session.send('Browser.setWindowBounds', {'windowId': window, 'bounds': {
                        'left': 80, 'top': 100, 'width': 920, 'height': 710}})
                    page.wait_for_timeout(500)
                    expected = session.send('Browser.getWindowBounds', {'windowId': window})['bounds']
                    self.assertEqual((expected['width'], expected['height']), (920, 710))
                finally:
                    context.close()
                self.assertTrue(browser_launch.has_saved_window_placement(directory))
                context = playwright.chromium.launch_persistent_context(directory, **options)
                try:
                    session = context.new_cdp_session(context.pages[0])
                    self.assertEqual(session.send('Browser.getWindowForTarget')['bounds'], expected)
                finally:
                    context.close()


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_CHROME_SANDBOX') == '1',
                     'opt-in dedicated Chrome sandbox check on macOS')
class ChromeSandboxTests(unittest.TestCase):
    def test_dedicated_chrome_runs_without_no_sandbox(self):
        # Use only a disposable profile and a blank tab; no searches or user data.
        from playwright import sync_api
        with tempfile.TemporaryDirectory() as directory, browser_launch.dedicated_chrome_launch():
            with sync_api.sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    directory, channel='chrome', headless=False, no_viewport=True, args=['--mute-audio'])
                try:
                    context.pages[0].goto('about:blank')
                    processes = subprocess.run(['/bin/ps', '-axww', '-o', 'command='],
                                               capture_output=True, text=True, check=True).stdout.splitlines()
                    owned = [line for line in processes if directory in line]
                    self.assertTrue([line for line in owned if '--type=' not in line], 'dedicated Chrome process not found')
                    self.assertFalse([line for line in owned if '--no-sandbox' in line])
                    # On macOS a sandboxed renderer is started as a seatbelt client.
                    self.assertTrue([line for line in owned if '--type=renderer' in line and '--seatbelt-client=' in line])
                finally:
                    context.close()


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_CHROME_HEADLESS') == '1',
                     'opt-in headless Chrome check on macOS')
class ChromeHeadlessTests(unittest.TestCase):
    def test_real_chrome_has_headless_flag_desktop_layout_and_sandbox(self):
        from playwright import sync_api
        with tempfile.TemporaryDirectory() as directory, browser_launch.dedicated_chrome_launch(headless=True):
            with sync_api.sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    directory, channel='chrome', headless=False, no_viewport=True,
                    args=['--start-maximized', '--mute-audio'])
                try:
                    page = context.pages[0]
                    page.set_content('<button>Safe Search: Moderate</button>')
                    self.assertEqual(page.viewport_size, {'width': 1440, 'height': 900})
                    self.assertTrue(page.get_by_role('button', name='Safe Search: Moderate').is_visible())
                    processes = subprocess.run(['/bin/ps', '-axww', '-o', 'command='],
                                               capture_output=True, text=True, check=True).stdout.splitlines()
                    owned = [line for line in processes if directory in line]
                    browser = [line for line in owned if '--type=' not in line]
                    self.assertTrue(browser, 'dedicated Chrome process not found')
                    self.assertTrue(all('--headless' in line for line in browser))
                    self.assertFalse([line for line in owned if '--no-sandbox' in line])
                    self.assertTrue([line for line in owned if '--type=renderer' in line and '--seatbelt-client=' in line])
                finally:
                    context.close()


if __name__ == '__main__':
    unittest.main()
