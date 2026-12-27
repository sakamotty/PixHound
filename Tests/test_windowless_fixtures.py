"""Existing image/retry fixtures must also work under the normal app's embedded-browser mode."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / 'ImageCollector/Resources/Engine'


class WindowlessInputFixtureTests(unittest.TestCase):
    def run_fixture(self, script, root_variable, destination, action):
        with tempfile.TemporaryDirectory(prefix='ic-fixture-entry-') as folder:
            root = Path(folder)
            env = {**os.environ, root_variable: folder, 'IMAGE_COLLECTOR_WINDOWLESS_BROWSER': '1'}
            env.pop('TIMEOUT_PREVIEW_MANUAL', None)
            process = subprocess.Popen([sys.executable, '-B', str(ROOT / 'Tests' / script), str(ENGINE),
                'Owned fixture', '--mode', 'general', '--engine', 'duckduckgo', '--dest', str(root / destination),
                '--cache', str(root / 'cache'), '--count', '1', '--max-candidates', '4', '--page-images', '0',
                '--sibling-pages', '0', '--no-preview'], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True)
            events = queue.Queue()
            reader = threading.Thread(target=lambda: [events.put(line) for line in process.stdout], daemon=True)
            reader.start()
            reviews = 0
            observed = []
            try:
                while True:
                    line = events.get(timeout=15)
                    event = json.loads(line)
                    observed.append(event)
                    if event.get('event') == 'review':
                        reviews += 1
                        process.stdin.write(json.dumps({'id': event['id'], 'action': action}) + '\n')
                        process.stdin.flush()
                    if event.get('event') == 'finished':
                        self.assertEqual(event['exit_code'], 0, observed[-8:])
                        break
                self.assertEqual(process.wait(timeout=5), 0)
                self.assertGreater(reviews, 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
                reader.join(timeout=1)

    def test_duplicate_review_fixture_preserves_real_decisions_with_windowless_entry(self):
        self.run_fixture('duplicate_review_fixture.py', 'DUPLICATE_REVIEW_ROOT', 'Existing image check', 'exclude')

    def test_timeout_fixture_preserves_download_policy_with_windowless_entry(self):
        self.run_fixture('timeout_download_fixture.py', 'TIMEOUT_PREVIEW_ROOT', 'Owned retry test', 'save')


if __name__ == '__main__':
    unittest.main()
