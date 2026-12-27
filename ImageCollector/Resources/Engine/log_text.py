"""Show the text the original engine writes in the app's language.

The original engine prints its progress, warnings and reasons in Japanese and is not changed. When the app
shows another language, a message is rebuilt from the same parts only if the whole message matches a known
Japanese wording exactly; anything else is shown as written. Values inside it (the search term, titles, URLs,
paths, sizes and error details from outside the engine) are kept as they are, except that a value which is
itself one of the engine's known messages is shown in the app's language too. Only the displayed text
changes: the original text is still sent with it, and what the engine records and decides stays the same.
"""
import re
import urllib.parse

import localization

ENGINE = "log.engine."
REASON = "log.reason."


def keep(value):
    return value


def known(value):
    """One of the engine's known messages in the app's language, or the value as it is."""
    found = diagnostic(value)
    return value if found is None else found


def phase(value):
    """Where the engine was when it stopped (a value it names itself)."""
    for name, slots in PHASES.items():
        found = render("log.phase." + name, slots, value)
        if found is not None:
            return found
    return value


def listing(value):
    """A list the engine joins with the Japanese comma; its items are kept."""
    return display(ENGINE + "list_separator").join(value.split(japanese(ENGINE + "list_separator")))


# Each value is (pattern, how it is shown). A value that may span lines is only ever the last one.
LINE = (r"([^\n]*)", keep)
ANY = (r"(.*)", keep)
NUMBER = (r"(\d+(?:\.\d+)?)", keep)
KNOWN_LINE = (r"([^\n]*)", known)
KNOWN = (r"(.*)", known)
SOURCE = (r"(Google|DuckDuckGo)", keep)
ENGINE_ID = (r"(google|duckduckgo)", keep)
PHASE = (r"([^\n]*)", phase)
LIST = (r"([^\n]*)", listing)
# The embedded browser keeps its caches directly in its profile; Chrome keeps them under Default.
CACHE = (r"((?:Default/)?(?:Cache|Code Cache))", keep)

PHASES = {"chrome": (), "search": (SOURCE,), "review": ()}
# Messages the engine prints, each as one print call.
MESSAGES = {
    "header": (LINE, LINE, NUMBER, LINE),
    "notice": (),
    "search_start": (SOURCE,),
    "search_unavailable": (SOURCE, KNOWN),
    "safesearch_settings": (),
    "safesearch_off": (),
    "duckduckgo_safesearch": (LINE,),
    "access_wait": (KNOWN_LINE,),
    "fetch_stopped": (ENGINE_ID, KNOWN),
    "saved": (LINE,),
    "excluded": (KNOWN_LINE,),
    "summary": (NUMBER, NUMBER, LINE, LINE),
    "stopped": (PHASE, KNOWN),
    "preview_failed": (ANY,),
    "cache_removed": (LIST,),
    "cache_skipped": (KNOWN_LINE,),
    "cache_failed": (CACHE, KNOWN),
    "source_error": (ENGINE_ID, KNOWN),
}
# The engine's reasons and error messages, which also appear inside other messages and warnings.
REASONS = {
    "svg_icon": (), "decorative": (), "svg_decorative": (), "name_missing": (), "name_unmatched": (),
    "exact_duplicate": (), "no_person": (), "manual_compared": (), "manual": (), "seen_url": (), "too_large": (),
    "too_small": (NUMBER, NUMBER, NUMBER),
    "same_as_skipped": (NUMBER, NUMBER, NUMBER, NUMBER),
    "not_image": (LINE,), "download_failed": (), "not_public_url": (), "not_public_url_because": (KNOWN_LINE,),
    "local_hostname": (), "private_address": (), "unsupported_format": (LINE,), "sips_failed": (LINE,),
    "pair_unclear": (), "candidate_failed": (LINE,), "page_unreadable": (), "page_http": (NUMBER,),
    "detection_timeout": (NUMBER,), "detection_unreadable": (), "detection_failed": (KNOWN_LINE,),
    "access_blocked": (LINE,), "safesearch_unconfirmed": (), "safesearch_not_off": (),
    "duckduckgo_safesearch_unreadable": (), "duckduckgo_safesearch_mismatch": (LINE,), "no_search_source": (),
    "authentication_incomplete": (SOURCE,), "interrupted": (),
    "cache_profile_link": (), "cache_locked": (), "cache_chrome_not_closed": (), "cache_link": (),
    "cache_not_folder": (),
}
# Reasons this app adds itself; they are already written in the app's language.
ADAPTER_REASONS = ("reason.same_pixels", "reason.ad_tracking_image", "general.invalid_image",
                   "general.source_mismatch", "undo.reason_excluded", "status.user_stopped")
