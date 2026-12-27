"""JSON-lines UI adapter. Person-mode decisions stay in the unmodified engine."""
from __future__ import annotations

import argparse
import builtins
import contextlib
import hashlib
from datetime import datetime
import io
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import sys
import threading
import time
from types import ModuleType
import uuid
from zoneinfo import ZoneInfo
from localization import text
from browser_launch import dedicated_chrome_launch
from browser_session import HiddenBrowserSession, SessionPage
import pagination
import log_text
import review_text
import same_pixels
import image_download
import headless_search

BEGIN = "read -r -d '' task_code <<'PERSON_IMAGES_PYTHON' || true\n"
END = "\nPERSON_IMAGES_PYTHON\n"

# Dedicated advertising/measurement services only. Photo CDNs and general-purpose
# hosts (including Amazon product images) must remain eligible.
AD_TRACKING_DOMAINS = (
    "assoc-amazon.jp", "assoc-amazon.com", "amazon-adsystem.com",
    "doubleclick.net", "googlesyndication.com", "googleadservices.com", "google-analytics.com",
)

# Minimum seconds between taking one search result and asking the source for the next, per source.
# Reading a Google result clicks its tile, so results that need no review (already saved, excluded,
# unreadable, filtered) must not follow one another at full speed. A fixed pace, no randomness.
SEARCH_RESULT_INTERVALS = {"google": 1.5}


def load_engine(*, windowless=False):
    script = Path(__file__).parent / "upstream/person-images.sh"
    code = script.read_text().split(BEGIN, 1)[1].split(END, 1)[0]
    # User-requested output naming only; keep the frozen upstream file and all
    # person/image decisions intact. Refuse an unexpected upstream layout.
    output_assignment = 'output = base / f"検索追加_{now:%Y-%m-%d}"'
    if code.count(output_assignment) != 1:
        raise RuntimeError(text("error.output_folder_layout"))
    code = code.replace(output_assignment, 'output = base / f"collected_{now:%Y-%m-%d}"', 1)
    if windowless:
        # This backend validates its own runtime; it does not require installed Chrome.
        # Only remove the exact dependency check, never any search/person/image rule.
        chrome_dependency = '    if not Path("/Applications/Google Chrome.app").exists():\n        parser.error("Google Chromeが見つかりません")\n'
        if code.count(chrome_dependency) != 1:
            raise RuntimeError(text('browser.dependency_layout'))
        code = code.replace(chrome_dependency, '', 1)
    engine = ModuleType("image_collector_person_images")
    exec(compile(code, str(script), "exec"), engine.__dict__)
    return engine


def general_evidence(engine, metadata, image_url, page_url, name):
    """Keep source/image correspondence and article boundaries; omit name matching."""
    key = engine.photo_key(image_url, page_url)
    if key is None or engine.non_photo_reason(image_url):
        return {"matched": False, "method": "general_source", "reason": text("general.invalid_image")}
    decorative = False
    for image in metadata.get("images", []):
        if not any(engine.photo_key(url, page_url) == key for url in image.get("urls", [])):
            continue
        if engine.non_photo_reason(image_url, image.get("description", "")):
            decorative = True
            continue
        if not image.get("content", True):
            continue
        linked = image.get("linked_page")
        linked_key = engine.photo_key(linked, page_url) if linked else None
        if linked_key is not None and linked_key != key:
            try:
                same_page = engine.canonical_page_url(engine.urllib.parse.urljoin(page_url, linked)) == engine.canonical_page_url(page_url)
            except ValueError:
                continue
            if not same_page and not engine.same_article_link(linked, page_url, image_url):
                continue
        return {"matched": True, "method": "general_source_image", "evidence": image.get("description") or metadata.get("title") or text("general.source_image")}
    if not decorative and any(engine.photo_key(url, page_url) == key for url in metadata.get("og_images", [])):
        return {"matched": True, "method": "general_og_image", "evidence": metadata.get("title") or text("general.source_og")}
    return {"matched": False, "method": "general_source", "reason": text("general.source_mismatch")}


def shown_argparse():
    """argparse for the original engine: the same checks and output, with its own messages about arguments
    also in the app's language. Only the error the engine reports itself is translated."""
    class ArgumentParser(argparse.ArgumentParser):
        def add_argument(self, *args, **kwargs):
            if "--engine" in args:
                kwargs.update(choices=("duckduckgo",), default="duckduckgo", help=text("argument.ddg_only"))
            if "--cache" in args:
                # Direct adapter invocations must choose a cache, never use the private CLI's default.
                kwargs.update(required=True, default=argparse.SUPPRESS)
            return super().add_argument(*args, **kwargs)

        def error(self, message):
            stream = sys.stderr
            shown = log_text.argument_error(message)
            if shown is None or not isinstance(stream, LogStream) or stream.pending:
                super().error(message)
            # Let the built-in error write what it always writes, then send it with the shown text.
            written = io.StringIO()
            try:
                with contextlib.redirect_stderr(written):
                    super().error(message)
            except SystemExit:
                original = written.getvalue()
                suffix = message + "\n"
                try:
                    sent = original.endswith(suffix) and stream.write_shown(original, original[:-len(suffix)] + shown + "\n")
                except Exception:
                    sent = False
                if not sent:
                    stream.write(original)
                raise

    module = ModuleType("argparse")
    module.__dict__.update(argparse.__dict__)
    module.ArgumentParser = ArgumentParser
    return module


