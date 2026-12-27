"""Run the real bridge and duplicate checks with self-owned search/download fixtures."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import unicodedata
from types import ModuleType
from contextlib import nullcontext

sys.path.insert(0, sys.argv[1])
import bridge
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument('--dest', required=True, type=Path)
options, _ = parser.parse_known_args(sys.argv[2:])
root = Path(os.environ['DUPLICATE_REVIEW_ROOT']).resolve()
destination = options.dest.resolve()
assert root in destination.parents, 'Fixtures must stay in the dedicated temporary root'
scenario = {'Existing image check': 'existing', 'Excluded image check': 'excluded', 'Similar candidate check': 'alternative',
            'Larger version check': 'replace'}[unicodedata.normalize('NFC', destination.name)]

def picture(width=600, height=800, fmt='PNG', variant=False):
    image = Image.new('RGB', (width, height), '#a5c5eb')
    draw = ImageDraw.Draw(image)
    draw.rectangle((width // 5, height // 6, width * 3 // 5, height * 4 // 5), fill='#ee7a43')
    draw.ellipse((width // 3, height // 5, width * 4 // 5, height * 2 // 3), fill='#127b51')
    if variant:
        draw.rectangle((width * 4 // 5, 10, width - 10, height // 3), fill='white')
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()

base = picture(1200, 1600)
small = picture(fmt='JPEG')
large = picture(1200, 1600, fmt='JPEG')
alternative = picture(variant=True)
if scenario in {'existing', 'alternative'}:
    old = destination / '過去の保存' / '既存_1200x1600.png'
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(base)
if scenario == 'existing':
    samples = [('完全一致する候補', base), ('サイズ・圧縮違いの候補', small)]
elif scenario == 'replace':
    old = destination / '過去の保存' / '既存_600x800.png'
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(picture())
    samples = [('既存より大きい版', large)]
elif scenario == 'excluded':
    samples = [('最初に除外する画像', picture()), ('除外した画像と同じ大きさの候補', small),
               ('除外した画像の大きい版', large), ('今回保存した画像との完全一致', large)]
else:
    samples = [('一部の模様が異なる候補', alternative), ('今回保存した画像との完全一致', alternative)]
items = [{'title': title, 'image_url': f'https://fixture.example.test/{scenario}/image-{index}.png',
          'page_url': f'https://fixture.example.test/{scenario}/source.html'} for index, (title, _) in enumerate(samples)]
payloads = {item['image_url']: data for item, (_, data) in zip(items, samples)}
(root / f'{scenario}-expected.json').write_text(json.dumps({
    'scenario': scenario, 'candidate_hashes': [hashlib.sha256(data).hexdigest() for _, data in samples],
    'existing_hash': hashlib.sha256(base).hexdigest(), 'titles': [title for title, _ in samples]}, ensure_ascii=False))

class Page:
    url = 'https://fixture.example.test/source.html'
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

# Only external search/page/download inputs are fixtures. Duplicate checks, scans,
# comparison image generation, bridge events and user answers remain production code.
package, api = ModuleType('playwright'), ModuleType('playwright.sync_api')
api.sync_playwright = Playwright
sys.modules['playwright'], sys.modules['playwright.sync_api'] = package, api
original_load = bridge.load_engine

def load(**options):
    engine = original_load(**options)
    engine.prepare_image_search = lambda *args, **kwargs: 'fixture-off'
    engine.duckduckgo_image_candidates = lambda *args: iter(items)
    engine.load_source_page = lambda *args, **kwargs: {
        'final_url': items[0]['page_url'], 'metadata': {
            'title': '自作の検証用画像', 'images': [
                {'urls': [item['image_url']], 'description': '青い背景・オレンジの四角・緑の楕円（検証用）'} for item in items]}}
    engine.download = lambda url, *args: payloads[url]
    return engine

# These fixtures replace the external browser/search boundary, not image or duplicate decisions.
bridge.dedicated_chrome_launch = lambda **options: nullcontext()
bridge.headless_search.install = lambda *args, **options: None
bridge.load_engine = load
raise SystemExit(bridge.main(sys.argv[2:]))