ARGUMENTS = ("name", "size", "count", "pages", "macos", "chrome")


def japanese(key):
    return localization.JAPANESE[key]


def display(key, *values):
    value = localization.STRINGS[key]
    return value % values if values else value


def render(key, slots, message):
    """`message` in the app's language if it is exactly the Japanese text of `key`, or None."""
    parts = japanese(key).split("%s")
    if len(parts) != len(slots) + 1:
        raise ValueError(key)
    expression = "".join(re.escape(part) + (slots[index][0] if index < len(slots) else "")
                         for index, part in enumerate(parts))
    found = re.fullmatch(expression, message, re.S)
    if found is None:
        return None
    return display(key, *(shown(value) for (_, shown), value in zip(slots, found.groups())))


def diagnostic(value):
    """One of the engine's known reasons or errors in the app's language, or None."""
    if not isinstance(value, str):
        return None
    for name, slots in REASONS.items():
        found = render(REASON + name, slots, value)
        if found is not None:
            return found
    if any(value == localization.STRINGS[key] for key in ADAPTER_REASONS):
        return value
    return None


def same_lines(original, shown):
    return shown if shown is not None and shown.count("\n") == original.count("\n") else None


def shown_text(value):
    """A reason or error from the engine as shown in the app; unknown text is kept. Any language."""
    if localization.LANGUAGE == "ja" or not isinstance(value, str):
        return value
    try:
        return same_lines(value, diagnostic(value)) or value
    except Exception:
        return value


# Candidates whose title the engine supplied itself because the page gave none, by (image URL, page URL), with
# the kind of candidate it was supplied for. When the same pair also comes with a page's own text in the same
# words, it cannot be told apart and is marked UNCLEAR, so nothing with that pair is translated.
SUPPLIED_TITLES = {}
UNCLEAR = object()
DUCKDUCKGO_TITLE = "log.title.duckduckgo"
PAGE_TITLE = "log.title.page_image"


def supplied_key(candidate):
    return candidate.get("image_url"), candidate.get("page_url")


def note(key, kind):
    previous = SUPPLIED_TITLES.get(key)
    SUPPLIED_TITLES[key] = kind if previous in (None, kind) else UNCLEAR


def note_duckduckgo_title(caption, pair):
    """Called with what the engine's duckduckgo_pair received and returned: an empty caption means the engine
    supplies its own title."""
    try:
        if not isinstance(pair, dict) or pair.get("title") != japanese(DUCKDUCKGO_TITLE):
            return
        note(supplied_key(pair), DUCKDUCKGO_TITLE if not caption else UNCLEAR)
    except Exception:
        pass


def note_page_title(metadata, candidate, usable):
    """An image found on a source page gets the engine's own title only when neither that image nor the page
    has a description or title. Only the entries the engine could have taken the candidate from are looked at:
    images that are page content, by the first URL `usable` accepts (the engine's own checks), and the page's
    shared (OG) images."""
    try:
        if candidate.get("title") != japanese(PAGE_TITLE):
            return
        page_url = candidate.get("page_url")
        entries = [entry for entry in metadata.get("images", []) if entry.get("content", True)]
        entries += [{"urls": [url], "description": ""} for url in metadata.get("og_images", [])]

        def selected(entry):
            for value in entry.get("preferred_urls", entry.get("urls", [])):
                try:
                    url = urllib.parse.urljoin(page_url, value)
                    if usable(url, entry.get("description", "")):
                        return url
                except (TypeError, ValueError):
                    continue
            return None

        own = [entry for entry in entries if selected(entry) == candidate.get("image_url")]
        supplied = own and not metadata.get("title") and not any(entry.get("description") for entry in own)
        note(supplied_key(candidate), PAGE_TITLE if supplied else UNCLEAR)
    except Exception:
        pass


