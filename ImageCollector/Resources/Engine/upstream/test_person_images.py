import io
import base64
import html
import json
import os
import random
import shlex
import shutil
import sys
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

from PIL import Image, ImageDraw, ImageEnhance
# 配布するシェル内のPython本体を読み、別の実装コピーを作らずにテストする。
SCRIPT = Path(__file__).with_name("person-images.sh")
BEGIN = "read -r -d '' task_code <<'PERSON_IMAGES_PYTHON' || true\n"
END = "\nPERSON_IMAGES_PYTHON\n"
CODE = SCRIPT.read_text().split(BEGIN, 1)[1].split(END, 1)[0]
app = ModuleType("person_images")
exec(compile(CODE, str(SCRIPT), "exec"), app.__dict__)


def picture(width=480, height=640, fmt="PNG", variant=False):
    image = Image.new("RGB", (width, height), "#a5c5eb")
    draw = ImageDraw.Draw(image)
    draw.rectangle((width // 5, height // 6, width * 3 // 5, height * 4 // 5), fill="#ee7a43")
    draw.ellipse((width // 3, height // 5, width * 4 // 5, height * 2 // 3), fill="#127b51")
    if variant:
        draw.rectangle((width * 4 // 5, 10, width - 10, height // 3), fill="white")
    output = io.BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


class Page:
    url = "https://example.com/source"
    def __init__(self, dimensions=(480, 640)):
        self.dimensions = dimensions
        self.context = SimpleNamespace(new_page=lambda: Page())
    def close(self):
        pass
    def wait_for_function(self, *args, **kwargs):
        pass
    def locator(self, *args, **kwargs):
        return SimpleNamespace(first=SimpleNamespace(evaluate=lambda expression: {"width": self.dimensions[0], "height": self.dimensions[1]}))
    def evaluate(self, *args, **kwargs):
        return {"title": "人物名の写真", "images": [{"urls": ["https://example.com/photo.png"], "description": "人物名"}]}
    def goto(self, *args, **kwargs):
        self.url = args[0]
        return SimpleNamespace(status=200, headers={"content-type": "image/png"})
    def title(self):
        return "Public image source"
    def bring_to_front(self):
        pass


class ImagesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.work = self.base / "work"
        self.work.mkdir()
        self.output = self.base / "person" / "検索追加_2026-12-10"
        self.options = SimpleNamespace(name="人物名", terminal=True, min_size=400)
        self.candidate = {"title": "source", "image_url": "https://example.com/photo.png", "page_url": "https://example.com/source"}
        detector = patch.object(app, "person_presence", return_value={"detected": True, "method": "test"})
        self.presence = detector.start()
        self.addCleanup(detector.stop)

    def tearDown(self):
        self.temp.cleanup()

    def process(self, data, answers, records=None):
        try:
            with Image.open(io.BytesIO(data)) as image:
                dimensions = image.size
        except OSError:
            dimensions = (480, 640)
        with patch.object(app, "ask", side_effect=answers) as ask, patch.object(app, "download", return_value=data) as download, patch.object(app.subprocess, "run"):
            result = app.process_candidate(self.candidate, 1, self.options, records if records is not None else [], Page(), Page(dimensions), self.work, self.output)
        return result, ask, download

    def test_identity_n_never_saves_after_duplicate_preflight(self):
        result, ask, download = self.process(picture(), [False])
        self.assertEqual(result["status"], "excluded")
        download.assert_called_once()
        ask.assert_called_once()
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_both_dimensions_required(self):
        result, ask, download = self.process(picture(800, 399), [True])
        ask.assert_not_called()
        download.assert_called_once()
        self.assertEqual(result["status"], "excluded")
        self.assertIn("サイズ不足", result["reason"])
        self.assertFalse(self.output.exists())

    def test_image_exactly_at_minimum_can_reach_confirmation(self):
        result, ask, download = self.process(picture(400, 400), [False])
        ask.assert_called_once()
        download.assert_called_once()
        self.assertEqual((result["width"], result["height"]), (400, 400))

    def test_corrupt_image_never_opens_browser_or_asks(self):
        image_page = Page()
        with patch.object(app, "download", return_value=b"not an image"), patch.object(image_page, "goto") as goto, patch.object(app, "ask") as ask:
            with self.assertRaises(OSError):
                app.process_candidate(self.candidate, 1, self.options, [], Page(), image_page, self.work, self.output)
        goto.assert_not_called()
        ask.assert_not_called()
        self.presence.assert_not_called()

    def test_small_download_is_excluded_before_browser_display(self):
        image_page = Page()
        with patch.object(app, "download", return_value=picture(399, 800)), patch.object(image_page, "goto") as goto, patch.object(app, "ask") as ask:
            result = app.process_candidate(self.candidate, 1, self.options, [], Page(), image_page, self.work, self.output)
        self.assertEqual(result["status"], "excluded")
        goto.assert_not_called()
        ask.assert_not_called()
        self.presence.assert_not_called()

    def test_svg_url_skips_source_fetch_download_and_display(self):
        for url in ("https://example.com/icon.svg", "https://example.com/photo.SVG?x=1", "https://example.com/file?format=svg"):
            with self.subTest(url=url), patch.object(app, "load_source_page") as source, patch.object(app, "download") as download, patch.object(app, "ask") as ask:
                result = app.process_candidate({**self.candidate, "image_url": url}, 1, self.options, [], Page(), Page(), self.work, self.output)
            self.assertEqual(result["status"], "excluded")
            source.assert_not_called()
            download.assert_not_called()
            ask.assert_not_called()

    def test_no_person_is_excluded_before_display_and_confirmation(self):
        self.presence.return_value = {"detected": False, "method": "test"}
        image_page = Page()
        with patch.object(app, "download", return_value=picture()), patch.object(image_page, "goto") as goto, patch.object(app, "ask") as ask:
            result = app.process_candidate(self.candidate, 1, self.options, [], Page(), image_page, self.work, self.output)
        self.assertEqual(result["status"], "excluded")
        self.assertFalse(result["person_presence"]["detected"])
        goto.assert_not_called()
        ask.assert_not_called()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_person_detection_error_cleans_temporary_image_without_confirming(self):
        self.presence.side_effect = app.PersonDetectionError("人物検出を実行できません")
        with patch.object(app, "download", return_value=picture()), patch.object(app, "ask") as ask:
            with self.assertRaises(app.PersonDetectionError):
                app.process_candidate(self.candidate, 1, self.options, [], Page(), Page(), self.work, self.output)
        ask.assert_not_called()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_missing_name_evidence_skips_image_and_confirmation(self):
        source, image = Page(), Page()
        with patch.object(source, "evaluate", return_value={"title": "別の記事", "images": []}), patch.object(image, "goto") as image_goto, patch.object(app, "ask") as ask, patch.object(app, "download") as download:
            result = app.process_candidate(self.candidate, 1, self.options, [], source, image, self.work, self.output)
        self.assertEqual(result["status"], "excluded")
        self.assertFalse(result["name_match"]["matched"])
        image_goto.assert_not_called()
        ask.assert_not_called()
        download.assert_not_called()

    def test_real_format_and_original_bytes_preserved(self):
        data = picture(fmt="WEBP")
        result, _, _ = self.process(data, [True])
        path = Path(result["path"])
        self.assertEqual(path.suffix, ".webp")
        self.assertEqual(path.read_bytes(), data)
        self.assertNotIn("fingerprints", result)
        json.dumps(result)  # 内部の画像特徴バイト列を実行記録へ混ぜない。

    def test_append_never_overwrites(self):
        data = picture()
        info = app.inspect_image(data)
        first = app.save_exclusive(data, info, self.output, "人物名")
        second = app.save_exclusive(data, info, self.output, "人物名")
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), data)
        self.assertIn("_02_", second.name)

    def test_recursive_exact_duplicate(self):
        old = self.base / "person" / "older" / "old.png"
        old.parent.mkdir(parents=True)
        old.write_bytes(picture())
        records, _ = app.scan_existing(self.base / "person")
        result, ask, download = self.process(picture(), [], records)
        ask.assert_not_called()
        download.assert_called_once()
        self.assertEqual(result["status"], "excluded")
        self.assertIn("SHA256", result["reason"])
        self.assertEqual(result["matches"], [str(old)])
        self.assertFalse(self.output.exists())

    def test_duplicate_of_image_saved_this_run_skips_confirmation(self):
        records = []
        first, _, _ = self.process(picture(), [True], records)
        second, ask, _ = self.process(picture(), [], records)
        self.assertEqual(first["status"], "saved")
        self.assertEqual(second["status"], "excluded")
        ask.assert_not_called()
        self.assertEqual(second["matches"], [first["path"]])
        self.assertEqual(len(list(self.output.iterdir())), 1)

    def test_saved_bytes_are_the_bytes_checked_before_confirmation(self):
        data = picture(fmt="WEBP")
        with patch.object(app, "download", return_value=data) as download, patch.object(app.subprocess, "run"):
            def accept(question, **kwargs):
                download.assert_called_once()
                self.assertIn("重複チェック済み", question)
                return True
            with patch.object(app, "ask", side_effect=accept):
                result = app.process_candidate(self.candidate, 1, self.options, [], Page(), Page(), self.work, self.output)
        self.assertEqual(Path(result["path"]).read_bytes(), data)
        download.assert_called_once()

    def test_resize_compression_duplicate_requires_visual_confirmation(self):
        old = self.base / "old.png"
        old.write_bytes(picture(960, 1280))
        records = [{**app.inspect_image(old.read_bytes()), "path": str(old)}]
        result, ask, _ = self.process(picture(fmt="JPEG"), [False], records)
        self.assertEqual(ask.call_count, 1)
        self.assertIn("同じ写真", ask.call_args.args[0])
        self.assertEqual(result["status"], "excluded")
        self.assertEqual(result["decision"], "exclude")
        json.dumps(result)

    def test_similar_but_different_photo_can_be_saved(self):
        old = self.base / "old.png"
        old.write_bytes(picture(960, 1280))
        records = [{**app.inspect_image(old.read_bytes()), "path": str(old)}]
        result, ask, download = self.process(picture(variant=True), [True], records)
        self.assertEqual(ask.call_count, 1)
        self.assertIn("同じ写真", ask.call_args.args[0])
        self.assertIn("本人の写真", ask.call_args.args[0])
        download.assert_called_once()
        self.assertEqual(result["status"], "saved")

    def test_comparison_stays_in_chrome_without_opening_external_app(self):
        old = self.base / "old.png"
        old.write_bytes(picture(960, 1280))
        records = [{**app.inspect_image(old.read_bytes()), "path": str(old)}]
        image_page = MagicMock()
        comparison_page = MagicMock()
        image_page.context.new_page.return_value = comparison_page
        with patch.object(app, "ask", side_effect=[True]) as ask, patch.object(app, "download", return_value=picture(variant=True)), patch.object(app.subprocess, "run") as external:
            result = app.process_candidate(self.candidate, 1, self.options, records, Page(), image_page, self.work, self.output)
        self.assertEqual(result["status"], "saved")
        # 候補の原寸は元のタブに、比較表は別タブに表示する。
        image_page.goto.assert_called_once_with((self.work / "review_001.html").resolve().as_uri(), wait_until="domcontentloaded")
        comparison_page.goto.assert_called_once_with((self.work / "compare_001.html").resolve().as_uri(), wait_until="domcontentloaded")
        self.assertFalse((self.work / "review_001.html").exists())
        self.assertFalse((self.work / "compare_001.html").exists())
        comparison_page.close.assert_called_once()
        self.assertIs(ask.call_args_list[0].kwargs["page"], comparison_page)
        ask.assert_called_once()
        external.assert_not_called()

    def run_with_rejected(self, data, answers, rejected, number=1):
        image_page = Page()
        with patch.object(app, "ask", side_effect=answers) as ask, patch.object(app, "download", return_value=data):
            result = app.process_candidate(self.candidate, number, self.options, [], Page(), image_page, self.work, self.output, rejected=rejected)
        return result, ask

    def test_smaller_or_same_version_of_excluded_photo_is_skipped_without_asking(self):
        rejected = []
        first, ask = self.run_with_rejected(picture(960, 1280), [False], rejected)
        self.assertEqual(first["decision"], "exclude")
        ask.assert_called_once()
        self.assertEqual(len(rejected), 1)
        self.assertTrue(Path(rejected[0]["path"]).exists())
        for data in (picture(480, 640, fmt="JPEG"), picture(960, 1280)):
            with self.subTest(size=len(data)):
                result, ask = self.run_with_rejected(data, [], rejected, number=2)
                ask.assert_not_called()
                self.assertEqual(result["status"], "excluded")
                self.assertIn("今回除外した画像と同じ写真", result["reason"])
                self.assertEqual(result["rejected_matches"], [self.candidate["image_url"]])
        self.presence.assert_called_once()
        self.assertFalse(self.output.exists())

    def test_larger_version_of_excluded_photo_is_asked_again_with_comparison(self):
        rejected = []
        self.run_with_rejected(picture(480, 640), [False], rejected)
        image_page = MagicMock()
        comparison_page = MagicMock()
        image_page.context.new_page.return_value = comparison_page
        with patch.object(app, "ask", side_effect=[True]) as ask, patch.object(app, "download", return_value=picture(960, 1280, fmt="JPEG")), \
                patch.object(app, "comparison", wraps=app.comparison) as sheet:
            result = app.process_candidate(self.candidate, 2, self.options, [], Page(), image_page, self.work, self.output, rejected=rejected)
        self.assertEqual(result["status"], "saved")
        self.assertIn("大きい版", ask.call_args.args[0])
        self.assertIs(ask.call_args.kwargs["page"], comparison_page)
        self.assertEqual([item["label"] for item in sheet.call_args.args[1]], ["EXCLUDED 1"])
        self.assertEqual(result["similar_matches"], [])

    def test_different_photo_is_not_affected_by_excluded_one(self):
        rejected = []
        self.run_with_rejected(picture(960, 1280), [False], rejected)
        other = Image.new("RGB", (960, 1280), "#203040")
        ImageDraw.Draw(other).ellipse((100, 100, 800, 1100), fill="#e0c090")
        buffer = io.BytesIO()
        other.save(buffer, format="PNG")
        result, ask = self.run_with_rejected(buffer.getvalue(), [False], rejected, number=2)
        ask.assert_called_once()
        self.assertNotIn("大きい版", ask.call_args.args[0])
        self.assertNotIn("rejected_matches", result)
        self.assertEqual(len(rejected), 2)

    def test_non_image_rejected(self):
        with self.assertRaises(Exception):
            self.process(b"<html>Login required</html>", [True])
        self.assertFalse(self.output.exists())

    def test_name_alias_folder_and_ambiguity(self):
        root = self.base / "root"
        first = root / "カ行" / "人物名（旧名）"
        first.mkdir(parents=True)
        self.assertEqual(app.target_folder(root, "人物名", None), first)
        second = root / "人物名"
        second.mkdir()
        with self.assertRaisesRegex(ValueError, "複数"):
            app.target_folder(root, "人物名", None)

    def test_image_and_page_url_are_decoded_once(self):
        image = "https://example.com/画像.png?quality=85%2C65&x=1"
        pair = app.google_pair("https://google.com/imgres?" + urlencode({"imgurl": image, "imgrefurl": self.candidate["page_url"]}))
        self.assertEqual(pair["image_url"], image)
        self.assertIsNone(app.google_pair("https://google.com/imgres?imgurl=file:///secret&imgrefurl=https://example.com"))

    def test_saved_url_skip_is_validated_against_existing_file(self):
        info = app.inspect_image(picture())
        index = self.base / "index.json"
        result = {**self.candidate, **info, "path": str(self.base / "existing.png")}
        app.remember_saved(index, result)
        records = [{**info, "path": result["path"]}]
        self.assertEqual(app.known_saved_urls(index, records), {self.candidate["image_url"]})
        self.assertEqual(app.known_saved_urls(index, []), set())

    def test_malformed_saved_index_is_ignored(self):
        info = app.inspect_image(picture())
        records = [{**info, "path": str(self.base / "existing.png")}]
        index = self.base / "index.json"
        for content in ('{"a": 1}', '["text", 3]', json.dumps([{"path": records[0]["path"], "sha256": info["sha256"]}]), "not json"):
            with self.subTest(content=content):
                index.write_text(content)
                self.assertEqual(app.known_saved_urls(index, records), set())
                app.remember_saved(index, {**self.candidate, **info, "path": records[0]["path"]})
                self.assertEqual(app.known_saved_urls(index, records), {self.candidate["image_url"]})

    def test_existing_scan_reuses_cache_until_file_changes(self):
        folder = self.base / "person"
        folder.mkdir()
        old = folder / "old.png"
        old.write_bytes(picture())
        cache = self.base / "scan.json"
        first, _ = app.scan_existing(folder, cache)
        with patch.object(app, "inspect_existing") as inspect:
            second, _ = app.scan_existing(folder, cache)
        inspect.assert_not_called()
        self.assertEqual(first, second)
        self.assertEqual(app.similar_images(app.inspect_image(picture()), second)[0]["path"], str(old))
        old.write_bytes(picture(variant=True))
        third, _ = app.scan_existing(folder, cache)
        self.assertNotEqual(third[0]["sha256"], first[0]["sha256"])

    def test_existing_bmp_and_tiff_take_part_in_similarity(self):
        folder = self.base / "person"
        folder.mkdir()
        for fmt, suffix in (("BMP", ".bmp"), ("TIFF", ".tif")):
            (folder / ("old" + suffix)).write_bytes(picture(fmt=fmt))
        records, errors = app.scan_existing(folder)
        self.assertEqual(errors, [])
        self.assertEqual(len(app.similar_images(app.inspect_image(picture(fmt="JPEG")), records)), 2)

    @unittest.skipUnless(Path("/usr/bin/sips").exists(), "macOS sips")
    def test_existing_heic_is_converted_with_sips(self):
        folder = self.base / "person"
        folder.mkdir()
        source = self.base / "source.png"
        source.write_bytes(picture())
        heic = folder / "old.heic"
        converted = subprocess.run(["/usr/bin/sips", "-s", "format", "heic", str(source), "--out", str(heic)], capture_output=True)
        if converted.returncode or not heic.exists():
            self.skipTest("HEICへの変換に未対応の環境")
        records, errors = app.scan_existing(folder)
        self.assertEqual(errors, [])
        matches = app.similar_images(app.inspect_image(picture(fmt="JPEG")), records)
        self.assertEqual([item["path"] for item in matches], [str(heic)])
        sheet = self.base / "sheet.png"
        candidate = self.base / "candidate.png"
        candidate.write_bytes(picture())
        app.comparison(candidate, matches, sheet)
        self.assertTrue(sheet.exists())

    def test_old_run_records_are_removed_after_retention_period(self):
        runs = self.base / "runs"
        old, recent, other, current = (runs / "20250101-000000-1", runs / "20261210-000000-2", runs / "keep-me", runs / "20250101-000000-3")
        for folder in (old, recent, other, current):
            folder.mkdir(parents=True)
            (folder / "results.json").write_text("{}")
        past = time.time() - (app.RUN_RETENTION_DAYS + 1) * 86400
        for folder in (old, other, current):
            os.utime(folder, (past, past))
        self.assertEqual(app.remove_old_runs(runs, keep=current), [old.name])
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists() and other.exists() and current.exists())

    def test_local_network_urls_are_rejected(self):
        for url in ("http://localhost/a.jpg", "http://127.0.0.1/a.jpg", "http://192.168.1.2/a.jpg", "http://10.0.0.1/a.jpg",
                    "http://169.254.169.254/latest", "http://[::1]/a.jpg", "http://[::ffff:127.0.0.1]/a.jpg", "http://printer.local/a.jpg"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                app.valid_url(url)
        self.assertEqual(app.valid_url("https://93.184.215.14/a.jpg"), "https://93.184.215.14/a.jpg")
        handler = app.PublicRedirectHandler()
        request = app.urllib.request.Request("https://example.com/a.jpg")
        for target in ("ftp://example.com/a.jpg", "http://127.0.0.1/a.jpg"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                handler.redirect_request(request, None, 302, "Found", {}, target)
        self.assertIsNotNone(handler.redirect_request(request, None, 302, "Found", {}, "https://example.com/b.jpg"))

    def test_google_challenge_waits_for_manual_completion(self):
        page = Page()
        page.url = "https://www.google.com/sorry/index?secret=not-for-log"
        def complete_manually(*args, **kwargs):
            page.url = "https://www.google.com/search?q=person"
            return True
        with patch.object(app, "ask", side_effect=complete_manually) as ask, patch.object(page, "goto") as goto, patch.object(app, "download") as download:
            app.check_search_access(page, terminal=True)
        ask.assert_called_once()
        self.assertTrue(ask.call_args.kwargs["terminal"])
        goto.assert_not_called()
        download.assert_not_called()

    def test_google_challenge_can_be_cancelled_without_continuing(self):
        page = Page()
        page.url = "https://www.google.com/sorry/index"
        with patch.object(app, "ask", return_value=False), patch.object(app, "download") as download:
            with self.assertRaises(app.StopRun):
                app.check_search_access(page)
        download.assert_not_called()

    def test_unresolved_google_challenge_requires_another_manual_confirmation(self):
        page = Page()
        page.url = "https://www.google.com/sorry/index"
        with patch.object(app, "ask", side_effect=[True, False]) as ask:
            with self.assertRaises(app.StopRun):
                app.check_search_access(page)
        self.assertEqual(ask.call_count, 2)

    def test_access_error_identifies_page_without_query_tokens(self):
        page = Page()
        page.url = "https://www.google.com/sorry/index?secret=not-for-log"
        with self.assertRaises(app.AccessBlocked) as error:
            app.check_access(page)
        self.assertIn("https://www.google.com/sorry/index", str(error.exception))
        self.assertNotIn("secret", str(error.exception))
        self.assertNotIn("not-for-log", str(error.exception))



class NearDuplicateTest(unittest.TestCase):
    def encoded(self, image, fmt="PNG", **kwargs):
        output = io.BytesIO()
        image.save(output, format=fmt, **kwargs)
        return output.getvalue()

    def textured_image(self):
        rng = random.Random(7712)
        image = Image.new("RGB", (48, 64))
        image.putdata([tuple(rng.randrange(20, 230) for _ in range(3)) for _ in range(48 * 64)])
        return image.resize((600, 800), Image.Resampling.BICUBIC)

    def matches(self, candidate, existing):
        old = {**app.inspect_image(existing), "path": "existing.png"}
        return app.similar_images(app.inspect_image(candidate), [old])

    def test_same_white_background_does_not_make_different_shapes_similar(self):
        first = Image.new("RGB", (600, 800), "white")
        second = first.copy()
        ImageDraw.Draw(first).rectangle((180, 80, 420, 720), fill="#26323a")
        ImageDraw.Draw(second).ellipse((180, 80, 420, 720), fill="#26323a")
        # 以前の64ビット判定では切り抜き間の距離8で誤検出した構図。
        self.assertEqual(self.matches(self.encoded(first), self.encoded(second)), [])

    def test_same_direction_brightness_ramps_are_not_duplicate_photos(self):
        first = Image.new("L", (600, 800))
        second = Image.new("L", (600, 800))
        first.putdata([int(x * 255 / 599) for _ in range(800) for x in range(600)])
        second.putdata([int((x / 599) ** 3 * 255) for _ in range(800) for x in range(600)])
        self.assertEqual(self.matches(self.encoded(first), self.encoded(second)), [])

    def test_uniform_crops_cannot_establish_similarity(self):
        self.assertEqual(self.matches(self.encoded(Image.new("RGB", (600, 800), "white")),
                                      self.encoded(Image.new("RGB", (600, 800), "#eeeeee"))), [])

    def test_resized_recompressed_photo_still_matches(self):
        original = self.textured_image()
        compressed = original.resize((300, 400), Image.Resampling.LANCZOS)
        self.assertTrue(self.matches(self.encoded(compressed, "JPEG", quality=40), self.encoded(original)))

    def test_central_crops_still_match(self):
        original = self.textured_image()
        for fraction in (.85, .70, .82):
            with self.subTest(fraction=fraction):
                width, height = original.size
                x, y = int(width * (1 - fraction) / 2), int(height * (1 - fraction) / 2)
                cropped = original.crop((x, y, width - x, height - y))
                self.assertTrue(self.matches(self.encoded(cropped, "JPEG", quality=65), self.encoded(original)))

    def test_brightness_and_contrast_adjustment_still_matches(self):
        original = self.textured_image()
        adjusted = ImageEnhance.Brightness(ImageEnhance.Contrast(original).enhance(.65)).enhance(1.2)
        self.assertTrue(self.matches(self.encoded(adjusted, "JPEG", quality=70), self.encoded(original)))

    def test_exif_rotation_preserves_visual_similarity(self):
        original = self.textured_image()
        rotated = original.transpose(Image.Transpose.ROTATE_90)
        exif = Image.Exif()
        exif[274] = 6
        self.assertTrue(self.matches(self.encoded(rotated, "JPEG", quality=85, exif=exif), self.encoded(original)))


class DualSearchTest(unittest.TestCase):
    def test_duckduckgo_pair_preserves_original_url_and_source(self):
        image = "https://images.example.com/photo.jpg?quality=85%2C65"
        address = "https://duckduckgo.com/?" + urlencode({"q": "人物名", "iax": "images", "ia": "images", "iai": image})
        self.assertEqual(app.duckduckgo_image_url(address), image)
        self.assertEqual(app.duckduckgo_pair(image, "https://example.com/article", "人物名の写真"),
                         {"title": "人物名の写真", "image_url": image, "page_url": "https://example.com/article"})

    def test_duckduckgo_pair_rejects_bad_data_and_thumbnail_urls(self):
        for image, source in ((None, "https://example.com"), ("file:///private/photo.jpg", "https://example.com"),
                              ("https://tse2.mm.bing.net/th?id=thumbnail", "https://example.com"),
                              ("https://external-content.duckduckgo.com/iu/?u=x", "https://example.com"),
                              ("https://example.com/photo.jpg", None), ("https://example.com/photo.jpg", "http://127.0.0.1/a")):
            with self.subTest(image=image, source=source):
                self.assertIsNone(app.duckduckgo_pair(image, source, "人物名"))
        self.assertIsNone(app.duckduckgo_image_url("https://duckduckgo.com/?q=x&iax=images"))

    def test_duckduckgo_safesearch_uses_kp_minus_two_by_default(self):
        query = dict(app.urllib.parse.parse_qsl(app.urllib.parse.urlsplit(app.duckduckgo_url("人物名")).query))
        self.assertEqual(query["kp"], "-2")
        self.assertEqual(query["q"], "人物名")
        self.assertEqual(dict(app.urllib.parse.parse_qsl(app.urllib.parse.urlsplit(app.duckduckgo_url("人物名", "moderate")).query))["kp"], "-1")

    def test_engines_are_interleaved_until_both_are_exhausted(self):
        sources = [("google", iter([{"title": "G1"}, {"title": "G2"}])), ("duckduckgo", iter([{"title": "D1"}]))]
        errors = {}
        results = list(app.combined_candidates(sources, errors))
        self.assertEqual([(r["engine"], r["title"]) for r in results], [("google", "G1"), ("duckduckgo", "D1"), ("google", "G2")])
        self.assertEqual(errors, {})

    def test_one_engine_failure_does_not_stop_the_other(self):
        def broken():
            raise RuntimeError("検索画面を取得できません")
            yield
        errors = {}
        results = list(app.combined_candidates([("google", broken()), ("duckduckgo", iter([{"title": "D1"}]))], errors))
        self.assertEqual([r["engine"] for r in results], ["duckduckgo"])
        self.assertIn("検索画面", errors["google"])

    def test_user_stop_is_not_treated_as_engine_failure(self):
        def stopped():
            raise app.StopRun("ユーザーによる終了")
            yield
        with self.assertRaises(app.StopRun):
            list(app.combined_candidates([("duckduckgo", stopped())], {}))


class NameEvidenceTest(unittest.TestCase):
    image_url = "https://cdn.example.com/photo.jpg?width=500"
    page_url = "https://example.com/article"

    def test_matching_image_description_accepts_space_and_width_variants(self):
        data = {"title": "撮影会", "images": [{"urls": ["http://cdn.example.com/photo.jpg?width=800"], "description": "人物 名さんの写真"}]}
        result = app.person_name_evidence(data, self.image_url, self.page_url, "人物名")
        self.assertTrue(result["matched"])
        self.assertEqual(result["method"], "image_description")

    def test_named_article_requires_original_image_correspondence(self):
        data = {"title": "人物名のインタビュー", "images": [{"urls": [self.image_url], "description": "写真"}]}
        self.assertTrue(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])
        data["images"][0]["urls"] = ["https://cdn.example.com/other.jpg"]
        self.assertFalse(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])

    def test_og_title_and_matching_og_image_are_accepted(self):
        data = {"og_titles": ["人物名の写真"], "og_images": [self.image_url]}
        self.assertTrue(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])

    def test_search_title_alone_is_not_source_evidence(self):
        data = {"title": "写真一覧", "images": [{"urls": [self.image_url], "description": "別の人物"}]}
        self.assertFalse(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])

    def test_different_photo_ids_are_not_treated_as_same_image(self):
        first = "https://example.com/photo.php?id=1&width=500"
        second = "https://example.com/photo.php?id=2&width=800"
        self.assertNotEqual(app.source_image_key(first, self.page_url), app.source_image_key(second, self.page_url))

    def test_relative_image_url_can_match_original(self):
        data = {"title": "人物名", "images": [{"urls": ["/photo.jpg"], "description": ""}]}
        self.assertTrue(app.person_name_evidence(data, "https://example.com/photo.jpg", self.page_url, "人物名")["matched"])

    def test_target_page_title_does_not_authorize_another_articles_card(self):
        data = {"title": "人物名の写真", "images": [{"urls": [self.image_url], "description": "別の人物", "linked_page": "/another-article"}]}
        self.assertFalse(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])
        # カードのaltに対象名があっても、リンク先の記事を照合せずには通さない。
        data["images"][0]["description"] = "人物名"
        self.assertFalse(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])

    def test_decoration_cannot_pass_via_alt_or_og_title(self):
        data = {"title": "人物名", "og_images": [self.image_url], "images": [{"urls": [self.image_url], "description": "人物名 ロゴ", "content": True}]}
        self.assertFalse(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])
        # 本文外の画像はog:imageでなければ根拠にしない。
        outside = {"title": "人物名", "images": [{"urls": [self.image_url], "description": "人物名", "content": False}]}
        self.assertFalse(app.person_name_evidence(outside, self.image_url, self.page_url, "人物名")["matched"])

    def test_og_image_outside_article_body_counts_with_page_name(self):
        # ヘッダーのアイキャッチなど本文外にあっても、ページ自身の代表画像（og:image）ならタイトルの氏名を根拠にする。
        data = {"title": "人物名の映画一覧", "og_images": [self.image_url], "images": [{"urls": [self.image_url], "description": "人物名の映画一覧", "content": False}]}
        result = app.person_name_evidence(data, self.image_url, self.page_url, "人物名")
        self.assertTrue(result["matched"])
        self.assertEqual(result["method"], "page_name_and_og_image")

    def test_photo_page_of_same_article_is_not_another_article(self):
        cases = [
            # 記事URLの下の写真ページ
            ("https://www.example.com/article/20261207-ABC/", "https://www.example.com/resizer/v2/XYZ123.webp?auth=1&width=1200",
             "https://www.example.com/article/20261207-ABC/photo/XYZ123/"),
            # 記事IDを含む写真一覧
            ("https://www.example.com/article/256800", "https://static.example.com/image/article/21012fcc_1.jpg",
             "https://www.example.com/article_photo/list?article_id=256800&photoid=1"),
            # 画像ファイル名のIDを含む画像ページ
            ("https://www.example.com/news/2020/09/25/kiji/20200925s00041000454000c.html", "https://www.example.com/news/2020/09/25/jpeg/20200925s00041000399000p_view.jpg",
             "https://www.example.com/news/2020/09/25/gazo/20200925s00041000399000p.html"),
        ]
        for page_url, image_url, linked in cases:
            with self.subTest(linked=linked):
                data = {"title": "記事", "images": [{"urls": [image_url], "description": "受賞が決まった人物名", "linked_page": linked}]}
                self.assertTrue(app.person_name_evidence(data, image_url, page_url, "人物名")["matched"])
        # 別記事へのカードはこれまでどおり除外する。
        other = {"title": "記事", "images": [{"urls": [self.image_url], "description": "人物名の別ニュース", "linked_page": "https://example.com/article/other-999999"}]}
        self.assertFalse(app.person_name_evidence(other, self.image_url, "https://example.com/article/123456", "人物名")["matched"])
        other_host = {"title": "記事", "images": [{"urls": [self.image_url], "description": "人物名", "linked_page": "https://other.example.net/article/123456/photo/1"}]}
        self.assertFalse(app.person_name_evidence(other_host, self.image_url, "https://example.com/article/123456", "人物名")["matched"])

    def test_tracking_parameters_are_ignored_in_image_comparison(self):
        tracked = "https://cdn.example.com/photo.jpg?utm_source=search&utm_campaign=index&fbclid=1"
        data = {"title": "記事", "images": [{"urls": ["https://cdn.example.com/photo.jpg"], "description": "人物名"}]}
        self.assertTrue(app.person_name_evidence(data, tracked, self.page_url, "人物名")["matched"])
        # 写真を識別するクエリは残す。
        self.assertNotEqual(app.source_image_key("https://cdn.example.com/p?id=1&utm_source=a", self.page_url),
                            app.source_image_key("https://cdn.example.com/p?id=2", self.page_url))

    def test_size_variants_of_the_same_photo_share_a_key(self):
        same = [
            ("https://upload.wikimedia.org/wikipedia/commons/5/54/Person_%28cropped%29.jpg?utm_source=ja.wikipedia.org",
             "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/54/Person_%28cropped%29.jpg/330px-Person_%28cropped%29.jpg"),
            ("https://upload.wikimedia.org/wikipedia/commons/5/54/Person.jpg", "//upload.wikimedia.org/wikipedia/commons/thumb/5/54/Person.jpg/1280px-Person.jpg"),
            ("https://example.com/wp-content/uploads/2025/08/photo-33.jpg", "https://example.com/wp-content/uploads/2025/08/photo-33-1024x575.jpg"),
            ("https://media.example.com/images/person/83068/0f126f330c25f0ee/640.jpg", "https://media.example.com/images/person/83068/0f126f330c25f0ee/320.jpg"),
        ]
        for first, second in same:
            with self.subTest(first=first):
                self.assertEqual(app.photo_key(first, self.page_url), app.photo_key(second, self.page_url))
        different = [
            # 年や連番のフォルダーの番号ファイルは別の写真として扱う。
            ("https://example.com/gallery/2026/1.jpg", "https://example.com/gallery/2026/2.jpg"),
            ("https://example.com/gallery/photos/640.jpg", "https://example.com/gallery/photos/320.jpg"),
            ("https://example.com/wp-content/uploads/2025/08/photo-33.jpg", "https://example.com/wp-content/uploads/2025/08/photo-34.jpg"),
            ("https://upload.wikimedia.org/wikipedia/commons/5/54/A.jpg", "https://upload.wikimedia.org/wikipedia/commons/5/54/B.jpg"),
            ("https://media.example.com/images/0f126f330c25f0ee/640.jpg", "https://media.example.com/images/1a2b3c4d5e6f7a8b/640.jpg"),
        ]
        for first, second in different:
            with self.subTest(first=first):
                self.assertNotEqual(app.photo_key(first, self.page_url), app.photo_key(second, self.page_url))
        data = {"title": "人物名：プロフィール", "images": [{"urls": ["https://media.example.com/images/person/83068/0f126f330c25f0ee/320.jpg"], "description": ""}]}
        self.assertTrue(app.person_name_evidence(data, "https://media.example.com/images/person/83068/0f126f330c25f0ee/640.jpg", self.page_url, "人物名")["matched"])

    def test_link_to_original_image_keeps_its_attribution(self):
        data = {"title": "人物名", "images": [{"urls": ["/thumb.jpg", self.image_url], "description": "", "linked_page": self.image_url}]}
        self.assertTrue(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])

    def test_javascript_lightbox_is_not_another_article(self):
        data = {"title": "人物名", "images": [{"urls": [self.image_url], "description": "", "linked_page": "javascript:void(0)"}]}
        self.assertTrue(app.person_name_evidence(data, self.image_url, self.page_url, "人物名")["matched"])


