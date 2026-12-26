import fcntl
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "ImageCollector/Resources/Engine"

# Real engine + real JSON pipes; search and download are self-owned fixtures.
FIXTURE = r'''
from datetime import datetime, timezone
import io
from pathlib import Path
import sys
from types import ModuleType
sys.path.insert(0, sys.argv[1])
import bridge
from PIL import Image, ImageDraw
image = Image.new("RGB", (600,800), "#a5c5eb")
ImageDraw.Draw(image).ellipse((60,80,450,600), fill="#127b51")
data = io.BytesIO()
image.save(data, format="PNG")
class Page:
    url = "https://example.com/source"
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
package = ModuleType("playwright")
api = ModuleType("playwright.sync_api")
api.sync_playwright = Playwright
sys.modules["playwright"] = package
sys.modules["playwright.sync_api"] = api
original = bridge.load_engine
def load():
    engine = original()
    class Clock:
        @staticmethod
        def now(tz): return datetime(2026, 12, 11, 15, 30, tzinfo=timezone.utc).astimezone(tz)
    engine.datetime = Clock
    engine.prepare_image_search = lambda *args, **kwargs: "fixture-off"
    engine.duckduckgo_image_candidates = lambda *args: iter([
        {"title":"自作の風景一枚目", "image_url":"https://example.com/one.png", "page_url":"https://example.com/source"},
        {"title":"自作の風景二枚目", "image_url":"https://example.com/two.png", "page_url":"https://example.com/source"}])
    engine.load_source_page = lambda *args, **kwargs: {"final_url":"https://example.com/source", "metadata":{"title":"公園", "images":[{"urls":["https://example.com/one.png","https://example.com/two.png"], "description":"青空"}]}}
    engine.download = lambda *args: data.getvalue()
    engine.person_presence = lambda *args: {"detected": True, "method": "fixture"}
    return engine
bridge.load_engine = load
raise SystemExit(bridge.main(sys.argv[2:]))
'''


