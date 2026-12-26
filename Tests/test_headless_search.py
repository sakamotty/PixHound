from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import bridge
import browser_launch


class HeadlessInstallationTests(unittest.TestCase):
    def test_visible_mode_keeps_original_access_check(self):
        engine = bridge.load_engine()
        original = engine.check_duckduckgo_access
        bridge.Bridge(engine).install()
        self.assertIs(engine.check_duckduckgo_access, original)


@unittest.skipUnless(sys.platform == 'darwin' and Path('/Applications/Google Chrome.app').exists(),
                     'installed Chrome on macOS')
class HeadlessAccessCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright import sync_api
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        profile = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(browser_launch.dedicated_chrome_launch(headless=True))
        playwright = stack.enter_context(sync_api.sync_playwright())
        cls.context = playwright.chromium.launch_persistent_context(profile, channel='chrome', headless=False)
        stack.callback(cls.context.close)
        # All test pages are self-authored and all network traffic is blocked.
        cls.context.route('**/*', lambda route: route.abort())

    def setUp(self):
        self.page = self.context.new_page()
        self.addCleanup(self.page.close)
        self.page.set_content('<title>Image search</title><button>セーフサーチ： 標準</button>')
        self.events = []

    def engine(self, *, candidates=None):
        engine = bridge.load_engine()
        if candidates is not None:
            engine.duckduckgo_image_candidates = candidates
        bridge.Bridge(engine, headless=True,
                      emit=lambda event, **payload: self.events.append((event, payload))).install()
        return engine

    def assert_stopped(self, engine, action):
        with self.assertRaises(engine.StopRun) as stopped:
            action()
        self.assertEqual(str(stopped.exception), bridge.text('review.headless_authentication'))
        self.assertTrue(any(kind == 'error' and payload['message'] == str(stopped.exception)
                            for kind, payload in self.events))
        self.assertFalse(any(kind == 'review' for kind, _ in self.events))

    def test_japanese_access_explanation_stops_without_waiting_for_input(self):
        self.page.set_content('<p>残念ながら、ボットもDuckDuckGoを使用しています。</p>'
                              '<p>この検索がボットにより行われていないことを確認するため、次のチャレンジを完了してください。</p>')
        engine = self.engine()
        self.assert_stopped(engine, lambda: engine.check_duckduckgo_access(self.page))

    def test_visible_challenge_tiles_are_recognized_without_language_dependency(self):
        self.page.set_content('<div class="anomaly-modal__box" data-testid="anomaly-modal-tile-0">自作の四角形</div>')
        engine = self.engine()
        self.assert_stopped(engine, lambda: engine.check_duckduckgo_access(self.page))

    def test_legacy_english_access_check_also_stops_headless_search(self):
        self.page.set_content('<p>Unfortunately, bots use DuckDuckGo too.</p>')
        engine = self.engine()
        self.assert_stopped(engine, lambda: engine.check_duckduckgo_access(self.page))

    def test_hidden_tiles_and_unrelated_bot_text_are_not_access_checks(self):
        engine = self.engine()
        for style in ('display:none', 'visibility:hidden', 'opacity:0'):
            with self.subTest(style=style):
                self.page.set_content('<p>ボットに関する写真の記事</p><div style="' + style + '">'
                                      '<div class="anomaly-modal__box" data-testid="anomaly-modal-tile-0">非表示</div></div>')
                engine.check_duckduckgo_access(self.page)
        self.assertEqual(self.events, [])

    def test_challenge_appearing_during_tile_wait_replaces_misleading_timeout(self):
        def delayed(page, *args, **kwargs):
            page.set_content('<div class="anomaly-modal__box" data-testid="anomaly-modal-tile-0">自作の四角形</div>')
            raise TimeoutError('waiting for image tiles')
            yield
        engine = self.engine(candidates=delayed)
        self.assert_stopped(engine, lambda: next(engine.duckduckgo_image_candidates(self.page, 8)))

    def test_ordinary_timeout_keeps_original_error(self):
        failure = TimeoutError('ordinary image tile timeout')
        def delayed(*args):
            raise failure
            yield
        engine = self.engine(candidates=delayed)
        with self.assertRaises(TimeoutError) as failed:
            next(engine.duckduckgo_image_candidates(self.page, 8))
        self.assertIs(failed.exception, failure)
        self.assertFalse(any(kind == 'error' for kind, _ in self.events))

    def test_closed_page_keeps_original_error(self):
        failure = RuntimeError('page closed during image tile wait')
        def closed(page, *args):
            page.close()
            raise failure
            yield
        engine = self.engine(candidates=closed)
        with self.assertRaises(RuntimeError) as failed:
            next(engine.duckduckgo_image_candidates(self.page, 8))
        self.assertIs(failed.exception, failure)

    def test_candidates_and_shared_seen_urls_still_pass_through_original_factory(self):
        item = {'title': '自作の画像', 'image_url': 'https://example.com/image.png',
                'page_url': 'https://example.com/article'}
        factory = MagicMock(return_value=iter([item]))
        engine = self.engine(candidates=factory)
        seen = {'https://example.com/known.png'}
        result = list(engine.duckduckgo_image_candidates(self.page, 8, seen))
        self.assertEqual(result, [item])
        self.assertIs(result[0], item)
        factory.assert_called_once_with(self.page, sys.maxsize, seen)
        self.assertEqual(seen, {'https://example.com/known.png'})
        self.assertFalse(any(kind == 'error' for kind, _ in self.events))


if __name__ == '__main__':
    unittest.main()
