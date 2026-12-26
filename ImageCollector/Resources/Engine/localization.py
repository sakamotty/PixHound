"""Read the same strings resource as the native UI (source UTF-8 or compiled plist)."""
import json
import os
from pathlib import Path
import plistlib
import re

RESOURCES = Path(__file__).parent.parent
DEVELOPMENT_LANGUAGE = "ja"
# Keys matched against, or inserted into, the original engine's Japanese text. They stay Japanese in every language.
UPSTREAM_KEYS = frozenset({"review.legacy_source_tab_hint", "review.legacy_save_instruction",
                           "review.general_evidence", "review.general_checked", "review.general_comparison"})


def read_strings(path):
    data = Path(path).read_bytes()
    try:
        return plistlib.loads(data)
    except plistlib.InvalidFileException:
        pattern = re.compile(r'^\s*("(?:\\.|[^"\\])*")\s*=\s*("(?:\\.|[^"\\])*");\s*$', re.MULTILINE)
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        return {json.loads(key): json.loads(value) for key, value in pattern.findall(data.decode(encoding))}


def strings_path(language):
    return RESOURCES / f"{language}.lproj/Localizable.strings"


def resolve_language(language=None):
    """The app passes the language its UI uses; anything unknown falls back to the development language."""
    if language and re.fullmatch(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*", language) and strings_path(language).is_file():
        return language
    return DEVELOPMENT_LANGUAGE


def load_strings(language=None):
    strings = read_strings(strings_path(DEVELOPMENT_LANGUAGE))
    language = resolve_language(language)
    if language != DEVELOPMENT_LANGUAGE:
        translated = read_strings(strings_path(language))
        strings.update({key: value for key, value in translated.items() if key not in UPSTREAM_KEYS})
    return strings


LANGUAGE = resolve_language(os.environ.get("IMAGE_COLLECTOR_LANGUAGE"))
STRINGS = load_strings(LANGUAGE)
# The original engine writes Japanese; its review text is matched against these values.
JAPANESE = read_strings(strings_path(DEVELOPMENT_LANGUAGE))


def text(key):
    return STRINGS[key]
