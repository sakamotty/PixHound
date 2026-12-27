from contextlib import contextmanager, nullcontext, redirect_stdout
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
import bridge
import localization
import log_text

UPSTREAM = (ENGINE / "upstream/person-images.sh").read_text()
USABLE = lambda url, description: not url.endswith("logo.png")
CANDIDATE = {"engine": "google", "title": "人物名 の写真", "page_url": "https://example.com/a"}


@contextmanager
def english():
    with patch.object(localization, "LANGUAGE", "en"), patch.object(localization, "STRINGS", localization.load_strings("en")):
        yield


def ja(key, *values):
    value = localization.JAPANESE[key]
    return value % values if values else value


def candidate_line(number=3, candidate=CANDIDATE):
    return ja("log.engine.candidate", number, candidate["engine"], candidate["title"], candidate["page_url"])


class LogTextTests(unittest.TestCase):
    def test_japanese_templates_are_the_original_wording(self):
        for key, value in localization.JAPANESE.items():
            if not key.startswith(("log.engine.", "log.reason.", "log.phase.", "log.title.", "log.argument.")):
                continue
            # Each fixed part between the values appears in the original engine as written.
            for part in value.replace("\n", "\\n").split("%s"):
                self.assertIn(part, UPSTREAM, key)

    def test_japanese_display_is_unchanged(self):
        self.assertIsNone(log_text.translate(ja("log.engine.saved", "a.jpg")))

    def test_frequent_lines_are_translated_with_their_values(self):
        with english():
            self.assertEqual(log_text.translate(ja("log.engine.saved", "人物名_1.jpg")), "Saved: 人物名_1.jpg")
            self.assertEqual(log_text.translate(ja("log.engine.search_start", "DuckDuckGo")),
                             "Looking for candidates on DuckDuckGo Images.")
            self.assertEqual(log_text.translate(ja("log.engine.search_unavailable", "Google", "接続できません")),
                             "Google Images can’t be used: 接続できません")
            self.assertEqual(log_text.translate(ja("log.engine.header", "人物名", "/tmp/a", 4, "/tmp/w")),
                             "Search term: 人物名\nSave to: /tmp/a\nSaved images found: 4\nRun record: /tmp/w")
            self.assertEqual(log_text.translate(ja("log.engine.duckduckgo_safesearch", "セーフサーチ: 中")),
                             "DuckDuckGo SafeSearch: confirmed セーフサーチ: 中.")

    def test_exclusion_reasons_are_translated(self):
        with english():
            excluded = lambda reason: log_text.translate(ja("log.engine.excluded", reason))
            self.assertEqual(excluded(ja("log.reason.too_small", 300, 400, 500)),
                             "Skipped: Too small (300 × 400 px; both sides must be at least 500 px)")
            self.assertEqual(excluded(ja("log.reason.manual")), "Skipped: Skipped by you after review")
            # This app's own reasons are already in the app's language.
            self.assertEqual(excluded(localization.STRINGS["reason.same_pixels"]), "Skipped: Same as a saved image")
            # Unknown reasons and error details keep their own text; only the frame is shown in English.
            for reason in ("HTTP Error 404: Not Found", ja("log.reason.too_small", "大", 400, 500),
                           ja("log.reason.manual") + "。"):
                self.assertEqual(excluded(reason), "Skipped: " + reason)
            # A reason on more than one line is not one the engine writes; the whole message is kept.
            self.assertIsNone(excluded(ja("log.reason.manual") + "\n追加"))
            # Known messages inside a reason are shown in English, values kept.
            self.assertEqual(excluded(ja("log.reason.not_public_url_because", ja("log.reason.private_address"))),
                             "Skipped: Not a public HTTP(S) URL (a non-public IP address)")
            self.assertEqual(excluded(ja("log.reason.page_http", 403)), "Skipped: Couldn’t open the source page (HTTP 403)")
            self.assertEqual(excluded(ja("log.reason.detection_timeout", "60")),
                             "Skipped: Face and body detection took longer than 60 seconds, so this candidate was skipped")

    def test_shown_text_keeps_its_lines(self):
        english_strings = localization.load_strings("en")
        for key, value in localization.JAPANESE.items():
            if key.startswith(("log.engine.", "log.reason.", "log.phase.", "log.title.", "log.argument.")):
                self.assertEqual(english_strings[key].count("\n"), value.count("\n"), key)
                self.assertEqual(english_strings[key].count("%s"), value.count("%s"), key)

    def test_messages_with_known_details(self):
        with english():
            safesearch = ja("log.reason.safesearch_unconfirmed")
            self.assertEqual(log_text.translate(ja("log.engine.search_unavailable", "Google", safesearch)),
                             "Google Images can’t be used: Couldn’t confirm that SafeSearch is off. Restrictions are never bypassed")
            self.assertEqual(log_text.translate(ja("log.engine.fetch_stopped", "duckduckgo", "Timeout 8000ms exceeded.\n=== logs ===")),
                             "Stopped reading candidates from duckduckgo: Timeout 8000ms exceeded.\n=== logs ===")
            blocked = ja("log.reason.access_blocked", "https://www.google.com/sorry/index")
            self.assertEqual(log_text.translate(ja("log.engine.access_wait", blocked)),
                             "\nA CAPTCHA or access restriction was detected: https://www.google.com/sorry/index\n"
                             "Chrome stays open and waits. Complete the check in the browser yourself.")
            self.assertEqual(log_text.translate(ja("log.engine.stopped", ja("log.phase.search", "DuckDuckGo"), "接続\n切断")),
                             "Stopped during: Preparing DuckDuckGo Images\nReason: 接続\n切断")
            self.assertEqual(log_text.translate(ja("log.engine.stopped", ja("log.phase.review"), ja("log.reason.no_search_source"))),
                             "Stopped during: Checking and saving candidates\nReason: No image search could be used. Check the error for each search source.")
            self.assertEqual(log_text.translate(ja("log.engine.summary", 2, 5, "/tmp/保存", "/tmp/r/results.json")),
                             "\nSaved 2 · Skipped 5\nSave to: /tmp/保存\nSkip reasons and sources: /tmp/r/results.json")
            self.assertEqual(log_text.translate(ja("log.engine.cache_removed", "Default/Cache、Default/Code Cache")),
                             "Cleared Chrome’s cache: Default/Cache, Default/Code Cache")
            self.assertEqual(log_text.translate(ja("log.engine.cache_failed", "Default/Code Cache", ja("log.reason.cache_link"))),
                             "Couldn’t clear the cache: Default/Code Cache: The cache is a symbolic link, so it isn’t removed")
            # The embedded browser's cache names, with this app's own reasons already in the app's language.
            for name in ("Cache", "Code Cache"):
                reason = localization.STRINGS["browser.cache_symlink"]
                self.assertEqual(log_text.translate(ja("log.engine.cache_failed", name, reason)),
                                 f"Couldn’t clear the cache: {name}: {reason}")
            self.assertIsNone(log_text.translate(ja("log.engine.cache_failed", "Other/Cache", "x")))
            self.assertEqual(log_text.translate(ja("log.engine.cache_skipped", ja("log.reason.cache_locked"))),
                             "Cache not cleared: Skipped because lock files remain for the dedicated Chrome")
            self.assertEqual(log_text.translate(ja("log.engine.source_error", "google", "接続できません")),
                             "Search source error (google): 接続できません")
            self.assertEqual(log_text.translate(ja("log.engine.notice")), localization.STRINGS["log.engine.notice"])

    def test_issues_keep_their_order_and_text(self):
        report = {"interruption": ja("log.reason.no_search_source"), "interruption_stage": ja("log.phase.review"),
                  "preview_error": "Command '['/usr/bin/open']' returned non-zero exit status 1.",
                  "search_errors": {"google": ja("log.reason.safesearch_not_off"), "duckduckgo": "接続できません"}}
        self.assertEqual(log_text.issues(report), [
            ja("log.engine.stopped", ja("log.phase.review"), ja("log.reason.no_search_source")),
            ja("log.engine.preview_failed", report["preview_error"]),
            "duckduckgo: 接続できません", "google: " + ja("log.reason.safesearch_not_off")])
        with english():
            self.assertEqual(log_text.issues(report), [
                "Stopped during: Checking and saving candidates\nReason: No image search could be used. Check the error for each search source.",
                "Couldn’t open Preview: " + report["preview_error"],
                "duckduckgo: 接続できません", "google: Stopped because SafeSearch wasn’t off after searching"])
            self.assertEqual(log_text.issues({"interruption": localization.STRINGS["status.user_stopped"]}), ["Stopped by you"])
        self.assertEqual(log_text.issues({"search_errors": {}}), [])

    def test_page_titles_are_translated_only_when_the_engine_supplied_them(self):
        fallback = ja("log.title.page_image")
        # What the engine yields for an image on a source page with no description and no page title.
        candidate = {"title": fallback, "image_url": "https://example.com/p.jpg", "page_url": "https://example.com/a",
                     "discovery": "same_page", "parent_page_url": "https://example.com/a"}
        image = {"urls": ["p.jpg"], "description": ""}
        other = {"urls": ["https://example.com/other.jpg"], "description": fallback}
        with english():
            for metadata in ({"images": [image]}, {"images": [other], "og_images": [candidate["image_url"]]}):
                log_text.SUPPLIED_TITLES.clear()
                log_text.note_page_title(metadata, candidate, USABLE)
                # Another image's caption with the same words does not count against this one.
                self.assertEqual(log_text.title(candidate), "Image on the source page", metadata)
            # Images the engine would not take this URL from do not count against it: not page content, or another
            # URL of theirs comes first.
            for skipped in ({**other, "urls": [candidate["image_url"]], "content": False},
                            {**other, "preferred_urls": ["https://example.com/first.jpg", candidate["image_url"]]}):
                log_text.SUPPLIED_TITLES.clear()
                log_text.note_page_title({"images": [skipped], "og_images": [candidate["image_url"]]}, candidate, USABLE)
                self.assertEqual(log_text.title(candidate), "Image on the source page", skipped)
            # When the first URL is not one the engine takes, the next one is.
            captioned = {**other, "preferred_urls": ["https://example.com/logo.png", candidate["image_url"]]}
            log_text.SUPPLIED_TITLES.clear()
            log_text.note_page_title({"images": [captioned], "og_images": [candidate["image_url"]]}, candidate, USABLE)
            self.assertEqual(log_text.title(candidate), fallback)
            # The page's own words are kept, even when they are the same as the engine's.
            for metadata in ({"images": [{**image, "description": fallback}]}, {"title": fallback, "images": [image]},
                             {"images": [other]}):
                log_text.SUPPLIED_TITLES.clear()
                log_text.note_page_title(metadata, candidate, USABLE)
                self.assertEqual(log_text.title(candidate), fallback, metadata)
            # Only an image found on a page gets this title.
            log_text.SUPPLIED_TITLES.clear()
            log_text.note_page_title({"images": [image]}, candidate, USABLE)
            self.assertEqual(log_text.title({**candidate, "discovery": "search"}), fallback)

    def test_page_title_check_uses_the_engines_own_choice(self):
        import pagination
        engine = bridge.load_engine()
        usable = lambda url, description="": pagination.usable_image(engine, url, description)
        self.assertTrue(usable("https://example.com/photo.jpg"))
        self.assertFalse(usable("https://example.com/logo.png"))
        with self.assertRaises(ValueError):
            usable("http://localhost/photo.jpg")
        candidate = {"title": ja("log.title.page_image"), "image_url": "https://example.com/photo.jpg",
                     "page_url": "https://example.com/a", "discovery": "same_page"}
        metadata = {"images": [{"preferred_urls": ["logo.png", "photo.jpg"], "description": ""}]}
        with english():
            log_text.SUPPLIED_TITLES.clear()
            log_text.note_page_title(metadata, candidate, usable)
            self.assertEqual(log_text.title(candidate), "Image on the source page")

    def test_duckduckgo_titles_are_translated_only_when_the_engine_supplied_them(self):
        engine = bridge.load_engine()
        bridge.Bridge(engine).install()
        image, source = "https://images.example.org/p.jpg", "https://example.org/a"
        fallback = ja("log.title.duckduckgo")
        with english():
            log_text.SUPPLIED_TITLES.clear()
            supplied = {**engine.duckduckgo_pair(image, source, ""), "engine": "duckduckgo", "discovery": "search"}
            self.assertEqual({key: supplied[key] for key in ("title", "image_url", "page_url")},
                             {"title": fallback, "image_url": image, "page_url": source})
            self.assertEqual(log_text.title(supplied), "DuckDuckGo image")
            heading = candidate_line(candidate=supplied)
            self.assertEqual(log_text.translate(heading, supplied).split("\n")[1], "Candidate 3 (duckduckgo): DuckDuckGo image")
            # The same pair from Google, or with a page's own caption in the same words, keeps its text.
            self.assertEqual(log_text.title({**supplied, "engine": "google"}), fallback)
            engine.duckduckgo_pair(image, source, fallback)
            self.assertEqual(log_text.title(supplied), fallback)
            # A caption in the same words first, then none: still unclear.
            log_text.SUPPLIED_TITLES.clear()
            engine.duckduckgo_pair(image, source, fallback)
            engine.duckduckgo_pair(image, source, "")
            self.assertEqual(log_text.title(supplied), fallback)
        log_text.SUPPLIED_TITLES.clear()
        engine.duckduckgo_pair(image, source, "")
        self.assertEqual(log_text.title(supplied), fallback)

    def test_keyword_mode_shows_its_own_start_notice(self):
        notice = ja("log.engine.notice")
        general_ja = localization.JAPANESE["log.general.notice"]
        # Person mode: unchanged in Japanese, translated in English.
        self.assertIsNone(log_text.translate(notice, mode="person"))
        # Keyword mode: its own notice in both languages, still asking to check the source, with the safety note.
        self.assertEqual(log_text.translate(notice, mode="general"), general_ja)
        self.assertNotIn("本人", general_ja)
        self.assertIn("未成年者の性的な画像は対象外です", general_ja)
        with english():
            self.assertEqual(log_text.translate(notice, mode="person"), localization.STRINGS["log.engine.notice"])
            self.assertEqual(log_text.translate(notice, mode="general"),
                             "Before choosing Save, check that the image matches what you searched for and review its source. "
                             "Sexual images of minors are not allowed.")
        # Only the engine's exact notice is replaced.
        for changed in (notice + " ", notice[:-1], "\n" + notice):
            self.assertIsNone(log_text.translate(changed, mode="general"))
        broken = {key: value for key, value in localization.JAPANESE.items() if key != "log.general.notice"}
        with patch.object(localization, "STRINGS", broken):
            self.assertIsNone(log_text.translate(notice, mode="general"))

    def test_nested_detection_error_is_translated(self):
        with english():
            self.assertEqual(log_text.shown_text(ja("log.reason.detection_failed", ja("log.reason.detection_unreadable"))),
                             "Stopped because face and body detection couldn’t run: Couldn’t read the face and body detection result")
            self.assertEqual(log_text.shown_text(ja("log.reason.detection_failed", "execution error: -1")),
                             "Stopped because face and body detection couldn’t run: execution error: -1")

    def test_missing_text_falls_back_to_the_original(self):
        broken = {key: value for key, value in localization.load_strings("en").items() if not key.startswith("log.")}
        report = {"interruption": ja("log.reason.interrupted"), "interruption_stage": ja("log.phase.chrome")}
        log_text.SUPPLIED_TITLES[("i", "p")] = "log.title.duckduckgo"
        candidate = {"title": ja("log.title.duckduckgo"), "image_url": "i", "page_url": "p", "engine": "duckduckgo",
                     "discovery": "search"}
        with english():
            self.assertEqual(log_text.title(candidate), "DuckDuckGo image", "The fallback below is reached")
        with patch.object(localization, "LANGUAGE", "en"), patch.object(localization, "STRINGS", broken), \
                patch.object(log_text, "display", wraps=log_text.display) as shown:
            self.assertEqual(log_text.title(candidate), candidate["title"])
            self.assertEqual(shown.call_count, 1)
            self.assertIsNone(log_text.argument_error(ja("log.argument.name")))
            self.assertIsNone(log_text.issues(report))
            self.assertIsNone(log_text.translate(ja("log.engine.saved", "a.jpg")))
            self.assertEqual(log_text.shown_text(ja("log.reason.interrupted")), ja("log.reason.interrupted"))

    def test_candidate_heading_must_be_this_candidate(self):
        with english():
            self.assertEqual(log_text.translate(candidate_line(), CANDIDATE),
                             "\nCandidate 3 (google): 人物名 の写真\nSource: https://example.com/a\nChecking for duplicates…")
            # A title spanning lines is kept whole, so the line count still matches.
            multiline = {**CANDIDATE, "title": "見出し\n" + ja("log.engine.saved", "x.jpg")}
            shown = log_text.translate(candidate_line(candidate=multiline), multiline)
            self.assertEqual(shown.count("\n"), candidate_line(candidate=multiline).count("\n"))
            self.assertIn("\n保存: x.jpg\n", shown)
            self.assertIsNone(log_text.translate(candidate_line(), None))
            self.assertIsNone(log_text.translate(candidate_line(), {**CANDIDATE, "title": "別の題"}))
            self.assertIsNone(log_text.translate(candidate_line() + "\n新しい注意", CANDIDATE))

    def test_unknown_or_changed_lines_are_shown_as_written(self):
        with english():
            for message in ("新しい案内です。", ja("log.engine.saved", "a.jpg") + "\n追加の行",
                            ja("log.engine.search_start", "Bing"), ja("log.engine.safesearch_off") + " ",
                            ja("log.engine.header", "人物名", "/tmp/a", "多数", "/tmp/w")):
                self.assertIsNone(log_text.translate(message, CANDIDATE), message)


class EnginePrintTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.engine = bridge.load_engine()
        self.adapter = bridge.Bridge(self.engine, emit=lambda event, **payload: self.events.append(payload)).install()
        self.adapter.candidate = CANDIDATE
        self.stream = bridge.LogStream(lambda event, **payload: self.events.append(payload))

    def printed(self, *values, **options):
        with redirect_stdout(self.stream):
            self.engine.print(*values, **options)
        self.stream.flush()
        return self.events

    def test_original_lines_are_sent_with_the_shown_text(self):
        with english():
            events = self.printed(candidate_line(), flush=True)
        self.assertEqual(events, [
            {"message": "候補 3 (google): 人物名 の写真", "display_message": "Candidate 3 (google): 人物名 の写真"},
            {"message": "掲載元: https://example.com/a", "display_message": "Source: https://example.com/a"},
            {"message": "重複判定中…", "display_message": "Checking for duplicates…"},
        ])

    def test_output_is_the_same_as_the_built_in_print(self):
        cases = [((candidate_line(),), {}), ((ja("log.engine.saved", "a.jpg"),), {"flush": True}),
                 (("除外:", "理由"), {}), ((ja("log.engine.saved", "a.jpg"),), {"end": ""}), (("未知",), {})]
        for values, options in cases:
            for language in (english, nullcontext):
                self.events.clear()
                with language():
                    events = self.printed(*values, **options)
                expected = []
                reference = bridge.LogStream(lambda event, **payload: expected.append(payload["message"]))
                with redirect_stdout(reference):
                    print(*values, **options)
                reference.flush()
                self.assertEqual([event["message"] for event in events], expected, values)

    def test_flush_is_kept(self):
        for language in (english, nullcontext):
            for flush in (True, False):
                with language(), patch.object(bridge.LogStream, "flush") as flushed, redirect_stdout(self.stream):
                    self.engine.print(ja("log.engine.saved", "a.jpg"), flush=flush)
                self.assertEqual(flushed.call_count, 1 if flush else 0, (language, flush))

    def test_unfinished_line_is_not_paired(self):
        with english(), redirect_stdout(self.stream):
            self.engine.print("途中", end="")
            self.engine.print(ja("log.engine.saved", "a.jpg"))
        self.assertEqual(self.events, [{"message": "途中保存: a.jpg"}])

    def test_keyword_notice_is_sent_with_the_original_line(self):
        self.adapter.mode = "general"
        events = self.printed(ja("log.engine.notice"), flush=True)
        self.assertEqual(events, [{"message": ja("log.engine.notice"),
                                   "display_message": localization.JAPANESE["log.general.notice"]}])

    def test_standard_error_is_translated_too(self):
        stream = self.stream
        with english(), redirect_stdout(stream), patch.object(sys, "stderr", stream):
            self.engine.print(ja("log.engine.source_error", "google", "x"), file=sys.stderr)
        self.assertEqual(self.events, [{"message": ja("log.engine.source_error", "google", "x"),
                                        "display_message": "Search source error (google): x"}])

    def test_argument_errors_write_what_argparse_writes(self):
        for language in (english, nullcontext):
            for message in (ja("log.argument.name"), "unrecognized arguments: --x"):
                self.events.clear()
                expected = []
                reference = bridge.LogStream(lambda event, **payload: expected.append(payload["message"]))
                with patch.object(sys, "stderr", reference), self.assertRaises(SystemExit) as built_in:
                    bridge.argparse.ArgumentParser(prog="engine").error(message)
                with language(), patch.object(sys, "stderr", self.stream), self.assertRaises(SystemExit) as wrapped:
                    self.engine.argparse.ArgumentParser(prog="engine").error(message)
                self.assertEqual(wrapped.exception.code, built_in.exception.code)
                self.assertEqual([event["message"] for event in self.events], expected)
                shown = [event.get("display_message") for event in self.events]
                if language is english and message == ja("log.argument.name"):
                    self.assertEqual(shown[-1], "engine: error: The name can’t contain path separators or control characters")
                else:
                    self.assertEqual(shown, [None] * len(shown))

    def test_other_files_get_the_original_print(self):
        with english(), patch("builtins.print") as original:
            self.engine.print(ja("log.engine.saved", "a.jpg"), file=sys.stderr)
        original.assert_called_once()
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