class ImagePreflightTest(unittest.TestCase):
    def test_clothing_description_with_logo_is_not_an_icon_label(self):
        self.assertIsNone(app.non_photo_reason("https://example.com/photo.jpg", "ロゴTシャツを着た人物名"))
        self.assertIsNotNone(app.non_photo_reason("https://example.com/photo.jpg", "Xアイコン"))

    def test_svg_mime_html_and_redirect_are_rejected_without_reading_body(self):
        for content_type, url in (("image/svg+xml", "https://example.com/opaque"),
                                  ("text/html; charset=utf-8", "https://example.com/image"),
                                  ("image/png", "https://example.com/redirected.svg")):
            response = MagicMock()
            response.__enter__.return_value = response
            response.url = url
            response.headers = {"Content-Type": content_type}
            with self.subTest(content_type=content_type, url=url), patch.object(app.urllib.request, "urlopen", return_value=response):
                with self.assertRaises(ValueError):
                    app.download("https://example.com/image.jpg", "https://example.com/article")
            response.read.assert_not_called()

    def test_non_ascii_image_and_referer_urls_are_encoded_for_http(self):
        image = "https://例え.jp/wp-content/uploads/2025/08/新垣結衣アイキャッチ５.png?q=写真&x=%E3%81%82"
        referer = "https://example.com/寝屋川/記事/"
        self.assertEqual(app.ascii_url(image), "https://xn--r8jz45g.jp/wp-content/uploads/2025/08/%E6%96%B0%E5%9E%A3%E7%B5%90%E8%A1%A3%E3%82%A2%E3%82%A4%E3%82%AD%E3%83%A3%E3%83%83%E3%83%81%EF%BC%95.png?q=%E5%86%99%E7%9C%9F&x=%E3%81%82")
        self.assertEqual(app.ascii_url("https://example.com/a%20b.jpg?x=1&y=%2F"), "https://example.com/a%20b.jpg?x=1&y=%2F")
        response = MagicMock()
        response.__enter__.return_value = response
        response.url = app.ascii_url(image)
        response.headers = {"Content-Type": "image/png"}
        response.read.return_value = b"png"
        with patch.object(app.urllib.request, "urlopen", return_value=response) as urlopen:
            self.assertEqual(app.download(image, referer), b"png")
        sent = urlopen.call_args.args[0]
        sent.full_url.encode("ascii")
        sent.get_header("Referer").encode("ascii")

    def test_native_detector_failure_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            image = work / "photo.png"
            image.write_bytes(picture())
            failure = subprocess.CalledProcessError(1, "osascript", stderr="Vision request failed")
            with patch.object(app.subprocess, "run", side_effect=failure):
                with self.assertRaisesRegex(app.PersonDetectionError, "人物検出を実行できない"):
                    app.person_presence(image, work)

    def test_detector_timeout_retries_once_then_excludes_only_that_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            image = work / "photo.png"
            image.write_bytes(picture())
            timeout = subprocess.TimeoutExpired("osascript", 15)
            with patch.object(app.subprocess, "run", side_effect=[timeout, timeout]) as run:
                with self.assertRaises(app.PersonDetectionTimeout) as caught:
                    app.person_presence(image, work)
            self.assertNotIsInstance(caught.exception, app.PersonDetectionError)
            self.assertEqual([call.kwargs["timeout"] for call in run.call_args_list], list(app.PERSON_PRESENCE_TIMEOUTS))
            success = SimpleNamespace(stdout=json.dumps({"detected": True}))
            with patch.object(app.subprocess, "run", side_effect=[timeout, success]):
                self.assertTrue(app.person_presence(image, work)["detected"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS Vision")
    def test_native_vision_rejects_a_picture_with_only_shapes(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            image = work / "shapes.png"
            image.write_bytes(picture())
            result = app.person_presence(image, work)
            self.assertEqual(result["method"], "macos_vision")
            self.assertFalse(result["detected"])


class RelatedPagesTest(unittest.TestCase):
    root = "https://example.com/photos/entry1.html"

    def metadata(self, images=(), links=(), title="人物名の写真"):
        return {"title": title, "images": [{"urls": [url], "description": ""} for url in images],
                "links": [{"url": url, "description": text} for url, text in links]}

    def candidates(self, metadata, seen=None, limit=30):
        return list(app.page_image_candidates(metadata, self.root, "人物名", seen if seen is not None else set(), limit, "same_page", self.root))

    def test_content_only_and_name_evidence_before_adding_candidates(self):
        data = self.metadata(["one.jpg", "two.jpg", "logo.png"])
        data["images"][2]["content"] = False
        self.assertEqual([c["image_url"] for c in self.candidates(data)],
                         ["https://example.com/photos/one.jpg", "https://example.com/photos/two.jpg"])
        data["title"] = "別の人物"
        self.assertEqual(self.candidates(data), [])

    def test_preferred_original_shared_urls_limits_and_resize_aliases(self):
        first = "https://cdn.example.com/a.jpg?w=800"
        data = self.metadata([first, first.replace("800", "400"), "new.jpg", "last.jpg"])
        data["images"][0]["preferred_urls"] = ["data:image/png;base64,xx", first]
        self.assertEqual(len(self.candidates(data)), 3)
        found = self.candidates(data, seen={first, first.replace("800", "400")}, limit=1)
        self.assertEqual([c["image_url"] for c in found], ["https://example.com/photos/new.jpg"])
        self.assertEqual(self.candidates(data, limit=0), [])

    def test_siblings_are_linked_related_pages_in_same_directory(self):
        data = self.metadata(links=[
            ("entry2.html?utm_source=test#photo", "人物名 part2"),
            ("entry3.html", "次ページ"), ("entry1.html?page=2", "2"),
            ("entry4.html", "会社案内"), ("sub/entry5.html", "人物名"),
            ("/other/entry6.html", "人物名"), ("https://elsewhere.test/entry7.html", "人物名"),
            ("full.jpg", "人物名"), ("delete.php?id=1", "人物名"),
            ("entry8.html?action=logout", "人物名"), ("entry2.html", "人物名"),
        ])
        self.assertEqual(app.sibling_page_urls(data, self.root, "人物名", 3), [
            "https://example.com/photos/entry2.html", "https://example.com/photos/entry3.html",
            "https://example.com/photos/entry1.html?page=2"])
        self.assertEqual(app.sibling_page_urls(data, self.root, "人物名", 0), [])

    def test_one_level_expansion_skips_visited_pages_and_keeps_going_after_error(self):
        sibling = "https://example.com/photos/entry2.html"
        broken = "https://example.com/photos/broken.html"
        deep = "https://example.com/photos/entry3.html"
        metadata = self.metadata(["one.jpg", "two.jpg"], [(broken, "人物名"), (sibling, "人物名")])
        child = self.metadata(["three.jpg"], [(deep, "人物名")])
        seed = {"image_url": "https://example.com/photos/one.jpg", "page_url": self.root, "title": "検索候補"}
        seen, visited, discovery = {seed["image_url"]}, set(), {"additional_candidates": 0, "errors": []}
        options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=3)
        def load(page, url, cache):
            if url == broken:
                raise ValueError("HTTP 403")
            return {"final_url": url, "metadata": metadata if url == self.root else child}
        with patch.object(app, "load_source_page", side_effect=load) as loader:
            results = list(app.expanded_candidates(iter([seed, seed]), Page(), options, seen, visited, {}, discovery))
        self.assertEqual([c["discovery"] for c in results], ["search", "same_page", "sibling_page", "search"])
        self.assertEqual(discovery["additional_candidates"], 2)
        self.assertEqual(discovery["errors"][0]["page_url"], broken)
        self.assertEqual(loader.call_count, 3)
        self.assertNotIn(deep, visited)

    def test_disabled_expansion_never_loads_source_pages(self):
        seed = {"page_url": self.root, "title": "検索候補"}
        options = SimpleNamespace(page_images=0)
        with patch.object(app, "load_source_page") as loader:
            self.assertEqual(len(list(app.expanded_candidates(iter([seed]), Page(), options, set(), set(), {}, {}))), 1)
        loader.assert_not_called()

    def test_unlimited_expansion_keeps_all_images_and_all_direct_siblings(self):
        siblings = [f"https://example.com/photos/page{i}.html" for i in range(2, 7)]
        images = [f"https://example.com/photo{i}.jpg" for i in range(35)]
        metadata = self.metadata(images, [(url, "人物名") for url in siblings])
        seed = {"title": "検索候補", "image_url": images[0], "page_url": self.root}
        options = SimpleNamespace(name="人物名", page_images=-1, sibling_pages=-1)
        visited, discovery = set(), {"additional_candidates": 0, "errors": []}
        def load(page, url, cache):
            data = metadata if url == self.root else self.metadata([url + ".jpg"], [("deeper.html", "人物名")])
            return {"final_url": url, "metadata": data}
        with patch.object(app, "load_source_page", side_effect=load):
            results = list(app.expanded_candidates(iter([seed]), Page(), options, {images[0]}, visited, {}, discovery))
        self.assertEqual(sum(item["discovery"] == "same_page" for item in results), 34)
        self.assertEqual(sum(item["discovery"] == "sibling_page" for item in results), 5)
        self.assertEqual(visited, {self.root, *siblings})
        self.assertEqual(discovery["additional_candidates"], 39)

    def test_source_cache_reuses_dom_but_refreshes_after_navigation(self):
        page, cache = Page(), {}
        with patch.object(page, "goto", wraps=page.goto) as goto:
            app.load_source_page(page, self.root, cache)
            app.load_source_page(page, self.root + "#photo", cache)
            self.assertEqual(goto.call_count, 1)
            page.url = "about:blank"
            app.load_source_page(page, self.root, cache)
            self.assertEqual(goto.call_count, 2)

    def test_failed_sources_are_not_retried_by_expansion(self):
        page, cache = Page(), {}
        with patch.object(page, "goto", side_effect=ValueError("HTTP 403")) as goto:
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "HTTP 403"):
                    app.load_source_page(page, self.root, cache)
        goto.assert_called_once()


class BrowserQuestionFlowTest(unittest.TestCase):
    def page(self, answers):
        page = MagicMock()
        page.is_closed.return_value = False
        page.evaluate.side_effect = answers
        return page

    def test_y_and_n_return_without_external_process(self):
        for answer, expected in (("y", True), ("n", False)):
            with self.subTest(answer=answer):
                page = self.page([None, answer, None])
                with patch.object(app.subprocess, "run", side_effect=AssertionError("external app")):
                    self.assertEqual(app.ask("確認", page=page), expected)
                page.bring_to_front.assert_called_once()
                self.assertEqual(page.evaluate.call_args.args[0], app.BROWSER_QUESTION_CLEANUP_JS)

    def test_untrusted_question_is_passed_as_data(self):
        question = '<script>window.BAD = true</script> " $(touch /tmp/BAD)'
        page = self.page(["y", None])
        self.assertTrue(app.ask(question, page=page))
        script, config = page.evaluate.call_args_list[0].args
        self.assertEqual(script, app.BROWSER_QUESTION_JS)
        self.assertNotIn(question, script)
        self.assertEqual(config["question"], question)

    def test_cancel_stops_and_cleans_up(self):
        page = self.page(["cancel", None])
        with self.assertRaisesRegex(app.StopRun, "終了が選択"):
            app.ask("確認", page=page)
        self.assertEqual(page.evaluate.call_args.args[0], app.BROWSER_QUESTION_CLEANUP_JS)

    def test_navigation_reinstalls_prompt_without_stealing_focus_again(self):
        page = self.page([RuntimeError("Execution context was destroyed, most likely because of a navigation"), None, "y", None])
        self.assertTrue(app.ask("確認", page=page))
        page.bring_to_front.assert_called_once()
        self.assertEqual(page.evaluate.call_args_list[0].args[1], page.evaluate.call_args_list[2].args[1])

    def test_closed_tab_stops_waiting(self):
        page = self.page([])
        def close_page(*args):
            page.is_closed.return_value = True
            return None
        page.evaluate.side_effect = close_page
        with self.assertRaisesRegex(app.StopRun, "タブが閉じ"):
            app.ask("確認", page=page)


@unittest.skipUnless(Path("/Applications/Google Chrome.app").exists(), "installed Chrome")
class BrowserQuestionUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 800})
        # 自作の図形画像のみを使い、外部サイトには接続しない。
        self.context.route("http://**/*", lambda route: route.abort())
        self.context.route("https://**/*", lambda route: route.abort())
        self.page = self.context.new_page()
        self.photo = "data:image/png;base64," + base64.b64encode(picture()).decode()
        self.page.goto(self.photo)
        self.config = {"key": "person-images-test", "question": "対象: 人物名\nこの画像を保存しますか？"}

    def tearDown(self):
        self.context.close()

    def render(self):
        return self.page.evaluate(app.BROWSER_QUESTION_JS, self.config)

    def cleanup(self):
        self.page.evaluate(app.BROWSER_QUESTION_CLEANUP_JS, self.config["key"])

    def test_horizontal_buttons_image_visibility_and_style_restoration(self):
        original_style = self.page.locator("img").get_attribute("style")
        self.assertIsNone(self.render())
        panel = self.page.get_by_role("dialog", name="person-images")
        self.assertTrue(panel.is_visible())
        buttons = panel.get_by_role("button")
        self.assertEqual(buttons.all_text_contents(), ["終了", "除外", "保存"])
        boxes = [button.bounding_box() for button in buttons.all()]
        self.assertEqual(len({round(box["y"]) for box in boxes}), 1)
        image = self.page.locator("img").bounding_box()
        self.assertLessEqual(image["x"] + image["width"], panel.bounding_box()["x"])
        self.cleanup()
        self.assertEqual(self.page.locator("img").get_attribute("style"), original_style)
        self.assertEqual(panel.count(), 0)

    def test_image_fills_available_area_and_tracks_window_resize(self):
        natural = self.page.locator("img").evaluate("image => ({width: image.naturalWidth, height: image.naturalHeight})")
        self.render()
        first = self.page.locator("img").bounding_box()
        self.assertGreater(first["height"], natural["height"])
        self.assertEqual(self.page.locator("img").evaluate("image => getComputedStyle(image).objectFit"), "contain")
        self.page.set_viewport_size({"width": 1600, "height": 1000})
        enlarged = self.page.locator("img").bounding_box()
        self.assertGreater(enlarged["height"], first["height"])
        self.assertGreater(enlarged["width"], first["width"])
        panel = self.page.get_by_role("dialog").bounding_box()
        self.assertLessEqual(enlarged["x"] + enlarged["width"], panel["x"])
        self.assertLessEqual(enlarged["y"] + enlarged["height"], 1000)
        self.assertEqual(self.page.locator("img").evaluate("image => ({width: image.naturalWidth, height: image.naturalHeight})"), natural)

    def test_each_real_browser_button_returns_its_answer(self):
        for label, expected in (("保存", "y"), ("除外", "n"), ("終了", "cancel")):
            with self.subTest(label=label):
                self.render()
                self.page.get_by_role("dialog").get_by_role("button", name=label, exact=True).click()
                self.assertEqual(self.render(), expected)
                self.cleanup()

    def test_keyboard_default_enter_and_escape(self):
        for key, expected in (("Enter", "n"), ("y", "y"), ("Escape", "cancel")):
            with self.subTest(key=key):
                self.render()
                self.page.keyboard.press(key)
                self.assertEqual(self.render(), expected)
                self.cleanup()

    def test_question_text_is_inert_and_typing_in_page_does_not_answer(self):
        self.page.goto("about:blank")
        self.page.set_content('<input aria-label="入力欄">', wait_until="domcontentloaded")
        self.config["question"] = '<script>window.BAD = true</script>'
        self.render()
        self.assertIn(self.config["question"], self.page.get_by_role("dialog").inner_text())
        self.assertIsNone(self.page.evaluate("window.BAD"))
        self.page.get_by_role("textbox", name="入力欄").fill("y")
        self.page.keyboard.press("y")
        self.assertIsNone(self.render())

    def test_prompt_can_be_recreated_after_navigation(self):
        self.render()
        self.page.goto("about:blank")
        self.render()
        self.assertTrue(self.page.get_by_role("dialog").is_visible())
        self.page.get_by_role("button", name="保存", exact=True).click()
        self.assertEqual(self.render(), "y")

    def test_authentication_has_continue_button_instead_of_save(self):
        self.config["authentication"] = True
        self.render()
        self.assertEqual(self.page.get_by_role("dialog").get_by_role("button").all_text_contents(), ["終了", "認証後に続行"])
        self.page.get_by_role("button", name="認証後に続行", exact=True).click()
        self.assertEqual(self.render(), "y")

    def duckduckgo_fixture(self, items, safesearch="無効"):
        # 実際のDuckDuckGoと同じく、タイルを開くとアドレスに iai が付き、詳細パネルに前後の画像も並ぶ。
        tiles = "".join('<figure data-image="' + html.escape(item["image"], quote=True) + '"><div><img alt="' + html.escape(item["title"], quote=True) + '" src="' + self.photo
                        + '" width="40" height="40"></div><figcaption><a href="' + html.escape(item["page"], quote=True) + '"><h3 title="' + html.escape(item["title"], quote=True) + '">'
                        + html.escape(item["title"]) + "</h3></a></figcaption></figure>" for item in items)
        slides = json.dumps([[item["page"], item.get("file", item["image"]), item["title"]] for item in items])
        body = ('<!doctype html><meta charset="utf-8"><title>人物名 at DuckDuckGo</title><button hidden>セーフサーチ： 厳重</button><button>セーフサーチ： ' + safesearch + '</button>' + tiles + '<script>'
                'const slides = ' + slides + ';'
                'addEventListener("click", event => { if (event.target.closest("a")) event.preventDefault(); });'
                'document.querySelectorAll("figure img").forEach(img => img.addEventListener("click", () => {'
                '  document.querySelector("aside")?.remove();'
                '  history.pushState({}, "", "?q=x&iax=images&iai=" + encodeURIComponent(img.closest("figure").dataset.image));'
                '  const aside = document.createElement("aside");'
                '  for (const [page, file, title] of slides) {'
                '    const slide = document.createElement("div");'
                '    slide.innerHTML = `<a href="${page}">${title}</a><a href="${page}">site</a><a href="${file}">ファイルを見る</a>`;'
                '    aside.appendChild(slide);'
                '  }'
                '  document.body.appendChild(aside);'
                '}));'
                'addEventListener("keydown", event => { if (event.key === "Escape") { document.querySelector("aside")?.remove(); history.pushState({}, "", "?q=x&iax=images"); } });'
                '</script>')
        url = "https://duckduckgo-fixture.test/"
        self.context.route(url + "**", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body))
        self.page.goto(url + "?q=x&iax=images", wait_until="domcontentloaded")

    def test_duckduckgo_visible_tiles_use_shared_seen_urls_and_detail_pairing(self):
        known = {"image": "https://example.com/known.jpg", "page": "https://example.com/a", "title": "既存画像"}
        new = {"image": "https://example.com/new.jpg", "page": "https://example.com/b", "title": "新しい画像"}
        # 詳細パネルの元画像リンクがタイルの画像と一致しないものは対応不明として除外する。
        mismatch = {"image": "https://example.com/other.jpg", "page": "https://example.com/c", "title": "対応しない画像", "file": "https://example.com/different.jpg"}
        self.duckduckgo_fixture([known, new, mismatch])
        seen = {known["image"]}
        with patch.object(app, "GOOGLE_SCROLL_WAIT_MS", 50), patch.object(app, "GOOGLE_IDLE_ROUNDS", 1):
            results = list(app.duckduckgo_image_candidates(self.page, 10, seen))
        self.assertEqual(len(results), 3)
        self.assertIn("確認済み", results[0]["error"])
        self.assertEqual({key: results[1][key] for key in ("image_url", "page_url", "title")}, {"image_url": new["image"], "page_url": new["page"], "title": new["title"]})
        self.assertIn("一意に取得できません", results[2]["error"])
        self.assertIn(new["image"], seen)
        self.assertEqual(self.page.locator("aside").count(), 0)

    def test_duckduckgo_safesearch_label_must_match_requested_setting(self):
        self.duckduckgo_fixture([], safesearch="無効")
        self.assertEqual(app.duckduckgo_safesearch(self.page, "off"), "search_results")
        with self.assertRaisesRegex(ValueError, "指定どおりではありません"):
            app.duckduckgo_safesearch(self.page, "moderate")

    def test_duckduckgo_block_page_is_treated_as_access_check(self):
        self.page.goto("about:blank")
        self.page.set_content("<p>Unfortunately, bots use DuckDuckGo too.</p>")
        with self.assertRaises(app.AccessBlocked):
            app.check_duckduckgo_access(self.page)

    def test_google_tiles_with_same_title_are_all_checked_after_scrolling(self):
        self.page.goto("about:blank")
        tile = lambda n: ('<a href="https://www.google.com/imgres?' + html.escape(urlencode({"imgurl": f"https://example.com/{n}.jpg", "imgrefurl": f"https://example.com/p{n}"}), quote=True)
                          + '"><div role="button" aria-label="人物名" tabindex="0"><img alt="人物名" src="' + self.photo + '" width="40" height="40"></div></a>')
        # 最初は2件、スクロール後に少し遅れて3件目が追加される。
        self.page.set_content('<div id="grid">' + tile(1) + tile(2) + '</div><div style="height:3000px"></div><script>'
                              'addEventListener("click", event => event.preventDefault());'
                              'let added = false; addEventListener("wheel", () => { if (added) return; added = true;'
                              'setTimeout(() => document.querySelector("#grid").insertAdjacentHTML("beforeend", ' + json.dumps(tile(3)) + '), 200); });</script>',
                              wait_until="domcontentloaded")
        with patch.object(app, "GOOGLE_SCROLL_WAIT_MS", 400), patch.object(app, "GOOGLE_IDLE_ROUNDS", 1):
            results = list(app.image_candidates(self.page, 10, set()))
        self.assertEqual([item.get("image_url") for item in results], [f"https://example.com/{n}.jpg" for n in (1, 2, 3)], results)

    def test_article_dom_selects_originals_srcset_lazy_images_and_direct_links(self):
        source = "https://gallery-fixture.test/photos/one.html"
        body = '''<title>人物名の撮影会</title><nav><img src="/logo.png"></nav><main><article>
          <a href="/full.jpg"><img src="/thumb.jpg" alt="人物名"></a>
          <img src="/small.jpg" srcset="/medium.jpg 600w, /large.jpg 1400w">
          <img src="/placeholder.png" data-original="/original.jpg" data-src="/lazy.jpg">
          <a href="/standalone.jpg">人物名の別写真</a>
          <aside><img src="/advert.jpg"></aside>
          <img src="/opaque" alt="Xアイコン"><img src="/something.svg">
          <div class="recommend-items"><img src="/recommend.jpg" alt="人物名"></div>
          <a href="/another-article"><img src="/other-person.jpg" alt="別の人物"></a>
          <a href="two.html">人物名 続き</a><a href="sub/deeper.html">人物名</a>
          </article></main>'''
        self.context.route(source, lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body))
        entry = app.load_source_page(self.page, source, {})
        candidates = list(app.page_image_candidates(entry["metadata"], source, "人物名", set(), 30, "same_page", source))
        self.assertEqual([item["image_url"] for item in candidates], [
            "https://gallery-fixture.test/full.jpg", "https://gallery-fixture.test/large.jpg",
            "https://gallery-fixture.test/original.jpg", "https://gallery-fixture.test/standalone.jpg"])
        self.assertEqual(app.sibling_page_urls(entry["metadata"], source, "人物名", 3),
                         ["https://gallery-fixture.test/photos/two.html"])

    def test_discovered_photos_pass_full_preflight_before_real_save_buttons(self):
        host = "https://gallery-fixture.test"
        root, sibling = host + "/photos/one.html", host + "/photos/two.html"
        data = {host + "/known.png": picture(), host + "/new.png": picture(600, 800, variant=True),
                host + "/small.png": picture(399, 800), host + "/duplicate.png": picture(),
                host + "/child.png": picture(700, 900, variant=True)}
        body = '<title>人物名の写真</title><article>' + ''.join('<img src="' + url + '">' for url in list(data)[:-1]) + '<a href="two.html">人物名 続き</a></article>'
        child = '<title>人物名の写真 続き</title><article><img src="/child.png"><a href="three.html">人物名 続き</a></article>'
        self.context.route(root, lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body))
        self.context.route(sibling, lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=child))
        for url, image in data.items():
            self.context.route(url, lambda route, request, image=image: route.fulfill(content_type="image/png", body=image))
        options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=3, min_size=400, terminal=False)
        seed = {"title": "検索候補", "image_url": host + "/known.png", "page_url": root}
        cache, visited, discovery = {}, set(), {"additional_candidates": 0, "errors": []}
        asked = []
        def accept(question, *, terminal, page):
            # 実際のChromeで表示されたボタンを押す。小サイズ・完全重複はここに来ない。
            asked.append(question)
            config = {"key": "person-images-preflight-test", "question": question}
            page.evaluate(app.BROWSER_QUESTION_JS, config)
            page.get_by_role("button", name="保存", exact=True).click()
            answer = page.evaluate(app.BROWSER_QUESTION_JS, config)
            page.evaluate(app.BROWSER_QUESTION_CLEANUP_JS, config["key"])
            return answer == "y"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            old = work / "existing.png"
            old.write_bytes(data[seed["image_url"]])
            records = [{**app.inspect_image(old.read_bytes()), "path": str(old)}]
            image_page = self.context.new_page()
            with patch.object(app, "download", side_effect=lambda url, referer: data[url]), patch.object(app, "ask", side_effect=accept), patch.object(app, "person_presence", return_value={"detected": True}):
                candidates = app.expanded_candidates(iter([seed]), self.page, options, {seed["image_url"]}, visited, cache, discovery)
                results = [app.process_candidate(candidate, i, options, records, self.page, image_page, work, work / "saved", source_cache=cache)
                           for i, candidate in enumerate(candidates, 1)]
            saved = [result for result in results if result["status"] == "saved"]
            self.assertEqual([result["image_url"] for result in saved], [host + "/new.png", host + "/child.png"])
            self.assertEqual(len(asked), 2)
            self.assertTrue(any("サイズ不足" in item.get("reason", "") for item in results))
            self.assertEqual(sum("SHA256" in item.get("reason", "") for item in results), 2)
            self.assertEqual([Path(result["path"]).read_bytes() for result in saved], [data[result["image_url"]] for result in saved])
            self.assertEqual(discovery["additional_candidates"], 4)
            self.assertNotIn(host + "/photos/three.html", visited)
            self.assertEqual(discovery["errors"], [])

    def test_sandboxed_source_does_not_block_owned_review_buttons(self):
        policy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
        source = "https://review-fixture.test/protected.jpg"
        self.context.route(source, lambda route: route.fulfill(status=200,
            headers={"content-type": "image/jpeg", "content-security-policy": policy}, body=picture(fmt="JPEG")))
        response = self.page.goto(source)
        self.assertEqual(response.headers["content-security-policy"], policy)
        # 既存不具合を再現する。見えているボタンでも配信元sandbox内では処理されない。
        self.render()
        self.page.get_by_role("button", name="保存", exact=True).click()
        self.assertIsNone(self.render())
        self.assertFalse(self.page.get_by_role("button", name="保存", exact=True).is_disabled())
        # 同じタブを自分の確認ページへ移す。元サーバーのヘッダーは変更しない。
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            image = folder / 'image " &.jpg'
            image.write_bytes(picture(fmt="JPEG"))
            document = folder / "review.html"
            app.show_review_image(self.page, image, document)
            self.assertEqual(self.page.url, document.resolve().as_uri())
            self.assertTrue(self.page.locator("img[data-person-images-preview]").is_visible())
            self.render()
            self.page.get_by_role("button", name="保存", exact=True).click()
            self.assertEqual(self.render(), "y")
            self.cleanup()