class ProtocolTests(unittest.TestCase):
    def start_fixture(self, *, mode="general", existing=None, language=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        script = base / "fixture.py"
        script.write_text(FIXTURE)
        if existing:
            from PIL import Image, ImageDraw
            prefix = "検索追加_" if existing == "legacy" else "collected_"
            folder = base / "images" / (prefix + "2026-12-12")
            folder.mkdir(parents=True)
            image = Image.new("RGB", (600, 800), "#a5c5eb" if existing == "legacy" else "#b04d23")
            if existing == "legacy": ImageDraw.Draw(image).ellipse((60, 80, 450, 600), fill="#127b51")
            image.save(folder / "公園_01_600x800.png", format="PNG")
        task = subprocess.Popen([sys.executable, "-B", "-u", str(script), str(ENGINE), "--mode", mode, "公園", "--engine", "duckduckgo", "--dest", str(base / "images"), "--cache", str(base / "cache"), "--no-preview", "--page-images", "0"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={**os.environ, **({"IMAGE_COLLECTOR_LANGUAGE": language} if language else {})})
        def cleanup():
            if task.poll() is None:
                task.kill()
                task.wait()
            for stream in (task.stdin, task.stdout, task.stderr):
                if stream and not stream.closed: stream.close()
        self.addCleanup(cleanup)
        events = queue.Queue()
        def read():
            for line in task.stdout:
                try: events.put(json.loads(line))
                except ValueError: events.put({"event": "invalid", "line": line})
        threading.Thread(target=read, daemon=True).start()
        return task, events, base

    def finish_fixture(self, task, events):
        seen = []
        while True:
            event = events.get(timeout=15)
            seen.append(event)
            self.assertNotEqual(event["event"], "invalid")
            if event["event"] == "review":
                self.assertTrue(Path(event["image_path"]).is_file())
                task.stdin.write(json.dumps({"id": event["id"], "action": "save"}) + "\n")
                task.stdin.flush()
            if event["event"] == "finished": break
        self.assertEqual(task.wait(timeout=10), 0, task.stderr.read())
        return seen, event

    def test_review_save_duplicate_and_final_report_over_real_pipes(self):
        task, events, base = self.start_fixture()
        seen, event = self.finish_fixture(task, events)
        self.assertEqual([event["status"] for event in seen if event["event"] == "result"], ["saved", "excluded"])
        self.assertEqual(sum(event["event"] == "review" for event in seen), 1)
        self.assertTrue(event["report"]["complete"])
        self.assertEqual(event["report"]["saved_count"], 1)
        self.assertEqual(Path(event["report"]["output"]).parent, (base / "images").resolve())
        # UTC is still Dec 11 in this fixture; the folder follows Asia/Tokyo.
        self.assertEqual(Path(event["report"]["output"]).name, "collected_2026-12-12")
        self.assertEqual(len(list((base / "images").rglob("*.png"))), 1)

    def test_person_mode_uses_the_same_collected_folder_format(self):
        task, events, base = self.start_fixture(mode="person")
        seen, event = self.finish_fixture(task, events)
        self.assertEqual(event["report"]["saved_count"], 1)
        output = base / "images/collected_2026-12-12"
        self.assertEqual(Path(event["report"]["output"]), output.resolve())
        self.assertEqual(len(list(output.glob("*.png"))), 1)

    def test_legacy_folder_stays_intact_and_prevents_duplicate_saves(self):
        task, events, base = self.start_fixture(existing="legacy")
        legacy = base / "images/検索追加_2026-12-12/公園_01_600x800.png"
        before = legacy.read_bytes()
        seen, event = self.finish_fixture(task, events)
        self.assertEqual(event["report"]["saved_count"], 0)
        self.assertEqual(sum(item["event"] == "review" for item in seen), 0)
        self.assertTrue(all("SHA256" in item["reason"] for item in event["report"]["results"]))
        self.assertEqual(legacy.read_bytes(), before)
        self.assertEqual(len(list((base / "images").rglob("*.png"))), 1)
        self.assertEqual(Path(event["report"]["output"]).name, "collected_2026-12-12")

    def test_existing_collected_folder_is_appended_without_overwrite(self):
        task, events, base = self.start_fixture(existing="collected")
        folder = base / "images/collected_2026-12-12"
        existing = folder / "公園_01_600x800.png"
        before = existing.read_bytes()
        seen, event = self.finish_fixture(task, events)
        saved = next(item for item in event["report"]["results"] if item["status"] == "saved")
        self.assertEqual(Path(saved["path"]), (folder / "公園_02_600x800.png").resolve())
        self.assertEqual(existing.read_bytes(), before)
        self.assertEqual(len(list(folder.glob("*.png"))), 2)

    def test_parent_exit_finishes_report_and_saves_nothing(self):
        task, events, base = self.start_fixture()
        while True:
            event = events.get(timeout=15)
            if event["event"] == "review":
                task.stdin.close()
            if event["event"] == "finished": break
        self.assertEqual(task.wait(timeout=10), 1)
        self.assertTrue(event["report"]["complete"])
        self.assertEqual(event["report"]["saved_count"], 0)
        self.assertFalse(list((base / "images").rglob("*.png")))

    def test_english_run_shows_engine_text_in_english_and_keeps_the_report(self):
        task, events, base = self.start_fixture(language="en")
        seen = []
        while True:
            event = events.get(timeout=15)
            seen.append(event)
            if event["event"] == "review":
                task.stdin.close()
            if event["event"] == "finished": break
        self.assertEqual(task.wait(timeout=10), 1)
        logs = {item["message"]: item.get("display_message") for item in seen if item["event"] == "log"}
        self.assertEqual(logs["対象: 公園"], "Search term: 公園")
        self.assertEqual(logs["DuckDuckGo画像検索で候補を探します。"], "Looking for candidates on DuckDuckGo Images.")
        report = event["report"]
        self.assertEqual(report["interruption_stage"], "画像候補の確認・保存")
        self.assertEqual(logs["終了箇所: 画像候補の確認・保存"], "Stopped during: Checking and saving candidates")
        self.assertEqual(len(event["display_issues"]), 1)
        self.assertTrue(event["display_issues"][0].startswith("Stopped during: Checking and saving candidates\nReason: "))
        # The report keeps the engine's own words.
        self.assertNotIn("Stopped during", json.dumps(report, ensure_ascii=False))

    def test_interrupt_cleans_up_review_and_finishes_report(self):
        task, events, base = self.start_fixture()
        while True:
            event = events.get(timeout=15)
            if event["event"] == "review": task.send_signal(signal.SIGINT)
            if event["event"] == "finished": break
        self.assertEqual(task.wait(timeout=10), 1)
        self.assertTrue(event["report"]["complete"])
        self.assertFalse(list((base / "cache").rglob("candidate_*.png")))

    def test_second_runtime_is_rejected_before_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with (cache / "runtime.lock").open("a+") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = subprocess.run([sys.executable, str(ENGINE / "bootstrap.py"), "--cache", str(cache)], text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertIn("別の画像収集アプリ", result.stderr)
            self.assertFalse((cache / "venv").exists())


    def test_runtime_record_versions_are_checked_before_the_bridge(self):
        sys.path.insert(0, str(ENGINE))
        import bootstrap
        from importlib.metadata import version
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            with unittest.mock.patch.object(bootstrap.sys, "prefix", str(prefix)):
                # Without a record, another Python only needs the packages.
                self.assertTrue(bootstrap.runtime_matches())
                from importlib.metadata import PackageNotFoundError
                def missing(name):
                    raise PackageNotFoundError(name)
                with unittest.mock.patch.object(bootstrap, "version", missing):
                    self.assertFalse(bootstrap.runtime_matches())
                record = {"packages": {"pillow": version("pillow"), "playwright": version("playwright")}}
                (prefix / "embedded-runtime.json").write_text(json.dumps(record))
                self.assertTrue(bootstrap.runtime_matches())
                record["packages"]["playwright"] = "0.0.1"
                (prefix / "embedded-runtime.json").write_text(json.dumps(record))
                self.assertFalse(bootstrap.runtime_matches())
                record["packages"] = {"not-installed-package": "1.0"}
                (prefix / "embedded-runtime.json").write_text(json.dumps(record))
                self.assertFalse(bootstrap.runtime_matches())

    def test_stop_before_the_bridge_starts_skips_it(self):
        sys.path.insert(0, str(ENGINE))
        import bootstrap
        with tempfile.TemporaryDirectory() as directory:
            def stopped_while_checking():
                bootstrap.signal.raise_signal(signal.SIGINT)
                return True
            with unittest.mock.patch.object(bootstrap, "runtime_matches", stopped_while_checking), \
                 unittest.mock.patch.object(bootstrap.subprocess, "Popen") as popen, \
                 unittest.mock.patch.object(sys, "argv", ["bootstrap.py", "--cache", directory]):
                try:
                    self.assertEqual(bootstrap.main(), 1)
                finally:
                    signal.signal(signal.SIGINT, signal.default_int_handler)
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)
                popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
