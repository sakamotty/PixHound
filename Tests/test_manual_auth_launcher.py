from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin', 'macOS test app launcher')
class ManualAuthLauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = self.root / 'Fixture App.app'
        executable = self.app / 'Contents/MacOS/Fixture Runner'
        executable.parent.mkdir(parents=True)
        executable.write_text('#!/bin/bash\nset -euo pipefail\nprintf "%s\\n" "$IMAGE_COLLECTOR_CACHE" "$IMAGE_COLLECTOR_HIDDEN_BROWSER"\n')
        executable.chmod(0o755)
        self.info = {'CFBundleIdentifier': 'test.imagecollector.public.manual-auth',
                     'CFBundleExecutable': executable.name,
                     'ImageCollectorCacheDirectory': str(self.root / 'Temporary Cache')}
        self.write_info()
        self.launcher = self.root / 'launch manual auth.sh'
        subprocess.run(['/bin/bash', str(ROOT / 'scripts/write-manual-auth-launcher.sh'), str(self.launcher),
                        str(self.app), self.info['CFBundleIdentifier'], self.info['ImageCollectorCacheDirectory']], check=True)

    def write_info(self):
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(self.info))

    def test_launcher_passes_hidden_mode_and_temporary_cache_with_spaces(self):
        result = subprocess.run([str(self.launcher)], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), [self.info['ImageCollectorCacheDirectory'], '1'])

    def test_stale_launcher_refuses_replaced_identity_or_cache(self):
        for key, replacement in [('CFBundleIdentifier', 'test.imagecollector.public.live'),
                                 ('ImageCollectorCacheDirectory', str(self.root / 'Other Cache'))]:
            with self.subTest(key=key):
                original = self.info[key]
                self.info[key] = replacement
                self.write_info()
                result = subprocess.run([str(self.launcher)], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                self.assertIn('test app changed', result.stderr)
                self.info[key] = original

    def test_launcher_refuses_missing_app(self):
        (self.app / 'Contents/Info.plist').unlink()
        result = subprocess.run([str(self.launcher)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')

    def test_windowless_launcher_passes_its_runtime_and_refuses_a_missing_one(self):
        executable = self.app / 'Contents/MacOS/Fixture Runner'
        executable.write_text('#!/bin/bash\nset -euo pipefail\nprintf "%s\\n" "$IMAGE_COLLECTOR_CACHE" "$IMAGE_COLLECTOR_WINDOWLESS_BROWSER" "$IMAGE_COLLECTOR_BROWSER_EXECUTABLE"\n')
        runtime = self.root / 'Owned Browser'
        runtime.write_text('#!/bin/bash\nexit 0\n')
        runtime.chmod(0o755)
        subprocess.run(['/bin/bash', str(ROOT / 'scripts/write-manual-auth-launcher.sh'), str(self.launcher),
                        str(self.app), self.info['CFBundleIdentifier'], self.info['ImageCollectorCacheDirectory'], str(runtime)], check=True)
        result = subprocess.run([str(self.launcher)], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), [self.info['ImageCollectorCacheDirectory'], '1', str(runtime)])
        runtime.unlink()
        result = subprocess.run([str(self.launcher)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
