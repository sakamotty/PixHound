from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import bridge
import browser_session
import browser_visibility
import test_browser_session as fixtures


class VisibilityBoundaryTests(unittest.TestCase):
    def browser(self, processes):
        browser = MagicMock()
        browser.new_browser_cdp_session.return_value.send.return_value = {'processInfo': processes}
        browser.is_connected.return_value = True
        return browser

    def test_only_one_valid_browser_pid_is_accepted(self):
        for processes in ([], [{'type': 'renderer', 'id': 12}], [{'type': 'browser', 'id': 0}],
                          [{'type': 'browser', 'id': True}], [{'type': 'browser', 'id': 1.5}],
                          [{'type': 'browser', 'id': 12}, {'type': 'browser', 'id': 13}]):
            with self.subTest(processes=processes):
                browser = self.browser(processes)
                with self.assertRaises(RuntimeError), patch.object(browser_visibility.subprocess, 'run') as native:
                    browser_visibility.BrowserVisibility(SimpleNamespace(browser=browser))
                native.assert_not_called()
                browser.new_browser_cdp_session.return_value.detach.assert_called_once()

    def test_closed_connection_never_calls_native_visibility(self):
        browser = self.browser([{'type': 'browser', 'id': 12345}])
        visibility = browser_visibility.BrowserVisibility(SimpleNamespace(browser=browser))
        browser.is_connected.return_value = False
        with self.assertRaises(RuntimeError), patch.object(browser_visibility.subprocess, 'run') as native:
            visibility.request('hide')
        native.assert_not_called()

    def test_wrong_pid_or_invalid_hidden_status_stops(self):
        for status in ({'pid': 99, 'hidden': True}, {'pid': 12345, 'hidden': 'true'}, {'pid': 12345, 'hidden': False}):
            browser = self.browser([{'type': 'browser', 'id': 12345}])
            visibility = browser_visibility.BrowserVisibility(SimpleNamespace(browser=browser))
            with patch.object(browser_visibility.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(status))) as native:
                with self.assertRaises(RuntimeError):
                    visibility.request('hide')
            self.assertEqual(native.call_args.args[0][-2:], ['12345', 'hide'])

    def test_initial_hide_failure_closes_owned_context_without_retry(self):
        raw = MagicMock()
        launch = MagicMock(return_value=raw)
        with patch.object(browser_session, 'BrowserVisibility', side_effect=RuntimeError('fixture visibility failure')):
            with self.assertRaises(RuntimeError):
                browser_session.HiddenBrowserSession(launch, ('/tmp/owned-profile',), {'headless': True})
        raw.close.assert_called_once()
        launch.assert_called_once_with('/tmp/owned-profile', headless=False)


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_HIDDEN_BROWSER') == '1',
                     'opt-in native hidden-window browser tests on macOS')
