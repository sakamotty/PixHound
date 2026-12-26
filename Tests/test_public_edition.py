"""Exercise the public launch boundary with real JSON pipes and self-owned fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_protocol import FIXTURE

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / 'ImageCollector/Resources/Engine'


class PublicEditionTests(unittest.TestCase):
    def test_default_and_explicit_search_use_only_ddg_in_both_modes(self):
        for mode in ['person', 'general']:
            for selection in [[], ['--engine', 'duckduckgo']]:
                with self.subTest(mode=mode, selection=selection), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    fixture = root / 'fixture.py'
                    fixture.write_text(FIXTURE.replace(
                        'engine.prepare_image_search = lambda *args, **kwargs: "fixture-off"',
                        '''def prepare(page, source, *args, **kwargs):
        assert source == 'duckduckgo', source
        return 'fixture-off'
    def google(*args, **kwargs):
        raise AssertionError('Google must never be called')
    engine.prepare_image_search = prepare
    engine.image_candidates = google'''))
                    task = subprocess.Popen([
                        sys.executable, '-B', '-u', str(fixture), str(ENGINE), '--mode', mode, '公園',
                        *selection, '--cache', str(root / 'cache'), '--dest', str(root / 'images'),
                        '--no-preview', '--page-images', '0'], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    try:
                        events = []
                        for line in task.stdout:
                            event = json.loads(line)
                            events.append(event)
                            if event['event'] == 'review':
                                task.stdin.write(json.dumps({'id': event['id'], 'action': 'exclude'}) + '\n')
                                task.stdin.flush()
                        self.assertEqual(task.wait(timeout=10), 0, task.stderr.read())
                        self.assertGreaterEqual(len([e for e in events if e['event'] == 'review']), 1)
                        report = next(e['report'] for e in events if e['event'] == 'finished')
                        self.assertEqual(report['engines'], ['duckduckgo'])
                    finally:
                        if task.poll() is None:
                            task.kill(); task.wait()
                        for stream in [task.stdin, task.stdout, task.stderr]: stream.close()

    def test_google_and_both_are_rejected_before_browser_launch(self):
        for args in [['--engine', 'google'], ['--engine=both'], ['--engine', 'google', '--engine', 'duckduckgo']]:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                code, output = self.rejected([
                    'test', *args, '--cache', str(root / 'cache'), '--dest', str(root / 'images')])
                self.assertEqual(code, 2, output)
                self.assertIn('invalid choice', output)
                self.assertFalse((root / 'cache').exists())
                self.assertFalse((root / 'images').exists())

    def test_direct_adapter_requires_an_explicit_cache(self):
        code, output = self.rejected(['test'])
        self.assertEqual(code, 2, output)
        self.assertIn('--cache', output)

    @staticmethod
    def rejected(arguments):
        # Keep the answer pipe open: EOF requests cancellation independently of argument validation.
        with subprocess.Popen([sys.executable, '-B', str(ENGINE / 'bridge.py'), *arguments],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as task:
            try:
                code = task.wait(timeout=10)
                return code, task.stdout.read() + task.stderr.read()
            finally:
                if task.poll() is None:
                    task.kill(); task.wait()

    def test_public_identity_is_separate_from_private_and_resources_are_reference_only(self):
        settings = (ROOT / 'Configuration/Branding.xcconfig').read_text()
        self.assertIn('APP_DISPLAY_NAME = PixHound\n', settings)
        self.assertIn('APP_BUNDLE_IDENTIFIER = local.PixHound.Public\n', settings)
        self.assertIn('APP_CACHE_DIRECTORY = PixHound-Public\n', settings)
        runtime = (ENGINE / 'runtime.sh').read_text()
        self.assertIn('/Library/Caches/PixHound-Public', runtime)
        self.assertNotIn('PIXHOUND_CACHE', runtime)
        self.assertNotIn('PIXHOUND_PYTHON', runtime)


if __name__ == '__main__':
    unittest.main()
