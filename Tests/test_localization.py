from pathlib import Path
import plistlib
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
from localization import STRINGS, UPSTREAM_KEYS, load_strings, read_strings

LOCALIZATIONS = sorted(path.parent.name.removesuffix(".lproj") for path in (ROOT / "ImageCollector/Resources").glob("*.lproj/Localizable.strings"))
FORMAT = re.compile(r"%(?:\d+\$)?(?:ld|d|s|@)")


class LocalizationTests(unittest.TestCase):
    def test_every_native_localization_key_exists(self):
        for source in (ROOT / "ImageCollector").glob("*.swift"):
            for key in re.findall(r'L10n\.(?:string|format)\("([^"]+)"', source.read_text()):
                self.assertIn(key, STRINGS, source.name)
                self.assertTrue(STRINGS[key])

    def test_every_language_has_every_key_with_the_same_placeholders(self):
        self.assertIn("en", LOCALIZATIONS)
        for language in LOCALIZATIONS:
            strings = read_strings(ROOT / f"ImageCollector/Resources/{language}.lproj/Localizable.strings")
            expected = set(STRINGS) if language == "ja" else set(STRINGS) - UPSTREAM_KEYS
            self.assertEqual(set(strings), expected, language)
            for key, value in strings.items():
                self.assertTrue(value, (language, key))
                self.assertEqual(sorted(FORMAT.findall(value)), sorted(FORMAT.findall(STRINGS[key])), (language, key))

    def test_engine_uses_the_app_language_but_keeps_upstream_matches_japanese(self):
        english = load_strings("en")
        self.assertEqual(english["action.save"], "Save")
        self.assertEqual(english["status.user_stopped"], "Stopped by you")
        for key in UPSTREAM_KEYS:
            self.assertEqual(english[key], STRINGS[key])
        for language in (None, "", "ja", "fr", "../ja", "en/../ja"):
            self.assertEqual(load_strings(language), STRINGS, language)

    def test_native_ui_has_no_inline_brand_or_japanese_copy(self):
        for source in (ROOT / "ImageCollector").glob("*.swift"):
            self.assertNotIn("PixHound", source.read_text(), source.name)
            self.assertIsNone(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', source.read_text()), source.name)

    def test_backend_reads_compiled_strings_too(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Localizable.strings"
            path.write_bytes(plistlib.dumps(STRINGS, fmt=plistlib.FMT_BINARY))
            self.assertEqual(read_strings(path), STRINGS)

    def test_backend_reads_xcode_utf16_strings(self):
        source = (ROOT / "ImageCollector/Resources/ja.lproj/Localizable.strings").read_text()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Localizable.strings"
            path.write_bytes(source.encode("utf-16"))
            self.assertEqual(read_strings(path), STRINGS)

    def test_display_name_and_final_id_have_one_configuration_source(self):
        project = (ROOT / "PixHound.xcodeproj/project.pbxproj").read_text()
        settings = (ROOT / "Configuration/Branding.xcconfig").read_text()
        info = plistlib.loads((ROOT / "ImageCollector/Info.plist").read_bytes())
        self.assertEqual(info["CFBundleDisplayName"], "$(APP_DISPLAY_NAME)")
        self.assertEqual(info["CFBundleIdentifier"], "$(PRODUCT_BUNDLE_IDENTIFIER)")
        self.assertIn("PRODUCT_MODULE_NAME = ImageCollector", settings)
        self.assertIn("APP_BUNDLE_IDENTIFIER = local.PixHound.Public", settings)
        self.assertIn("APP_BUNDLE_IDENTIFIER_STATUS = final", settings)
        self.assertNotIn("local.PixHound", project)
        self.assertEqual(project.count("baseConfigurationReference ="), 2)


if __name__ == "__main__":
    unittest.main()