class SearchSettingTest(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock()
        self.page.get_by_role.return_value.count.return_value = 0
        self.verification = self.page.context.new_page.return_value
        self.verification.url = "https://www.google.com/safesearch"
        self.verification.title.return_value = "セーフサーチ設定"
        self.radio = self.verification.get_by_role.return_value
        self.radio.evaluate.return_value = True

    def test_visible_off_selection_needs_no_extra_page(self):
        self.page.get_by_role.return_value.count.return_value = 1
        self.page.get_by_role.return_value.first.evaluate.return_value = True
        self.assertEqual(app.verify_result_setting(self.page), "search_results")
        self.page.context.new_page.assert_not_called()

    def test_absent_search_setting_ui_uses_same_context_without_iframe(self):
        self.assertEqual(app.verify_result_setting(self.page), "session_settings")
        self.verification.goto.assert_called_once_with("https://www.google.com/safesearch", wait_until="domcontentloaded")
        self.page.frame_locator.assert_not_called()
        self.radio.click.assert_not_called()
        self.verification.close.assert_called_once()
        self.page.bring_to_front.assert_called_once()

    def test_filter_or_blur_stops_without_changing_setting(self):
        self.radio.evaluate.return_value = False
        with self.assertRaisesRegex(ValueError, "オフではない"):
            app.verify_result_setting(self.page)
        self.radio.click.assert_not_called()
        self.verification.close.assert_called_once()

    def test_unavailable_setting_propagates_full_error_and_closes_extra_tab(self):
        self.radio.wait_for.side_effect = RuntimeError("Timeout\nCall log: waiting for Off radio")
        with self.assertRaisesRegex(RuntimeError, "Call log: waiting for Off radio"):
            app.verify_result_setting(self.page)
        self.verification.close.assert_called_once()
        self.page.bring_to_front.assert_called_once()

    def test_manual_google_confirmation_is_available_in_fallback(self):
        with patch.object(app, "check_search_access") as check:
            app.verify_result_setting(self.page, terminal=True)
        check.assert_called_once_with(self.verification, terminal=True)


class CacheCleanupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.profile = self.base / "chrome-profile"
        self.default = self.profile / "Default"
        for name in ("Cache", "Code Cache"):
            folder = self.default / name
            folder.mkdir(parents=True)
            (folder / "cached.bin").write_bytes(b"cached data")

    def test_only_two_cache_directories_are_removed_and_state_is_untouched(self):
        kept = ("Local State", "Default/Preferences", "Default/Secure Preferences", "Default/Cookies",
                "Default/Network/Cookies", "Default/Local Storage/leveldb/session", "Default/IndexedDB/session",
                "Default/Service Worker/registration", "Default/GPUCache/data")
        for name in kept:
            file = self.profile / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"preserve " + name.encode())
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "file").write_bytes(b"preserve outside")
        (self.default / "Cache" / "external-link").symlink_to(outside, target_is_directory=True)
        result = app.cleanup_chrome_cache(self.profile)
        self.assertEqual(result["removed"], ["Default/Cache", "Default/Code Cache"])
        self.assertEqual(result["errors"], [])
        self.assertIsNone(result["skipped_reason"])
        for name in kept:
            self.assertEqual((self.profile / name).read_bytes(), b"preserve " + name.encode())
        self.assertEqual((outside / "file").read_bytes(), b"preserve outside")
        self.assertFalse((self.default / "Cache").exists())
        self.assertFalse((self.default / "Code Cache").exists())
        self.assertEqual(app.cleanup_chrome_cache(self.profile)["removed"], [])

    def test_dangling_browser_lock_skips_all_deletion(self):
        (self.profile / "SingletonLock").symlink_to("fixture-host-12345")
        with patch.object(app.time, "sleep"):
            result = app.cleanup_chrome_cache(self.profile)
        self.assertTrue(result["skipped_reason"])
        self.assertEqual(result["removed"], [])
        self.assertTrue((self.default / "Cache/cached.bin").exists())

    def test_cache_directory_symlink_is_never_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "file").write_bytes(b"keep")
        shutil.rmtree(self.default / "Cache")
        (self.default / "Cache").symlink_to(outside, target_is_directory=True)
        result = app.cleanup_chrome_cache(self.profile)
        self.assertTrue(result["errors"])
        self.assertTrue((self.default / "Cache").is_symlink())
        self.assertEqual((outside / "file").read_bytes(), b"keep")

    def test_linked_profile_directory_skips_all_deletion(self):
        linked = self.base / "linked-profile"
        linked.symlink_to(self.profile, target_is_directory=True)
        result = app.cleanup_chrome_cache(linked)
        self.assertTrue(result["skipped_reason"])
        self.assertTrue((self.default / "Cache/cached.bin").exists())
        real_default = self.profile / "saved-default"
        self.default.rename(real_default)
        self.default.symlink_to(real_default, target_is_directory=True)
        result = app.cleanup_chrome_cache(self.profile)
        self.assertTrue(result["skipped_reason"])
        self.assertTrue((real_default / "Cache/cached.bin").exists())

    def test_permission_error_is_reported_without_raising(self):
        with patch.object(app.shutil, "rmtree", side_effect=PermissionError("denied")):
            result = app.cleanup_chrome_cache(self.profile)
        self.assertEqual(len(result["errors"]), 2)
        self.assertTrue((self.default / "Cache/cached.bin").exists())


