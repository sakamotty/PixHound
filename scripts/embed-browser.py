"""Rebrand, package and sign a pinned Electron runtime inside the macOS app at build time."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def sign(path):
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none',
                    '--preserve-metadata=entitlements', '--generate-entitlement-der', str(path)],
                   check=True, capture_output=True)


def verify(path):
    return subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(path)],
                          capture_output=True).returncode == 0


def main():
    executable, architecture = Path(sys.argv[1]), sys.argv[2]
    source = executable.parents[3]
    resources = Path(os.environ['TARGET_BUILD_DIR']) / os.environ['UNLOCALIZED_RESOURCES_FOLDER_PATH']
    frameworks = resources.parent / 'Frameworks'
    target = frameworks / 'Browser.app'
    identity = os.environ['PRODUCT_BUNDLE_IDENTIFIER'] + '.browser'
    display = os.environ['APP_DISPLAY_NAME'] + ' Browser'
    version = (source / 'version').read_text().strip()
    archive_hash = (source / '.stamp').read_text().strip()
    inputs = b''.join((ROOT / name).read_bytes() for name in (
        'scripts/embed-browser.py', 'scripts/browser-runtime.sh', 'scripts/browser-runtime.env',
        'ImageCollector/Resources/Engine/windowless_host.js'))
    stamp = hashlib.sha256(inputs + json.dumps([architecture, identity, display, archive_hash]).encode()).hexdigest()
    record = resources / 'BrowserRuntime.json'
    try:
        cached = json.loads(record.read_text())
    except (OSError, ValueError):
        cached = {}
    if not isinstance(cached, dict):
        cached = {}
    frameworks.mkdir(parents=True, exist_ok=True)
    # Remove residues of the earlier in-bundle staging scheme, including interrupted builds.
    for residue in frameworks.glob('.browser-build-*'):
        if residue.is_dir() and not residue.is_symlink():
            shutil.rmtree(residue)
        else:
            residue.unlink()
    if cached.get('stamp') != stamp or not (target / 'Contents/MacOS/Electron').is_file() or not verify(target):
        # Alongside the outer app: outside its signature, on the destination filesystem
        # even when OBJROOT/TARGET_TEMP_DIR are on another volume.
        staging = Path(os.environ['TARGET_BUILD_DIR'])
        staging.mkdir(parents=True, exist_ok=True)
        prefix = 'browser-build-' + hashlib.sha256(identity.encode()).hexdigest()[:12] + '-'
        for residue in staging.glob(prefix + '*'):
            if residue.is_dir() and not residue.is_symlink():
                shutil.rmtree(residue)
            else:
                residue.unlink()
        with tempfile.TemporaryDirectory(prefix=prefix, dir=staging) as folder:
            app = Path(folder) / 'Browser.app'
            subprocess.run(['/usr/bin/ditto', str(source / 'Electron.app'), str(app)], check=True)
            # Packaged entry, rather than Electron's development/default application.
            default = app / 'Contents/Resources/default_app.asar'
            default.unlink(missing_ok=True)
            packaged = app / 'Contents/Resources/app'
            packaged.mkdir(parents=True, exist_ok=True)
            (packaged / 'package.json').write_text(json.dumps({
                'name': 'image-collector-browser', 'productName': display, 'version': version, 'main': 'main.js'
            }) + '\n')
            shutil.copyfile(ROOT / 'ImageCollector/Resources/Engine/windowless_host.js', packaged / 'main.js')
            bundles = [app, *sorted((app / 'Contents/Frameworks').glob('*.app'))]
            for index, bundle in enumerate(bundles):
                info_path = bundle / 'Contents/Info.plist'
                info = plistlib.loads(info_path.read_bytes())
                suffix = '' if index == 0 else '.helper.' + str(index)
                info['CFBundleIdentifier'] = identity + suffix
                info['CFBundleDisplayName'] = display if index == 0 else display + ' Helper ' + str(index)
                info['CFBundleName'] = info['CFBundleDisplayName']
                info['LSUIElement'] = True
                info.pop('CFBundleURLTypes', None)
                info.pop('CFBundleDocumentTypes', None)
                info_path.write_bytes(plistlib.dumps(info))
            signed = 0
            for path in sorted(app.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                if not path.is_file() or path.is_symlink():
                    continue
                with path.open('rb') as handle:
                    magic = handle.read(4)
                if magic in (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xfe\xed\xfa\xce',
                             b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca', b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca'):
                    sign(path)
                    signed += 1
            nested = [p for p in app.rglob('*') if not p.is_symlink() and p.suffix in ('.app', '.framework')]
            for bundle in sorted(nested, key=lambda p: len(p.parts), reverse=True):
                sign(bundle)
            sign(app)
            if not verify(app):
                raise RuntimeError('Embedded browser signature validation failed')
            if app.stat().st_dev != frameworks.stat().st_dev:
                raise RuntimeError('Browser staging must share the destination filesystem')
            if target.exists():
                shutil.rmtree(target)
            app.rename(target)
            record.write_text(json.dumps({'version': version, 'architecture': architecture, 'bundle_identifier': identity,
                                          'source_sha256': archive_hash, 'signed_files': signed, 'stamp': stamp}, indent=2) + '\n')
    licenses = resources / 'Licenses/Browser'
    licenses.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / 'LICENSE', licenses / 'LICENSE.txt')
    shutil.copyfile(source / 'LICENSES.chromium.html', licenses / 'LICENSES.chromium.html')
    (licenses / 'README.txt').write_text(
        f'Electron {version} ({architecture})\nSource: https://github.com/electron/electron\n'
        f'Corresponding source and build/dependency revisions: https://github.com/electron/electron/tree/v{version}\n'
        f'Chromium/FFmpeg dependency revisions: https://github.com/electron/electron/blob/v{version}/DEPS\n'
        'FFmpeg upstream source: https://chromium.googlesource.com/chromium/third_party/ffmpeg/\n'
        f'Official distribution SHA256: {archive_hash}\n\n'
        'Electron: MIT; full text in LICENSE.txt.\n'
        'Chromium, Node.js and other bundled components: see LICENSES.chromium.html.\n')
    index = resources / 'Licenses/README.txt'
    notice = '\nEmbedded browser runtime and its dependencies: see Browser/README.txt\n'
    text = index.read_text() if index.exists() else ''
    if notice not in text:
        index.write_text(text + notice)


if __name__ == '__main__':
    main()
