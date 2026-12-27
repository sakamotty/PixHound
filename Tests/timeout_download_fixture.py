"""Real bridge and download policy with simulated timeouts; no external requests.

For a manual preview, set TIMEOUT_PREVIEW_ROOT to an isolated temporary folder.
While a request waits, write 'continue' there to release it. Without
TIMEOUT_PREVIEW_MANUAL=1, all responses are immediate for protocol tests.
"""
import argparse
import io
import os
from pathlib import Path
import sys
import time
from types import ModuleType
from contextlib import nullcontext

sys.path.insert(0, sys.argv[1])
import bridge
import image_download
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument('--dest', required=True, type=Path)
options, _ = parser.parse_known_args(sys.argv[2:])
root = Path(os.environ['TIMEOUT_PREVIEW_ROOT']).resolve()
assert root in options.dest.resolve().parents, 'Use only the temporary fixture destination'
manual = os.environ.get('TIMEOUT_PREVIEW_MANUAL') == '1'
root.mkdir(parents=True, exist_ok=True)

image = Image.new('RGB', (800, 600), '#a5c5eb')
ImageDraw.Draw(image).ellipse((120, 100, 640, 500), fill='#127b51')
encoded = io.BytesIO()
image.save(encoded, format='PNG')
items = [{'title': '応答しない配信先の検証', 'image_url': f'https://slow.example.test/image-{i}.png',
          'page_url': 'https://source.example.test/story'} for i in range(3)]
items += [{'title': 'ほかの配信先の検証', 'image_url': 'https://photos.example.test/image.png',
           'page_url': 'https://source.example.test/story'}]


class Page:
    url = 'https://source.example.test/story'
    def __init__(self, context): self.context = context
    def is_closed(self): return False
    def bring_to_front(self): pass
    def close(self): pass


class Context:
    def __init__(self): self.pages = [Page(self)]
    def new_page(self): return Page(self)
    def close(self): pass
    def set_default_timeout(self, value): pass


class Playwright:
    def __init__(self): self.chromium = self
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def launch_persistent_context(self, *args, **kwargs): return Context()


class Response:
    headers = {'Content-Type': 'image/png'}
    url = items[-1]['image_url']
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, limit): return encoded.getvalue()[:limit]


calls = 0

def open_image(request, timeout):
    global calls
    calls += 1
    (root / 'request').write_text(str(calls))
    if manual:
        marker = root / 'continue'
        while not marker.exists():
            time.sleep(0.1)
        marker.unlink()
    if image_download.ImageDownloads.host(request.full_url) == 'slow.example.test':
        raise TimeoutError('simulated response timeout')
    return Response()


package, api = ModuleType('playwright'), ModuleType('playwright.sync_api')
api.sync_playwright = Playwright
sys.modules['playwright'], sys.modules['playwright.sync_api'] = package, api
image_download.urllib.request.urlopen = open_image
original_load = bridge.load_engine


def load(**options):
    engine = original_load(**options)
    engine.prepare_image_search = lambda *args, **kwargs: 'fixture-off'
    engine.duckduckgo_image_candidates = lambda *args: iter(items)
    engine.load_source_page = lambda *args, **kwargs: {
        'final_url': items[0]['page_url'], 'metadata': {
            'title': '待機表示の検証', 'images': [
                {'urls': [item['image_url']], 'description': '自作の検証用画像'} for item in items]}}
    engine.person_presence = lambda *args: {'detected': True, 'method': 'fixture'}
    return engine


# These fixtures replace the external browser/search boundary, not image or duplicate decisions.
bridge.dedicated_chrome_launch = lambda **options: nullcontext()
bridge.headless_search.install = lambda *args, **options: None
bridge.load_engine = load
raise SystemExit(bridge.main(sys.argv[2:]))