class LogStream(io.TextIOBase):
    def __init__(self, emit):
        self.emit = emit
        self.pending = ""

    def write(self, value):
        self.pending += value
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if line.strip():
                self.emit("log", message=line)
        return len(value)

    def flush(self):
        if self.pending:
            self.emit("log", message=self.pending)
            self.pending = ""

    def write_shown(self, original, shown):
        """Write one whole message with its text in the app's language, line for line.

        Returns False, writing nothing, when it cannot be paired that way; the caller then writes it as usual."""
        lines, shown_lines = original.split("\n"), shown.split("\n")
        if self.pending or len(lines) != len(shown_lines) or not original.endswith("\n"):
            return False
        for line, shown_line in zip(lines[:-1], shown_lines[:-1]):
            if line.strip():
                self.emit("log", message=line, display_message=shown_line)
        return True


class DetachedPage:
    """Stands in for the browser tab the terminal version shows review images in.

    The app shows images in its own window, so that tab (and the comparison tab opened from it)
    would stay blank. Only what process_candidate touches is provided.
    """
    url = "about:blank"

    @property
    def context(self):
        return self

    def new_page(self):
        return self

    def close(self):
        pass

    def is_closed(self):
        return False

    def bring_to_front(self):
        pass


class SamePixelsFound(Exception):
    """A candidate whose pixels equal a saved file's; only its metadata differs."""

    def __init__(self, info, paths):
        super().__init__(text("reason.same_pixels"))
        self.info, self.paths = info, paths


