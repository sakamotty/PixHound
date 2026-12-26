"""Timeouts are simulated; these tests never request external images."""
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

ENGINE = Path(__file__).resolve().parents[1] / 'ImageCollector/Resources/Engine'
sys.path.insert(0, str(ENGINE))
import bridge
import image_download


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.engine = bridge.load_engine()
        self.events = []
        self.activity = lambda *args: self.events.append(args)
        self.policy = image_download.ImageDownloads(self.engine, self.activity, lambda *args, **kwargs: None)
        self.url = 'https://images.example.com/one.jpg'
        self.referer = 'https://article.example.com/story'
        self.open = patch.object(image_download.urllib.request, 'urlopen').start()
        self.sleep = patch.object(self.engine.time, 'sleep').start()
        self.addCleanup(patch.stopall)

    def response(self, *, url=None, content_type='image/jpeg', data=b'photo', error=None):
        response = MagicMock()
        response.url = url or self.url
        response.headers = {'Content-Type': content_type}
        response.read.return_value = data
        response.read.side_effect = error
        response.__enter__.return_value = response
        return response

    def timed_out_image(self, url=None):
        self.open.side_effect = TimeoutError('response timed out')
        with self.assertRaises(TimeoutError):
            self.policy.download(url or self.url, self.referer)

    def test_two_images_trip_host_and_skip_without_a_network_request(self):
        self.timed_out_image()
        self.assertIsNone(self.policy.skipped_reason(self.url))
        self.timed_out_image('https://images.example.com/two.jpg')
        self.assertEqual(self.open.call_count, 4)
        self.assertEqual([item[0] for item in self.events], ['downloading', 'retrying', 'downloading', 'retrying', 'host_skipped'])
        self.assertTrue(all(call.kwargs['timeout'] == 10 for call in self.open.call_args_list))
        self.open.reset_mock()
        with self.assertRaises(image_download.HostSkipped):
            self.policy.download('https://IMAGES.EXAMPLE.COM./three.jpg', self.referer)
        self.open.assert_not_called()
        self.assertIsNone(self.policy.skipped_reason('https://other.example.com/one.jpg'))
        self.assertIsNone(self.policy.skipped_reason('https://child.images.example.com/one.jpg'))
        self.assertIsNone(self.policy.skipped_reason('https://images.example.com.evil.test/one.jpg'))

    def test_successful_retry_and_later_success_clear_the_timeout_streak(self):
        self.timed_out_image()
        self.open.side_effect = [TimeoutError(), self.response()]
        self.assertEqual(self.policy.download(self.url, self.referer), b'photo')
        self.timed_out_image()
        self.assertIsNone(self.policy.skipped_reason(self.url))

    def test_timeout_inside_url_error_and_during_read_count(self):
        self.open.side_effect = urllib.error.URLError(TimeoutError())
        with self.assertRaises(urllib.error.URLError):
            self.policy.download(self.url, self.referer)
        self.open.side_effect = None
        self.open.return_value = self.response(error=TimeoutError())
        with self.assertRaises(TimeoutError):
            self.policy.download(self.url, self.referer)
        self.assertIsNotNone(self.policy.skipped_reason(self.url))

    def test_other_errors_do_not_block_the_host_or_count_as_timeouts(self):
        for error in [urllib.error.URLError('DNS failure'),
                      urllib.error.HTTPError(self.url, 404, 'missing', {}, None),
                      urllib.error.HTTPError(self.url, 503, 'unavailable', {}, None)]:
            with self.subTest(error=error):
                self.policy.timeouts.clear()
                self.timed_out_image()
                self.open.side_effect = error
                with self.assertRaises(urllib.error.URLError):
                    self.policy.download(self.url, self.referer)
                self.timed_out_image()
                self.assertIsNone(self.policy.skipped_reason(self.url))

    def test_mixed_http_failure_and_timeout_does_not_block_host(self):
        self.timed_out_image()
        self.open.side_effect = [urllib.error.HTTPError(self.url, 503, '', {}, None), TimeoutError()]
        with self.assertRaises(TimeoutError):
            self.policy.download(self.url, self.referer)
        self.assertIsNone(self.policy.skipped_reason(self.url))

    def test_host_state_is_not_shared_between_searches(self):
        self.timed_out_image()
        self.timed_out_image()
        fresh = image_download.ImageDownloads(self.engine, self.activity, lambda *args, **kwargs: None)
        self.assertIsNone(fresh.skipped_reason(self.url))

    def test_stop_is_propagated_without_retries_or_host_penalty(self):
        for error in [KeyboardInterrupt(), self.engine.StopRun('stop')]:
            self.open.reset_mock()
            self.open.side_effect = error
            with self.assertRaises(type(error)):
                self.policy.download(self.url, self.referer)
            self.assertEqual(self.open.call_count, 1)
            self.assertIsNone(self.policy.skipped_reason(self.url))

    def test_original_url_mime_size_and_ad_checks_are_preserved(self):
        self.open.return_value = self.response()
        with self.assertRaises(ValueError):
            self.policy.download('http://localhost/private.jpg', self.referer)
        self.open.assert_not_called()
        for response in [self.response(url='http://127.0.0.1/private.jpg'),
                         self.response(content_type='text/html'), self.response(content_type='image/svg+xml'),
                         self.response(url='https://example.com/logo.svg')]:
            self.open.return_value = response
            with self.assertRaises(ValueError):
                self.policy.download(self.url, self.referer)
        self.engine.MAX_BYTES = 4
        self.open.return_value = self.response(data=b'12345')
        with self.assertRaises(ValueError):
            self.policy.download(self.url, self.referer)
        self.open.return_value.read.assert_called_once_with(5)

    def test_request_and_downloaded_bytes_preserve_original_behavior(self):
        data = b'\x00\xfforiginal'
        self.open.return_value = self.response(data=data)
        self.assertEqual(self.policy.download(self.url, self.referer), data)
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, self.url)
        self.assertEqual(request.get_header('Referer'), self.referer)
        self.assertEqual(request.get_header('User-agent'), 'Mozilla/5.0 (person-images)')

    def test_skipped_host_bypasses_source_and_review_in_both_modes(self):
        for mode in ['person', 'general']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                engine = bridge.load_engine()
                events = []
                adapter = bridge.Bridge(engine, mode, emit=lambda event, **payload: events.append((event, payload))).install()
                adapter.downloads.timeouts['images.example.com'] = 2
                adapter.excluded_index = Path(directory) / 'excluded.json'
                candidate = {'image_url': self.url, 'page_url': self.referer, 'title': 'test image', 'discovery': 'same_page'}
                with patch.object(engine, 'load_source_page') as source, patch.object(engine, 'download') as download:
                    result = engine.process_candidate(candidate, 1, SimpleNamespace(min_size=500, name='test'), [],
                                                      None, None, Path(directory), Path(directory) / 'images', rejected=[])
                self.assertEqual(result['status'], 'excluded')
                self.assertIn('images.example.com', result['reason'])
                self.assertNotIn('decision', result)
                source.assert_not_called()
                download.assert_not_called()
                self.assertFalse(adapter.excluded_index.exists())
                self.assertFalse(any(event == 'review' for event, _ in events))
                self.assertTrue(any(event == 'activity' and payload['state'] == 'host_skipped' for event, payload in events))


if __name__ == '__main__':
    unittest.main()