class HiddenBrowserTests(unittest.TestCase):
    @staticmethod
    def chrome_visibility():
        # Read only PIDs and hidden state, never tabs, profiles, paths or credentials.
        source = '''ObjC.import('AppKit'); const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('com.google.Chrome');
          const result = []; for(let index=0; index<apps.count; index++) {const app = apps.objectAtIndex(index);
          result.push({pid:Number(app.processIdentifier), hidden:Boolean(app.hidden)});} JSON.stringify(result);'''
        data = subprocess.check_output(['/usr/bin/osascript', '-l', 'JavaScript', '-e', source], text=True)
        return {item['pid']: item['hidden'] for item in json.loads(data)}

    def setUp(self):
        from playwright import sync_api
        self.previous_visibility = self.chrome_visibility()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.profile = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.playwright = self.stack.enter_context(sync_api.sync_playwright())
        self.requires_confirmation = True
        self.events, self.launches, self.requests = [], [], []
        self.on_review = None
        self.configure_engine()

        def route(request):
            self.requests.append(request.request.url)
            if request.request.url.startswith('https://example.com/article'):
                body = '<title>Owned test image</title><main><article><img src="https://example.com/photo.png" alt="Owned test image"></article></main>'
            elif self.requires_confirmation and 'fixture_access=ok' not in request.request.headers.get('cookie', ''):
                body = fixtures.ManualAuthenticationTests.challenge()
            else:
                body = fixtures.ManualAuthenticationTests.results()
            request.fulfill(content_type='text/html; charset=utf-8', body=body)

        def launch(*args, **options):
            self.launches.append(options)
            context = self.playwright.chromium.launch_persistent_context(*args, **options)
            context.route('**/*', route)  # Self-authored pages only; all external page requests are intercepted.
            return context

        self.session = self.create_session(launch)
        self.stack.callback(self.session.close)
        self.page = self.session.pages[0]
        self.pid = self.session.pid

    def create_session(self, launch):
        return browser_session.HiddenBrowserSession(launch, (self.profile,), dict(channel='chrome',
            executable_path=str(ENGINE / 'chrome-launcher.sh'), chromium_sandbox=True, locale='ja-JP',
            viewport={'width': 1440, 'height': 900}, args=['--mute-audio']))

    def configure_engine(self, mode='person', factory=None):
        self.engine = bridge.load_engine()
        if factory is not None:
            self.engine.duckduckgo_image_candidates = factory
        self.adapter = bridge.Bridge(self.engine, mode=mode, hidden_browser=True, emit=self.emit).install()
        self.url = self.engine.duckduckgo_url('Owned test image', 'moderate')

    def emit(self, event, **payload):
        self.events.append((event, payload))
        if event == 'review' and self.on_review is not None:
            self.on_review(payload)

    def prepare(self):
        return self.engine.prepare_image_search(self.page, 'duckduckgo', 'Owned test image', safesearch='moderate')

    def complete(self, payload, respond=True):
        self.assertFalse(self.session.visibility.request('status')['hidden'])
        self.page.get_by_role('button', name='テスト用確認を完了').click()
        self.page.goto(self.url)  # Simulate our own fixture returning to results after the user's confirmation.
        self.page.evaluate("window.ownedMemory = 19; sessionStorage.setItem('owned', 'kept'); document.cookie='owned_session=kept; path=/'")
        if respond:
            self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})

    def assert_same_hidden_process(self):
        self.assertEqual(self.session.pid, self.pid)
        self.assertEqual(self.session.generation, 0)
        self.assertEqual(len(self.launches), 1)
        self.assertFalse(self.launches[0]['headless'])
        self.assertTrue(self.session.visibility.request('status')['hidden'])
        after = self.chrome_visibility()
        for pid, hidden in self.previous_visibility.items():
            if pid in after:
                self.assertEqual(after[pid], hidden, 'A pre-existing Chrome instance changed visibility')

    def test_show_hide_keeps_pid_page_and_session_state_and_other_chrome_visibility(self):
        self.requires_confirmation = False
        self.prepare()
        raw_page = self.page._page
        self.page.evaluate("window.ownedMemory = 19; sessionStorage.setItem('owned', 'kept'); document.cookie='owned_session=kept; path=/'")
        for background in (False, True, False, True):
            self.session.switch(background, self.page)
            self.assertEqual(self.session.visibility.request('status')['hidden'], background)
            self.assertIs(self.page._page, raw_page)
            self.assertEqual(self.page.evaluate('window.ownedMemory'), 19)
            self.assertEqual(self.page.evaluate("sessionStorage.getItem('owned')"), 'kept')
            self.assertIn('owned_session=kept', self.page.evaluate('document.cookie'))
        self.session.new_page()
        self.assert_same_hidden_process()

    def test_confirmation_continues_original_page_without_restart_or_reload(self):
        self.on_review = self.complete
        self.prepare()
        self.assertEqual(self.requests.count(self.url), 2)  # Initial search plus fixture user navigation only.
        self.assertEqual(self.page.evaluate('window.ownedMemory'), 19)
        self.assertEqual(self.page.evaluate("sessionStorage.getItem('owned')"), 'kept')
        items = list(self.engine.duckduckgo_image_candidates(self.page, 1, set()))
        self.assertEqual(items[0]['image_url'], 'https://example.com/photo.png')
        checks = [payload['diagnostic'] for _, payload in self.events if payload.get('diagnostic', {}).get('stage') == 'hidden_resume']
        self.assertEqual(checks[-1]['mode'], 'hidden')
        self.assertEqual(checks[-1]['reason'], 'ready')
        self.assert_same_hidden_process()

    def test_unfinished_confirmation_and_stale_answers_do_not_advance(self):
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
            else:
                self.assertIn(bridge.text('review.authentication_pending'), payload['question'])
                self.adapter.answers.put({'id': reviews[0]['id'], 'action': 'continue'})
                self.adapter.answers.put({'id': payload['id'], 'action': 'save'})
                self.complete(payload)
        self.on_review = respond
        self.prepare()
        self.assertEqual(len(reviews), 2)
        self.assertNotEqual(reviews[0]['id'], reviews[1]['id'])
        self.assert_same_hidden_process()

    def test_wrong_query_and_safesearch_stay_in_manual_review(self):
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                self.complete(payload, respond=False)
                self.page.evaluate("history.replaceState({}, '', '?q=Other&ia=images')")
            elif len(reviews) == 2:
                self.page.goto(self.url)
                self.page.get_by_role('button').evaluate("e => e.innerText = 'セーフサーチ： 無効'")
            else:
                self.page.get_by_role('button').evaluate("e => e.innerText = 'セーフサーチ： 標準'")
            self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
        self.on_review = respond
        self.prepare()
        self.assertEqual(len(reviews), 3)
        self.assert_same_hidden_process()

    def test_late_confirmation_preserves_generator_counts_seen_urls_and_last_decision(self):
        self.requires_confirmation = False
        calls = []
        first = {'title': '一枚目', 'image_url': 'https://example.com/one.png', 'page_url': 'https://example.com/article'}
        second = {'title': '二枚目', 'image_url': 'https://example.com/two.png', 'page_url': 'https://example.com/article'}
        def candidates(page, maximum, seen):
            calls.append(seen)
            seen.add(first['image_url'])
            yield first
            self.requires_confirmation = True
            page.goto(self.url)
            self.engine.check_duckduckgo_access(page)
            seen.add(second['image_url'])
            yield second
        self.configure_engine(factory=candidates)
        self.prepare()
        self.on_review = self.complete
        known = set()
        decision = {'result': {'status': 'saved', 'path': '/tmp/owned-fixture.png'}}
        self.adapter.last = decision
        items = list(self.engine.duckduckgo_image_candidates(self.page, 2, known))
        self.assertEqual(items, [first, second])
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0], known)
        self.assertEqual(self.adapter.progress['duckduckgo']['checked'], 2)
        self.assertIs(self.adapter.last, decision)
        self.assert_same_hidden_process()

    def test_late_initial_tile_timeout_can_resume_with_same_seen_set(self):
        self.requires_confirmation = False
        calls = []
        item = {'title': '自作', 'image_url': 'https://example.com/photo.png', 'page_url': 'https://example.com/article'}
        def candidates(page, maximum, seen):
            calls.append(seen)
            if len(calls) == 1:
                self.requires_confirmation = True
                page.goto(self.url)
                raise TimeoutError('owned tile wait timeout')
            yield item
        self.configure_engine(factory=candidates)
        self.prepare()
        self.on_review = self.complete
        known = set()
        self.assertEqual(list(self.engine.duckduckgo_image_candidates(self.page, 1, known)), [item])
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(seen is known for seen in calls))
        self.assert_same_hidden_process()

    def test_stop_during_confirmation_does_not_restart(self):
        self.on_review = lambda payload: self.adapter.answers.put({'id': payload['id'], 'action': 'stop'})
        with self.assertRaises(self.engine.StopRun):
            self.prepare()
        self.assertEqual(len(self.launches), 1)

    def test_closing_confirmation_tab_stops_without_restarting(self):
        def close(payload):
            self.page.close()
            self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
        self.on_review = close
        with self.assertRaises(self.engine.StopRun) as stopped:
            self.prepare()
        self.assertEqual(str(stopped.exception), bridge.text('review.authentication_closed'))
        self.assertEqual(len(self.launches), 1)

    def test_owned_image_is_saved_after_confirmation_and_source_inspection_then_rehidden(self):
        from PIL import Image, ImageDraw
        self.configure_engine(mode='general')
        def respond(payload):
            if payload['authentication']:
                self.complete(payload)
            else:
                self.assertTrue(self.session.visibility.request('status')['hidden'])
                self.adapter.answers.put({'id': payload['id'], 'action': 'source'})
                self.adapter.answers.put({'id': payload['id'], 'action': 'save'})
        self.on_review = respond
        self.prepare()
        candidate = next(self.engine.duckduckgo_image_candidates(self.page, 1, set()))
        image = Image.new('RGB', (600, 800), '#a5c5eb')
        ImageDraw.Draw(image).ellipse((60, 80, 450, 600), fill='#127b51')
        data = io.BytesIO()
        image.save(data, format='PNG')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory) / 'work'
            work.mkdir()
            options = SimpleNamespace(name='Owned test image', terminal=False, min_size=500)
            with patch.object(self.engine, 'download', return_value=data.getvalue()), \
                    patch.object(self.session, 'switch', wraps=self.session.switch) as switched:
                result = self.engine.process_candidate(candidate, 1, options, [], self.session.new_page(),
                    self.session.new_page(), work, Path(directory) / 'images/collected_2026-12-26', rejected=[])
            self.assertEqual(switched.call_count, 1)
            self.assertIs(switched.call_args.args[0], False)
            self.assertEqual(result['status'], 'saved')
            self.assertEqual(Path(result['path']).read_bytes(), data.getvalue())
        self.assert_same_hidden_process()


if __name__ == '__main__':
    unittest.main()