def title(candidate):
    """The candidate's title as shown. Only a title the engine supplied itself, for that kind of candidate,
    is translated."""
    value = candidate.get("title") if isinstance(candidate, dict) else None
    try:
        if localization.LANGUAGE == "ja" or not isinstance(value, str):
            return value
        kind = SUPPLIED_TITLES.get(supplied_key(candidate))
        if kind is UNCLEAR or kind is None or value != japanese(kind):
            return value
        discovery = candidate.get("discovery")
        if kind == DUCKDUCKGO_TITLE and (candidate.get("engine") != "duckduckgo" or discovery not in (None, "search")):
            return value
        if kind == PAGE_TITLE and discovery in (None, "search"):
            return value
        return display(kind)
    except Exception:
        return value


def candidate_message(message, candidate):
    """The candidate heading, only when its title and source are this candidate's own.

    The title is taken from the page and may span lines, so it is compared as a whole rather than read
    from the message."""
    if not candidate:
        return None
    heading, page_url = candidate.get("title"), candidate.get("page_url")
    if not isinstance(heading, str) or not isinstance(page_url, str) or "\n" in page_url:
        return None
    engine = candidate.get("engine", "google")
    if not isinstance(engine, str) or not re.fullmatch(r"[a-z]+", engine):
        return None
    prefix = japanese(ENGINE + "candidate").split("%s", 1)[0]
    found = re.fullmatch(re.escape(prefix) + r"(\d+)(.*)", message, re.S)
    if found is None:
        return None
    number = found.group(1)
    if message != japanese(ENGINE + "candidate") % (number, engine, heading, page_url):
        return None
    shown = title(candidate)
    if shown.count("\n") != heading.count("\n"):
        return None
    return display(ENGINE + "candidate", number, engine, shown, page_url)


def translate(message, candidate=None, mode="person"):
    """`message` printed by the original engine, in the app's language, or None to show it as written.

    The result has as many lines as the message, so each shown line stays paired with its original. In
    keyword mode the start notice, written for people, is shown in the keyword mode's own words in every
    language."""
    try:
        if mode == "general" and message == japanese(ENGINE + "notice"):
            return same_lines(message, display("log.general.notice"))
    except Exception:
        return None
    if localization.LANGUAGE == "ja":
        return None
    try:
        if message.startswith(japanese(ENGINE + "candidate").split("%s", 1)[0]):
            return same_lines(message, candidate_message(message, candidate))
        for name, slots in MESSAGES.items():
            shown = render(ENGINE + name, slots, message)
            if shown is not None:
                return same_lines(message, shown)
        return None
    except Exception:
        # Translating is only for display and must never stop the original processing.
        return None


def argument_error(message):
    """A check of the engine's arguments that failed, in the app's language, or None."""
    try:
        if localization.LANGUAGE == "ja":
            return None
        for name in ARGUMENTS:
            if message == japanese("log.argument." + name):
                return same_lines(message, display("log.argument." + name))
    except Exception:
        pass
    return None


# The error from a DuckDuckGo search that DuckDuckGo itself showed as having no images, or None.
NO_IMAGES_ERROR = None


def note_no_images(error):
    global NO_IMAGES_ERROR
    NO_IMAGES_ERROR = error


def issues(report):
    """The warnings shown when a run ends, or None to build them from the report as before."""
    try:
        return report_issues(report)
    except Exception:
        return None


def report_issues(report):
    """The warnings shown when a run ends, from the engine's report, which is not changed. Any language.

    The order is the one the app used before: why the run stopped (with where), the Preview error, then each
    search source's error."""
    shown = []
    interruption = report.get("interruption")
    if interruption:
        stage = report.get("interruption_stage")
        reason = shown_text(interruption)
        shown.append(display(ENGINE + "stopped", phase(stage) if localization.LANGUAGE != "ja" else stage, reason)
                     if isinstance(stage, str) and stage else reason)
    if report.get("preview_error"):
        shown.append(display(ENGINE + "preview_failed", report["preview_error"]))
    for engine, error in sorted((report.get("search_errors") or {}).items()):
        if engine == "duckduckgo" and NO_IMAGES_ERROR is not None and error == NO_IMAGES_ERROR:
            shown.append(display("search.no_images"))
        else:
            shown.append(f"{engine}: {shown_text(error)}")
    return shown
