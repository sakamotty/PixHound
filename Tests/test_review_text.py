from contextlib import contextmanager
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
import localization
import review_text

JAPANESE_TEXT = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
UPSTREAM = (ENGINE / "upstream/person-images.sh").read_text()


@contextmanager
def english():
    with patch.object(localization, "LANGUAGE", "en"), patch.object(localization, "STRINGS", localization.load_strings("en")):
        yield


def ja(name, *values):
    value = localization.JAPANESE["review.question." + name]
    return value % values if values else value


def head(evidence="人物名 の写真", label="evidence"):
    return "\n".join((ja("target", "人物名"), ja("size", 600, 800), ja("source", "example.com"), ja(label, evidence)))


class ReviewTextTests(unittest.TestCase):
    def test_japanese_templates_are_the_original_wording(self):
        source = lambda name: ja(name).replace("\n", "\\n")
        for name in ("checked", "larger_than_excluded", "similar_existing", "authentication_duckduckgo"):
            self.assertIn(source(name), UPSTREAM, name)
        self.assertIn(source("authentication").replace("%s", "{engine}"), UPSTREAM)
        values = ("{options.name}", "{info['width']}", "{info['height']}", "{host}", "{name_match['evidence'][:180]}")
        base = "\\n".join((ja("target", values[0]), "本人の写真で、採用条件に合う画像なら「保存」を選んでください。",
                             ja("size", values[1], values[2]), ja("source", values[3]), ja("evidence", values[4]),
                             "掲載ページは別タブで確認できます。"))
        self.assertIn(base, UPSTREAM)

    def test_japanese_display_keeps_the_text(self):
        question = head() + "\n" + ja("checked")
        self.assertEqual(review_text.translate(question), question)

    def test_person_review_is_translated_with_values_kept(self):
        evidence = "記事「人物名」 " + ja("size", 100, 200) + " 人物・サイズ"
        with english():
            text = review_text.translate(head(evidence) + "\n" + ja("checked"))
        self.assertEqual(text, "Search term: 人物名\nImage size: 600 × 800 px\nSource: example.com\n"
                               f"Name found on the page: {evidence}\n"
                               "A face or body was detected, and the size and duplicates were checked.")

    def test_comparison_blocks_are_translated_in_order(self):
        both = head() + "\n\n" + ja("larger_than_excluded") + "\n\n" + ja("similar_existing")
        with english():
            larger = review_text.translate(head() + "\n\n" + ja("larger_than_excluded"), comparisons=["excluded"])
            similar = review_text.translate(head() + "\n\n" + ja("similar_existing"), comparisons=["existing", "existing"])
            combined = review_text.translate(both, comparisons=["existing", "excluded"])
        self.assertIn("larger version of a photo you skipped", larger)
        self.assertNotIn("Similar saved images", larger)
        self.assertIn("Similar saved images found (EXISTING)", similar)
        self.assertLess(combined.index("larger version"), combined.index("Similar saved images"))
        self.assertIsNone(JAPANESE_TEXT.search(combined.replace("人物名 の写真", "").replace("人物名", "")))

    def test_general_review_uses_its_own_wording(self):
        question = head("青空", "general_evidence") + "\n" + ja("general_checked")
        with english():
            text = review_text.translate(question, mode="general")
            as_person = review_text.translate(question, mode="person")
        self.assertIn("Image found on the page: 青空", text)
        self.assertTrue(text.endswith("The size and duplicates were checked."))
        self.assertEqual(as_person, question)

    def test_authentication_is_translated(self):
        with english():
            google = review_text.translate(ja("authentication", "Google"), authentication=True)
            duckduckgo = review_text.translate(ja("authentication_duckduckgo"), authentication=True)
        self.assertTrue(google.startswith("Google is showing a verification"))
        self.assertIn("search results or the settings page", google)
        self.assertIn("image search results", duckduckgo)
        self.assertIsNone(JAPANESE_TEXT.search(google + duckduckgo))

    def test_unknown_or_changed_text_is_shown_as_written(self):
        questions = [head() + "\n" + ja("checked") + "\n追加の注意", head(), head().replace("画像サイズ", "サイズ") + "\n" + ja("checked"),
                     "未知の説明", ja("authentication", "Google") + "追加", "", None]
        with english():
            for question in questions:
                self.assertEqual(review_text.translate(question), question)
                self.assertEqual(review_text.translate(question, authentication=True), question)


    def test_blocks_must_match_the_compared_images(self):
        similar = head() + "\n\n" + ja("similar_existing")
        with english():
            for comparisons in ([], ["excluded"], ["existing", "excluded"]):
                self.assertEqual(review_text.translate(similar, comparisons=comparisons), similar, comparisons)
            checked = head() + "\n" + ja("checked")
            self.assertEqual(review_text.translate(checked, comparisons=["existing"]), checked)

    def test_evidence_that_looks_like_a_block_is_never_cut(self):
        # The evidence ends with the EXCLUDED explanation, but only a saved image is compared.
        tricky = head("記事\n\n" + ja("larger_than_excluded")[:60]) + "\n\n" + ja("similar_existing")
        looks_like = head("記事") + "\n\n" + ja("larger_than_excluded") + "\n\n" + ja("similar_existing")
        with english():
            self.assertEqual(review_text.translate(tricky, comparisons=["existing"]), tricky)
            self.assertEqual(review_text.translate(looks_like, comparisons=["existing"]), looks_like)
            for evidence in ("記事" + ja("checked"), "あ" * 181):
                question = head(evidence) + "\n" + ja("checked")
                self.assertEqual(review_text.translate(question), question)
            self.assertTrue(review_text.translate(head("あ" * 180) + "\n" + ja("checked")).startswith("Search term: "))

    def test_unknown_note_before_a_block_is_shown_as_written(self):
        question = head() + "\n\n新しい注意です。\n\n" + ja("similar_existing")
        with english():
            self.assertEqual(review_text.translate(question, comparisons=["existing"]), question)

    def test_comparison_text_points_to_the_original_tab(self):
        with english():
            text = review_text.translate(head() + "\n\n" + ja("larger_than_excluded") + "\n\n" + ja("similar_existing"),
                                         comparisons=["excluded", "existing"])
        self.assertNotIn("previous tab", text)
        self.assertEqual(text.count("choose Original to see it at full size") + text.count("Choose Original to see it at full size"), 2)

    def test_unknown_line_after_the_evidence_is_shown_as_written(self):
        # A note added on its own line cannot be told apart from the evidence, so nothing is translated.
        checked = head() + "\n新しい注意です。\n" + ja("checked")
        before_block = head() + "\n新しい注意です。\n\n" + ja("similar_existing")
        multiline = head("見出し\n写真の説明") + "\n" + ja("checked")
        with english():
            self.assertEqual(review_text.translate(checked), checked)
            self.assertEqual(review_text.translate(before_block, comparisons=["existing"]), before_block)
            self.assertEqual(review_text.translate(multiline), multiline)

if __name__ == "__main__":
    unittest.main()
