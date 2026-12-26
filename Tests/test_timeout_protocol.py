"""Run the real timeout policy through JSON pipes, without network access."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / 'ImageCollector/Resources/Engine'


class TimeoutProtocolTests(unittest.TestCase):
    def test_slow_host_is_skipped_and_another_host_reaches_review(self):
        for language in ['ja', 'en']:
            with self.subTest(language=language), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                task = subprocess.Popen([
                    sys.executable, '-B', '-u', str(ROOT / 'Tests/timeout_download_fixture.py'), str(ENGINE),
                    '--mode', 'general', 'Preview', '--engine', 'duckduckgo', '--dest', str(root / 'images'),
                    '--cache', str(root / 'cache'), '--no-preview', '--page-images', '0'],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    env={**os.environ, 'TIMEOUT_PREVIEW_ROOT': str(root), 'IMAGE_COLLECTOR_LANGUAGE': language})
                events = []
                try:
                    for line in task.stdout:
                        event = json.loads(line)
                        events.append(event)
                        if event['event'] == 'review':
                            task.stdin.write(json.dumps({'id': event['id'], 'action': 'exclude'}) + '\n')
                            task.stdin.flush()
                    self.assertEqual(task.wait(timeout=10), 0, task.stderr.read())
                finally:
                    if task.poll() is None:
                        task.kill()
                        task.wait()
                    for stream in [task.stdin, task.stdout, task.stderr]:
                        stream.close()
                self.assertEqual((root / 'request').read_text(), '5')
                results = [e for e in events if e['event'] == 'result']
                self.assertEqual(len(results), 4)
                self.assertTrue(all('timeout' in e['reason'] for e in results[:2]))
                self.assertIn('slow.example.test', results[2]['reason'])
                self.assertEqual(results[-1]['decision'], 'exclude')
                self.assertEqual(sum(e['event'] == 'review' for e in events), 1)
                activities = [e for e in events if e['event'] == 'activity']
                self.assertEqual(sum(e['state'] == 'retrying' for e in activities), 2)
                skipped = [e for e in activities if e['state'] == 'host_skipped']
                self.assertTrue(skipped)
                self.assertIn('slow.example.test', skipped[0]['detail'])
                self.assertEqual(skipped[0]['message'], '応答しない画像配信先をスキップしました' if language == 'ja'
                                 else 'Skipped an unresponsive image host')
                self.assertTrue(any(e['state'] == 'downloading' and 'photos.example.test' in e['detail'] for e in activities))
                excluded = next((root / 'cache/indexes').glob('*.excluded.json'))
                self.assertEqual([item['image_url'] for item in json.loads(excluded.read_text())],
                                 ['https://photos.example.test/image.png'])
                self.assertTrue(events[-1]['report']['complete'])