class Bridge:
    def __init__(self, engine, mode="person", emit=None, answers=None, related_pages=pagination.RELATED_PAGES_DEFAULT,
                 headless=False, hidden_browser=False, windowless_browser=False):
        self.engine = engine
        self.mode = mode
        self.related_pages = related_pages
        self.headless = headless
        self.hidden_browser = hidden_browser
        self.windowless_browser = windowless_browser
        self.headless_access = None
        self.pixel_check = None
        self.emit = emit or self.write_event
        self.answers = answers or queue.Queue()
        self.images = []
        self.candidate = {}
        self.source_page = None
        self.report_path = None
        self.matches = []
        self.candidate_size = None
        self.destination_root = None
        self.replace_requested = False
        self.progress = {}
        self.excluded_index = None
        self.saved_index = None
        # The last candidate the user saved or excluded, kept so it can be undone during this run.
        self.last = None
        self.answered = None
        self.undo_folder = None
        self.removed_records = []
        # Results saved in this run by file, so replacing one of them also takes it out of this run's saved list.
        self.saved_results = {}
        self.superseded = []
        self.detached_page = DetachedPage()
        self.closed_review_tabs = set()
        self.downloads = image_download.ImageDownloads(engine, self.activity, self.emit_download_event)

    @property
    def background_browser(self):
        return self.headless or self.hidden_browser or self.windowless_browser

    def activity(self, state, message, detail):
        self.emit("activity", state=state, message=message, detail=detail)

    def emit_download_event(self, event, **payload):
        self.emit(event, **payload)

    @staticmethod
    def write_event(event, **payload):
        sys.__stdout__.write(json.dumps({"event": event, **payload}, ensure_ascii=False) + "\n")
        sys.__stdout__.flush()

    def install(self):
        engine = self.engine
        engine.print = self.engine_print
        engine.argparse = shown_argparse()
        original_pair = engine.duckduckgo_pair

        def duckduckgo_pair(image, source, title):
            pair = original_pair(image, source, title)
            # Only notes whether the engine supplied the title itself; the pair is returned unchanged.
            log_text.note_duckduckgo_title(title, pair)
            return pair

        engine.duckduckgo_pair = duckduckgo_pair
        engine.ask = self.ask
        engine.show_review_image = self.show_image
        if self.background_browser:
            self.headless_access = headless_search.install(engine, self.emit)
        if self.windowless_browser:
            from windowless_browser import cleanup_windowless_cache
            engine.cleanup_chrome_cache = cleanup_windowless_cache
        original_process = engine.process_candidate
        original_cleanup = engine.remove_old_runs
        original_comparison = engine.comparison
        original_prepare = engine.prepare_image_search
        original_inspect = engine.inspect_image
        original_non_photo = engine.non_photo_reason
        original_source = engine.load_source_page
        same = same_pixels.SamePixels()

        def non_photo(url, description=""):
            host = (engine.urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
            if any(host == domain or host.endswith("." + domain) for domain in AD_TRACKING_DOMAINS):
                return text("reason.ad_tracking_image")
            return original_non_photo(url, description)

        def source(page, url, *args, **kwargs):
            self.activity("loading_page", text("activity.loading_page"), image_download.ImageDownloads.host(url))
            return original_source(page, url, *args, **kwargs)

        def inspect(data, *args, **kwargs):
            if self.pixel_check is not None:
                self.activity("checking", text("activity.checking"), text("activity.checking_detail"))
            info = original_inspect(data, *args, **kwargs)
            # Only the candidate's own first inspection, after the original size check would pass.
            pending, self.pixel_check = self.pixel_check, None
            if pending is not None and not kwargs.get("any_format"):
                records, options = pending
                if min(info["width"], info["height"]) >= options.min_size:
                    try:
                        found = same.matches(data, info, records)
                    except Exception:
                        # This added check must never stop the original processing.
                        found = []
                    if found:
                        raise SamePixelsFound(info, found)
            return info

        def process(candidate, *args, **kwargs):
            self.images = []
            self.candidate = candidate
            self.matches = []
            self.candidate_size = None
            self.replace_requested = False
            self.answered = None
            self.removed_records = []
            self.superseded = []
            args, kwargs = self.detach_review_tab(args, kwargs)
            self.source_page = args[3] if len(args) > 3 else kwargs.get("source_page")
            options = args[1] if len(args) > 1 else kwargs.get("options")
            records = args[2] if len(args) > 2 else kwargs.get("records")
            work = args[5] if len(args) > 5 else kwargs.get("work")
            output = args[6] if len(args) > 6 else kwargs.get("output")
            if self.undo_folder is None and work is not None:
                self.undo_folder = Path(work) / "undo"
            self.destination_root = Path(output).parent if output is not None else None
            source = candidate.get("engine")
            if source in self.progress and candidate.get("discovery") in ("same_page", "sibling_page"):
                self.update_progress(source, related=self.progress[source]["related"] + 1)
            self.pixel_check = (records, options) if records is not None and options is not None else None
            try:
                skipped = self.downloads.skipped_reason(candidate.get("image_url", ""))
                if skipped and not candidate.get("error"):
                    self.downloads.announce_skip(candidate["image_url"])
                    result = {**candidate, "status": "excluded", "reason": skipped}
                else:
                    result = original_process(candidate, *args, **kwargs)
            except SamePixelsFound as found:
                details = {key: value for key, value in found.info.items() if key not in {"hashes", "fingerprints"}}
                result = {**candidate, **details, "status": "excluded", "reason": str(found), "matches": found.paths}
            except engine.StopRun:
                raise
            except BaseException as error:
                if isinstance(error, Exception):
                    self.emit("result", status="excluded", reason=str(error), title=log_text.title(candidate) or "")
                raise
            finally:
                self.pixel_check = None
            if result.get("decision") == "exclude":
                self.remember_excluded(result)
            if result.get("status") == "saved":
                self.track_saved(result)
            if result.get("status") == "saved" and self.replace_requested:
                targets = self.replacement_targets(result, self.matches)
                if targets:
                    result.update(self.replace_existing(targets, records))
            undoable = result.get("decision") in ("save", "exclude") and self.answered is not None
            if undoable:
                self.last = {**self.answered, "result": result, "options": options, "records": records, "work": work,
                             "output": output, "rejected": kwargs.get("rejected"), "removed_records": self.removed_records,
                             "superseded": self.superseded}
            self.emit("result", **self.shown_result(result), undoable=undoable)
            self.emit_superseded(self.superseded)
            return result

        def compare(candidate_path, matches, output):
            original_comparison(candidate_path, matches, output)
            self.describe_matches(Path(candidate_path), matches)

        def cleanup(runs, *, keep, **kwargs):
            self.report_path = keep / "results.json"
            self.undo_folder = keep / "undo"
            self.emit("run", report_path=str(self.report_path))
            return original_cleanup(runs, keep=keep, **kwargs)

        def prepare(page, source, *args, **kwargs):
            self.update_progress(source, state="preparing")
            try:
                return original_prepare(page, source, *args, **kwargs)
            except engine.StopRun:
                raise
            except Exception:
                self.update_progress(source, state="failed")
                raise

        def known(index, records):
            # In-place edits keep their source URL saved. A deleted file must be downloadable again.
            # Only paths in this destination's current scan qualify; keep the original SHA256 in history.
            current_paths = {item["path"] for item in records}
            urls = set()
            for item in engine.read_saved_index(index):
                if item["path"] not in current_paths:
                    continue
                try:
                    if Path(item["path"]).is_file():
                        urls.add(item["image_url"])
                except OSError:
                    continue
            # Images the user excluded for this destination are skipped before any download too.
            self.saved_index = Path(index)
            self.excluded_index = Path(index).with_name(Path(index).stem + ".excluded.json")
            excluded = {item["image_url"] for item in self.read_excluded()} - urls
            if excluded:
                self.emit("log", message=text("log.excluded_known") % len(excluded))
            return urls | excluded

        engine.non_photo_reason = non_photo
        engine.download = self.downloads.download
        engine.load_source_page = source
        engine.process_candidate = process
        engine.inspect_image = inspect
        engine.known_saved_urls = known
        engine.prepare_image_search = prepare
        engine.image_candidates = self.tracked_candidates("google", engine.image_candidates)
        engine.duckduckgo_image_candidates = self.tracked_candidates("duckduckgo", engine.duckduckgo_image_candidates)
        engine.remove_old_runs = cleanup
        engine.comparison = compare
        pagination.install(engine, self.related_pages)
        if self.mode == "general":
            engine.person_name_evidence = lambda *args: general_evidence(engine, *args)
            engine.person_presence = lambda image, work: {"detected": True, "method": "not_required_general", "skipped": True}
        return self

    def read_excluded(self):
        """Ignore a damaged record instead of failing the search."""
        if self.excluded_index is None:
            return []
        try:
            saved = json.loads(self.excluded_index.read_text())
        except (OSError, ValueError):
            return []
        if not isinstance(saved, list):
            return []
        return [item for item in saved if isinstance(item, dict) and isinstance(item.get("image_url"), str) and item["image_url"]]

    def remember_excluded(self, result):
        """Only images the user chose to exclude are remembered; automatic exclusions may pass under other settings."""
        url = result.get("image_url")
        if self.excluded_index is None or not isinstance(url, str) or not url:
            return
        item = {"image_url": url, "page_url": result.get("page_url"), "title": result.get("title"),
                "excluded_at": datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds")}
        previous = [old for old in self.read_excluded() if old["image_url"] != url]
        try:
            self.excluded_index.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.excluded_index.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps([*previous, item], ensure_ascii=False, indent=2))
            temporary.replace(self.excluded_index)
        except OSError as error:
            self.emit("log", message=text("log.excluded_record_failed") % error)

    def update_progress(self, source, **changes):
        """Report how far each search source has got; the engine's own decisions are unchanged."""
        entry = self.progress.setdefault(source, {"state": "preparing", "checked": 0, "limit": 0, "related": 0, "skipped": 0})
        entry.update(changes)
        self.emit("progress", engine=source, **entry)

    def tracked_candidates(self, source, factory):
        """Pass every search result through unchanged while counting it.

        Results whose image URL was already saved, excluded or seen are not counted toward the
        per-source limit, so repeated searches reach new images instead of re-reading the same top results.
        """
        engine = self.engine

        def candidates(page, maximum, *args, **kwargs):
            self.update_progress(source, state="searching", checked=0, limit=maximum, skipped=0)

            def iterate():
                interval = SEARCH_RESULT_INTERVALS.get(source, 0)
                taken = None
                try:
                    # The source itself stops when its results run out; the limit is applied here.
                    results = iter(factory(page, sys.maxsize, *args, **kwargs))
                    while True:
                        # Wait before asking for the next result: the source acts on the page when asked.
                        # Time spent reviewing or processing the previous result counts toward the interval.
                        if taken is not None and (remaining := interval - (self.clock() - taken)) > 0:
                            self.pause(page, remaining)
                        try:
                            item = next(results)
                        except StopIteration:
                            break
                        taken = self.clock()
                        entry = self.progress[source]
                        if "error" in item and item.get("image_url"):
                            self.update_progress(source, skipped=entry["skipped"] + 1)
                            yield item
                            continue
                        self.update_progress(source, checked=entry["checked"] + 1)
                        yield item
                        if self.progress[source]["checked"] >= maximum:
                            break
                except engine.StopRun:
                    raise
                except Exception:
                    self.update_progress(source, state="failed")
                    raise
                self.update_progress(source, state="done")
            return iterate()
        return candidates

    @staticmethod
    def clock():
        return time.monotonic()

    @staticmethod
    def pause(page, seconds):
        # Let Playwright keep handling browser events while pacing; plain pages (fixtures) just sleep.
        wait = getattr(page, "wait_for_timeout", None)
        if wait is None:
            time.sleep(seconds)
        else:
            wait(seconds * 1000)

    def display_size(self, path):
        with self.engine.open_local_image(path) as image:
            return self.engine.ImageOps.exif_transpose(image).size

    def inside_destination(self, path):
        if self.destination_root is None or path.is_symlink() or not path.is_file():
            return False
        try:
            return path.resolve().is_relative_to(self.destination_root.resolve())
        except OSError:
            return False

    def describe_matches(self, candidate_path, matches):
        """Expose the compared files so the app can show each one and offer to replace smaller saved copies."""
        self.matches = []
        try:
            width, height = self.display_size(candidate_path)
        except (OSError, ValueError):
            return
        self.candidate_size = (width, height)
        for index, item in enumerate(matches, 1):
            path = Path(item["path"])
            try:
                match_width, match_height = self.display_size(path)
            except (OSError, ValueError):
                continue
            existing = "label" not in item
            # Same size counts too: a saved copy with a watermark can be swapped for a clean one.
            smaller = width >= match_width and height >= match_height
            self.matches.append({"label": item.get("label") or f"EXISTING {index}", "kind": "existing" if existing else "excluded",
                                 "path": str(path.resolve()), "width": match_width, "height": match_height,
                                 "replaceable": existing and smaller and self.inside_destination(path)})

    def replacement_targets(self, result, matches):
        """Replaceable saved copies, never the file this decision just saved (it may reuse a trashed copy's name)."""
        saved = self.file_key(result["path"]) if result.get("path") else None
        return [item["path"] for item in matches if item["replaceable"] and self.file_key(item["path"]) != saved]

    @staticmethod
    def present_matches(matches):
        """Drop compared files that are gone (for example trashed by an undo), so they are never offered again."""
        return [{**item, "replaceable": item["replaceable"] and Path(item["path"]).is_file()}
                for item in matches if Path(item["path"]).is_file()]

    def refresh_review(self, payload):
        """After an undo, the candidate on screen compares only with files that still exist."""
        self.matches = self.present_matches(self.matches)
        if payload["matches"]:
            payload["matches"] = self.present_matches(payload["matches"])

    def replace_existing(self, targets, records):
        """Ask the app to move smaller saved copies to the Trash, only after the new file was saved."""
        # What is trashed now identifies the copy on undo; the scan record may be older than the file.
        contents = {path: self.content_hash(Path(path)) for path in targets}
        answer = self.request_trash(targets, "replace")
        if answer is None:
            # Keep the saved result; the next review sees the stop.
            return {"replace_errors": [{"path": path, "reason": text("status.user_stopped")} for path in targets]}
        moved = [item for item in answer.get("trashed", []) if isinstance(item, dict) and item.get("path") in targets]
        moved_paths = {item["path"] for item in moved}
        self.removed_records = [record for record in records if str(Path(record.get("path", "")).resolve()) in moved_paths]
        self.supersede(moved_paths)
        records[:] = [record for record in records if str(Path(record.get("path", "")).resolve()) not in moved_paths]
        sizes = {item["path"]: (item["width"], item["height"]) for item in self.matches}
        failed = [item for item in answer.get("failed", []) if isinstance(item, dict) and item.get("path") in targets]
        result = {"replaced": [{"path": item["path"], "trash_path": item.get("trash_path"), "sha256": contents.get(item["path"]),
                                "width": sizes[item["path"]][0], "height": sizes[item["path"]][1]} for item in moved]}
        if failed:
            result["replace_errors"] = [{"path": item["path"], "reason": str(item.get("reason", ""))} for item in failed]
        return result

    @staticmethod
    def file_key(path):
        return str(Path(path).resolve())

    def track_saved(self, result):
        if result.get("path"):
            self.saved_results[self.file_key(result["path"])] = result

    def supersede(self, moved_paths):
        """A file saved earlier in this run went to the Trash for a larger copy: it is no longer a saved result."""
        self.superseded = []
        for path in moved_paths:
            earlier = self.saved_results.pop(self.file_key(path), None)
            if earlier is None:
                continue
            self.superseded.append((earlier, dict(earlier)))
            earlier.update(status="excluded", reason=text("replace.reason_superseded"))

    def emit_superseded(self, superseded):
        for earlier, _ in superseded:
            self.emit("superseded", path=earlier.get("path"), reason=earlier.get("reason"))

    def restore_superseded(self, superseded, restored):
        """Undoing a replacement makes the earlier result of this run a saved one again, if its file came back."""
        for earlier, snapshot in superseded:
            if self.file_key(snapshot.get("path", "")) not in restored:
                continue
            earlier.clear()
            earlier.update(snapshot)
            self.track_saved(earlier)
            self.emit("restored", path=earlier.get("path"), reason=earlier.get("reason"))

    def detach_review_tab(self, args, kwargs):
        """Close the blank review tab the engine opened and hand it a stand-in instead."""
        if len(args) > 4:
            page, args = args[4], (*args[:4], self.detached_page, *args[5:])
        elif "image_page" in kwargs:
            page, kwargs = kwargs["image_page"], {**kwargs, "image_page": self.detached_page}
        else:
            return args, kwargs
        if page is not self.detached_page and id(page) not in self.closed_review_tabs:
            self.closed_review_tabs.add(id(page))
            try:
                page.close()
            except Exception:
                pass
        return args, kwargs

    def request_trash(self, paths, purpose):
        """Ask the app to move files to the Trash. Other answers wait in the queue; None means the user stopped."""
        request_id = uuid.uuid4().hex
        self.emit("trash", id=request_id, paths=paths, purpose=purpose)
        deferred = []
        try:
            while True:
                answer = self.answers.get()
                if answer.get("action") == "stop":
                    deferred.append(answer)
                    return None
                if answer.get("id") == request_id and answer.get("action") == "trashed":
                    return answer
                if answer.get("action") == "undo":
                    deferred.append(answer)
        finally:
            for answer in deferred:
                self.answers.put(answer)

    def keep_for_undo(self, payload, question):
        """Copy what the review showed before the engine deletes its temporary files."""
        work = self.undo_folder
        if work is None:
            return None
        work.mkdir(parents=True, exist_ok=True)
        # Only the copies of the decision that can still be undone are kept.
        keep = {self.last["payload"].get(key) for key in ("image_path", "comparison_path")} if self.last else set()
        for old in work.iterdir():
            if str(old) not in keep:
                old.unlink(missing_ok=True)
        copies, stem = {}, uuid.uuid4().hex
        for key in ("image_path", "comparison_path"):
            if payload.get(key):
                source = Path(payload[key])
                target = work / f"{stem}_{key}{source.suffix}"
                shutil.copyfile(source, target)
                copies[key] = str(target)
        return {"payload": {**payload, **copies}, "question": question, "matches": [dict(item) for item in self.matches],
                "candidate_size": self.candidate_size}

    def take_pending_undo(self):
        """An undo pressed while the engine was busy runs before the next review is shown."""
        kept, undo = [], False
        while True:
            try:
                answer = self.answers.get_nowait()
            except queue.Empty:
                break
            if answer.get("action") == "undo":
                undo = True
            else:
                kept.append(answer)
        for answer in kept:
            self.answers.put(answer)
        return undo

    def forget_saved(self, url, path):
        if self.saved_index is None or not self.saved_index.exists():
            return
        items = [item for item in self.engine.read_saved_index(self.saved_index) if not (item["image_url"] == url and item["path"] == path)]
        temporary = self.saved_index.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(items, ensure_ascii=False, indent=2))
        temporary.replace(self.saved_index)

    def forget_excluded(self, url):
        if self.excluded_index is None or not self.excluded_index.exists():
            return
        items = [item for item in self.read_excluded() if item["image_url"] != url]
        temporary = self.excluded_index.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(items, ensure_ascii=False, indent=2))
        temporary.replace(self.excluded_index)

    def revert_last(self):
        """Undo the effects of the last decision. Returns False and leaves everything as it was if the saved file cannot be moved."""
        last = self.last
        result = last["result"]
        url = result.get("image_url")
        if result.get("decision") == "save":
            path = result["path"]
            answer = self.request_trash([path], "undo")
            if answer is None:
                return False
            if not any(isinstance(item, dict) and item.get("path") == path for item in answer.get("trashed", [])):
                reasons = [str(item.get("reason", "")) for item in answer.get("failed", []) if isinstance(item, dict)]
                self.emit("undo_failed", message=text("undo.trash_failed") % "、".join(reasons))
                return False
            records = last["records"]
            records[:] = [record for record in records if record.get("path") != path]
            self.saved_results.pop(self.file_key(path), None)
            self.forget_saved(url, path)
            # Files moved to the Trash by "replace saved copies" go back where they were.
            restored = self.restore_replaced(result.get("replaced", []), last["removed_records"], records)
            self.emit("undone", status="saved", path=path)
            self.restore_superseded(last.get("superseded", []), restored)
            last["superseded"] = []
        else:
            rejected = last["rejected"]
            if rejected is not None:
                rejected[:] = [item for item in rejected if item.get("image_url") != url]
            self.forget_excluded(url)
            self.emit("undone", status="excluded", path=None)
        for key in ("path", "replaced", "replace_errors"):
            result.pop(key, None)
        result.update(status="excluded", decision=None, reason=text("undo.reason_pending"))
        return True

    def restore_replaced(self, replaced, removed_records, records):
        """Put trashed saved copies back; a copy that cannot be restored is shown to the user, not only logged."""
        removed = {self.file_key(record.get("path", "")): record for record in removed_records}
        failed, restored_paths = [], set()
        for item in replaced:
            original, trashed = Path(item["path"]), Path(item.get("trash_path") or "")
            record = removed.get(self.file_key(original))
            expected = item.get("sha256") or (record or {}).get("sha256")
            # Already put back (moved or copied) from the Trash by the user.
            restored = expected is not None and self.content_hash(original) == expected
            # Another file may have taken the copy's name in the Trash after the copy was deleted from it.
            in_trash = trashed.is_file() and (expected is None or self.content_hash(trashed) == expected)
            if not restored and in_trash and not original.exists():
                try:
                    shutil.move(str(trashed), str(original))
                    restored = True
                except OSError:
                    pass
            if restored:
                restored_paths.add(self.file_key(original))
                if record is not None:
                    records.append(record)
            else:
                failed.append(text("undo.restore_in_trash" if in_trash else "undo.restore_missing") % original.name)
        if failed:
            message = text("undo.restore_failed") % "、".join(failed)
            self.emit("log", message=message)
            self.emit("error", message=message)
        return restored_paths

    @staticmethod
    def content_hash(path):
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        except OSError:
            return None

    @staticmethod
    def shown_result(result):
        """A result event as the app shows it: the result itself, which the engine records, is not changed."""
        return {**result, "title": log_text.title(result)} if "title" in result else result

    def engine_print(self, *values, sep=" ", end="\n", file=None, flush=False):
        """print for the original engine: the same output, with its messages also in the app's language.

        Only a single text printed to the current standard output or error with the usual ending is
        translated; the rest goes to the built-in print unchanged."""
        stream = sys.stdout if file is None else file
        if (stream is sys.stdout or stream is sys.stderr) and isinstance(stream, LogStream) and len(values) == 1 \
                and isinstance(values[0], str) and sep == " " and end == "\n":
            shown = log_text.translate(values[0], self.candidate, self.mode)
            if shown is not None and stream.write_shown(values[0] + end, shown + end):
                if flush:
                    stream.flush()
                return
        builtins.print(*values, sep=sep, end=end, file=file, flush=flush)

    def shown(self, payload, **extra):
        """The review event as the app shows it. The payload keeps the engine's own text; it is translated each
        time from the images compared now, which an undo can change."""
        comparisons = [item["kind"] for item in payload.get("matches") or []] if payload.get("comparison_path") else []
        question = review_text.translate(payload["question"], mode=self.mode, authentication=payload["authentication"],
                                         comparisons=comparisons)
        if self.windowless_browser and payload['authentication'] and \
                payload['question'] == review_text.japanese('authentication_duckduckgo'):
            question = text('review.windowless_authentication_question')
        return {**payload, "question": question, **extra}

    def ask_again(self):
        """Show the undone candidate again and return the new answer."""
        last = self.last
        matches = self.present_matches(last["matches"])
        request_id = uuid.uuid4().hex
        self.emit("review", **self.shown({**last["payload"], "matches": matches if last["payload"].get("comparison_path") else []}, id=request_id, undo=True))
        while True:
            answer = self.answers.get()
            action = answer.get("action")
            if action == "stop":
                raise self.engine.StopRun(text("status.user_stopped"))
            if answer.get("id") == request_id and action in ("save", "exclude"):
                return action, answer.get("replace") is True, matches

    def apply_again(self, action, replace, matches):
        last = self.last
        result, engine = last["result"], self.engine
        data = Path(last["payload"]["image_path"]).read_bytes()
        info = engine.inspect_image(data)
        url = result.get("image_url")
        if action == "save":
            path = engine.save_exclusive(data, info, Path(last["output"]), last["options"].name)
            last["records"].append({**info, "path": str(path)})
            result.update(status="saved", decision="save", path=str(path), undone=True)
            result.pop("reason", None)
            self.track_saved(result)
            if self.saved_index is not None:
                engine.remember_saved(self.saved_index, result)
            self.emit("log", message=text("undo.saved_again") % path.name)
            targets = self.replacement_targets(result, matches) if replace else []
            last["removed_records"] = []
            if targets:
                # The candidate on screen keeps its own comparison state.
                current_matches, current_removed, current_superseded = self.matches, self.removed_records, self.superseded
                self.matches = matches
                try:
                    result.update(self.replace_existing(targets, last["records"]))
                    last["removed_records"] = self.removed_records
                    last["superseded"] = self.superseded
                finally:
                    self.matches, self.removed_records, self.superseded = current_matches, current_removed, current_superseded
        else:
            if last["rejected"] is not None:
                engine.remember_rejected(last["rejected"], data, info, Path(last["work"]), url)
            self.remember_excluded(result)
            result.update(status="excluded", decision="exclude", reason=text("undo.reason_excluded"), undone=True)
        self.emit("result", **self.shown_result(result), undoable=True)
        self.emit_superseded(last.get("superseded", []))

    def undo_last(self):
        """Undo the last decision and ask again. Returns True when the candidate was decided again."""
        if self.last is None:
            self.emit("undo_failed", message=text("undo.nothing"))
            return False
        if not self.revert_last():
            return False
        self.apply_again(*self.ask_again())
        return True

    def show_image(self, page, image_path, document_path):
        self.images.append(str(image_path.resolve()))

    def _switch_authentication(self, session, background, page):
        try:
            session.switch(background, page)
        except self.engine.StopRun:
            raise
        except Exception as error:
            raise self.engine.StopRun(text('browser.visibility_failed')) from error

    def ask(self, question, *, terminal=False, page=None, authentication=False):
        inspected_sessions = []
        try:
            return self._ask(question, terminal=terminal, page=page, authentication=authentication,
                             inspected_sessions=inspected_sessions)
        finally:
            for session in inspected_sessions:
                if not session.closed:
                    try:
                        session.set_hidden(True)
                    except Exception as error:
                        # Do not save a candidate or continue searching with an unmanaged visible window.
                        raise self.engine.StopRun(text('browser.visibility_failed')) from error

    def _ask(self, question, *, terminal=False, page=None, authentication=False, inspected_sessions):
        authentication_session = None
        if authentication:
            if self.background_browser:
                if isinstance(page, SessionPage) and self.headless_access is not None \
                        and page in self.headless_access.searches:
                    if page.is_closed():
                        raise self.engine.StopRun(text("review.authentication_closed"))
                    authentication_session = page.context
                    self._switch_authentication(authentication_session, False, page)
                else:
                    message = text("review.windowless_authentication_unavailable" if self.windowless_browser else "review.headless_authentication")
                    self.emit("error", message=message)
                    raise self.engine.StopRun(message)
            if page is None or page.is_closed():
                raise self.engine.StopRun(text("review.authentication_closed"))
            page.bring_to_front()
        elif not self.images:
            raise RuntimeError(text("review.image_missing"))
        if not authentication:
            hidden_lines = {text("review.legacy_save_instruction"), text("review.legacy_source_tab_hint")}
            question = "\n".join(line for line in question.split("\n") if line not in hidden_lines)
        if self.mode == "general" and not authentication:
            question = question.replace("掲載情報の一致根拠", text("review.general_evidence")).replace("人物・サイズ・重複チェック済み", text("review.general_checked")).replace("比較・本人確認", text("review.general_comparison"))
        request_id = uuid.uuid4().hex
        payload = dict(authentication=authentication, question=question,
                       image_path=self.images[0] if self.images and not authentication else None,
                       comparison_path=self.images[-1] if len(self.images) > 1 and not authentication else None,
                       matches=self.matches if len(self.images) > 1 and not authentication else [],
                       candidate_width=self.candidate_size[0] if self.candidate_size and not authentication else None,
                       candidate_height=self.candidate_size[1] if self.candidate_size and not authentication else None,
                       page_url=page.url if authentication else self.candidate.get("page_url"),
                       title=(log_text.title(self.candidate) if "title" in self.candidate else text("authentication.label"))
                       if not authentication else text("authentication.label"))
        if not authentication and self.take_pending_undo() and self.undo_last():
            self.refresh_review(payload)
        self.emit("review", **self.shown(payload, id=request_id))
        while True:
            if authentication_session is not None:
                try:
                    answer = self.answers.get(timeout=0.25)
                except queue.Empty:
                    if page.is_closed():
                        raise self.engine.StopRun(text("review.authentication_closed"))
                    try:
                        page.wait_for_timeout(0)  # Pump browser close/navigation events while waiting for the user.
                    except Exception:
                        if page.is_closed():
                            raise self.engine.StopRun(text("review.authentication_closed"))
                        raise
                    continue
            else:
                answer = self.answers.get()
            if answer.get("action") == "stop":
                raise self.engine.StopRun(text("status.user_stopped"))
            if answer.get("action") == "undo":
                # The candidate on screen waits while the previous one is decided again.
                if not authentication and self.undo_last():
                    self.refresh_review(payload)
                    self.emit("review", **self.shown(payload, id=request_id))
                continue
            if answer.get("id") != request_id:
                continue
            action = answer.get("action")
            if action == "source":
                source = page if authentication else self.source_page
                if source is not None and not source.is_closed():
                    if self.background_browser and not authentication:
                        try:
                            if isinstance(source, SessionPage) and isinstance(source.context, HiddenBrowserSession):
                                session = source.context
                                if session not in inspected_sessions:
                                    inspected_sessions.append(session)
                                session.switch(False, source)
                            else:
                                self.engine.subprocess.run(["/usr/bin/open", self.engine.valid_url(source.url)],
                                                           check=True, capture_output=True, timeout=10)
                        except self.engine.StopRun:
                            raise
                        except Exception:
                            self.emit('log', message=text('review.source_open_failed'))
                    else:
                        if self.windowless_browser and authentication:
                            self._switch_authentication(source.context, False, source)
                        source.bring_to_front()
                continue
            if action == "save" and not authentication:
                self.replace_requested = answer.get("replace") is True
                self.answered = self.keep_for_undo(payload, question)
                return True
            if authentication and action == "continue":
                if authentication_session is not None:
                    if page.is_closed():
                        raise self.engine.StopRun(text("review.authentication_closed"))
                    ready = self.headless_access.ready(page, stage="visible_continue")
                    repeated = False
                    resume_failed = False
                    if ready:
                        self._switch_authentication(authentication_session, True, page)
                        stage = "hidden_resume" if self.hidden_browser or self.windowless_browser else "headless_resume"
                        ready = self.headless_access.ready(page, stage=stage)
                        if not ready:
                            repeated = self.headless_access.last_readiness["reason"].startswith("access_")
                            resume_failed = True
                            self._switch_authentication(authentication_session, False, page)
                    if not ready:
                        if self.windowless_browser:
                            self._switch_authentication(authentication_session, False, page)
                        request_id = uuid.uuid4().hex
                        payload["page_url"] = page.url
                        shown = self.shown(payload, id=request_id)
                        if repeated:
                            hint = "review.hidden_authentication_reappeared" if self.hidden_browser or self.windowless_browser else "review.authentication_reappeared"
                        elif resume_failed:
                            hint = "review.hidden_resume_not_ready" if self.hidden_browser or self.windowless_browser else "review.resume_not_ready"
                        else:
                            hint = "review.authentication_pending"
                        shown["question"] += "\n\n" + text(hint)
                        self.emit("review", **shown)
                        page.bring_to_front()
                        continue
                    self.emit("log", message=text("review.hidden_authentication_resumed" if self.hidden_browser or self.windowless_browser
                                                  else "review.authentication_resumed"))
                return True
            if action == "exclude" and not authentication:
                self.answered = self.keep_for_undo(payload, question)
                return False


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mode", choices=("person", "general"), default="person")
    # Adapter-only option: how far to follow a related article's own pagination.
    parser.add_argument("--related-pages", type=int, default=pagination.RELATED_PAGES_DEFAULT)
    options, arguments = parser.parse_known_args(argv)
    if options.related_pages != -1 and options.related_pages < 1:
        parser.error(text("error.related_pages_invalid"))
    # Bundled app entry points use their own browser; source-only legacy checks remain available.
    from windowless_browser import embedded_executable
    windowless = os.environ.get("IMAGE_COLLECTOR_WINDOWLESS_BROWSER") == "1" or embedded_executable().is_file()
    hidden = windowless or os.environ.get("IMAGE_COLLECTOR_HIDDEN_BROWSER") == "1"
    headless = not hidden and os.environ.get("IMAGE_COLLECTOR_HEADLESS") == "1"
    engine = load_engine(windowless=True) if windowless else load_engine()
    bridge = Bridge(engine, options.mode, related_pages=options.related_pages,
                    headless=headless, hidden_browser=hidden, windowless_browser=windowless).install()

    # A parent exit closes stdin. SIGINT wakes both network work and the review queue.
    def interrupted(signum, frame):
        raise KeyboardInterrupt(text("status.user_stopped"))

    signal.signal(signal.SIGINT, interrupted)
    signal.signal(signal.SIGTERM, interrupted)

    def read_answers():
        for line in sys.stdin:
            try:
                answer = json.loads(line)
                if isinstance(answer, dict):
                    bridge.answers.put(answer)
            except ValueError:
                pass
        import os
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=read_answers, daemon=True).start()
    output = LogStream(bridge.emit)
    code = 1
    try:
        with dedicated_chrome_launch(headless=headless, manual_auth=headless, hidden=hidden, windowless=windowless), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = bridge.engine.main(arguments)
    except KeyboardInterrupt:
        bridge.emit("log", message=text("status.user_stopped"))
    except Exception as error:
        shown = log_text.shown_text(str(error))
        bridge.emit("error", message=str(error), **({"display_message": shown} if shown != str(error) else {}))
    finally:
        output.flush()
        if bridge.undo_folder is not None:
            shutil.rmtree(bridge.undo_folder, ignore_errors=True)
        report = None
        if bridge.report_path and bridge.report_path.is_file():
            report = json.loads(bridge.report_path.read_text())
        # The report is sent as the engine wrote it; the warnings to show come with it.
        bridge.emit("finished", exit_code=code, mode=options.mode, report=report,
                    display_issues=log_text.issues(report) if isinstance(report, dict) else None)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
