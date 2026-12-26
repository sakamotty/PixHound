from contextlib import ExitStack
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import bridge
import browser_session


class SessionFailureTests(unittest.TestCase):
    def test_failed_relaunch_can_still_be_closed_and_does_not_retry(self):
        raw_page = MagicMock()
        raw_page.url = 'https://example.com/'
        raw_page.is_closed.return_value = False
        context = MagicMock(pages=[raw_page])
        failure = RuntimeError('fixture launch failure')
        launch = MagicMock(side_effect=[context, failure])
        session = browser_session.BrowserSession(launch, ('/tmp/self-owned-profile',), {})
        with self.assertRaises(RuntimeError) as failed:
            session.switch(False, session.pages[0])
        self.assertIs(failed.exception, failure)
        session.close()
        session.close()
        context.close.assert_called_once()
        self.assertEqual(launch.call_count, 2)


@unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('IMAGE_COLLECTOR_TEST_MANUAL_AUTH') == '1',
                     'opt-in visible manual-confirmation fixture on macOS')
class ManualAuthenticationTests(unittest.TestCase):
    """Self-authored pages only. The fixture button is not a real CAPTCHA or authentication service."""
    def setUp(self):
        from playwright import sync_api
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        profile = self.stack.enter_context(tempfile.TemporaryDirectory())
        playwright = self.stack.enter_context(sync_api.sync_playwright())
        self.requires_confirmation = True
        self.launches = []
        self.requests = []
        self.events = []
        self.on_review = None
        self.engine = bridge.load_engine()
        self.adapter = bridge.Bridge(self.engine, headless=True, emit=self.emit).install()
        self.url = self.engine.duckduckgo_url('Owned test image', 'moderate')

        def route(request):
            self.requests.append(request.request.url)
            if request.request.url.startswith('https://example.com/article'):
                body = '<title>Owned test image</title><main><article><img src="https://example.com/photo.png" alt="Owned test image"></article></main>'
            elif self.requires_confirmation and 'fixture_access=ok' not in request.request.headers.get('cookie', ''):
                body = self.challenge()
            else:
                body = self.results()
            request.fulfill(content_type='text/html; charset=utf-8', body=body)

        def launch(*args, **options):
            self.launches.append((args, options))
            context = playwright.chromium.launch_persistent_context(*args, **options)
            context.route('**/*', route)  # No requests reach any external site.
            return context

        self.session = browser_session.BrowserSession(launch, (profile,), dict(
            executable_path=str(ENGINE / 'chrome-launcher.sh'), channel='chrome', chromium_sandbox=True,
            locale='ja-JP', no_viewport=False, viewport={'width': 1440, 'height': 900}, args=['--mute-audio']))
        self.stack.callback(self.session.close)
        self.page = self.session.pages[0]

    def emit(self, event, **payload):
        self.events.append((event, payload))
        if event == 'review' and self.on_review is not None:
            self.on_review(payload)

    @staticmethod
    def challenge():
        return '''<title>Owned confirmation fixture</title><button>セーフサーチ： 標準</button>
          <div class="anomaly-modal__box" data-testid="anomaly-modal-tile-0">自作の確認用画面</div>
          <button id="fixtureComplete" onclick="document.cookie='fixture_access=ok; path=/; max-age=3600';
          localStorage.setItem('owned_fixture', 'kept');
          document.querySelector('.anomaly-modal__box').remove(); this.remove();">テスト用確認を完了</button>'''

    @staticmethod
    def results():
        return '''<title>Owned image results</title><button>セーフサーチ： 標準</button>
          <figure><img alt="自作画像" width="40" height="40"
          src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='40' height='40'%3E%3Crect width='40' height='40' fill='blue'/%3E%3C/svg%3E">
          <figcaption><a href="https://example.com/article"><h3>自作画像</h3></a></figcaption></figure>
          <script>document.querySelector('img').onclick = () => {
            history.pushState({}, '', '?q=Owned+test+image&ia=images&iai=https%3A%2F%2Fexample.com%2Fphoto.png');
            const aside = document.createElement('aside');
            aside.innerHTML = '<div><a href="https://example.com/article">掲載元</a><a href="https://example.com/photo.png">ファイルを見る</a></div>';
            document.body.appendChild(aside);
          }; addEventListener('keydown', event => { if(event.key === 'Escape') document.querySelector('aside')?.remove(); });</script>'''

    def complete(self, payload):
        self.assertFalse(self.session.headless)
        self.assertTrue(payload['authentication'])
        # Explicit simulation of a user action on our own fixture, never on a real challenge.
        self.page.get_by_role('button', name='テスト用確認を完了').click()
        self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})

    def prepare(self):
        return self.engine.prepare_image_search(self.page, 'duckduckgo', 'Owned test image', safesearch='moderate')

    def modes(self):
        return [options['headless'] for _, options in self.launches]

    def test_manual_confirmation_returns_to_headless_and_original_candidates(self):
        self.on_review = self.complete
        self.assertEqual(self.prepare(), 'search_results')
        self.assertEqual(self.modes(), [True, False, True])
        self.assertEqual(len({args[0] for args, _ in self.launches}), 1)
        self.assertTrue(self.session.headless)
        self.assertEqual(self.page.evaluate("localStorage.getItem('owned_fixture')"), 'kept')
        known = set()
        candidates = list(self.engine.duckduckgo_image_candidates(self.page, 1, known))
        self.assertEqual(candidates, [{'title': '自作画像', 'image_url': 'https://example.com/photo.png',
                                       'page_url': 'https://example.com/article'}])
        self.assertEqual(known, {'https://example.com/photo.png'})
        self.assertEqual(self.adapter.progress['duckduckgo']['checked'], 1)
        self.assertFalse(any(event == 'error' for event, _ in self.events))

    def test_no_confirmation_keeps_browser_headless(self):
        self.requires_confirmation = False
        self.assertEqual(self.prepare(), 'search_results')
        self.assertEqual(self.modes(), [True])
        self.assertFalse(any(event == 'review' for event, _ in self.events))

    def test_continue_before_completion_reasks_with_new_id_and_ignores_stale_answers(self):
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
        self.assertEqual(self.modes(), [True, False, True])

    def test_wrong_query_and_safesearch_are_not_accepted(self):
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                self.page.get_by_role('button', name='テスト用確認を完了').click()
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
        self.assertEqual(self.modes(), [True, False, True])

    def test_stop_during_confirmation_does_not_restart_or_resume(self):
        self.on_review = lambda payload: self.adapter.answers.put({'id': payload['id'], 'action': 'stop'})
        with self.assertRaises(self.engine.StopRun):
            self.prepare()
        self.assertEqual(self.modes(), [True, False])

    def test_closing_confirmation_tab_stops_cleanly(self):
        def close(payload):
            self.page.close()
            self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
        self.on_review = close
        with self.assertRaises(self.engine.StopRun) as stopped:
            self.prepare()
        self.assertEqual(str(stopped.exception), bridge.text('review.authentication_closed'))
        self.assertEqual(self.modes(), [True, False])

    def test_other_page_references_restore_lazily_after_switch(self):
        self.requires_confirmation = False
        self.prepare()
        other = self.session.new_page()
        other.goto('https://example.com/owned-page')
        before = self.requests.count('https://example.com/owned-page')
        self.session.switch(False, self.page)
        self.assertEqual(self.requests.count('https://example.com/owned-page'), before)
        self.assertIs(other.context, self.session)
        self.assertEqual(other.url, 'https://example.com/owned-page')
        other.title()
        self.assertEqual(self.requests.count('https://example.com/owned-page'), before + 1)

    def test_late_confirmation_preserves_seen_urls_candidate_count_and_decisions(self):
        self.requires_confirmation = False
        engine = bridge.load_engine()
        first = {'title': '一枚目', 'image_url': 'https://example.com/one.png', 'page_url': 'https://example.com/article'}
        second = {'title': '二枚目', 'image_url': 'https://example.com/two.png', 'page_url': 'https://example.com/article'}
        calls = []
        def candidates(page, maximum, seen):
            calls.append(seen)
            if len(calls) == 1:
                seen.add(first['image_url'])
                yield first
                self.requires_confirmation = True
                page.goto(self.url)
                engine.check_duckduckgo_access(page)
            yield {**first, 'error': '同じ画像URLを確認済みです'}
            seen.add(second['image_url'])
            yield second
        engine.duckduckgo_image_candidates = candidates
        self.engine = engine
        self.adapter = bridge.Bridge(engine, headless=True, emit=self.emit).install()
        self.prepare()
        self.on_review = self.complete
        decision = {'result': {'status': 'saved', 'path': '/tmp/self-owned-fixture.png'}}
        self.adapter.last = decision
        known = set()
        result = list(engine.duckduckgo_image_candidates(self.page, 2, known))
        self.assertEqual([item['title'] for item in result], ['一枚目', '一枚目', '二枚目'])
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(item is known for item in calls))
        self.assertEqual(known, {first['image_url'], second['image_url']})
        self.assertEqual(self.adapter.progress['duckduckgo']['checked'], 2)
        self.assertEqual(self.adapter.progress['duckduckgo']['skipped'], 1)
        self.assertIs(self.adapter.last, decision)
        self.assertEqual(self.modes(), [True, False, True])

    def test_reappearing_confirmation_waits_for_another_user_action(self):
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                # A non-persistent fixture cookie deliberately does not survive a browser restart.
                self.page.evaluate("document.cookie='fixture_access=ok; path=/'")
                self.page.locator('.anomaly-modal__box').evaluate('e => e.remove()')
                self.adapter.answers.put({'id': payload['id'], 'action': 'continue'})
            else:
                self.assertIn(bridge.text('review.authentication_reappeared'), payload['question'])
                self.adapter.answers.put({'id': payload['id'], 'action': 'stop'})
        self.on_review = respond
        with self.assertRaises(self.engine.StopRun):
            self.prepare()
        self.assertEqual(len(reviews), 2)
        self.assertEqual(self.modes(), [True, False, True, False])

    def test_failed_headless_safesearch_is_not_reported_as_a_new_access_check(self):
        from localization import JAPANESE
        controller = self.adapter.headless_access
        original = controller.original_safesearch
        def safesearch(page, *args, **kwargs):
            if self.session.headless and self.session.generation >= 2:
                raise ValueError(JAPANESE['log.reason.duckduckgo_safesearch_unreadable'])
            return original(page, *args, **kwargs)
        controller.original_safesearch = safesearch
        reviews = []
        def respond(payload):
            reviews.append(payload)
            if len(reviews) == 1:
                self.complete(payload)
            else:
                self.assertIn(bridge.text('review.resume_not_ready'), payload['question'])
                self.assertNotIn(bridge.text('review.authentication_reappeared'), payload['question'])
                self.adapter.answers.put({'id': payload['id'], 'action': 'stop'})
        self.on_review = respond
        with self.assertRaises(self.engine.StopRun):
            self.prepare()
        checks = [payload['diagnostic'] for event, payload in self.events if payload.get('diagnostic', {}).get('stage') == 'headless_resume']
        self.assertEqual(checks[-1]['reason'], 'safesearch_unreadable')
        self.assertEqual(self.modes(), [True, False, True, False])

    def test_owned_image_can_be_reviewed_and_saved_after_manual_confirmation(self):
        from PIL import Image, ImageDraw
        self.engine = bridge.load_engine()
        self.adapter = bridge.Bridge(self.engine, mode='general', headless=True, emit=self.emit).install()
        def respond(payload):
            if payload['authentication']:
                self.complete(payload)
            else:
                self.assertTrue(self.session.headless)
                self.adapter.answers.put({'id': payload['id'], 'action': 'save'})
        self.on_review = respond
        self.prepare()
        candidate = next(self.engine.duckduckgo_image_candidates(self.page, 1, set()))
        image = Image.new('RGB', (600, 800), '#a5c5eb')
        ImageDraw.Draw(image).ellipse((60, 80, 450, 600), fill='#127b51')
        data = io.BytesIO()
        image.save(data, format='PNG')
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / 'work'
            work.mkdir()
            options = SimpleNamespace(name='Owned test image', terminal=False, min_size=500)
            with patch.object(self.engine, 'download', return_value=data.getvalue()):
                result = self.engine.process_candidate(candidate, 1, options, [], self.session.new_page(),
                    self.session.new_page(), work, Path(folder) / 'images/collected_2026-12-26', rejected=[])
            self.assertEqual(result['status'], 'saved')
            self.assertEqual(Path(result['path']).read_bytes(), data.getvalue())
        self.assertEqual(self.modes(), [True, False, True])


if __name__ == '__main__':
    unittest.main()
