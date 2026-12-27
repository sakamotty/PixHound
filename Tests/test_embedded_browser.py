"""Opt-in checks of a built, isolated app's embedded browser (no real sites)."""
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

APP = os.environ.get('IMAGE_COLLECTOR_TEST_APP')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'))


@unittest.skipUnless(sys.platform == 'darwin' and APP, 'built isolated macOS app required')
class EmbeddedBrowserTests(unittest.TestCase):
    def setUp(self):
        self.app = Path(APP)
        self.info = plistlib.loads((self.app / 'Contents/Info.plist').read_bytes())
        # No test that may launch a browser may use the normal app's identifier or settings.
        self.assertTrue(self.info['CFBundleIdentifier'].startswith('test.imagecollector.'))
        self.resources = self.app / 'Contents/Resources'
        self.browser = self.app / 'Contents/Frameworks/Browser.app'

    def test_bundle_signature_packaged_entry_and_complete_license_texts(self):
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(self.app)], check=True, capture_output=True)
        record = json.loads((self.resources / 'BrowserRuntime.json').read_text())
        self.assertEqual(record['bundle_identifier'], self.info['CFBundleIdentifier'] + '.browser')
        self.assertIn(record['architecture'], ('arm64', 'x86_64'))
        self.assertGreater(record['signed_files'], 5)
        manifest = json.loads((self.browser / 'Contents/Resources/app/package.json').read_text())
        self.assertEqual(manifest['version'], record['version'])
        self.assertEqual((self.browser / 'Contents/Resources/app/main.js').read_bytes(),
                         (self.resources / 'Engine/windowless_host.js').read_bytes())
        self.assertFalse((self.browser / 'Contents/Resources/default_app.asar').exists())
        self.assertEqual({path.name for path in self.browser.parent.iterdir()}, {'Browser.app'})
        self.assertGreater((self.resources / 'Licenses/Browser/LICENSE.txt').stat().st_size, 100)
        self.assertGreater((self.resources / 'Licenses/Browser/LICENSES.chromium.html').stat().st_size, 10000)
        self.assertIn('Browser/README.txt', (self.resources / 'Licenses/README.txt').read_text())

    def test_all_helper_apps_have_edition_specific_identifiers_and_background_policy(self):
        bundles = [self.browser, *sorted((self.browser / 'Contents/Frameworks').glob('*.app'))]
        identifiers = []
        self.assertGreater(len(bundles), 2)
        for bundle in bundles:
            info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
            identifiers.append(info['CFBundleIdentifier'])
            self.assertTrue(info['CFBundleIdentifier'].startswith(self.info['CFBundleIdentifier'] + '.browser'))
            self.assertIs(info['LSUIElement'], True)
            self.assertNotIn('CFBundleURLTypes', info)
            self.assertNotIn('CFBundleDocumentTypes', info)
        self.assertEqual(len(set(identifiers)), len(identifiers))

    def test_bundled_engine_launches_its_browser_without_runtime_or_mode_overrides(self):
        # Import from the built app to exercise path resolution after installation.
        engine = self.resources / 'Engine'
        spec = importlib.util.spec_from_file_location('owned_bundled_browser', engine / 'windowless_browser.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.embedded_executable(), self.browser / 'Contents/MacOS/Electron')
        from playwright.sync_api import sync_playwright
        environment = {key: value for key, value in os.environ.items() if not key.startswith('IMAGE_COLLECTOR_')}
        with tempfile.TemporaryDirectory(prefix='ic-bundled-profile-') as profile, sync_playwright() as playwright:
            session = module.WindowlessBrowserSession(playwright.chromium.launch_persistent_context, (profile,),
                        dict(channel='chrome', chromium_sandbox=True, env=environment))
            try:
                state = session.visibility.request('status')
                self.assertEqual(state['windows'], 0)
                self.assertTrue(state['hidden'])
                self.assertIs(state['isolated_storage'], True)
                connection = session.browser.new_browser_cdp_session()
                try:
                    args = connection.send('Browser.getBrowserCommandLine')['arguments']
                finally:
                    connection.detach()
                self.assertNotIn('--no-sandbox', args)
                self.assertIn('--use-mock-keychain', args)
                self.assertFalse(any('windowless_host.js' in arg for arg in args))
            finally:
                session.close()

    def test_killed_owned_driver_exits_browser_and_allows_same_profile_relaunch(self):
        from playwright.sync_api import sync_playwright
        spec = importlib.util.spec_from_file_location('owned_bundled_driver_loss', self.resources / 'Engine/windowless_browser.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        environment = {key: value for key, value in os.environ.items() if not key.startswith('IMAGE_COLLECTOR_')}
        with tempfile.TemporaryDirectory(prefix='ic-owned-driver-loss-') as profile:
            playwright = sync_playwright().start()
            session = None
            try:
                session = module.WindowlessBrowserSession(playwright.chromium.launch_persistent_context, (profile,),
                            dict(channel='chrome', chromium_sandbox=True, env=environment))
                pid = session.pid
                driver = int(subprocess.check_output(['/bin/ps', '-o', 'ppid=', '-p', str(pid)], text=True))
                parent = int(subprocess.check_output(['/bin/ps', '-o', 'ppid=', '-p', str(driver)], text=True))
                command = subprocess.check_output(['/bin/ps', '-o', 'comm=', '-p', str(driver)], text=True).strip()
                self.assertEqual(parent, os.getpid())
                self.assertTrue(command.endswith('/playwright/driver/node'))
                os.kill(driver, signal.SIGKILL)  # Only this test's directly owned driver.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(.05)
                else:
                    self.fail('The browser survived its owned driver being killed')
            finally:
                if session is not None:
                    try:
                        session.close()
                    except Exception:
                        pass  # The driver was deliberately killed; cleanup may report a closed transport.
                try:
                    playwright.stop()
                except Exception:
                    pass
            with sync_playwright() as restarted:
                session = module.WindowlessBrowserSession(restarted.chromium.launch_persistent_context, (profile,),
                            dict(channel='chrome', chromium_sandbox=True, env=environment))
                try:
                    self.assertEqual(session.visibility.request('status')['windows'], 0)
                finally:
                    session.close()

    def test_no_images_warning_uses_embedded_session_and_original_written_report(self):
        import bridge
        import log_text
        from browser_launch import dedicated_chrome_launch
        from browser_session import SessionPage
        from localization import text
        from playwright import sync_api
        from windowless_browser import WindowlessBrowserSession
        self.addCleanup(log_text.note_no_images, None)
        executable = self.browser / 'Contents/MacOS/Electron'
        for position in ('visible', 'heading', 'ancestor'):
            with self.subTest(position=position), tempfile.TemporaryDirectory(prefix='ic-empty-report-') as folder:
                root = Path(folder)
                engine = bridge.load_engine(windowless=True)
                events = []
                adapter = bridge.Bridge(engine, 'general', windowless_browser=True,
                                        emit=lambda event, **values: events.append(dict(event=event, **values))).install()
                self.assertTrue(adapter.background_browser)
                heading_style = ' style="opacity:0"' if position == 'heading' else ''
                ancestor_style = ' style="opacity:0"' if position == 'ancestor' else ''
                html = ('<button>セーフサーチ：標準</button><div' + ancestor_style +
                        '><section data-testid="zci-images"><h2' + heading_style +
                        '>No images found for Owned</h2></section></div>')
                sessions = []
                with patch.dict(os.environ, {'IMAGE_COLLECTOR_BROWSER_EXECUTABLE': str(executable)}), \
                        dedicated_chrome_launch(windowless=True):
                    original_factory = sync_api.sync_playwright
                    @contextlib.contextmanager
                    def configured_factory():
                        with original_factory() as playwright:
                            original_launch = playwright.chromium.launch_persistent_context
                            def launch(*args, **options):
                                session = original_launch(*args, **options)
                                self.assertIsInstance(session, WindowlessBrowserSession)
                                self.assertEqual(session.visibility.request('status')['windows'], 0)
                                # Fulfill every request locally; there is no real search or external traffic.
                                session.route('**/*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
                                sessions.append(session)
                                return session
                            playwright.chromium.launch_persistent_context = launch
                            try:
                                yield playwright
                            finally:
                                playwright.chromium.launch_persistent_context = original_launch
                    with patch.object(sync_api, 'sync_playwright', configured_factory), \
                            contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                        code = engine.main(['Owned', '--engine', 'duckduckgo', '--duckduckgo-safesearch', 'moderate',
                                            '--cache', str(root / 'cache'), '--dest', str(root / 'images'),
                                            '--count', '1', '--max-candidates', '1', '--page-images', '0',
                                            '--sibling-pages', '0', '--no-preview'])
                # The original engine returns 1 for a search-source timeout in every case.
                self.assertEqual(code, 1, (events[-5:], output.getvalue()))
                self.assertEqual(len(sessions), 1)
                self.assertTrue(sessions[0].closed)
                self.assertEqual(len(adapter.headless_access.searches), 1)
                page = next(iter(adapter.headless_access.searches))
                self.assertIsInstance(page, SessionPage)
                self.assertIs(page.context, sessions[0])
                reports = list((root / 'cache/runs').glob('*/results.json'))
                self.assertEqual(len(reports), 1)
                written = reports[0].read_bytes()
                report = json.loads(written)
                error = report['search_errors']['duckduckgo']
                self.assertIn('Timeout 10000ms exceeded', error)
                self.assertIn('figure:has(figcaption a[href])', error)
                self.assertEqual(log_text.NO_IMAGES_ERROR, error if position == 'visible' else None)
                self.assertEqual(log_text.issues(report), [text('search.no_images') if position == 'visible'
                                                         else 'duckduckgo: ' + error])
                self.assertEqual(reports[0].read_bytes(), written)
                self.assertEqual(report['saved_count'], 0)


if __name__ == '__main__':
    unittest.main()