@unittest.skipUnless(Path("/Applications/Google Chrome.app").exists(), "installed Chrome")
class CacheCleanupBrowserTest(unittest.TestCase):
    def test_real_chrome_retains_cookies_preferences_and_local_storage(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as directory, sync_playwright() as playwright:
            profile = Path(directory) / "profile"
            origin = "http://cache-retention.test/"
            def launch():
                context = playwright.chromium.launch_persistent_context(str(profile), channel="chrome", headless=True)
                context.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<title>Owned cache test fixture</title>"))
                return context
            context = launch()
            try:
                context.add_cookies([{"name": "session_fixture", "value": "test-only", "url": origin, "expires": time.time() + 86400}])
                page = context.pages[0]
                page.goto(origin)
                page.evaluate("localStorage.setItem('session_fixture', 'test-only')")
                for name in ("Cache", "Code Cache"):
                    cache = profile / "Default" / name
                    cache.mkdir(parents=True, exist_ok=True)
                    (cache / "active-fixture").write_bytes(b"keep while Chrome is running")
                active = app.cleanup_chrome_cache(profile)
                self.assertTrue(active["skipped_reason"])
                self.assertEqual(active["removed"], [])
                self.assertTrue((profile / "Default/Cache/active-fixture").exists())
            finally:
                context.close()
            state_files = [profile / name for name in ("Local State", "Default/Preferences", "Default/Cookies", "Default/Network/Cookies")]
            before = {file: file.read_bytes() for file in state_files if file.is_file()}
            self.assertGreaterEqual(len(before), 3)
            for name in ("Cache", "Code Cache"):
                cache = profile / "Default" / name
                cache.mkdir(parents=True, exist_ok=True)
                (cache / "cleanup-fixture").write_bytes(b"cached data")
            result = app.cleanup_chrome_cache(profile)
            self.assertEqual(result["removed"], ["Default/Cache", "Default/Code Cache"])
            self.assertEqual(result["errors"], [])
            self.assertIsNone(result["skipped_reason"])
            self.assertEqual(before, {file: file.read_bytes() for file in before})
            context = launch()
            try:
                cookies = {cookie["name"]: cookie["value"] for cookie in context.cookies([origin])}
                self.assertEqual(cookies["session_fixture"], "test-only")
                page = context.pages[0]
                page.goto(origin)
                self.assertEqual(page.evaluate("localStorage.getItem('session_fixture')"), "test-only")
            finally:
                context.close()


class MainDualSearchTest(unittest.TestCase):
    def run_main(self, engine=None, broken_google=False, extra_args=(), candidate_count=1, save_results=False,
                 processing_exception=None, close_callback=None, launch_exception=None, process_hook=None):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            context = MagicMock()
            context.pages = [MagicMock()]
            playwright = MagicMock()
            playwright.__enter__.return_value = playwright
            playwright.chromium.launch_persistent_context.return_value = context
            playwright.chromium.launch_persistent_context.side_effect = launch_exception
            context.close.side_effect = close_callback
            def prepare(page, selected, name, **kwargs):
                if broken_google and selected == "google":
                    raise RuntimeError("Google unavailable")
                return "search_results"
            def process(candidate, *args, **kwargs):
                if process_hook is not None:
                    process_hook(candidate, *args, **kwargs)
                if processing_exception is not None:
                    raise processing_exception
                if save_results:
                    # 保存件数によるループ終了だけを検査し、画像の取得・保存は行わない。
                    return {**candidate, "status": "saved", "path": str(base / (candidate["title"] + ".png"))}
                return {**candidate, "status": "excluded", "reason": "テストで除外"}
            args = ["人物名", "--dest", str(base / "person"), "--cache", str(base / "cache"), "--no-preview"]
            args += list(extra_args)
            if engine:
                args += ["--engine", engine]
            with patch("playwright.sync_api.sync_playwright", return_value=playwright), patch.object(app, "prepare_image_search", side_effect=prepare) as preparation, patch.object(app, "image_candidates", return_value=iter({"title": f"G{i}"} for i in range(candidate_count))) as google, patch.object(app, "duckduckgo_image_candidates", return_value=iter({"title": f"D{i}"} for i in range(candidate_count))) as duckduckgo, patch.object(app, "process_candidate", side_effect=process) as processing, patch.object(app, "remember_saved"):
                code = app.main(args)
            report_path, = (base / "cache/runs").glob("*/results.json")
            report = json.loads(report_path.read_text())
            self.leftover_rejected = list((base / "cache/runs").glob("*/rejected"))
            return code, report, preparation, google, duckduckgo, processing

    def test_default_main_searches_both_with_shared_url_set(self):
        code, report, preparation, google, duckduckgo, processing = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(report["engines"], ["google", "duckduckgo"])
        self.assertEqual(report["duckduckgo_safesearch"], "off")
        self.assertEqual([c.args[1] for c in preparation.call_args_list], ["google", "duckduckgo"])
        self.assertEqual({c.kwargs["safesearch"] for c in preparation.call_args_list}, {"off"})
        self.assertEqual([c.args[0]["engine"] for c in processing.call_args_list], ["google", "duckduckgo"])
        self.assertIs(google.call_args.args[2], duckduckgo.call_args.args[2])

    def test_duckduckgo_safesearch_option_reaches_search_setup(self):
        code, report, preparation, *_ = self.run_main("duckduckgo", extra_args=["--duckduckgo-safesearch", "moderate"])
        self.assertEqual(code, 0)
        self.assertEqual(report["engines"], ["duckduckgo"])
        self.assertEqual(preparation.call_args.kwargs["safesearch"], "moderate")
        self.assertEqual(report["duckduckgo_safesearch"], "moderate")

    def test_report_has_same_shape_during_and_after_run(self):
        snapshots = []
        original = app.Path.write_text
        def capture(path, text, *args, **kwargs):
            if path.name == "results.json.tmp":
                snapshots.append(json.loads(text))
            return original(path, text, *args, **kwargs)
        with patch.object(app.Path, "write_text", capture):
            code, report, *_ = self.run_main("google", candidate_count=2)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(snapshots), 3)
        self.assertTrue(all(isinstance(item, dict) and item["person"] == "人物名" for item in snapshots))
        self.assertEqual([item["complete"] for item in snapshots], [False] * (len(snapshots) - 1) + [True])
        self.assertEqual(len(snapshots[0]["results"]), 1)
        self.assertTrue(report["complete"])

    def test_excluded_photo_copies_are_shared_within_a_run_and_removed_at_end(self):
        seen = []
        def hook(candidate, number, options, records, source_page, image_page, work, output, **kwargs):
            seen.append(kwargs["rejected"])
            (work / "rejected").mkdir(exist_ok=True)
            (work / "rejected" / f"rejected_{number:03d}.png").write_bytes(picture())
        code, report, *_ = self.run_main("google", candidate_count=2, process_hook=hook)
        self.assertEqual(code, 0)
        self.assertEqual(len(seen), 2)
        self.assertIs(seen[0], seen[1])
        self.assertEqual(self.leftover_rejected, [])

    def test_google_only_remains_available(self):
        code, report, preparation, google, duckduckgo, processing = self.run_main("google")
        self.assertEqual(code, 0)
        duckduckgo.assert_not_called()
        self.assertEqual(report["engines"], ["google"])

    def test_cleanup_follows_close_on_success_stop_interrupt_and_error(self):
        for failure in (None, app.StopRun("終了"), KeyboardInterrupt(), app.PersonDetectionError("検出エラー")):
            with self.subTest(failure=type(failure).__name__):
                events = []
                def cleanup(profile):
                    events.append("cleanup")
                    return {"removed": ["Default/Cache", "Default/Code Cache"], "errors": [], "skipped_reason": None}
                with patch.object(app, "cleanup_chrome_cache", side_effect=cleanup):
                    code, report, *_ = self.run_main("google", processing_exception=failure, close_callback=lambda: events.append("close"))
                self.assertEqual(events, ["close", "cleanup"])
                self.assertEqual(code, 0 if failure is None else 1)
                self.assertEqual(len(report["chrome_cache_cleanup"]["removed"]), 2)

    def test_launch_or_close_failure_does_not_delete_cache(self):
        def fail_close():
            raise RuntimeError("close failed")
        for kwargs in ({"launch_exception": RuntimeError("profile in use")},
                       {"close_callback": fail_close}):
            with self.subTest(kwargs=list(kwargs)), patch.object(app, "cleanup_chrome_cache") as cleanup:
                code, report, *_ = self.run_main("google", **kwargs)
                self.assertEqual(code, 1)
                cleanup.assert_not_called()

    def test_cleanup_error_is_reported_without_discarding_saved_results(self):
        result = {"removed": [], "errors": [{"path": "Default/Cache", "reason": "denied"}], "skipped_reason": None}
        with patch.object(app, "cleanup_chrome_cache", return_value=result):
            code, report, *_ = self.run_main("google", save_results=True)
        self.assertEqual(code, 0)
        self.assertEqual(report["saved_count"], 1)
        self.assertEqual(report["chrome_cache_cleanup"], result)

    def test_default_and_explicit_unlimited_count_continue_beyond_twenty_saves(self):
        for args in ([], ["--count", "-1"]):
            with self.subTest(args=args):
                code, report, *_, processing = self.run_main("google", extra_args=args, candidate_count=25, save_results=True)
                self.assertEqual(code, 0)
                self.assertEqual(report["count_limit"], -1)
                self.assertEqual(report["saved_count"], 25)
                self.assertEqual(processing.call_count, 25)

    def test_positive_count_stops_after_requested_saves_but_exclusions_do_not_count(self):
        code, report, *_, processing = self.run_main("google", extra_args=["--count", "3"], candidate_count=25, save_results=True)
        self.assertEqual(code, 0)
        self.assertEqual(report["count_limit"], 3)
        self.assertEqual(report["saved_count"], 3)
        self.assertEqual(processing.call_count, 3)
        code, report, *_, processing = self.run_main("google", extra_args=["--count", "3"], candidate_count=25)
        self.assertEqual(code, 0)
        self.assertEqual(report["saved_count"], 0)
        self.assertEqual(processing.call_count, 25)

    def test_zero_and_invalid_negative_count_are_rejected_before_work(self):
        for count in ("0", "-2"):
            with self.subTest(count=count), patch("sys.stderr", new=io.StringIO()), patch.object(app, "scan_existing") as scan:
                with self.assertRaises(SystemExit) as error:
                    app.main(["人物名", "--count", count])
                self.assertEqual(error.exception.code, 2)
                scan.assert_not_called()

    def test_unlimited_cli_options_are_accepted_and_recorded(self):
        code, report, *_ = self.run_main(extra_args=["--page-images", "-1", "--sibling-pages", "-1"])
        self.assertEqual(code, 0)
        self.assertEqual(report["discovery"]["page_images_limit"], -1)
        self.assertEqual(report["discovery"]["sibling_pages_limit"], -1)

    def test_limit_below_minus_one_is_rejected_before_work(self):
        for flag in ("--page-images", "--sibling-pages"):
            with self.subTest(flag=flag), patch("sys.stderr", new=io.StringIO()), patch.object(app, "scan_existing") as scan:
                with self.assertRaises(SystemExit) as error:
                    app.main(["人物名", flag, "-2"])
                self.assertEqual(error.exception.code, 2)
                scan.assert_not_called()

    def test_duckduckgo_continues_after_google_setup_failure(self):
        code, report, preparation, google, duckduckgo, processing = self.run_main(broken_google=True)
        self.assertEqual(code, 1)
        self.assertIn("Google unavailable", report["search_errors"]["google"])
        self.assertEqual([c.args[0]["engine"] for c in processing.call_args_list], ["duckduckgo"])


class ShellLaunchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.standalone = self.base / "standalone file.sh"
        shutil.copy2(SCRIPT, self.standalone)
        self.cache = self.base / "cache"
        interpreter = self.cache / "venv/bin/python"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n')
        interpreter.chmod(0o755)
        self.env = {**os.environ, "PERSON_IMAGES_CACHE": str(self.cache),
                    "PERSON_IMAGES_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}

    def tearDown(self):
        self.temp.cleanup()

    def test_single_file_runs_after_moving_and_via_path_symlink(self):
        links = self.base / "bin"
        links.mkdir()
        (links / "person-images").symlink_to("../standalone file.sh")
        (links / "chained").symlink_to("person-images")
        self.env["PATH"] = str(links) + os.pathsep + self.env.get("PATH", "")
        for command in (str(self.standalone), "person-images", "chained"):
            with self.subTest(command=command):
                result = subprocess.run([command, "--help-all"], cwd="/private/tmp", env=self.env,
                                        text=True, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--min-size", result.stdout)
                self.assertIn("usage: person-images", result.stdout)

    @unittest.skipUnless(sys.platform == "darwin", "macOS entry point")
    def test_fatal_error_keeps_complete_details_and_processing_stage(self):
        package = self.base / "diagnostic-modules" / "playwright"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "sync_api.py").write_text('def sync_playwright():\n    raise RuntimeError("Timeout 8000ms exceeded.\\nCall log: waiting for setting link")\n')
        self.env["PYTHONPATH"] = str(package.parent)
        result = subprocess.run([str(self.standalone), "人物名", "--dest", str(self.base / "empty-person")],
                                cwd="/private/tmp", env=self.env, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1, result.stderr)
        report_path, = (self.cache / "runs").glob("*/results.json")
        report = json.loads(report_path.read_text())
        self.assertIn("Call log: waiting for setting link", report["interruption"])
        self.assertEqual(report["interruption_stage"], "Chromeの起動")
        self.assertIn("終了箇所: Chromeの起動", result.stderr)

    @unittest.skipUnless(sys.platform == "darwin", "macOS entry point")
    def test_terminal_stdin_and_arguments_reach_embedded_application(self):
        fake_modules = self.base / "fake-modules"
        package = fake_modules / "playwright"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "sync_api.py").write_text('''class FakePlaywright:
    def __init__(self):
        self.chromium = self
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def launch_persistent_context(self, *args, **kwargs):
        from __main__ import ask, StopRun
        assert kwargs["no_viewport"] is True
        assert "--start-maximized" in kwargs["args"]
        assert ask("terminal stdin test", terminal=True) is True
        raise StopRun("TERMINAL_STDIN_OK")
def sync_playwright():
    return FakePlaywright()
''')
        self.env["PYTHONPATH"] = str(fake_modules)
        destination = self.base / "empty person folder"
        result = subprocess.run([str(self.standalone), "人物 名", "--terminal", "--dest", str(destination)],
                                cwd="/private/tmp", env=self.env, input="y\n", text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("TERMINAL_STDIN_OK", result.stderr)
        report_path, = (self.cache / "runs").glob("*/results.json")
        report = json.loads(report_path.read_text())
        self.assertEqual(report["person"], "人物 名")
        self.assertEqual(Path(report["output"]).parent, destination)
        self.assertEqual(report["interruption"], "TERMINAL_STDIN_OK")
        self.assertEqual(report["saved_count"], 0)
        self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
