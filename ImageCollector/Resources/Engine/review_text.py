"""Show the original engine's review text in the app's language.

The original engine writes its review explanations in Japanese and is not changed. When the app shows
another language, the explanation is rebuilt from the same parts only if the whole text matches the known
Japanese wording exactly; anything else is shown as written. Text from the source page (the evidence) and
values such as the search term, size and host are kept as they are. Only the displayed text changes: what
the engine records and decides stays the same.
"""
import re

import localization

KEY = "review.question."
# The original engine cuts the evidence to this length; anything longer is not its plain evidence.
EVIDENCE_LIMIT = 180
# Which compared images each explanation block describes.
BLOCK_KINDS = {"larger_than_excluded": "excluded", "similar_existing": "existing"}


def japanese(name):
    return localization.JAPANESE[KEY + name]


def display(name, *values):
    value = localization.STRINGS[KEY + name]
    return value % values if values else value


def pattern(name, *groups):
    """The Japanese template as a regular expression, each %s replaced by the given group."""
    parts = japanese(name).split("%s")
    if len(parts) != len(groups) + 1:
        raise ValueError(name)
    return "".join(re.escape(part) + (groups[index] if index < len(groups) else "") for index, part in enumerate(parts))


def review_parts(question, mode, comparisons):
    """Split a review question into its head values and the explanation blocks after it, or None.

    `comparisons` is the set of kinds of the images shown for comparison ("existing", "excluded"); the blocks
    split off must describe exactly those, so evidence that happens to end like a block is never cut."""
    checked = "general_checked" if mode == "general" else "checked"
    blocks = []
    rest = question
    if rest.endswith("\n" + japanese(checked)):
        rest = rest[:-len("\n" + japanese(checked))]
        blocks.append(checked)
    else:
        for name in ("similar_existing", "larger_than_excluded"):
            suffix = "\n\n" + japanese(name)
            if rest.endswith(suffix):
                rest = rest[:-len(suffix)]
                blocks.insert(0, name)
        if not blocks:
            return None
    evidence = "general_evidence" if mode == "general" else "evidence"
    head = re.fullmatch("\n".join((pattern("target", r"([^\n]*)"), pattern("size", r"(\d+)", r"(\d+)"),
                                   pattern("source", r"([^\n]*)"), pattern(evidence, r"(.*)"))), rest, re.S)
    if head is None:
        return None
    if {BLOCK_KINDS[name] for name in blocks if name in BLOCK_KINDS} != set(comparisons):
        return None
    found = head.group(5)
    known = [japanese(name) for name in ("checked", "general_checked", *BLOCK_KINDS)]
    # Only single-line evidence is accepted: a note the engine might add on its own line would otherwise be
    # taken for part of the evidence. Evidence with a line break is shown as written.
    if len(found) > EVIDENCE_LIMIT or "\n" in found or any(text in found for text in known):
        return None
    return head.groups(), evidence, blocks


def translate_review(question, mode, comparisons):
    parts = review_parts(question, mode, comparisons)
    if parts is None:
        return None
    (target, width, height, source, found), evidence, blocks = parts
    text = "\n".join((display("target", target), display("size", width, height), display("source", source),
                      display(evidence, found)))
    for name in blocks:
        text += ("\n" if name.endswith("checked") else "\n\n") + display(name)
    return text


def translate_authentication(question):
    if question == japanese("authentication_duckduckgo"):
        return display("authentication_duckduckgo")
    match = re.fullmatch(pattern("authentication", r"([^\n]+?)"), question)
    return display("authentication", match.group(1)) if match else None


def translate(question, *, mode="person", authentication=False, comparisons=()):
    """The review text to show. Unknown or changed wording is returned unchanged.

    `comparisons` lists the kinds of the images compared on this review; none means no comparison."""
    if localization.LANGUAGE == localization.DEVELOPMENT_LANGUAGE or not isinstance(question, str):
        return question
    try:
        translated = translate_authentication(question) if authentication else translate_review(question, mode, comparisons)
    except (KeyError, TypeError, ValueError):
        return question
    return translated if translated is not None else question
