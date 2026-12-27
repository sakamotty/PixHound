from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import bridge
import browser_launch
import localization
import log_text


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
        self.adapter = bridge.Bridge(engine, headless=True,
                      emit=lambda event, **payload: self.events.append((event, payload))).install()
        return engine

    def owned_search(self):
        engine = self.engine()
        body = '<title>Owned search</title><button>セーフサーチ： 標準</button>'
        self.page.route('**/*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=body))
        self.page.goto(engine.duckduckgo_url('Owned query', 'moderate'))
        controller = self.adapter.headless_access
        controller.searches[self.page] = ('Owned query', 'moderate')
        return controller

    def test_access_logs_distinguish_page_text_tiles_and_japanese_notice(self):
        controller = self.owned_search()
        for body, reason in (
            ('<title>Access denied</title>', 'access_page'),
            ('<p>Unfortunately, bots use DuckDuckGo too.</p>', 'access_text'),
            ('<div class="anomaly-modal__box" data-testid="anomaly-modal-tile-0">自作</div>', 'access_tiles'),
            ('<p>残念ながら、ボットもDuckDuckGoを使用しています。</p><p>この検索がボットにより行われていないことを確認するため、次のチャレンジを完了してください。</p>', 'access_notice'),
        ):
            with self.subTest(reason=reason):
                self.page.set_content(body)
                self.assertFalse(controller.ready(self.page, stage='headless_resume'))
                self.assertEqual(controller.last_readiness['reason'], reason)
                self.assertEqual(self.events[-1][1]['diagnostic']['stage'], 'headless_resume')
                if reason == 'access_tiles':
                    self.assertEqual(controller.last_readiness['visible_tiles'], 1)
                    self.assertEqual(controller.last_readiness['viewport_tiles'], 1)

    def test_url_logs_identify_failed_condition_without_recording_urls_or_search_terms(self):
        controller = self.owned_search()
        for url, field in (
            ('http://duckduckgo.com/?q=Owned+query&ia=images', 'scheme_matches'),
            ('https://example.com/?q=Owned+query&ia=images', 'host_matches'),
            ('https://duckduckgo.com/?q=sensitive_search_phrase&ia=images&token=sensitive_token', 'query_matches'),
            ('https://duckduckgo.com/?q=Owned+query&ia=web', 'image_tab_matches'),
        ):
            with self.subTest(field=field):
                self.page.goto(url)
                self.assertFalse(controller.ready(self.page))
                self.assertEqual(controller.last_readiness['reason'], 'url_mismatch')
                self.assertFalse(controller.last_readiness[field])
        logged = json.dumps(self.events, ensure_ascii=False)
        for private in ('sensitive_search_phrase', 'sensitive_token', 'https://', 'http://', 'Owned query'):
            self.assertNotIn(private, logged)

    def test_safesearch_logs_distinguish_mismatch_unreadable_and_other_error(self):
        from localization import JAPANESE
        controller = self.owned_search()
        self.page.get_by_role('button').evaluate("e => e.innerText = 'セーフサーチ： 無効'")
        self.assertFalse(controller.ready(self.page))
        self.assertEqual(controller.last_readiness['reason'], 'safesearch_mismatch')
        for failure, reason in (
            (ValueError(JAPANESE['log.reason.duckduckgo_safesearch_unreadable']), 'safesearch_unreadable'),
            (RuntimeError('sensitive_exception_details'), 'safesearch_error'),
        ):
            with patch.object(controller, 'original_safesearch', side_effect=failure):
                self.assertFalse(controller.ready(self.page))
                self.assertEqual(controller.last_readiness['reason'], reason)
                self.assertFalse(controller.validating)
        self.assertNotIn('sensitive_exception_details', json.dumps(self.events))

    def test_page_error_closed_page_and_missing_search_are_separate(self):
        controller = self.owned_search()
        with patch.object(controller, 'original_check', side_effect=RuntimeError('sensitive_page_details')):
            self.assertFalse(controller.ready(self.page))
            self.assertEqual(controller.last_readiness['reason'], 'page_error')
        self.page.close()
        self.assertFalse(controller.ready(self.page))
        self.assertEqual(controller.last_readiness['reason'], 'page_closed')
        controller.searches.clear()
        self.assertFalse(controller.ready(self.page))
        self.assertEqual(controller.last_readiness['reason'], 'no_search')
        self.assertNotIn('sensitive_page_details', json.dumps(self.events))

    def test_failed_diagnostic_callback_does_not_change_successful_validation(self):
        controller = self.owned_search()
        controller.emit = MagicMock(side_effect=RuntimeError('fixture log failure'))
        self.assertTrue(controller.ready(self.page))
        self.assertEqual(controller.last_readiness['reason'], 'ready')
        self.assertFalse(controller.validating)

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

    def test_only_duckduckgos_own_no_images_page_changes_the_final_warning(self):
        failure = TimeoutError('image tile timeout')
        def delayed(*args):
            raise failure
            yield
        engine = self.engine(candidates=delayed)
        self.addCleanup(log_text.note_no_images, None)
        self.adapter.headless_access.searches[self.page] = ('site:example.com', 'moderate')
        page = '<div data-testid="zci-images"><h2><span>%s</span></h2></div>'
        japanese = '<b>site:example.com</b>の画像は見つかりませんでした'
        for body, empty in (
            (page % japanese, True),
            (page % 'No images found for <b>site:example.com</b>', True),
            ('<p>読み込み中</p>', False),
            (page % '<b>別の検索</b>の画像は見つかりませんでした', False),
            ('<h2>' + japanese + '</h2>', False),
            ('<div style="display:none">' + page % japanese + '</div>', False),
            (page % japanese + '<figure><figcaption><a href="https://example.com/">自作</a></figcaption></figure>', False),
        ):
            with self.subTest(body=body):
                self.page.set_content(body)
                with self.assertRaises(TimeoutError) as failed:
                    next(engine.duckduckgo_image_candidates(self.page, 8))
                self.assertIs(failed.exception, failure)
                report = {'search_errors': {'duckduckgo': str(failure)}}
                self.assertEqual(log_text.issues(report), [localization.text('search.no_images') if empty
                                                            else 'duckduckgo: image tile timeout'])
                self.assertEqual(report, {'search_errors': {'duckduckgo': 'image tile timeout'}})

    def test_transparent_no_images_messages_keep_the_original_timeout(self):
        failure = TimeoutError('owned image tile timeout')
        def delayed(*args):
            raise failure
            yield
        engine = self.engine(candidates=delayed)
        self.addCleanup(log_text.note_no_images, None)
        self.adapter.headless_access.searches[self.page] = ('Owned', 'moderate')
        for message in ('No images found for Owned', 'Ownedの画像は見つかりませんでした'):
            for style, visible in (('opacity:0', False), ('opacity:0.0', False),
                                   ('visibility:hidden', False), ('visibility:collapse', False),
                                   ('display:none', False), ('opacity:0.5', True)):
                for position in ('heading', 'ancestor'):
                    with self.subTest(message=message, style=style, position=position):
                        heading = '<h2' + (f' style="{style}"' if position == 'heading' else '') + '>' + message + '</h2>'
                        container_style = f' style="{style}"' if position == 'ancestor' else ''
                        self.page.set_content('<div' + container_style + '><section data-testid="zci-images">' +
                                              heading + '</section></div>')
                        with self.assertRaises(TimeoutError) as failed:
                            next(engine.duckduckgo_image_candidates(self.page, 8))
                        self.assertIs(failed.exception, failure)
                        report = {'search_errors': {'duckduckgo': str(failure)}}
                        self.assertEqual(log_text.issues(report), [localization.text('search.no_images') if visible
                                                                  else 'duckduckgo: owned image tile timeout'])
                        self.assertEqual(report, {'search_errors': {'duckduckgo': 'owned image tile timeout'}})

    def test_other_errors_on_a_no_images_page_keep_their_text(self):
        def broken(*args):
            raise RuntimeError('connection lost')
            yield
        engine = self.engine(candidates=broken)
        self.adapter.headless_access.searches[self.page] = ('Owned', 'moderate')
        self.page.set_content('<div data-testid="zci-images"><h2>No images found for Owned</h2></div>')
        with self.assertRaises(RuntimeError):
            next(engine.duckduckgo_image_candidates(self.page, 8))
        self.assertEqual(log_text.issues({'search_errors': {'duckduckgo': 'connection lost'}}),
                         ['duckduckgo: connection lost'])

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
