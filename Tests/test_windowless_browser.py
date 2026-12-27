import json
import contextlib
import io
import os
import re
import shlex
import shutil
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import MagicMock

import test_hidden_browser as fixtures
from windowless_browser import HostControl, WindowlessBrowserSession, cleanup_windowless_cache
import bridge

ROOT = Path(__file__).resolve().parents[1]


class WindowlessBoundaryTests(unittest.TestCase):
    def test_unmanaged_authentication_uses_embedded_browser_guidance(self):
        engine = bridge.load_engine(windowless=True)
        events = []
        adapter = bridge.Bridge(engine, windowless_browser=True,
                                emit=lambda event, **values: events.append((event, values))).install()
        with self.assertRaises(engine.StopRun):
            adapter.ask('Owned verification fixture', authentication=True)
        self.assertEqual(events[-1], ('error', {'message': bridge.text('review.windowless_authentication_unavailable')}))

    def test_failed_initialization_and_failed_close_still_request_host_quit(self):
        context = MagicMock()
        context.close.side_effect = RuntimeError('owned close failure')
        state = {'hidden': True, 'windows': 0, 'isolated_storage': False}
        with patch.dict(os.environ, {'IMAGE_COLLECTOR_BROWSER_EXECUTABLE': sys.executable}), \
                patch('windowless_browser.BrowserVisibility') as visibility, \
                patch('windowless_browser.HostControl.request', side_effect=[state, {'ok': True}]) as request, \
                patch('windowless_browser.tempfile.TemporaryDirectory') as directory:
            directory.return_value.name = '/private/tmp/owned-constructor-check'
            visibility.return_value.pid = 12345
            with self.assertRaises(RuntimeError) as stopped:
                WindowlessBrowserSession(lambda *args, **options: context, ('/tmp/owned-profile',), {})
            self.assertNotIn('owned close failure', str(stopped.exception))
        self.assertEqual([call.args[0] for call in request.call_args_list], ['status', 'quit'])
        directory.return_value.cleanup.assert_called_once()

    def test_failed_close_requests_host_quit_and_cleans_control_directory(self):
        session = WindowlessBrowserSession.__new__(WindowlessBrowserSession)
        session.closed = False
        raw = MagicMock()
        raw.close.side_effect = RuntimeError('owned close failure')
        session._context = raw
        session.visibility = MagicMock()
        session._temporary = MagicMock()
        with self.assertRaises(RuntimeError):
            session.close()
        session.visibility.request.assert_called_once_with('quit')
        session._temporary.cleanup.assert_called_once()
        self.assertTrue(session.closed)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS engine entry')
    def test_windowless_entry_reaches_backend_when_installed_chrome_is_absent(self):
        class NoChromePath(type(Path())):
            def exists(self, *args, **kwargs):
                if str(self) == '/Applications/Google Chrome.app':
                    return False
                return super().exists(*args, **kwargs)
        from playwright import sync_api
        for windowless in (False, True):
            engine = bridge.load_engine(windowless=windowless)
            launched = MagicMock(side_effect=engine.StopRun('owned launch reached'))
            fake = MagicMock()
            fake.__enter__.return_value.chromium.launch_persistent_context = launched
            with tempfile.TemporaryDirectory() as directory, patch.object(engine, 'Path', NoChromePath), \
                    patch.object(sync_api, 'sync_playwright', return_value=fake), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                args = ['Owned fixture', '--engine', 'duckduckgo', '--cache', directory + '/cache',
                        '--dest', directory + '/images', '--no-preview']
                if windowless:
                    self.assertEqual(engine.main(args), 1)
                    launched.assert_called_once()
                else:
                    with self.assertRaises(SystemExit) as stopped:
                        engine.main(args)
                    self.assertEqual(stopped.exception.code, 2)
                    launched.assert_not_called()

    def test_host_rejects_wrong_identity_malformed_partial_and_oversized_responses(self):
        valid = {'ok': True, 'pid': 12345, 'hidden': True, 'windows': 0, 'pages': 1}
        responses = [json.dumps({**valid, 'pid': 99}).encode() + b'\n',
                     json.dumps({**valid, 'windows': False}).encode() + b'\n',
                     json.dumps({**valid, 'hidden': 'true'}).encode() + b'\n',
                     b'[]\n', b'{\n', b'', b'x' * 8193]
        for response in responses:
            with self.subTest(response_length=len(response)):
                connection = MagicMock()
                connection.__enter__.return_value = connection
                connection.recv.return_value = response
                control = HostControl('/tmp/owned-host.sock', 'owned-token')
                control.pid = 12345
                with patch('windowless_browser.socket.socket', return_value=connection):
                    with self.assertRaises(RuntimeError):
                        control.request('status')
                connection.__exit__.assert_called_once()

    def test_host_disconnect_after_handoff_does_not_wait_or_retry(self):
        control = HostControl('/tmp/owned-host.sock', 'owned-token')
        control.connected = True
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.connect.side_effect = ConnectionRefusedError()
        with patch('windowless_browser.socket.socket', return_value=connection), \
                patch('windowless_browser.time.sleep') as sleep:
            with self.assertRaises(RuntimeError):
                control.request('hide')
        sleep.assert_not_called()

    def test_missing_runtime_does_not_launch_or_create_profile(self):
        with patch.dict(os.environ, {'IMAGE_COLLECTOR_BROWSER_EXECUTABLE': ''}), \
                patch('windowless_browser.tempfile.TemporaryDirectory') as directory:
            with self.assertRaises(RuntimeError):
                WindowlessBrowserSession(lambda *args, **kwargs: self.fail('unexpected launch'), ('unused',), {})
        directory.assert_not_called()

    def test_browser_cache_cleanup_stays_in_its_own_profile(self):
        engine = bridge.load_engine()
        with patch('windowless_browser.cleanup_windowless_cache', return_value={}) as cleanup:
            bridge.Bridge(engine, windowless_browser=True).install()
            engine.cleanup_chrome_cache(Path('/tmp/owned-fixture/chrome-profile'))
        cleanup.assert_called_once_with(Path('/tmp/owned-fixture/chrome-profile'))

    def test_cleanup_preserves_the_other_backend_profile(self):
        engine = bridge.load_engine(windowless=True)
        bridge.Bridge(engine, windowless_browser=True).install()
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'profile'
            original = profile / 'Default/Cache/owned-original'
            embedded = profile / 'windowless/Cache/owned-embedded'
            for path in (original, embedded):
                path.parent.mkdir(parents=True)
                path.write_text('owned fixture')
            result = engine.cleanup_chrome_cache(profile)
            self.assertEqual(original.read_text(), 'owned fixture')
            self.assertFalse(embedded.exists())
            self.assertEqual(result['removed'], ['Cache'])

    def test_cleanup_rejects_profile_cache_symlinks_and_active_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / 'profile'
            root = profile / 'windowless'
            outside = Path(folder) / 'outside'
            outside.mkdir()
            sentinel = outside / 'owned-preserved'
            sentinel.write_text('owned fixture')
            profile.mkdir()
            root.symlink_to(outside, target_is_directory=True)
            self.assertTrue(cleanup_windowless_cache(profile)['skipped_reason'])
            root.unlink()
            root.mkdir()
            (root / 'Cache').symlink_to(outside, target_is_directory=True)
            self.assertTrue(cleanup_windowless_cache(profile)['errors'])
            self.assertTrue(sentinel.exists())
            (root / 'Cache').unlink()
            (root / 'Cache').mkdir()
            (root / 'SingletonLock').symlink_to('owned-locked-process')
            with patch('windowless_browser.time.sleep'):
                self.assertTrue(cleanup_windowless_cache(profile)['skipped_reason'])
            self.assertTrue((root / 'Cache').exists())

    def test_person_and_image_rules_are_identical_between_backends(self):
        classic, embedded = bridge.load_engine(), bridge.load_engine(windowless=True)
        for name in ('person_name_evidence', 'person_presence', 'photo_key', 'inspect_image', 'scan_existing',
                     'comparison', 'process_candidate', 'download', 'page_image_candidates'):
            self.assertEqual(getattr(classic, name).__code__.co_code, getattr(embedded, name).__code__.co_code, name)
            self.assertEqual(getattr(classic, name).__code__.co_consts, getattr(embedded, name).__code__.co_consts, name)

    def test_authentication_text_changes_only_known_display_question(self):
        from localization import JAPANESE
        engine = bridge.load_engine()
        adapter = bridge.Bridge(engine, windowless_browser=True)
        original = JAPANESE['review.question.authentication_duckduckgo']
        payload = {'authentication': True, 'question': original}
        self.assertEqual(adapter.shown(payload)['question'], bridge.text('review.windowless_authentication_question'))
        self.assertEqual(payload['question'], original)
        unknown = {**payload, 'question': original + ' unknown fixture'}
        self.assertEqual(adapter.shown(unknown)['question'], unknown['question'])

    def test_runtime_script_rejects_wrong_archive_without_extracting(self):
        with tempfile.TemporaryDirectory() as directory:
            version = re.search(r'^BROWSER_RUNTIME_VERSION=(.+)$', (ROOT / 'scripts/browser-runtime.env').read_text(), re.M).group(1)
            (Path(directory) / f'electron-v{version}-darwin-arm64.zip').write_bytes(b'owned invalid archive')
            result = subprocess.run(['/bin/bash', str(ROOT / 'scripts/browser-runtime.sh'), 'arm64'],
                                    env={**os.environ, 'IMAGE_COLLECTOR_BROWSER_RUNTIME_WORK': directory},
                                    text=True, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((Path(directory) / 'arm64').exists())
            self.assertFalse((Path(directory) / f'electron-v{version}-darwin-arm64.zip').exists())

    def test_download_checksum_failure_leaves_no_poisoned_cached_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            curl = bin_dir / 'curl'
            curl.write_text('#!/bin/bash\nwhile [[ "$#" -gt 0 ]]; do if [[ "$1" == "-o" ]]; then printf "owned invalid archive" > "$2"; exit 0; fi; shift; done\nexit 1\n')
            curl.chmod(0o700)
            cache = root / 'cache'
            result = subprocess.run(['/bin/bash', str(ROOT / 'scripts/browser-runtime.sh'), 'arm64'],
                env={**os.environ, 'PATH': str(bin_dir) + ':' + os.environ['PATH'],
                     'IMAGE_COLLECTOR_BROWSER_RUNTIME_WORK': str(cache)}, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual([path.name for path in cache.iterdir() if path.name != '.lock'], [])


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_WINDOWLESS') == '1',
                     'opt-in embedded browser tests on macOS')
class WindowlessBrowserTests(fixtures.HiddenBrowserTests):
    __unittest_skip__ = False

    def create_session(self, launch):
        if self._testMethodName in ('test_user_window_close_keeps_dom_and_can_show_same_page_again',
                                    'test_user_can_return_from_wrong_site_with_browser_shortcut',
                                    'test_closed_authentication_window_is_reshown_when_continue_is_incomplete'):
            # CDP keyboard events bypass Electron's native input handlers. A temporary
            # trusted host fixture sends native events/closes BaseWindow instead. The
            # application source contains no fixture commands or test environment switch.
            folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='ic-native-input-')))
            engine = ROOT / 'ImageCollector/Resources/Engine'
            host = (engine / 'windowless_host.js').read_text()
            host = host.replace("case 'status':", """case 'fixture_input':
            active.webContents.sendInputEvent(request.input); result = status(); break;
          case 'fixture_close': window.close(); result = status(); break;
          case 'status':""", 1)
            (folder / 'host.js').write_text(host)
            runtime = Path(os.environ['IMAGE_COLLECTOR_BROWSER_EXECUTABLE'])
            runtime_bundle = runtime.parents[2]
            if (runtime_bundle / 'Contents/Resources/app/package.json').is_file():
                copied = folder / 'Browser.app'
                shutil.copytree(runtime_bundle, copied, symlinks=True)
                (copied / 'Contents/Resources/app/main.js').write_text(host)
                subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none',
                                '--preserve-metadata=entitlements', str(copied)], check=True, capture_output=True)
                runtime = copied / 'Contents/MacOS/Electron'
            launcher = folder / 'launch.sh'
            launcher.write_text('#!/bin/bash\nunset ELECTRON_RUN_AS_NODE NODE_OPTIONS\nexec "$IMAGE_COLLECTOR_BROWSER_EXECUTABLE" ' +
                                shlex.quote(str(folder / 'host.js')) + ' "$@"\n')
            launcher.chmod(0o700)
            original = launch
            def launch(*args, **options):
                environment = {**options.get('env', {}), 'IMAGE_COLLECTOR_BROWSER_EXECUTABLE': str(runtime)}
                return original(*args, **{**options, 'executable_path': str(launcher), 'env': environment})
        return WindowlessBrowserSession(launch, (self.profile,), dict(channel='chrome',
            chromium_sandbox=True, locale='ja-JP', viewport={'width': 1440, 'height': 900}, args=['--mute-audio']))

    def configure_engine(self, mode='person', factory=None):
        super().configure_engine(mode, factory)
        self.adapter.windowless_browser = True

    def test_no_window_exists_during_search_and_additional_page_loading(self):
        self.requires_confirmation = False
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)
        self.assertIs(self.session.visibility.request('status')['isolated_storage'], True)
        self.prepare()
        item = next(self.engine.duckduckgo_image_candidates(self.page, 1, set()))
        extra = self.session.new_page()
        extra.goto(item['page_url'])
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)
        self.assertTrue(self.session.visibility.request('status')['hidden'])

    def test_presentation_window_can_be_destroyed_without_destroying_page(self):
        self.requires_confirmation = False
        self.prepare()
        original = self.page._page
        self.page.evaluate('window.ownedState=57')
        self.session.switch(False, self.page)
        self.assertEqual(self.session.visibility.request('status')['windows'], 1)
        self.session.switch(True, self.page)
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)
        self.assertIs(self.page._page, original)
        self.assertEqual(self.page.evaluate('window.ownedState'), 57)
        self.session.switch(False, self.page)
        self.assertEqual(self.page.evaluate('window.ownedState'), 57)
        self.session.switch(True, self.page)
        self.assert_same_hidden_process()

    def test_user_window_close_keeps_dom_and_can_show_same_page_again(self):
        self.requires_confirmation = False
        self.prepare()
        raw = self.page._page
        self.page.evaluate('window.ownedState=82')
        self.session.switch(False, self.page)
        self.session.visibility.request('fixture_close')
        self.page.wait_for_timeout(50)
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)
        self.assertFalse(self.page.is_closed())
        self.assertEqual(self.page.evaluate('window.ownedState'), 82)
        self.session.switch(False, self.page)
        self.assertIs(self.page._page, raw)
        self.assertEqual(self.session.visibility.request('status')['windows'], 1)
        self.session.switch(True, self.page)

    def test_user_can_return_from_wrong_site_with_browser_shortcut(self):
        self.requires_confirmation = False
        self.prepare()
        expected = self.page.url
        self.session.switch(False, self.page)
        self.page.goto('https://example.com/owned-wrong-site')
        self.session.visibility.request('fixture_input', input={'type': 'keyDown', 'keyCode': '[', 'modifiers': ['meta']})
        self.session.visibility.request('fixture_input', input={'type': 'keyUp', 'keyCode': '[', 'modifiers': ['meta']})
        self.page.wait_for_url(expected, timeout=3000)
        self.assertEqual(self.page.url, expected)
        self.session.switch(True, self.page)

    def test_real_profile_cache_layout_is_cleaned_without_removing_session_storage(self):
        self.requires_confirmation = False
        self.prepare()
        self.page.evaluate("localStorage.setItem('owned','preserve')")
        self.session.close()
        root = Path(self.profile) / 'windowless'
        self.assertTrue((root / 'Cache').is_dir())
        self.assertTrue((root / 'Code Cache').is_dir())
        self.assertTrue((root / 'Local Storage').is_dir())
        result = cleanup_windowless_cache(self.profile)
        self.assertEqual(result['removed'], ['Cache', 'Code Cache'])
        self.assertEqual(result['errors'], [])
        self.assertTrue((root / 'Local Storage').is_dir())

    def test_host_can_quit_with_presentation_window_open(self):
        browser = self.session.browser
        self.session.switch(False, self.page)
        with self.page.expect_event('close', timeout=3000):
            self.session.visibility.request('quit')
        # A deliberate external app.quit closes the browser before Playwright cleanup.
        try:
            self.session.close()
        except Exception as error:
            from playwright.sync_api import Error
            self.assertIsInstance(error, Error)
            self.assertFalse(browser.is_connected())
        self.assertFalse(browser.is_connected())

    def test_closed_authentication_window_is_reshown_when_continue_is_incomplete(self):
        raw = self.page._page
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                self.page.evaluate('window.ownedClosedState=97')
                self.session.visibility.request('fixture_close')
                self.assertTrue(self.session.hidden)
                self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
            else:
                self.assertEqual(self.session.visibility.request('status')['windows'], 1)
                self.assertFalse(self.session.hidden)
                self.assertIs(self.page._page, raw)
                self.assertEqual(self.page.evaluate('window.ownedClosedState'), 97)
                self.complete(payload)
        self.on_review = respond
        self.prepare()
        self.assertEqual(len(reviews), 2)
        self.assert_same_hidden_process()

    def test_active_profile_lock_prevents_cleanup_and_duplicate_launch(self):
        from playwright.sync_api import Error
        root = Path(self.profile) / 'windowless'
        self.assertTrue((root / 'SingletonLock').is_symlink() or (root / 'SingletonLock').exists())
        with patch('windowless_browser.time.sleep'):
            self.assertTrue(cleanup_windowless_cache(self.profile)['skipped_reason'])
        launches = []
        def launch(*args, **options):
            launches.append(options)
            return self.playwright.chromium.launch_persistent_context(*args, **options)
        with self.assertRaises(Error):
            WindowlessBrowserSession(launch, (self.profile,),
                                     dict(channel='chrome', chromium_sandbox=True))
        self.assertEqual(len(launches), 1)
        self.assert_same_hidden_process()

    def test_diagnostic_ipc_failure_does_not_change_successful_readiness(self):
        self.requires_confirmation = False
        self.prepare()
        with patch.object(self.session.visibility, 'request', side_effect=RuntimeError('owned diagnostic failure')):
            self.assertTrue(self.adapter.headless_access.ready(self.page, stage='visible_continue'))
        self.assertEqual(self.adapter.headless_access.last_readiness['mode'], 'unavailable')
        self.assertEqual(self.adapter.headless_access.last_readiness['reason'], 'ready')

    def test_remote_page_has_no_node_access_or_unrequested_popup_window(self):
        self.requires_confirmation = False
        self.prepare()
        self.assertEqual(self.page.evaluate('({require:typeof require,process:typeof process})'),
                         {'require': 'undefined', 'process': 'undefined'})
        self.page.evaluate("window.open('https://example.com/unrequested', '_blank')")
        self.page.evaluate("() => { alert('Owned ignored alert'); confirm('Owned ignored confirm'); try { prompt('Owned ignored prompt'); } catch (_) {} }")
        self.page.wait_for_timeout(50)
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)

    def test_browser_uses_pipe_and_keeps_renderer_sandbox_enabled(self):
        connection = self.session.browser.new_browser_cdp_session()
        try:
            arguments = connection.send('Browser.getBrowserCommandLine')['arguments']
        finally:
            connection.detach()
        self.assertIn('--remote-debugging-pipe', arguments)
        self.assertNotIn('--no-sandbox', arguments)
        self.assertFalse(any(arg.startswith('--remote-debugging-port') for arg in arguments))

    def test_host_socket_rejects_requests_without_token(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(self.session.visibility.path)
            connection.sendall(b'{"command":"show","id":"initial"}\n')
            result = json.loads(connection.recv(4096))
        self.assertFalse(result['ok'])
        self.assertEqual(self.session.visibility.request('status')['windows'], 0)


if __name__ == '__main__':
    unittest.main()
