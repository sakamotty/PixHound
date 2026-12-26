import contextlib
from contextlib import contextmanager
import importlib.util
import io
import json
from pathlib import Path
import queue
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
import bridge

spec = importlib.util.spec_from_file_location("reference", ENGINE / "upstream/test_person_images.py")
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.work = self.base / "work"
        self.work.mkdir()
        self.output = self.base / "person/collected_2026-12-12"
        self.options = SimpleNamespace(name="人物名", terminal=False, min_size=500)
        self.candidate = {"title": "写真", "image_url": "https://example.com/photo.png", "page_url": "https://example.com/source"}
        self.metadata = {"title": "人物名の写真", "images": [{"urls": [self.candidate["image_url"]], "description": "人物名"}]}
        self.events = []

    def configured(self, mode="person", decide="exclude"):
        engine = bridge.load_engine()
        adapter = bridge.Bridge(engine, mode, emit=lambda event, **payload: self.events.append((event, payload))).install()
        def emit(event, **payload):
            self.events.append((event, payload))
            if event == "review":
                adapter.answers.put({"id": payload["id"], "action": decide})
        adapter.emit = emit
        return engine, adapter

    def process(self, engine, *, data=None, metadata=None, records=None, rejected=None, detected=True, number=1):
        data = data or reference.picture(600, 800)
        with patch.object(engine, "download", return_value=data), patch.object(engine, "load_source_page", return_value={"metadata": self.metadata if metadata is None else metadata, "final_url": self.candidate["page_url"]}):
            if detected is not None:
                with patch.object(engine, "person_presence", return_value={"method": "fixture", "detected": detected}):
                    return engine.process_candidate(self.candidate, number, self.options, records if records is not None else [], reference.Page(), reference.Page(), self.work, self.output, rejected=rejected)
            return engine.process_candidate(self.candidate, number, self.options, records if records is not None else [], reference.Page(), reference.Page(), self.work, self.output, rejected=rejected)

    def test_headless_authentication_stops_without_invisible_review_or_wait(self):
        for mode in ('person', 'general'):
            engine = bridge.load_engine()
            events = []
            answers = MagicMock()
            adapter = bridge.Bridge(engine, mode, headless=True, answers=answers,
                                    emit=lambda event, **payload: events.append((event, payload))).install()
            page = MagicMock()
            with self.assertRaises(engine.StopRun) as stopped:
                adapter.ask('original access check', page=page, authentication=True)
            self.assertEqual(str(stopped.exception), bridge.text('review.headless_authentication'))
            self.assertEqual(events, [('error', {'message': bridge.text('review.headless_authentication')})])
            page.bring_to_front.assert_not_called()
            answers.get.assert_not_called()

    def test_headless_image_reviews_can_still_save_in_both_modes(self):
        for mode in ('person', 'general'):
            engine, adapter = self.configured(mode, decide='save')
            adapter.headless = True
            result = self.process(engine)
            self.assertEqual(result['status'], 'saved')
            self.assertEqual(Path(result['path']).read_bytes(), reference.picture(600, 800))
            self.assertTrue(any(kind == 'review' and not payload['authentication'] for kind, payload in self.events))

    def test_person_rules_are_original_functions(self):
        engine = bridge.load_engine()
        names = ("person_name_evidence", "person_presence", "photo_key", "same_article_link", "scan_existing", "similar_images", "target_folder", "save_exclusive", "page_image_candidates", "sibling_page_urls", "cleanup_chrome_cache")
        originals = {name: getattr(engine, name) for name in names}
        bridge.Bridge(engine).install()
        for name, original in originals.items():
            self.assertIs(getattr(engine, name), original, name)
        # Gallery pagination is the user-requested adapter change; page images are still judged by the original.
        self.assertEqual(engine.expanded_candidates.__module__, "pagination")

    def test_ad_tracking_images_are_excluded_before_any_network_or_review(self):
        for mode in ("person", "general"):
            for url in (
                "http://www.assoc-amazon.jp/e/ir?t=example-22&l=as2&o=9",
                "http://ir-jp.amazon-adsystem.com/e/ir?t=example-22",
                "https://ad.doubleclick.net/pixel",
                "https://pagead2.googlesyndication.com/pagead/imgad?id=1",
                "https://WWW.ASSOC-AMAZON.JP.:80/e/ir",
            ):
                with self.subTest(mode=mode, url=url):
                    engine, adapter = self.configured(mode)
                    adapter.excluded_index = self.base / "excluded.json"
                    candidate = {**self.candidate, "image_url": url}
                    with patch.object(engine, "load_source_page") as source, patch.object(engine, "download") as download:
                        result = engine.process_candidate(candidate, 1, self.options, [], reference.Page(),
                                                          reference.Page(), self.work, self.output, rejected=[])
                    self.assertEqual(result["status"], "excluded")
                    self.assertEqual(result["reason"], bridge.text("reason.ad_tracking_image"))
                    source.assert_not_called()
                    download.assert_not_called()
                    self.assertFalse(any(kind == "review" for kind, _ in self.events))
                    self.assertFalse(adapter.excluded_index.exists())
                    self.assertFalse(self.output.exists())

    def test_gallery_ads_do_not_use_the_page_image_limit(self):
        for mode in ("person", "general"):
            with self.subTest(mode=mode):
                engine, _ = self.configured(mode)
                metadata = {**self.metadata, "images": [
                    {"urls": ["http://www.assoc-amazon.jp/e/ir"], "description": self.options.name},
                    {"urls": ["http://ir-jp.amazon-adsystem.com/e/ir"], "description": self.options.name},
                    *self.metadata["images"],
                ]}
                candidates = list(engine.page_image_candidates(metadata, self.candidate["page_url"],
                                  self.options.name, set(), 1, "same_page", self.candidate["page_url"]))
                self.assertEqual([item["image_url"] for item in candidates], [self.candidate["image_url"]])

    def test_ad_filter_keeps_photos_and_original_decoration_rules(self):
        for mode in ("person", "general"):
            engine = bridge.load_engine()
            original = engine.non_photo_reason
            bridge.Bridge(engine, mode, emit=lambda *args, **kwargs: None).install()
            for url, description in (
                ("https://images-na.ssl-images-amazon.com/images/I/photo.jpg", ""),
                ("https://m.media-amazon.com/images/I/photo.jpg", ""),
                ("https://example.com/photos/ad-2026.jpg", ""),
                ("https://assoc-amazon.jp.example.com/photo.jpg", ""),
                ("https://notassoc-amazon.jp/photo.jpg", ""),
                ("https://example.com/photo.jpg?source=ir-jp.amazon-adsystem.com", ""),
                ("https://assoc-amazon.jp@example.com/photo.jpg", ""),
                ("https://example.com/logo.png", ""),
                ("https://example.com/photo.jpg", "バナー画像"),
                ("https://example.com/vector.svg", ""),
            ):
                with self.subTest(mode=mode, url=url, description=description):
                    self.assertEqual(engine.non_photo_reason(url, description), original(url, description))

    def encoded(self, image, fmt, **options):
        buffer = io.BytesIO()
        image.save(buffer, fmt, **options)
        return buffer.getvalue()

    def photo(self, width=600, height=800):
        from PIL import Image
        image = Image.linear_gradient("L").resize((width, height)).convert("RGB")
        image.paste((200, 30, 30), (50, 60, 250, 300))
        return image

    def existing(self, engine, data, name="saved.jpg"):
        path = self.base / "person" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return [{**engine.inspect_existing(path, data), "path": str(path)}]

    def exif(self, **tags):
        from PIL import Image
        exif = Image.Exif()
        for tag, value in tags.items():
            exif[{"model": 0x0110, "orientation": 0x0112, "description": 0x010E}[tag]] = value
        return exif.tobytes()

    def same_pixel_reason(self, result):
        return result["reason"] == bridge.text("reason.same_pixels")

    def test_metadata_only_differences_are_the_same_image(self):
        from PIL import PngImagePlugin
        image = self.photo()
        first, second = PngImagePlugin.PngInfo(), PngImagePlugin.PngInfo()
        first.add_text("Comment", "site A")
        second.add_text("Comment", "site B")
        for saved, candidate in [
            (self.encoded(image, "JPEG", quality=90, exif=self.exif(model="Camera A", description="A")),
             self.encoded(image, "JPEG", quality=90)),
            (self.encoded(image, "PNG", pnginfo=first), self.encoded(image, "PNG", pnginfo=second, dpi=(350, 350))),
            # Lossless: an orientation tag and a pre-rotated copy display the same pixels.
            (self.encoded(image, "PNG", exif=self.exif(orientation=6)),
             self.encoded(image.rotate(-90, expand=True), "PNG")),
        ]:
            with self.subTest(fmt=saved[:4], size=len(saved)):
                self.events = []
                engine, _ = self.configured(decide="save")
                records = self.existing(engine, saved)
                result = self.process(engine, data=candidate, records=records)
                self.assertEqual(result["status"], "excluded")
                self.assertTrue(self.same_pixel_reason(result))
                self.assertEqual(result["matches"], [records[0]["path"]])
                self.assertFalse(any(kind == "review" for kind, _ in self.events))
                self.assertEqual(self.events[-1][1]["status"], "excluded")

    def test_visible_differences_still_go_to_comparison(self):
        from PIL import ImageCms
        image = self.photo()
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        for label, saved, candidate in [
            ("colour profile", self.encoded(image, "PNG"), self.encoded(image, "PNG", icc_profile=profile)),
            ("orientation", self.encoded(image, "JPEG", quality=90),
             self.encoded(image, "JPEG", quality=90, exif=self.exif(orientation=3))),
            ("recompressed", self.encoded(image, "JPEG", quality=95), self.encoded(image, "JPEG", quality=70)),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved))
                self.assertFalse(self.same_pixel_reason(result))
                self.assertTrue(any(kind == "review" for kind, _ in self.events))

    def test_pixels_are_compared_exactly(self):
        from PIL import Image
        def deep(value):
            return self.encoded(Image.new("I;16", (600, 800), value), "PNG")
        def animation(second, fmt):
            frames = [Image.new("RGB", (600, 800), (220, 0, 0)), Image.new("RGB", (600, 800), second)]
            return self.encoded(frames[0], fmt, save_all=True, append_images=frames[1:], duration=200, loop=0, **({"lossless": True} if fmt == "WEBP" else {}))
        still = self.encoded(Image.new("RGB", (600, 800), (220, 0, 0)), "PNG")
        for label, saved, candidate in [
            ("16-bit values that round to the same 8-bit value", deep(1000), deep(50000)),
            ("animation with another second frame", animation((0, 0, 220), "GIF"), animation((0, 220, 0), "GIF")),
            ("animated WebP", animation((0, 0, 220), "WEBP"), animation((0, 220, 0), "WEBP")),
            ("animation whose first frame is a saved still", still, animation((0, 0, 220), "GIF")),
            ("still whose pixels are a saved animation's first frame", animation((0, 0, 220), "GIF"), still),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="saved" + str(len(saved))))
                self.assertFalse(self.same_pixel_reason(result))
        # Exact 16-bit pixels with other metadata are still the same image.
        from PIL import PngImagePlugin
        note = PngImagePlugin.PngInfo()
        note.add_text("Comment", "another site")
        engine, _ = self.configured()
        records = self.existing(engine, deep(1000), name="deep.png")
        result = self.process(engine, data=self.encoded(Image.new("I;16", (600, 800), 1000), "PNG", pnginfo=note), records=records)
        self.assertTrue(self.same_pixel_reason(result))

    def png_chunk(self, kind, body):
        import struct, zlib
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    def deep_colour_png(self, value, extra=b""):
        """A 16-bit RGB PNG, which Pillow decodes to 8 bits per channel."""
        import struct, zlib
        width, height = 600, 800
        row = b"\0" + struct.pack(">HHH", value, value, value) * width
        header = self.png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 16, 2, 0, 0, 0))
        return (b"\x89PNG\r\n\x1a\n" + header + extra + self.png_chunk(b"IDAT", zlib.compress(row * height))
                + self.png_chunk(b"IEND", b""))

    def with_gamma(self, data, gamma):
        import struct
        end = 8 + 25  # signature + IHDR chunk
        return data[:end] + self.png_chunk(b"gAMA", struct.pack(">I", gamma)) + data[end:]

    def test_unclear_cases_are_left_to_the_comparison_screen(self):
        from PIL import PngImagePlugin
        image = self.photo()
        note = PngImagePlugin.PngInfo()
        note.add_text("Comment", "another site")
        plain = self.encoded(image, "PNG")
        for label, saved, candidate in [
            ("16-bit colour values that decode alike", self.deep_colour_png(0x1201), self.deep_colour_png(0x12FE)),
            ("16-bit colour with only other metadata",
             self.deep_colour_png(0x1201), self.deep_colour_png(0x1201, self.png_chunk(b"tEXt", b"Comment\0other"))),
            ("another PNG gamma", self.with_gamma(plain, 45455), self.with_gamma(plain, 100000)),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="saved.png"))
                self.assertFalse(self.same_pixel_reason(result))
        # The same gamma with other metadata is still the same image.
        engine, _ = self.configured()
        records = self.existing(engine, self.with_gamma(plain, 45455), name="gamma.png")
        result = self.process(engine, data=self.with_gamma(self.encoded(image, "PNG", pnginfo=note), 45455), records=records)
        self.assertTrue(self.same_pixel_reason(result))

    def test_png_colour_chunks_pillow_does_not_read_are_compared(self):
        from PIL import PngImagePlugin
        image = self.photo()
        note = PngImagePlugin.PngInfo()
        note.add_text("Comment", "another site")
        plain, noted = self.encoded(image, "PNG"), self.encoded(image, "PNG", pnginfo=note)
        def chunk(data, kind, body):
            end = 8 + 25  # signature + IHDR chunk
            return data[:end] + self.png_chunk(kind, body) + data[end:]
        bt709, bt2020 = bytes([1, 13, 0, 1]), bytes([9, 13, 0, 1])
        for label, saved, candidate in [
            ("another cICP", chunk(plain, b"cICP", bt709), chunk(plain, b"cICP", bt2020)),
            ("cICP on one side only", plain, chunk(plain, b"cICP", bt2020)),
            ("an unknown chunk that differs", chunk(plain, b"zzZz", b"a"), chunk(plain, b"zzZz", b"b")),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="saved.png"))
                self.assertFalse(self.same_pixel_reason(result))
        # The same cICP with only other metadata is still the same image.
        engine, _ = self.configured()
        records = self.existing(engine, chunk(plain, b"cICP", bt709), name="cicp.png")
        result = self.process(engine, data=chunk(noted, b"cICP", bt709), records=records)
        self.assertTrue(self.same_pixel_reason(result))

    def gif_with_application(self, data, identifier, payload):
        flags = data[10]
        start = 13 + (3 * (2 << (flags & 7)) if flags & 0x80 else 0)
        blocks = b"".join(bytes([len(payload[i:i + 255])]) + payload[i:i + 255] for i in range(0, len(payload), 255))
        return data[:start] + b"\x21\xff\x0b" + identifier + blocks + b"\x00" + data[start:]

    def test_unusual_file_structures_are_left_to_the_comparison_screen(self):
        import struct
        from PIL import Image, ImageCms
        image = self.photo()
        plain = self.encoded(image, "PNG")
        text = self.png_chunk(b"tEXt", b"Comment\0first")
        def misplaced(value):  # a chunk before IHDR hides the 16-bit colour depth
            deep = self.deep_colour_png(value)
            return deep[:8] + text + deep[8:]
        jpeg = self.encoded(image, "JPEG", quality=90)
        mpf = b"\xff\xe2" + struct.pack(">H", 2 + 4 + 8) + b"MPF\x00" + b"\0" * 8
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        gif = self.encoded(image.convert("P"), "GIF")
        for label, saved, candidate in [
            ("a PNG cut short", plain, plain[:-2]),
            ("a PNG with a wrong checksum", plain, plain[:-1] + bytes([plain[-1] ^ 1])),
            ("a chunk before IHDR", misplaced(0x12FE), misplaced(0x1201)),
            ("non-square PNG pixels", plain, self.with_chunk(plain, b"pHYs", struct.pack(">IIB", 2835, 5670, 1))),
            ("a multi-picture JPEG such as an HDR gain map", jpeg, jpeg[:2] + mpf + jpeg[2:]),
            ("a GIF colour profile", gif, self.gif_with_application(gif, b"ICCRGBG1012", icc)),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="saved.bin"))
                self.assertFalse(self.same_pixel_reason(result))
        # Plain GIFs and square-pixel PNGs with only other metadata are still the same image.
        for saved, candidate in [
            (gif, self.gif_with_application(gif, b"XMP DataXMP", b"<x:xmpmeta/>")),
            (plain, self.with_chunk(plain, b"pHYs", struct.pack(">IIB", 5670, 5670, 1))),
        ]:
            engine, _ = self.configured()
            result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="same.bin"))
            self.assertTrue(self.same_pixel_reason(result))

    def test_gif_text_drawing_double_headers_and_damaged_files(self):
        import struct
        image = self.photo()
        gif = self.encoded(image.convert("P"), "GIF")
        def drawn(text):  # a plain text extension draws text over the image
            body = b"\x21\x01\x0c" + struct.pack("<HHHHBBBB", 0, 0, 100, 20, 8, 16, 1, 0) + bytes([len(text)]) + text + b"\x00"
            return gif[:-1] + body + gif[-1:]
        def doubled(value):  # an 8-bit IHDR followed by the 16-bit one that is decoded
            deep = self.deep_colour_png(value)
            first = self.png_chunk(b"IHDR", struct.pack(">IIBBBBB", 600, 800, 8, 2, 0, 0, 0))
            return deep[:8] + first + deep[8:]
        for label, saved, candidate in [
            ("other text drawn by a GIF", drawn(b"A"), drawn(b"B")),
            ("a second IHDR", doubled(0x1201), doubled(0x12FE)),
        ]:
            with self.subTest(label):
                self.events = []
                engine, _ = self.configured(decide="exclude")
                result = self.process(engine, data=candidate, records=self.existing(engine, saved, name="saved.bin"))
                self.assertFalse(self.same_pixel_reason(result))
        # A damaged saved GIF of the same size neither matches nor stops the candidate.
        self.events = []
        engine, _ = self.configured(decide="exclude")
        damaged = self.existing(engine, gif[:-1] + b"\x21\xff", name="damaged.gif")
        result = self.process(engine, data=self.encoded(image, "PNG"), records=damaged)
        self.assertEqual(result["status"], "excluded")
        self.assertTrue(any(kind == "review" for kind, _ in self.events))

    def test_an_error_in_the_added_check_never_stops_the_original_processing(self):
        import same_pixels
        data = self.encoded(self.photo(), "PNG")
        self.events = []
        engine, _ = self.configured(decide="exclude")
        records = self.existing(engine, self.encoded(self.photo(), "PNG", dpi=(72, 72)), name="saved.png")
        with patch.object(same_pixels.SamePixels, "matches", side_effect=RuntimeError("unexpected")):
            result = self.process(engine, data=data, records=records)
        self.assertFalse(self.same_pixel_reason(result))
        self.assertTrue(any(kind == "review" for kind, _ in self.events))

    def with_chunk(self, data, kind, body):
        end = 8 + 25  # signature + IHDR chunk
        return data[:end] + self.png_chunk(kind, body) + data[end:]

    def test_saved_files_that_cannot_be_read_exactly_are_not_matched(self):
        import same_pixels
        candidate = self.encoded(self.photo(), "PNG")
        heic = self.base / "saved.heic"
        heic.write_bytes(b"\0\0\0\x18ftypheic" + b"\0" * 64)
        info = {"sha256": "candidate", "width": 600, "height": 800}
        record = {"path": str(heic), "sha256": "saved", "width": 600, "height": 800}
        self.assertEqual(same_pixels.SamePixels().matches(candidate, info, [record]), [])

    def test_byte_identical_and_small_files_keep_the_original_reasons(self):
        image = self.photo()
        data = self.encoded(image, "PNG")
        engine, _ = self.configured()
        result = self.process(engine, data=data, records=self.existing(engine, data))
        self.assertIn("SHA256", result["reason"])
        small = self.photo(400, 400)
        engine, _ = self.configured()
        records = self.existing(engine, self.encoded(small, "PNG", dpi=(72, 72)))
        result = self.process(engine, data=self.encoded(small, "PNG", dpi=(300, 300)), records=records)
        self.assertIn("サイズ不足", result["reason"])

    def test_person_missing_name_rejects_before_review(self):
        engine, _ = self.configured(decide="save")
        result = self.process(engine, metadata={"title": "風景", "images": []})
        self.assertEqual(result["status"], "excluded")
        self.assertFalse(any(kind == "review" for kind, _ in self.events))

    def test_person_no_presence_rejects_before_review(self):
        engine, _ = self.configured(decide="save")
        result = self.process(engine, detected=False)
        self.assertEqual(result["status"], "excluded")
        self.assertFalse(any(kind == "review" for kind, _ in self.events))

    def test_save_preserves_original_and_extension(self):
        engine, _ = self.configured(decide="save")
        data = reference.picture(600, 800, fmt="WEBP")
        result = self.process(engine, data=data)
        self.assertEqual(result["status"], "saved")
        self.assertEqual(Path(result["path"]).read_bytes(), data)
        self.assertEqual(Path(result["path"]).suffix, ".webp")
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertNotIn(bridge.text("review.legacy_save_instruction"), review["question"])
        self.assertNotIn("\n\n", review["question"])
        self.assertNotIn(bridge.text("review.legacy_source_tab_hint"), review["question"])
        self.assertIsNone(review["comparison_path"])
        self.assertFalse(Path(review["image_path"]).exists())

    def test_person_exact_duplicate_never_asks(self):
        engine, _ = self.configured(decide="save")
        data = reference.picture(600, 800)
        record = {**engine.inspect_image(data), "path": "existing.png"}
        result = self.process(engine, data=data, records=[record])
        self.assertEqual(result["status"], "excluded")
        self.assertIn("SHA256", result["reason"])
        self.assertFalse(any(kind == "review" for kind, _ in self.events))

    def test_excluded_same_or_smaller_is_suppressed_larger_is_compared(self):
        engine, _ = self.configured()
        rejected = []
        first = self.process(engine, rejected=rejected)
        self.assertEqual(first["decision"], "exclude")
        self.assertEqual(len(rejected), 1)
        self.events.clear()
        self.process(engine, rejected=rejected, number=2)
        self.assertFalse(any(kind == "review" for kind, _ in self.events))
        self.process(engine, data=reference.picture(1200, 1600), rejected=rejected, number=3)
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertIn("EXCLUDED", review["question"])
        self.assertIsNotNone(review["comparison_path"])
        self.assertNotEqual(review["image_path"], review["comparison_path"])

    def existing_record(self, engine, width=600, height=800, folder=None):
        data = reference.picture(width, height)
        path = (folder or self.output.parent / "過去の保存") / f"既存_{width}x{height}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {**engine.inspect_image(data), "path": str(path)}

    def replacing(self, adapter, *, replace=True, trash=None):
        """Answer the review with save, then answer the trash request like the app (moving files aside)."""
        trash_folder = self.base / "trash"
        def emit(event, **payload):
            self.events.append((event, payload))
            if event == "review":
                adapter.answers.put({"id": payload["id"], "action": "save", **({"replace": True} if replace else {})})
            if event == "trash":
                if trash is not None:
                    return trash(payload)
                trash_folder.mkdir(exist_ok=True)
                moved = []
                for path in payload["paths"]:
                    target = trash_folder / Path(path).name
                    Path(path).rename(target)
                    moved.append({"path": path, "trash_path": str(target)})
                adapter.answers.put({"id": payload["id"], "action": "trashed", "trashed": moved, "failed": []})
        adapter.emit = emit

    def test_comparison_lists_each_compared_file_with_replaceable_flag(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine)
        self.process(engine, data=reference.picture(1200, 1600), records=[record])
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertEqual((review["candidate_width"], review["candidate_height"]), (1200, 1600))
        self.assertEqual(len(review["matches"]), 1)
        match = review["matches"][0]
        self.assertEqual((match["label"], match["kind"], match["width"], match["height"]), ("EXISTING 1", "existing", 600, 800))
        self.assertEqual(match["path"], str(Path(record["path"]).resolve()))
        self.assertTrue(match["replaceable"])

    def test_save_with_replace_trashes_smaller_existing_after_saving(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine)
        records = [record]
        saved_before_trash = []
        def trash(payload):
            saved_before_trash.append(any(path.is_file() for path in self.output.glob("*")))
            target = self.base / "trash.png"
            Path(payload["paths"][0]).rename(target)
            adapter.answers.put({"id": payload["id"], "action": "trashed", "trashed": [{"path": payload["paths"][0], "trash_path": str(target)}], "failed": []})
        self.replacing(adapter, trash=trash)
        result = self.process(engine, data=reference.picture(1200, 1600), records=records)
        self.assertEqual(result["status"], "saved")
        self.assertEqual(saved_before_trash, [True])
        self.assertFalse(Path(record["path"]).exists())
        self.assertEqual(result["replaced"][0]["path"], str(Path(record["path"]).resolve()))
        self.assertEqual((result["replaced"][0]["width"], result["replaced"][0]["height"]), (600, 800))
        self.assertEqual([item["path"] for item in records], [result["path"]])
        self.assertEqual(next(payload for kind, payload in self.events if kind == "result")["replaced"], result["replaced"])

    def test_save_without_replace_keeps_existing(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine)
        self.replacing(adapter, replace=False)
        result = self.process(engine, data=reference.picture(1200, 1600), records=[record])
        self.assertEqual(result["status"], "saved")
        self.assertTrue(Path(record["path"]).exists())
        self.assertNotIn("replaced", result)
        self.assertFalse(any(kind == "trash" for kind, _ in self.events))

    def test_exclude_never_trashes_even_if_replace_was_offered(self):
        engine, adapter = self.configured(decide="exclude")
        record = self.existing_record(engine)
        result = self.process(engine, data=reference.picture(1200, 1600), records=[record])
        self.assertEqual(result["status"], "excluded")
        self.assertTrue(Path(record["path"]).exists())
        self.assertFalse(any(kind == "trash" for kind, _ in self.events))

    def test_same_size_existing_is_replaceable(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine, 1200, 1600)
        self.replacing(adapter)
        self.process(engine, data=reference.picture(1200, 1600, variant=True), records=[record])
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertTrue(review["matches"][0]["replaceable"])

    def test_larger_existing_is_not_replaceable(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine, 1200, 1600)
        self.replacing(adapter)
        result = self.process(engine, data=reference.picture(600, 800), records=[record])
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertFalse(review["matches"][0]["replaceable"])
        self.assertEqual(result["status"], "saved")
        self.assertTrue(Path(record["path"]).exists())
        self.assertFalse(any(kind == "trash" for kind, _ in self.events))

    def test_existing_outside_destination_is_not_replaceable(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine, folder=self.base / "elsewhere")
        self.replacing(adapter)
        self.process(engine, data=reference.picture(1200, 1600), records=[record])
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertFalse(review["matches"][0]["replaceable"])
        self.assertTrue(Path(record["path"]).exists())

    def test_excluded_matches_are_listed_but_never_replaceable(self):
        engine, adapter = self.configured()
        rejected = []
        self.process(engine, rejected=rejected)
        self.events.clear()
        self.replacing(adapter)
        self.process(engine, data=reference.picture(1200, 1600), rejected=rejected, number=2)
        review = next(payload for kind, payload in self.events if kind == "review")
        self.assertEqual([(item["kind"], item["replaceable"]) for item in review["matches"]], [("excluded", False)])
        self.assertTrue(review["matches"][0]["label"].startswith("EXCLUDED"))
        self.assertFalse(any(kind == "trash" for kind, _ in self.events))

    def test_stop_while_trashing_keeps_saved_result_and_stops_next_review(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine)
        self.replacing(adapter, trash=lambda payload: adapter.answers.put({"action": "stop"}))
        result = self.process(engine, data=reference.picture(1200, 1600), records=[record])
        self.assertEqual(result["status"], "saved")
        self.assertTrue(Path(record["path"]).exists())
        self.assertIn("replace_errors", result)
        adapter.images = ["/tmp/self-created-fixture.png"]
        with self.assertRaises(engine.StopRun):
            adapter.ask("確認")

    def test_only_offered_paths_are_accepted_from_the_trash_answer(self):
        engine, adapter = self.configured()
        record = self.existing_record(engine)
        outside = self.existing_record(engine, folder=self.base / "elsewhere")
        records = [record, outside]
        not_offered = str(Path(outside["path"]).resolve())
        def trash(payload):
            self.assertEqual(payload["paths"], [str(Path(record["path"]).resolve())])
            adapter.answers.put({"id": payload["id"], "action": "trashed", "trashed": [{"path": not_offered, "trash_path": "x"}], "failed": []})
        self.replacing(adapter, trash=trash)
        result = self.process(engine, data=reference.picture(1200, 1600), records=records)
        self.assertEqual(result["replaced"], [])
        self.assertIn(outside["path"], [item["path"] for item in records])

    def test_general_can_save_non_person_without_name(self):
        engine, _ = self.configured(mode="general", decide="save")
        metadata = {"title": "夏の公園", "images": [{"urls": [self.candidate["image_url"]], "description": "青空"}]}
        result = self.process(engine, metadata=metadata, detected=None)
        self.assertEqual(result["status"], "saved")
        self.assertTrue(result["person_presence"]["skipped"])
        self.assertEqual(result["name_match"]["method"], "general_source_image")
        question = next(payload["question"] for kind, payload in self.events if kind == "review")
        self.assertNotIn("本人の写真", question)
        self.assertNotIn("採用条件に合う画像なら", question)
        self.assertNotIn("\n\n", question)
        self.assertNotIn("人物・サイズ", question)
        self.assertNotIn(bridge.text("review.legacy_source_tab_hint"), question)

    def test_general_keeps_size_and_duplicate_filters(self):
        engine, _ = self.configured(mode="general", decide="save")
        result = self.process(engine, data=reference.picture(499, 900), detected=None)
        self.assertEqual(result["status"], "excluded")
        self.assertIn("サイズ不足", result["reason"])
        data = reference.picture(600, 800)
        records = [{**engine.inspect_image(data), "path": "existing.png"}]
        result = self.process(engine, data=data, records=records, detected=None)
        self.assertIn("SHA256", result["reason"])
        self.assertFalse(any(kind == "review" for kind, _ in self.events))

    def test_general_keeps_source_correspondence(self):
        engine, _ = self.configured(mode="general", decide="save")
        result = self.process(engine, metadata={"title": "公園", "images": []}, detected=None)
        self.assertEqual(result["status"], "excluded")
        self.assertFalse(any(kind == "review" for kind, _ in self.events))

    def test_general_keeps_article_and_decoration_boundaries(self):
        engine, _ = self.configured(mode="general")
        for image in (
            {"urls": [self.candidate["image_url"]], "description": "ロゴ"},
            {"urls": [self.candidate["image_url"]], "linked_page": "/other-article"},
            {"urls": [self.candidate["image_url"]], "content": False},
        ):
            result = engine.person_name_evidence({"images": [image]}, self.candidate["image_url"], self.candidate["page_url"], "公園")
            self.assertFalse(result["matched"])

    def test_general_page_discovery_does_not_require_name(self):
        engine, _ = self.configured(mode="general")
        metadata = {"title": "公園", "images": [{"urls": [self.candidate["image_url"]], "description": "青空"}]}
        candidates = list(engine.page_image_candidates(metadata, self.candidate["page_url"], "紅葉", set(), 30, "same_page", self.candidate["page_url"]))
        self.assertEqual(len(candidates), 1)

    def test_person_and_general_instances_are_isolated(self):
        general, _ = self.configured(mode="general")
        person, _ = self.configured(mode="person")
        metadata = {"images": [{"urls": [self.candidate["image_url"]]}]}
        self.assertTrue(general.person_name_evidence(metadata, self.candidate["image_url"], self.candidate["page_url"], "人物名")["matched"])
        self.assertFalse(person.person_name_evidence(metadata, self.candidate["image_url"], self.candidate["page_url"], "人物名")["matched"])

    def test_stale_answer_does_not_save_next_candidate(self):
        engine, adapter = self.configured()
        adapter.images = ["/tmp/self-created-fixture.png"]
        def emit(event, **payload):
            adapter.answers.put({"id": "previous-request", "action": "save"})
            adapter.answers.put({"id": payload["id"], "action": "exclude"})
        adapter.emit = emit
        self.assertFalse(adapter.ask("確認"))

    def test_stop_never_becomes_save(self):
        engine, adapter = self.configured()
        adapter.images = ["/tmp/self-created-fixture.png"]
        adapter.answers.put({"action": "stop"})
        with self.assertRaises(engine.StopRun):
            adapter.ask("確認")

    def test_source_opens_the_dedicated_browser_without_answering(self):
        engine, adapter = self.configured()
        adapter.images = ["/tmp/self-created-fixture.png"]
        source = MagicMock()
        source.is_closed.return_value = False
        adapter.source_page = source
        def emit(event, **payload):
            adapter.answers.put({"id": payload["id"], "action": "source"})
            adapter.answers.put({"id": payload["id"], "action": "exclude"})
        adapter.emit = emit
        self.assertFalse(adapter.ask("確認"))
        source.bring_to_front.assert_called_once()

    def test_authentication_only_accepts_continue(self):
        engine, adapter = self.configured()
        page = MagicMock()
        page.is_closed.return_value = False
        def emit(event, **payload):
            adapter.answers.put({"id": payload["id"], "action": "save"})
            adapter.answers.put({"id": payload["id"], "action": "continue"})
        adapter.emit = emit
        self.assertTrue(adapter.ask("認証", page=page, authentication=True))
        page.bring_to_front.assert_called_once()

    def test_headless_source_opens_only_on_request_and_keeps_review_pending(self):
        engine, adapter = self.configured()
        adapter.headless = True
        adapter.images = ["/tmp/self-created-fixture.png"]
        source = MagicMock(url="https://example.com/source")
        source.is_closed.return_value = False
        adapter.source_page = source
        def emit(event, **payload):
            adapter.answers.put({"id": "stale-review", "action": "source"})
            adapter.answers.put({"id": payload["id"], "action": "source"})
            adapter.answers.put({"id": payload["id"], "action": "exclude"})
        adapter.emit = emit
        with patch.object(engine.subprocess, 'run') as opened:
            self.assertFalse(adapter.ask("確認"))
        opened.assert_called_once_with(['/usr/bin/open', source.url], check=True, capture_output=True, timeout=10)
        source.bring_to_front.assert_not_called()

    def test_source_open_failure_keeps_candidate_available_for_save(self):
        import subprocess
        failures = [subprocess.CalledProcessError(1, ['/usr/bin/open']),
                    subprocess.TimeoutExpired(['/usr/bin/open'], 10), OSError('fixture open failure')]
        for hidden in (False, True):
            for failure in failures:
                with self.subTest(hidden=hidden, failure=type(failure).__name__):
                    engine, adapter = self.configured(decide='source')
                    adapter.headless, adapter.hidden_browser = not hidden, hidden
                    adapter.excluded_index = self.base / 'excluded.json'
                    original_emit = adapter.emit
                    def emit(event, **payload):
                        original_emit(event, **payload)
                        if event == 'review':
                            adapter.answers.put({'id': payload['id'], 'action': 'save'})
                    adapter.emit = emit
                    source = MagicMock(url=self.candidate['page_url'])
                    source.is_closed.return_value = False
                    def detach(args, kwargs):
                        return (*args[:3], source, *args[4:]), kwargs
                    with patch.object(adapter, 'detach_review_tab', side_effect=detach), \
                            patch.object(engine.subprocess, 'run', side_effect=failure):
                        result = self.process(engine)
                    self.assertEqual(result['status'], 'saved')
                    self.assertEqual(Path(result['path']).read_bytes(), reference.picture(600, 800))
                    Path(result['path']).unlink()
                    self.assertFalse(adapter.excluded_index.exists())
                    self.assertTrue(any(kind == 'log' and item['message'] == bridge.text('review.source_open_failed')
                                        for kind, item in self.events))

    def test_invalid_source_url_keeps_review_pending(self):
        engine, adapter = self.configured(decide='source')
        adapter.headless = True
        adapter.images = ['/tmp/self-created-fixture.png']
        source = MagicMock(url='file:///tmp/fixture.html')
        source.is_closed.return_value = False
        adapter.source_page = source
        original_emit = adapter.emit
        def emit(event, **payload):
            original_emit(event, **payload)
            if event == 'review':
                adapter.answers.put({'id': payload['id'], 'action': 'save'})
        adapter.emit = emit
        with patch.object(engine.subprocess, 'run') as opened:
            self.assertTrue(adapter.ask('fixture review'))
        opened.assert_not_called()

    def test_hidden_source_is_rehidden_on_decision_stop_or_closed_tab(self):
        for decision in ('save', 'exclude', 'stop'):
            for close_tab in (False, True):
                with self.subTest(decision=decision, close_tab=close_tab):
                    engine, adapter = self.configured()
                    adapter.hidden_browser = True
                    adapter.images = ['/tmp/self-created-fixture.png']
                    session = MagicMock(spec=bridge.HiddenBrowserSession)
                    session.closed = False
                    raw = MagicMock()
                    raw.is_closed.return_value = False
                    source = bridge.SessionPage(session, raw)
                    adapter.source_page = source
                    def shown(*args):
                        if close_tab:
                            source.close()
                    session.switch.side_effect = shown
                    def emit(event, **payload):
                        if event == 'review':
                            adapter.answers.put({'id': 'stale', 'action': 'source'})
                            adapter.answers.put({'id': payload['id'], 'action': 'source'})
                            adapter.answers.put({'id': payload['id'], 'action': decision})
                    adapter.emit = emit
                    with patch.object(engine.subprocess, 'run') as opened:
                        if decision == 'stop':
                            with self.assertRaises(engine.StopRun):
                                adapter.ask('fixture review')
                        else:
                            self.assertEqual(adapter.ask('fixture review'), decision == 'save')
                    opened.assert_not_called()
                    session.switch.assert_called_once_with(False, source)
                    session.set_hidden.assert_called_once_with(True)

    def test_hidden_source_visibility_failure_is_logged_and_rehide_failure_stops(self):
        for hide_fails in (False, True):
            engine, adapter = self.configured()
            adapter.hidden_browser = True
            adapter.images = ['/tmp/self-created-fixture.png']
            session = MagicMock(spec=bridge.HiddenBrowserSession)
            session.closed = False
            session.switch.side_effect = RuntimeError('fixture show failure')
            if hide_fails:
                session.set_hidden.side_effect = RuntimeError('fixture hide failure')
            raw = MagicMock()
            raw.is_closed.return_value = False
            adapter.source_page = bridge.SessionPage(session, raw)
            def emit(event, **payload):
                self.events.append((event, payload))
                if event == 'review':
                    adapter.answers.put({'id': payload['id'], 'action': 'source'})
                    adapter.answers.put({'id': payload['id'], 'action': 'save'})
            adapter.emit = emit
            if hide_fails:
                with self.assertRaises(engine.StopRun):
                    adapter.ask('fixture review')
            else:
                self.assertTrue(adapter.ask('fixture review'))
            self.assertTrue(any(kind == 'log' and item['message'] == bridge.text('review.source_open_failed')
                                for kind, item in self.events))
            session.set_hidden.assert_called_once_with(True)

    def test_authentication_visibility_failures_stop_instead_of_becoming_source_errors(self):
        for failure_at in (1, 2, 3):
            with self.subTest(switch_number=failure_at):
                engine = bridge.load_engine()
                adapter = bridge.Bridge(engine, hidden_browser=True).install()
                session = MagicMock(spec=bridge.HiddenBrowserSession)
                session.closed = False
                session.switch.side_effect = [None] * (failure_at - 1) + [RuntimeError('fixture visibility failure')]
                raw = MagicMock()
                raw.is_closed.return_value = False
                raw.url = engine.duckduckgo_url('Owned fixture', 'moderate')
                page = bridge.SessionPage(session, raw)
                adapter.headless_access.searches[page] = ('Owned fixture', 'moderate')
                adapter.headless_access.ready = MagicMock(side_effect=[True, failure_at != 3])
                adapter.headless_access.last_readiness = {'reason': 'page_error'}
                def emit(event, **payload):
                    if event == 'review':
                        adapter.answers.put({'id': payload['id'], 'action': 'continue'})
                adapter.emit = emit
                def candidates():
                    adapter.ask('fixture authentication', authentication=True, page=page)
                    yield self.candidate
                errors = {}
                with self.assertRaises(engine.StopRun) as stopped:
                    list(engine.combined_candidates([('duckduckgo', candidates())], errors))
                self.assertEqual(str(stopped.exception), bridge.text('browser.visibility_failed'))
                self.assertEqual(errors, {})
                self.assertEqual(session.switch.call_count, failure_at)

    def test_log_lines_are_valid_json_transport_data(self):
        events = []
        stream = bridge.LogStream(lambda event, **payload: events.append(payload["message"]))
        stream.write('一行\n<script>" $(touch /tmp/NO)\npartial')
        stream.flush()
        self.assertEqual(events, ["一行", '<script>" $(touch /tmp/NO)', "partial"])

    def test_person_save_result_equals_cli_for_same_input(self):
        baseline = bridge.load_engine()
        native, _ = self.configured(decide="save")
        with patch.object(baseline, "ask", return_value=True), patch.object(baseline, "show_review_image"):
            expected = self.process(baseline, data=reference.picture(600, 800, fmt="WEBP"))
        expected_bytes = Path(expected["path"]).read_bytes()
        Path(expected["path"]).unlink()
        actual = self.process(native, data=reference.picture(600, 800, fmt="WEBP"))
        self.assertEqual(actual, expected)
        self.assertEqual(Path(actual["path"]).read_bytes(), expected_bytes)


    def tracked_engine(self, google=None, duckduckgo=None, prepare=None):
        engine = bridge.load_engine()
        engine.image_candidates = google or (lambda page, maximum, known=None: iter([]))
        engine.duckduckgo_image_candidates = duckduckgo or (lambda page, maximum, known=None: iter([]))
        if prepare is not None:
            engine.prepare_image_search = prepare
        adapter = bridge.Bridge(engine, emit=lambda event, **payload: self.events.append((event, payload))).install()
        # A fake clock: pauses are recorded and advance it, so no test waits in real time.
        self.now, self.pauses = 0.0, []
        adapter.clock = lambda: self.now
        def pause(page, seconds):
            self.pauses.append(round(seconds, 6))
            self.now += seconds
        adapter.pause = pause
        self.adapter = adapter
        return engine

    def progress(self):
        return [payload for event, payload in self.events if event == "progress"]

    def test_progress_counts_search_results_without_changing_them(self):
        items = [{"title": "一", "image_url": "https://example.com/1.png"}, {"title": "二", "error": "取得失敗"}]
        received = []
        engine = self.tracked_engine(google=lambda page, maximum, known=None: (received.append((maximum, known)), iter(items))[1])
        known = set()
        candidates = engine.image_candidates(None, 80, known)
        self.assertEqual(self.progress()[-1], {"engine": "google", "state": "searching", "checked": 0, "limit": 80, "related": 0, "skipped": 0})
        self.assertEqual(list(candidates), items)
        self.assertEqual(received[0][0], sys.maxsize)
        self.assertIs(received[0][1], known)
        self.assertEqual([(item["state"], item["checked"]) for item in self.progress()], [("searching", 0), ("searching", 1), ("searching", 2), ("done", 2)])

    def test_progress_marks_a_failed_source_and_keeps_the_error(self):
        def broken(page, maximum, known=None):
            yield {"title": "一"}
            raise ValueError("検索結果を読み込めません")
        engine = self.tracked_engine(duckduckgo=broken)
        errors = {}
        merged = list(engine.combined_candidates([("duckduckgo", engine.duckduckgo_image_candidates(None, 5))], errors))
        self.assertEqual(len(merged), 1)
        self.assertEqual(errors, {"duckduckgo": "検索結果を読み込めません"})
        self.assertEqual(self.progress()[-1]["state"], "failed")

    def test_progress_leaves_a_user_stop_unmarked(self):
        def stopped(page, maximum, known=None):
            raise engine.StopRun("終了")
            yield
        engine = self.tracked_engine(google=stopped)
        with self.assertRaises(engine.StopRun):
            list(engine.image_candidates(None, 5))
        self.assertNotIn("failed", [item["state"] for item in self.progress()])
        self.assertNotIn("done", [item["state"] for item in self.progress()])

    def test_progress_reports_preparation_and_its_failure(self):
        def prepare(page, source, name, *, terminal=False, safesearch="off"):
            if source == "google":
                raise engine.AccessBlocked("認証が必要です")
            return "確認済み"
        engine = self.tracked_engine(prepare=prepare)
        self.assertEqual(engine.prepare_image_search(None, "duckduckgo", "紅葉", terminal=False, safesearch="off"), "確認済み")
        with self.assertRaises(engine.AccessBlocked):
            engine.prepare_image_search(None, "google", "紅葉")
        self.assertEqual([(item["engine"], item["state"]) for item in self.progress()], [("duckduckgo", "preparing"), ("google", "preparing"), ("google", "failed")])

    def test_progress_counts_candidates_found_on_source_pages(self):
        engine, adapter = self.configured(decide="exclude")
        adapter.update_progress("google", state="searching", limit=80)
        self.candidate = {**self.candidate, "engine": "google", "discovery": "same_page"}
        self.process(engine)
        self.candidate = {**self.candidate, "discovery": "search"}
        self.process(engine)
        self.assertEqual(self.progress()[-1]["related"], 1)

    def test_known_images_are_not_counted_toward_the_limit(self):
        def results(page, maximum, known=None):
            for index in range(10):
                url = f"https://example.com/{index}.png"
                yield {"title": str(index), "image_url": url, "error": "同じ画像URLを確認済みです"} if index % 2 == 0 else {"title": str(index), "image_url": url}
        engine = self.tracked_engine(google=results)
        taken = list(engine.image_candidates(None, 3, set()))
        self.assertEqual([item["title"] for item in taken], ["0", "1", "2", "3", "4", "5"])
        last = self.progress()[-1]
        self.assertEqual((last["state"], last["checked"], last["skipped"], last["limit"]), ("done", 3, 3, 3))

    def test_limit_stops_without_reading_the_next_result(self):
        pulled = []
        def results(page, maximum, known=None):
            for index in range(5):
                pulled.append(index)
                yield {"title": str(index), "image_url": f"https://example.com/{index}.png"}
        engine = self.tracked_engine(google=results)
        self.assertEqual(len(list(engine.image_candidates(None, 2))), 2)
        self.assertEqual(pulled, [0, 1])

    def test_google_results_are_paced_without_waiting_for_the_first(self):
        pulled = []
        def results(page, maximum, known=None):
            for index in range(4):
                pulled.append((index, len(self.pauses)))
                yield {"title": str(index), "image_url": f"https://example.com/{index}.png", "error": "同じ画像URLを確認済みです"} if index == 1 else {"title": str(index), "image_url": f"https://example.com/{index}.png"}
        engine = self.tracked_engine(google=results)
        candidates = engine.image_candidates(None, 80, set())
        taken = [next(candidates)]
        self.now += 0.2  # quickly decided, as for a skipped or filtered result
        taken.append(next(candidates))
        self.now += 2.0  # a review that took longer than the interval
        taken.append(next(candidates))
        taken.append(next(candidates))
        self.assertEqual([item["title"] for item in taken], ["0", "1", "2", "3"])
        self.assertEqual(self.pauses, [1.3, 1.5])
        # Each pause happens before the source is asked for (and clicks) the next result.
        self.assertEqual(pulled, [(0, 0), (1, 1), (2, 1), (3, 2)])
        last = self.progress()[-1]
        self.assertEqual((last["checked"], last["skipped"]), (3, 1))

    def test_unreadable_google_results_are_paced_and_still_counted(self):
        def results(page, maximum, known=None):
            for index in range(3):
                yield {"title": str(index), "error": "検索候補の取得に失敗"}
        engine = self.tracked_engine(google=results)
        self.assertEqual(len(list(engine.image_candidates(None, 80))), 3)
        # The last pause precedes asking for more: the source may still scroll and click before it ends.
        self.assertEqual(self.pauses, [1.5, 1.5, 1.5])
        self.assertEqual(self.progress()[-1]["checked"], 3)

    def test_google_limit_stops_without_another_pause(self):
        def results(page, maximum, known=None):
            for index in range(5):
                yield {"title": str(index), "image_url": f"https://example.com/{index}.png"}
        engine = self.tracked_engine(google=results)
        self.assertEqual(len(list(engine.image_candidates(None, 2))), 2)
        self.assertEqual(self.pauses, [1.5])

    def test_duckduckgo_results_are_not_paced(self):
        def results(page, maximum, known=None):
            for index in range(3):
                yield {"title": str(index), "image_url": f"https://example.com/{index}.png"}
        engine = self.tracked_engine(duckduckgo=results)
        self.assertEqual(len(list(engine.duckduckgo_image_candidates(None, 80))), 3)
        self.assertEqual(self.pauses, [])

    def test_stopping_during_a_pause_does_not_read_the_next_result(self):
        pulled = []
        def results(page, maximum, known=None):
            for index in range(3):
                pulled.append(index)
                yield {"title": str(index), "image_url": f"https://example.com/{index}.png"}
        engine = self.tracked_engine(google=results)
        def interrupted(page, seconds):
            raise KeyboardInterrupt("停止")
        candidates = engine.image_candidates(None, 80)
        next(candidates)
        self.adapter.pause = interrupted
        with self.assertRaises(KeyboardInterrupt):
            next(candidates)
        self.assertEqual(pulled, [0])
        self.assertNotIn("failed", [item["state"] for item in self.progress()])

    def test_google_failures_during_or_after_a_pause_keep_their_meaning(self):
        def results(page, maximum, known=None):
            yield {"title": "一", "image_url": "https://example.com/1.png"}
            raise ValueError("検索結果を読み込めません")
        engine = self.tracked_engine(google=results)
        candidates = engine.image_candidates(None, 80)
        next(candidates)
        with self.assertRaises(ValueError):
            next(candidates)
        self.assertEqual(self.progress()[-1]["state"], "failed")

        self.events.clear()
        engine = self.tracked_engine(google=results)
        def stopped(page, seconds):
            raise engine.StopRun("終了")
        candidates = engine.image_candidates(None, 80)
        next(candidates)
        self.adapter.pause = stopped
        with self.assertRaises(engine.StopRun):
            next(candidates)
        self.assertNotIn("failed", [item["state"] for item in self.progress()])

    def test_pause_uses_the_browser_wait_when_the_page_has_one(self):
        page = MagicMock()
        bridge.Bridge.pause(page, 1.25)
        page.wait_for_timeout.assert_called_once_with(1250)
        with patch.object(bridge.time, "sleep") as sleep:
            bridge.Bridge.pause(object(), 0.5)  # protocol fixtures drive the engine with plain pages
        sleep.assert_called_once_with(0.5)

    def exclusion_engine(self, decide):
        engine, adapter = self.configured(decide=decide)
        index = self.base / "cache/indexes/destination.json"
        known = engine.known_saved_urls(index, [])
        return engine, adapter, index.with_name("destination.excluded.json"), known

    def test_edited_saved_url_is_skipped_but_a_manually_deleted_file_can_return(self):
        for mode in ("person", "general"):
            for atomic_save in (False, True):
                with self.subTest(mode=mode, atomic_save=atomic_save):
                    engine, _ = self.configured(mode=mode)
                    data = self.encoded(self.photo(), "PNG")
                    original = self.existing(engine, data, name="edited.png")[0]
                    index = self.base / "cache/indexes/edited.json"
                    engine.remember_saved(index, {**self.candidate, **original})
                    history = index.read_bytes()
                    path = Path(original["path"])
                    edited = self.encoded(self.photo().crop((80, 100, 480, 700)), "PNG")
                    if atomic_save:
                        replacement = path.with_suffix(".tmp")
                        replacement.write_bytes(edited)
                        replacement.replace(path)
                    else:
                        path.write_bytes(edited)
                    records, _ = engine.scan_existing(path.parent)
                    self.assertNotEqual(records[0]["sha256"], original["sha256"])
                    restarted, _ = self.configured(mode=mode)
                    self.assertEqual(restarted.known_saved_urls(index, records), {self.candidate["image_url"]})
                    self.assertEqual(index.read_bytes(), history)
                    # A real deletion is checked even if the scan snapshot still contains the old path.
                    path.unlink()
                    self.assertEqual(restarted.known_saved_urls(index, records), set())
                    records, _ = restarted.scan_existing(path.parent)
                    self.assertEqual(restarted.known_saved_urls(index, records), set())
                    self.assertFalse(index.with_name("edited.excluded.json").exists())
                    self.assertEqual(index.read_bytes(), history)

    def test_existing_file_outside_the_current_scan_does_not_skip_its_saved_url(self):
        engine, _ = self.configured()
        record = self.existing(engine, self.encoded(self.photo(), "PNG"))[0]
        index = self.base / "cache/indexes/destination.json"
        engine.remember_saved(index, {**self.candidate, **record})
        self.assertEqual(engine.known_saved_urls(index, []), set())
        self.assertEqual(engine.known_saved_urls(index, [record]), {self.candidate["image_url"]})
        # A directory at the old filename does not count as a remaining saved image.
        path = Path(record["path"])
        path.unlink()
        path.mkdir()
        self.assertEqual(engine.known_saved_urls(index, [record]), set())

    def test_user_exclusion_is_remembered_for_the_destination(self):
        engine, adapter, record, known = self.exclusion_engine("exclude")
        self.assertEqual(known, set())
        result = self.process(engine)
        self.assertEqual(result["decision"], "exclude")
        saved = json.loads(record.read_text())
        self.assertEqual([item["image_url"] for item in saved], [self.candidate["image_url"]])
        self.assertTrue(saved[0]["excluded_at"].endswith("+09:00"))
        self.events.clear()
        engine2, adapter2 = self.configured()
        self.assertEqual(engine2.known_saved_urls(self.base / "cache/indexes/destination.json", []), {self.candidate["image_url"]})
        self.assertTrue(any(kind == "log" and "1 件" in payload["message"] for kind, payload in self.events))
        self.assertEqual(engine2.known_saved_urls(self.base / "cache/indexes/other.json", []), set())

    def test_saved_and_automatic_exclusions_are_not_remembered(self):
        engine, adapter, record, _ = self.exclusion_engine("save")
        self.assertEqual(self.process(engine)["status"], "saved")
        self.assertEqual(self.process(engine, data=reference.picture(300, 300), number=2)["status"], "excluded")
        self.assertFalse(record.exists())

    def test_repeated_exclusion_keeps_one_entry_and_ignores_a_damaged_record(self):
        engine, adapter, record, _ = self.exclusion_engine("exclude")
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("{broken")
        self.process(engine)
        self.process(engine, number=2)
        self.assertEqual(len(json.loads(record.read_text())), 1)

    def scripted(self, adapter, script):
        """Answer reviews in order like the app; an entry may be a list of answers sent together, and trash requests move files aside."""
        trash_folder = self.base / "trash"
        reviews = iter(script)
        def emit(event, **payload):
            self.events.append((event, payload))
            if event == "review":
                answers = next(reviews)
                for answer in answers if isinstance(answers, list) else [answers]:
                    adapter.answers.put({"id": payload["id"], **answer})
            if event == "trash":
                trash_folder.mkdir(exist_ok=True)
                moved = []
                for path in payload["paths"]:
                    target = trash_folder / f"{len(list(trash_folder.iterdir()))}_{Path(path).name}"
                    Path(path).rename(target)
                    moved.append({"path": path, "trash_path": str(target)})
                adapter.answers.put({"id": payload["id"], "action": "trashed", "trashed": moved, "failed": []})
        adapter.emit = emit

    @staticmethod
    def other_picture():
        """A clearly different photo, so duplicate checks never link it to the first candidate."""
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (900, 600), "#203040")
        draw = ImageDraw.Draw(image)
        for index in range(6):
            draw.rectangle((index * 150, 0, index * 150 + 70, 600), fill="#f0d020")
        draw.ellipse((300, 150, 600, 450), fill="#d03050")
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    def second_candidate(self):
        self.candidate = {"title": "二枚目", "image_url": "https://example.com/second.png", "page_url": "https://example.com/source"}
        self.metadata = {"title": "人物名の写真", "images": [{"urls": [self.candidate["image_url"]], "description": "人物名"}]}

    def undo_engine(self):
        engine, adapter = self.configured()
        index = self.base / "cache/indexes/destination.json"
        engine.known_saved_urls(index, [])
        return engine, adapter, index

    def test_undo_reopens_a_saved_candidate_and_moves_the_file_to_the_trash(self):
        engine, adapter, index = self.undo_engine()
        records, results = [], []
        self.scripted(adapter, [{"action": "save"}, {"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        first = self.process(engine, records=records)
        results.append(first)
        saved_path = first["path"]
        engine.remember_saved(index, first)
        self.second_candidate()
        second = self.process(engine, data=self.other_picture(), records=records, number=2)
        self.assertFalse(Path(saved_path).exists())
        self.assertEqual(records, [])
        self.assertEqual(engine.read_saved_index(index), [])
        self.assertEqual((first["status"], first["decision"], first.get("undone")), ("excluded", "exclude", True))
        self.assertNotIn("path", first)
        self.assertEqual(second["status"], "excluded")
        kinds = [kind for kind, _ in self.events]
        self.assertEqual([kind for kind in kinds if kind in ("review", "trash", "undone", "result")],
                         ["review", "result", "review", "trash", "undone", "review", "result", "review", "result"])
        reviews = [payload for kind, payload in self.events if kind == "review"]
        self.assertTrue(reviews[2]["undo"] and Path(reviews[2]["image_path"]).read_bytes() == reference.picture(600, 800))
        self.assertEqual(reviews[3]["id"], reviews[1]["id"])
        trash = next(payload for kind, payload in self.events if kind == "trash")
        self.assertEqual((trash["paths"], trash["purpose"]), ([saved_path], "undo"))
        self.assertEqual(json.loads((index.with_name("destination.excluded.json")).read_text())[0]["image_url"], "https://example.com/photo.png")

    def test_undo_of_an_exclusion_can_save_it_and_forgets_the_exclusion(self):
        engine, adapter, index = self.undo_engine()
        records, rejected = [], []
        self.scripted(adapter, [{"action": "exclude"}, {"action": "undo"}, {"action": "save"}, {"action": "exclude"}])
        first = self.process(engine, records=records, rejected=rejected)
        record = index.with_name("destination.excluded.json")
        self.assertEqual(len(json.loads(record.read_text())), 1)
        self.assertEqual(len(rejected), 1)
        self.second_candidate()
        self.process(engine, data=self.other_picture(), records=records, rejected=rejected, number=2)
        self.assertEqual((first["status"], first["decision"]), ("saved", "save"))
        self.assertTrue(Path(first["path"]).is_file())
        self.assertEqual(Path(first["path"]).read_bytes(), reference.picture(600, 800))
        self.assertEqual([item["path"] for item in records], [first["path"]])
        self.assertEqual([item["image_url"] for item in engine.read_saved_index(index)], ["https://example.com/photo.png"])
        self.assertEqual([item["image_url"] for item in json.loads(record.read_text())], ["https://example.com/second.png"])
        self.assertEqual([item["image_url"] for item in rejected], ["https://example.com/second.png"])

    def test_undo_pressed_while_searching_runs_before_the_next_review(self):
        engine, adapter, index = self.undo_engine()
        self.scripted(adapter, [{"action": "exclude"}, {"action": "save"}, {"action": "exclude"}])
        self.process(engine)
        adapter.answers.put({"id": "undo", "action": "undo"})
        self.second_candidate()
        self.process(engine, data=self.other_picture(), number=2)
        reviews = [payload for kind, payload in self.events if kind == "review"]
        self.assertEqual([review.get("undo", False) for review in reviews], [False, True, False])
        self.assertEqual(reviews[1]["title"], "写真")

    def test_undo_restores_saved_copies_replaced_by_the_undone_save(self):
        engine, adapter, index = self.undo_engine()
        existing = self.existing_record(engine)
        records = [existing]
        self.scripted(adapter, [{"action": "save", "replace": True}, {"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        first = self.process(engine, data=reference.picture(1200, 1600), records=records)
        self.assertFalse(Path(existing["path"]).exists())
        self.second_candidate()
        self.process(engine, data=self.other_picture(), records=records, number=2)
        self.assertTrue(Path(existing["path"]).is_file())
        self.assertEqual([item["path"] for item in records], [existing["path"]])
        self.assertEqual(first["status"], "excluded")
        self.assertNotIn("replaced", first)

    def test_replacing_after_a_pending_undo_never_trashes_the_file_just_saved(self):
        # A is saved, undo is pressed while searching and A is excluded again, then B of the same size is saved
        # with replacement: B reuses A's file name, so the comparison must no longer offer A's path.
        engine, adapter, index = self.undo_engine()
        records = []
        self.scripted(adapter, [{"action": "save"}, {"action": "exclude"}, {"action": "save", "replace": True}])
        first = self.process(engine, records=records)
        first_path = first["path"]
        adapter.answers.put({"id": "undo", "action": "undo"})
        self.second_candidate()
        second = self.process(engine, data=reference.picture(600, 800, variant=True), records=records, number=2)
        self.assertEqual(second["status"], "saved")
        self.assertEqual(second["path"], first_path)
        self.assertTrue(Path(second["path"]).is_file())
        self.assertEqual(Path(second["path"]).read_bytes(), reference.picture(600, 800, variant=True))
        self.assertNotIn("replaced", second)
        self.assertEqual([item["path"] for item in records], [second["path"]])
        review = [payload for kind, payload in self.events if kind == "review"][-1]
        self.assertFalse(any(item["path"] == first_path for item in review["matches"]))
        trashes = [payload for kind, payload in self.events if kind == "trash"]
        self.assertEqual([(item["purpose"], item["paths"]) for item in trashes], [("undo", [first_path])])

    def test_replacement_never_targets_the_file_just_saved(self):
        engine, adapter = self.configured()
        saved = self.output / "人物名_01_600x800.png"
        result = {"status": "saved", "path": str(saved)}
        self.assertEqual(adapter.replacement_targets(result, [{"path": str(saved.resolve()), "replaceable": True},
                                                             {"path": str(self.base / "other.png"), "replaceable": True},
                                                             {"path": str(self.base / "kept.png"), "replaceable": False}]),
                         [str(self.base / "other.png")])

    def undo_after_replacing(self, existing, before_undo):
        """Save with replacement, change the Trash with before_undo, then undo and exclude."""
        engine, adapter, index = self.undo_engine()
        records = list(existing)
        self.scripted(adapter, [{"action": "save", "replace": True}, {"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        first = self.process(engine, data=reference.picture(1200, 1600), records=records)
        self.assertEqual(len(first["replaced"]), len(existing))
        before_undo(first["replaced"])
        self.second_candidate()
        self.process(engine, data=self.other_picture(), records=records, number=2)
        return first, records

    def test_undo_reports_a_saved_copy_that_was_emptied_from_the_trash(self):
        existing = self.existing_record(bridge.load_engine())
        first, records = self.undo_after_replacing([existing], lambda replaced: Path(replaced[0]["trash_path"]).unlink())
        self.assertEqual(first["status"], "excluded")
        self.assertEqual(records, [])
        errors = [payload["message"] for kind, payload in self.events if kind == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn(Path(existing["path"]).name, errors[0])
        self.assertIn("ゴミ箱にありません", errors[0])

    def test_undo_keeps_a_saved_copy_the_user_already_put_back(self):
        existing = self.existing_record(bridge.load_engine())
        def put_back(replaced):
            Path(replaced[0]["trash_path"]).rename(replaced[0]["path"])
        _, records = self.undo_after_replacing([existing], put_back)
        self.assertTrue(Path(existing["path"]).is_file())
        self.assertEqual([item["path"] for item in records], [existing["path"]])
        self.assertFalse(any(kind == "error" for kind, _ in self.events))

    def test_undo_never_restores_another_file_that_took_the_name_in_the_trash(self):
        existing = self.existing_record(bridge.load_engine())
        def replace_in_trash(replaced):
            Path(replaced[0]["trash_path"]).write_bytes(self.other_picture())
        _, records = self.undo_after_replacing([existing], replace_in_trash)
        self.assertFalse(Path(existing["path"]).exists())
        self.assertEqual(records, [])
        errors = [payload["message"] for kind, payload in self.events if kind == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("ゴミ箱にありません", errors[0])

    def test_undo_keeps_an_earlier_result_excluded_when_its_copy_cannot_come_back(self):
        engine, adapter, index = self.undo_engine()
        records, results = [], []
        self.scripted(adapter, [{"action": "save"}, {"action": "save", "replace": True}, {"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        results.append(self.process(engine, records=records))
        first_path = results[0]["path"]
        self.second_candidate()
        results.append(self.process(engine, data=reference.picture(1200, 1600), records=records, number=2))
        self.assertFalse(Path(first_path).exists())
        Path(first_path).write_bytes(self.other_picture())
        self.candidate = {"title": "三枚目", "image_url": "https://example.com/third.png", "page_url": "https://example.com/source"}
        self.metadata = {"title": "人物名の写真", "images": [{"urls": [self.candidate["image_url"]], "description": "人物名"}]}
        self.process(engine, data=reference.picture(900, 600, variant=True), records=records, number=3)
        self.assertEqual(results[0]["status"], "excluded")
        self.assertEqual(Path(first_path).read_bytes(), self.other_picture())
        self.assertFalse(any(kind == "restored" for kind, _ in self.events))
        self.assertEqual(len([kind for kind, _ in self.events if kind == "error"]), 1)
        self.assertNotIn(first_path, [item["path"] for item in records])

    def test_undo_restores_a_copy_whose_scan_record_is_older_than_the_file(self):
        existing = self.existing_record(bridge.load_engine())
        existing["sha256"] = "0" * 64  # The file changed after the folder was scanned.
        _, records = self.undo_after_replacing([existing], lambda replaced: None)
        self.assertTrue(Path(existing["path"]).is_file())
        self.assertEqual([item["path"] for item in records], [existing["path"]])
        self.assertFalse(any(kind == "error" for kind, _ in self.events))

    def test_undo_keeps_a_saved_copy_the_user_copied_back(self):
        existing = self.existing_record(bridge.load_engine())
        def copy_back(replaced):
            shutil.copyfile(replaced[0]["trash_path"], replaced[0]["path"])
        _, records = self.undo_after_replacing([existing], copy_back)
        self.assertEqual(Path(existing["path"]).read_bytes(), reference.picture(600, 800))
        self.assertEqual([item["path"] for item in records], [existing["path"]])
        self.assertFalse(any(kind == "error" for kind, _ in self.events))

    def test_undo_matches_each_restored_copy_with_its_own_record(self):
        for failing in range(2):
            with self.subTest(failing=failing):
                self.events = []
                engine = bridge.load_engine()
                existing = [self.existing_record(engine, 600, 800), self.existing_record(engine, 900, 1200)]
                kept = {}
                def lose_one(replaced):
                    lost = sorted(replaced, key=lambda item: item["path"])[failing]
                    kept["path"] = next(item["path"] for item in replaced if item is not lost)
                    Path(lost["trash_path"]).unlink()
                _, records = self.undo_after_replacing(existing, lose_one)
                self.assertEqual([str(Path(item["path"]).resolve()) for item in records], [kept["path"]])
                self.assertTrue(Path(kept["path"]).is_file())
                for path in self.output.parent.rglob("*.png"):
                    path.unlink()

    def test_automatic_exclusions_are_not_the_undo_target_and_nothing_to_undo_is_reported(self):
        engine, adapter, index = self.undo_engine()
        self.scripted(adapter, [[{"action": "undo"}, {"action": "exclude"}]])
        self.process(engine)
        self.assertTrue(any(kind == "undo_failed" for kind, _ in self.events))
        self.events.clear()
        self.scripted(adapter, [{"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        self.process(engine, data=reference.picture(300, 300), number=2)
        self.second_candidate()
        self.process(engine, data=self.other_picture(), number=3)
        reopened = [payload for kind, payload in self.events if kind == "review" and payload.get("undo")]
        self.assertEqual([review["title"] for review in reopened], ["写真"])

    def test_stop_while_reopened_keeps_the_undone_result_and_stops(self):
        engine, adapter, index = self.undo_engine()
        self.scripted(adapter, [{"action": "save"}, {"action": "undo"}, {"action": "stop"}])
        first = self.process(engine)
        self.second_candidate()
        with self.assertRaises(engine.StopRun):
            self.process(engine, data=self.other_picture(), number=2)
        self.assertEqual((first["status"], first["decision"]), ("excluded", None))

    def test_review_tab_is_closed_and_no_comparison_tab_is_opened(self):
        engine, adapter = self.configured(decide="exclude")
        class Tab(reference.Page):
            closed = 0
            opened = 0
            def __init__(self):
                super().__init__()
                self.context = SimpleNamespace(new_page=self.open)
            def open(self):
                Tab.opened += 1
                return reference.Page()
            def close(self):
                Tab.closed += 1
        tab = Tab()
        record = self.existing_record(engine)
        data = reference.picture(1200, 1600)
        with patch.object(engine, "download", return_value=data), patch.object(engine, "load_source_page", return_value={"metadata": self.metadata, "final_url": self.candidate["page_url"]}), patch.object(engine, "person_presence", return_value={"method": "fixture", "detected": True}):
            for number in (1, 2):
                result = engine.process_candidate(self.candidate, number, self.options, [record], reference.Page(), tab, self.work, self.output, rejected=[])
        review = [payload for kind, payload in self.events if kind == "review"][-1]
        self.assertTrue(review["comparison_path"] and review["matches"])
        self.assertEqual(result["decision"], "exclude")
        self.assertEqual((Tab.closed, Tab.opened), (1, 0))

    def test_replacing_a_file_saved_in_the_same_run_takes_it_out_of_the_saved_results(self):
        engine, adapter, index = self.undo_engine()
        records, results = [], []
        self.scripted(adapter, [{"action": "save"}, {"action": "save", "replace": True}])
        results.append(self.process(engine, records=records))
        first_path = results[0]["path"]
        self.second_candidate()
        results.append(self.process(engine, data=reference.picture(1200, 1600), records=records, number=2))
        self.assertFalse(Path(first_path).exists())
        self.assertEqual([item["status"] for item in results], ["excluded", "saved"])
        self.assertEqual(results[0]["reason"], bridge.text("replace.reason_superseded"))
        self.assertEqual(sum(item["status"] == "saved" for item in results), len(list(self.output.glob("*"))))
        superseded = [payload for kind, payload in self.events if kind == "superseded"]
        self.assertEqual([item["path"] for item in superseded], [first_path])
        kinds = [kind for kind, _ in self.events if kind in ("result", "superseded")]
        self.assertEqual(kinds, ["result", "result", "superseded"])

    def test_undoing_a_replacement_makes_the_earlier_result_saved_again(self):
        engine, adapter, index = self.undo_engine()
        records, results = [], []
        self.scripted(adapter, [{"action": "save"}, {"action": "save", "replace": True}, {"action": "undo"}, {"action": "exclude"}, {"action": "exclude"}])
        results.append(self.process(engine, records=records))
        first_path = results[0]["path"]
        self.second_candidate()
        results.append(self.process(engine, data=reference.picture(1200, 1600), records=records, number=2))
        self.candidate = {"title": "三枚目", "image_url": "https://example.com/third.png", "page_url": "https://example.com/source"}
        self.metadata = {"title": "人物名の写真", "images": [{"urls": [self.candidate["image_url"]], "description": "人物名"}]}
        results.append(self.process(engine, data=self.other_picture(), records=records, number=3))
        self.assertTrue(Path(first_path).is_file())
        self.assertEqual((results[0]["status"], results[0]["path"]), ("saved", first_path))
        self.assertNotIn("reason", results[0])
        self.assertEqual(results[1]["status"], "excluded")
        self.assertEqual(sum(item["status"] == "saved" for item in results), len(list(self.output.glob("*"))))
        restored = [payload for kind, payload in self.events if kind == "restored"]
        self.assertEqual([item["path"] for item in restored], [first_path])
        kinds = [kind for kind, _ in self.events if kind in ("undone", "restored")]
        self.assertEqual(kinds, ["undone", "restored"])

    @contextmanager
    def english(self):
        """Show the review in English; the engine itself is unchanged."""
        import localization
        with patch.object(localization, "LANGUAGE", "en"), patch.object(localization, "STRINGS", localization.load_strings("en")):
            yield


    def review_question(self):
        return next(payload["question"] for kind, payload in self.events if kind == "review")

    def test_saved_candidate_review_is_english(self):
        with self.english():
            engine, _ = self.configured(decide="save")
            result = self.process(engine)
        self.assertEqual(result["status"], "saved")
        question = self.review_question()
        self.assertTrue(question.startswith("Search term: 人物名\nImage size: 600 × 800 px\nSource: example.com\nName found on the page: "))
        self.assertTrue(question.endswith("the size and duplicates were checked."))

    def test_larger_than_excluded_review_is_english(self):
        with self.english():
            engine, _ = self.configured()
            rejected = []
            self.process(engine, rejected=rejected)
            self.events.clear()
            self.process(engine, data=reference.picture(1200, 1600), rejected=rejected, number=2)
        question = self.review_question()
        self.assertIn("larger version of a photo you skipped", question)
        self.assertNotIn("前に除外", question)

    def test_similar_existing_review_is_english(self):
        with self.english():
            engine, _ = self.configured()
            records = [self.existing_record(engine)]
            self.process(engine, data=reference.picture(1200, 1600), records=records)
        question = self.review_question()
        self.assertIn("Similar saved images found (EXISTING)", question)
        self.assertNotIn("類似する既存画像", question)

    def test_general_review_is_english(self):
        metadata = {"title": "夏の公園", "images": [{"urls": [self.candidate["image_url"]], "description": "青空"}]}
        with self.english():
            engine, _ = self.configured(mode="general", decide="save")
            self.process(engine, metadata=metadata, detected=None)
        question = self.review_question()
        self.assertIn("Image found on the page: ", question)
        self.assertTrue(question.endswith("The size and duplicates were checked."))

    def test_language_does_not_change_the_decision(self):
        engine, _ = self.configured(decide="save")
        japanese = self.process(engine)
        self.events.clear()
        self.output = self.base / "english/collected_2026-12-12"
        with self.english():
            engine, _ = self.configured(decide="save")
            translated = self.process(engine)
        for key in ("status", "decision", "name_match", "person_presence", "sha256"):
            self.assertEqual(japanese.get(key), translated.get(key), key)


    def test_review_is_translated_for_the_images_compared_now(self):
        """After an undo removes a compared file, the shown text is checked again and falls back to the original."""
        engine = bridge.load_engine()
        adapter = bridge.Bridge(engine, "person")
        question = "\n".join(("対象: 人物名", "画像サイズ: 600×800px", "掲載元: example.com", "掲載情報の一致根拠: 人物名",
                              "", bridge.review_text.japanese("similar_existing")))
        payload = {"authentication": False, "question": question, "comparison_path": "compare.png",
                   "matches": [{"kind": "existing", "label": "EXISTING 1"}]}
        with self.english():
            compared = adapter.shown(payload, id="first")
            undone = adapter.shown({**payload, "matches": []}, id="second", undo=True)
        self.assertIn("Similar saved images found (EXISTING)", compared["question"])
        self.assertEqual(compared["id"], "first")
        self.assertEqual(undone["question"], question)
        self.assertTrue(undone["undo"])
        self.assertEqual(payload["question"], question, "The kept payload holds the engine's own text")

    def test_candidate_log_is_shown_in_english_and_kept_as_written(self):
        engine, adapter = self.configured(decide="save")
        logs = []
        stream = bridge.LogStream(lambda event, **payload: logs.append(payload))
        with self.english(), contextlib.redirect_stdout(stream):
            result = self.process(engine)
        stream.flush()
        self.assertEqual(result["status"], "saved")
        shown = {item["message"]: item.get("display_message") for item in logs}
        self.assertEqual(shown["重複判定中…"], "Checking for duplicates…")
        self.assertEqual(shown["保存: " + Path(result["path"]).name], "Saved: " + Path(result["path"]).name)
        self.assertEqual(shown["掲載元: " + self.candidate["page_url"]], "Source: " + self.candidate["page_url"])

if __name__ == "__main__":
    unittest.main()
