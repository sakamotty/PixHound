"""Follow an article's numbered pages before its bounded related articles."""
import heapq
import posixpath
import re
import time
import unicodedata
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from localization import text
import log_text

PAGE_PARAMETERS = {"page", "paged", "pg", "p", "page_no", "page_num", "pagenum", "pageno", "pagenumber", "pageindex", "page_index", "offset", "start"}
OFFSET_PARAMETERS = {"offset", "start"}
ZERO_BASED_PARAMETERS = {"pageindex", "page_index"}
WEB_EXTENSIONS = {".html", ".htm", ".shtml", ".xhtml", ".php", ".asp", ".aspx", ".jsp"}
ARTICLE_ID_PARAMETERS = {"id", "article_id", "articleid", "album_id", "albumid", "gallery_id", "galleryid", "post_id", "postid", "aid", "gid"}
# Listing roots: a tag/category/search page is not one gallery even if it paginates.
LISTING_SEGMENTS = {"tag", "tags", "category", "categories", "search", "archive", "archives", "label", "labels", "author", "authors"}
LISTING_PARAMETERS = {"s", "q", "tag", "category", "search"}
# Pagination is followed to the end in principle; these are the agreed stop conditions.
EMPTY_PAGE_LIMIT = 5
ALBUM_PAGE_LIMIT = 200
# Pages read per related article, its first page included (-1: to the end). 1 keeps the original.
RELATED_PAGES_DEFAULT = 1

# Enrich only navigation metadata; the original image/name rules are unchanged.
PAGINATION_METADATA_JS = r'''metadata => {
  const anchors = Array.from(document.querySelectorAll('a[href]'));
  const pagerSelector = '.pagination,.pager,.pages,#pages,.paging,.paginator,.page-numbers:not(a):not(span),.pagenavi,.wp-pagenavi,.page-links,[aria-label*="pagination" i],[aria-label*="ページ"]';
  const selector = pagerSelector + ',nav,[role="navigation"]';
  const containers = new Set();
  anchors.forEach((anchor, index) => {
    const container = anchor.closest(selector);
    if (!container) return;
    const identity = [container.className, container.id, container.getAttribute('aria-label')].join(' ');
    if (/post[-_ ]?navigation|article[-_ ]?navigation|next_pics/i.test(identity)) return;
    const explicit = container.matches(pagerSelector);
    const numeric = Array.from(container.querySelectorAll('a[href]')).filter(a => /^\s*[0-9０-９]+\s*$/.test(a.innerText));
    if (!explicit && numeric.length < 2) return;
    if (metadata.links[index]?.url === anchor.href) metadata.links[index].pagination = true;
    containers.add(container);
  });
  const positions = new Set();
  containers.forEach(container => {
    container.querySelectorAll('[aria-current="page"],.current,.active,span').forEach(node => {
      const marked = node.matches('[aria-current="page"],.current,.active');
      if (!marked && (node.closest('a') || node.querySelector('a'))) return;
      const label = (node.innerText || '').normalize('NFKC').trim();
      if (/^\d+$/.test(label)) positions.add(Number(label));
    });
  });
  if (positions.size === 1) metadata.pagination_current = positions.values().next().value;
  const canonicals = Array.from(document.querySelectorAll('link[rel="canonical"]'));
  metadata.article_urls = (canonicals.length ? canonicals : Array.from(document.querySelectorAll('meta[property="og:url"]')))
    .map(node => node.href || node.content).filter(Boolean).map(value => {
      try { return new URL(value, location.href).href; } catch { return null; }
    }).filter(Boolean);
  metadata.site_names = Array.from(document.querySelectorAll('meta[property="og:site_name"]')).map(node => node.content);
  return metadata;
}'''


def usable_image(engine, url, description):
    """Whether the engine would take this URL for a page image (its own checks; raises like valid_url)."""
    engine.valid_url(url)
    return not engine.non_photo_reason(url, description)


def base_path(path):
    """Directory roots and their conventional index files share a page family."""
    path = path.rstrip("/")
    directory, filename = posixpath.split(path)
    stem, extension = posixpath.splitext(filename)
    if stem.lower() in {"index", "default"} and extension.lower() in WEB_EXTENSIONS:
        return directory.rstrip("/") + "/"
    return path if extension else path + "/"


def path_identity(path):
    clean = path.rstrip("/")
    directory, filename = posixpath.split(clean)
    stem, extension = posixpath.splitext(filename)
    is_document = extension.lower() in WEB_EXTENSIONS
    number = stem if is_document else filename
    # /album/page/2/, /album/pg/2.html and /album/2/.
    if re.fullmatch(r"\d+", number) and (not extension or is_document):
        parent, marker = posixpath.split(directory)
        prefix = parent if marker.lower() in {"page", "pages", "pg", "p"} else directory
        return base_path(prefix), int(number)
    if not extension or is_document:
        # /album/pg2.html, page_2.html, index2.html, default-2.aspx.
        match = re.fullmatch(r"(?:pg|page|index|default)[_-]?(\d+)", stem, re.I)
        if match:
            return base_path(directory), int(match[1])
        # album-2.html, album_2.php, album-page-2.html, album_pg2.htm.
        match = re.fullmatch(r"(.+?)[_-](?:(?:page|pg|p)[_-]?)?(\d+)", stem, re.I)
        if match:
            return base_path(posixpath.join(directory, match[1] + extension)), int(match[2])
    return base_path(path), 1


def page_identity(url):
    """Return a family and position; never invent or request a page URL."""
    parsed = urlsplit(url)
    path = parsed.path
    query = parse_qsl(parsed.query, keep_blank_values=True)
    page_parameters = [(key, value) for key, value in query if key.lower() in PAGE_PARAMETERS]
    if page_parameters:
        if len(page_parameters) != 1 or not re.fullmatch(r"\d+", page_parameters[0][1]):
            return None
        position = int(page_parameters[0][1])
        query = [(key, value) for key, value in query if key.lower() not in PAGE_PARAMETERS]
        family = urlunsplit((parsed.scheme, parsed.netloc, base_path(path), urlencode(sorted(query)), ""))
        return family, position
    path, position = path_identity(path)
    return urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(sorted(query)), "")), position


def navigation_link(link, position, url, *, current_known=False, probe=False):
    description = unquote(link.get("description", "")).strip()
    rel = set(link.get("rel", "").lower().split())
    number = re.fullmatch(r"(?:page\s*|第\s*)?([\d０-９]+)(?:\s*(?:ページ|[页頁])|\s*/\s*[\d０-９]+)?", description, re.I)
    parameters = {key.lower() for key, _ in parse_qsl(urlsplit(url).query)}
    offset = bool(parameters & OFFSET_PARAMETERS)
    zero_based = bool(parameters & ZERO_BASED_PARAMETERS)
    # A bare number/"next" can identify another article. Ambiguous URL counters
    # require the selected position in a pager, or an explicitly named page link.
    parsed = urlsplit(url)
    named_counter = bool(re.search(r"(?:^|[/_-])(?:page|pages|pg)(?:[/_-]?\d|/\d)", parsed.path, re.I)) or bool(parameters & (PAGE_PARAMETERS - {"p"}))
    labelled = bool(re.search(r"page|ページ|[页頁]", description, re.I))
    matching_number = bool(number and (int(number[1]) == position or (zero_based and int(number[1]) == position + 1) or offset))
    # An unselected numeric pager is a candidate for verification, never proof
    # by itself. The loaded page must link back and match the article identity.
    unselected = probe and link.get("pagination") and matching_number
    if not ((link.get("pagination") and current_known) or named_counter or labelled or unselected):
        return False
    if number and (int(number[1]) == position or (zero_based and int(number[1]) == position + 1) or offset):
        return True
    return bool({"next", "prev", "previous"} & rel) or bool(re.fullmatch(r"(?:次(?:のページ|ページ|へ|頁)?|前(?:のページ|ページ|へ|頁)?|下一[页頁]|上一[页頁]|next(?:\s+page)?|prev(?:ious)?(?:\s+page)?)\s*[›»→‹«←]?", description, re.I))


def article_identity(engine, metadata, current):
    # A first page can itself end in an article ID/year, e.g. album-2026.html.
    # Only its observed numbered links can establish that this is the base URL.
    for link in metadata.get("links", []):
        try:
            url = engine.canonical_page_url(urljoin(current, link["url"]))
            target = page_identity(url)
            if target and target[0] == current and navigation_link(link, target[1], url, current_known=isinstance(metadata.get("pagination_current"), int), probe=True):
                return current, 1
        except (KeyError, TypeError, ValueError):
            continue
    identity = page_identity(current)
    displayed = metadata.get("pagination_current")
    parameters = {key.lower() for key, _ in parse_qsl(urlsplit(current).query)}
    if identity and isinstance(displayed, int) and not parameters & (OFFSET_PARAMETERS | ZERO_BASED_PARAMETERS):
        if identity[1] != displayed:
            # e.g. article-2024.html showing page 1: keep 2024 in the article ID.
            return (current, 1) if displayed == 1 else None
    return identity


def pagination_urls(engine, metadata, page_url, *, probe=False):
    """Use real navigation links within the same URL family, on the same host."""
    current = engine.canonical_page_url(page_url)
    identity = article_identity(engine, metadata, current)
    if identity is None:
        return []
    family, position = identity
    choices = {}
    current_known = isinstance(metadata.get("pagination_current"), int)
    pager = current_known and any(item.get("pagination") for item in metadata.get("links", []))
    for link in metadata.get("links", []):
        try:
            url = engine.canonical_page_url(urljoin(current, link["url"]))
            target = (family, 1) if url == family else page_identity(url)
        except (KeyError, TypeError, ValueError):
            continue
        if url == current or target is None or target[0] != family:
            continue
        # A named breadcrumb to the unnumbered first page belongs to this family too.
        first_page = target[1] == 1 and position > 1 and pager
        if navigation_link(link, target[1], url, current_known=current_known, probe=probe) or first_page:
            choices[url] = target[1]
    return sorted(choices, key=lambda url: (choices[url], url))


def title_key(engine, value, position, *, parenthesized=False, ratios=True):
    """Keep years/long IDs; bare counters additionally need a displayed position."""
    value = unicodedata.normalize("NFKC", value)
    def ratio(match):
        number, total = map(int, match.groups())
        return f"[pages:{total}]" if number == position and 1 <= number <= total else match[0]
    if ratios:
        value = re.sub(r"\(\s*(\d+)\s*/\s*(\d+)\s*\)", ratio, value)
    value = re.sub(r"第\s*\d+\s*[页頁]|\bpage\s+\d+\b", "", value, flags=re.I)
    if parenthesized and 0 <= position < 1000:
        value = re.sub(r"[（(]\s*" + str(position) + r"\s*[)）](?=\s*(?:$|[-–—|]))", "", value)
    return engine.normalized_name(value)


def declared_articles(engine, metadata):
    result = set()
    for url in metadata.get("article_urls", []):
        try:
            result.add(engine.canonical_page_url(url))
        except (TypeError, ValueError):
            pass
    return result


def article_scope(url):
    """Is there an article identifier left after removing the page counter?"""
    parsed = urlsplit(url)
    if any(key.lower() in ARTICLE_ID_PARAMETERS and value for key, value in parse_qsl(parsed.query)):
        return True
    name = posixpath.splitext(unquote(parsed.path).rstrip('/').rsplit('/', 1)[-1])[0]
    generic = {"", "index", "default", "album", "albums", "photo", "photos", "gallery", "galleries", "article", "articles", "post", "posts", "news", "beauty", "image", "images"}
    return name.lower() not in generic and (bool(re.search(r"\d", name)) or len(name) >= 6)


def listing_page(url):
    """A tag/category/search/archive listing, e.g. /tag/kyoto-autumn/?page=3 or /?s=name&paged=2."""
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query)
    if any(key.lower() in ARTICLE_ID_PARAMETERS and value for key, value in query):
        return False
    if any(key.lower() in LISTING_PARAMETERS and value.strip() for key, value in query):
        return True
    identity = page_identity(url)
    path = urlsplit(identity[0]).path if identity else parsed.path
    segments = [segment.lower() for segment in unquote(path).split("/") if segment]
    # A dated archive stays a listing in every page form: /archive/2024/12/?page=2, .../page/2/.
    if any(segment in {"archive", "archives"} and all(part.isdigit() for part in segments[index + 1:])
           for index, segment in enumerate(segments)):
        return True
    # /tag/<name>/ and /archive/2024/12/ are listings; /category/travel/kyoto-album/ is an article.
    return any(segment in LISTING_SEGMENTS and len(segments) - index - 1 <= 1
               for index, segment in enumerate(segments))


def specific_title(engine, metadata, position, subject):
    title = title_key(engine, metadata.get("title", ""), position)
    site_names = {engine.normalized_name(value) for value in metadata.get("site_names", [])}
    for heading in metadata.get("headings", []):
        value = title_key(engine, heading, position)
        if not value or value in site_names or not title.startswith(value):
            continue
        value = re.sub(r"\[pages:\d+\]", "", value)
        value = value.replace(engine.normalized_name(subject), "") if subject else value
        for word in ("写真集", "ギャラリー", "画像", "写真", "photographs", "photos", "photo", "gallery", "album", "の"):
            value = value.replace(word, "")
        if len(re.sub(r"[\W_\d]", "", value)) >= 4:
            return True
    return False


def same_article_titles(engine, original, candidate, original_position, candidate_position, *, continuation=False, scoped=False, page_family=None):
    declared_first = declared_articles(engine, original)
    declared_second = declared_articles(engine, candidate)
    if declared_first and declared_second and declared_first.isdisjoint(declared_second):
        first_families = {page_identity(url)[0] for url in declared_first if page_identity(url)}
        second_families = {page_identity(url)[0] for url in declared_second if page_identity(url)}
        if page_family is None or page_family not in first_families & second_families:
            return False
    original_title = original.get("title", "").strip()
    candidate_title = candidate.get("title", "").strip()
    if not original_title or not candidate_title:
        return False
    first_title = title_key(engine, original_title, original_position)
    second_title = title_key(engine, candidate_title, candidate_position)
    first_raw = title_key(engine, original_title, original_position, ratios=False)
    second_raw = title_key(engine, candidate_title, candidate_position, ratios=False)
    if first_raw == second_raw:
        first_title, second_title = first_raw, second_raw
    if not first_title or not second_title:
        return False
    counter_match = False
    if first_title != second_title:
        # A fixed '(2)' in the album name must remain fixed. Only try removing
        # different counters after comparing titles with all such numbers intact.
        first_position = original.get("pagination_current")
        second_position = candidate.get("pagination_current")
        if continuation and scoped:
            first_position = first_position if isinstance(first_position, int) else original_position
            second_position = second_position if isinstance(second_position, int) else candidate_position
        matched = isinstance(first_position, int) and isinstance(second_position, int) and title_key(engine, original_title, first_position, parenthesized=True) == title_key(engine, candidate_title, second_position, parenthesized=True)
        counter_match = matched
        if not matched:
            # Page-specific subtitles may differ only with an anchored article,
            # a verified pager connection and an identical complete H1 prefix.
            if not (continuation and scoped):
                return False
            first_heads = {title_key(engine, value, original_position) for value in original.get("headings", []) if value.strip()}
            second_heads = {title_key(engine, value, candidate_position) for value in candidate.get("headings", []) if value.strip()}
            if not first_heads or first_heads != second_heads:
                return False
            if re.findall(r"\d+", first_title) != re.findall(r"\d+", second_title):
                return False
            if not any(first_title.startswith(heading) and second_title.startswith(heading)
                       and re.match(r"^[-–—|:]", first_title[len(heading):])
                       and re.match(r"^[-–—|:]", second_title[len(heading):]) for heading in first_heads):
                return False
    first_raw_heads = {title_key(engine, value, original_position, ratios=False) for value in original.get("headings", []) if value.strip()}
    second_raw_heads = {title_key(engine, value, candidate_position, ratios=False) for value in candidate.get("headings", []) if value.strip()}
    if first_raw_heads == second_raw_heads:
        return True
    first = {title_key(engine, value, original_position) for value in original.get("headings", []) if value.strip()}
    second = {title_key(engine, value, candidate_position) for value in candidate.get("headings", []) if value.strip()}
    if not (first and second) or first == second:
        return True
    first_position = original.get("pagination_current")
    second_position = candidate.get("pagination_current")
    if continuation and scoped and counter_match:
        first_position = first_position if isinstance(first_position, int) else original_position
        second_position = second_position if isinstance(second_position, int) else candidate_position
    if not isinstance(first_position, int) or not isinstance(second_position, int):
        return False
    first = {title_key(engine, value, first_position, parenthesized=True) for value in original.get("headings", []) if value.strip()}
    second = {title_key(engine, value, second_position, parenthesized=True) for value in candidate.get("headings", []) if value.strip()}
    return first == second


def pager_link_to(engine, entry, destination):
    destination_url = destination["final_url"]
    destination_id = article_identity(engine, destination["metadata"], destination_url)
    for link in entry["metadata"].get("links", []):
        try:
            url = engine.canonical_page_url(urljoin(entry["final_url"], link["url"]))
            identity = page_identity(url)
        except (KeyError, TypeError, ValueError):
            continue
        same = url == destination_url or (identity is not None and identity == destination_id)
        position = destination_id[1] if destination_id else identity[1] if identity else 1
        if same and identity and navigation_link(link, position, url,
                current_known=isinstance(entry["metadata"].get("pagination_current"), int), probe=True):
            return True
    return False


def page_total(metadata, position):
    position = metadata.get("pagination_current", position)
    totals = set()
    for value in [metadata.get("title", ""), *metadata.get("headings", [])]:
        for number, total in re.findall(r"\(\s*(\d+)\s*/\s*(\d+)\s*\)", unicodedata.normalize("NFKC", value)):
            number, total = int(number), int(total)
            if number == position and 1 <= number <= total:
                totals.add(total)
    return next(iter(totals)) if len(totals) == 1 else None


def expanded_candidates(engine, seeds, page, options, seen_urls, visited_pages, cache, discovery,
                        related_pages=RELATED_PAGES_DEFAULT):
    """Follow a gallery's pages to the end within the stop conditions; a related article up to related_pages."""
    deferred = cache.setdefault("_pagination_deferred", {})
    # Pages whose images were already taken. A related page promoted to an
    # independent search result is explored again without exceeding its page limit.
    extracted = cache.setdefault("_pagination_extracted", set())
    # Per search only: page loads per gallery, and galleries stopped by a stop condition.
    # A stopped gallery is not resumed in the same search, whichever page leads back to it.
    budgets = cache.setdefault("_pagination_loads", {})
    stopped = cache.setdefault("_pagination_stopped", set())
    # Pages without candidates, counted once per page and across resumed walks.
    empty_streaks = cache.setdefault("_pagination_empty", {})
    evaluated = cache.setdefault("_pagination_evaluated", set())
    # Pages fetched outside a gallery walk (a search result or a related link) and
    # not yet charged to a gallery: the walk that starts from one charges it.
    uncharged = cache.setdefault("_pagination_uncharged", set())

    def gallery_key(entry):
        family = article_identity(engine, entry["metadata"], entry["final_url"])
        return family[0] if family else entry["final_url"]

    def load(url, *, revisit=False, charge=None):
        """Every real fetch is counted once: to `charge` in a gallery walk, otherwise to
        the gallery of the fetched page, when a walk starts from it or it redirects away."""
        key = engine.canonical_page_url(url)
        if revisit and key in deferred:
            entry = deferred.pop(key)
            deferred.pop(entry["final_url"], None)
            return entry
        if key in visited_pages:
            return None
        visited_pages.add(key)
        if charge is not None:
            budgets[charge] = budgets.get(charge, 0) + 1
            # Many already-known images can otherwise turn pagination into a request burst.
            time.sleep(1)
        try:
            entry = engine.load_source_page(page, url, cache)
            final = entry["final_url"]
            if final != key and final in visited_pages:
                if charge is None:
                    gallery = gallery_key(entry)
                    budgets[gallery] = budgets.get(gallery, 0) + 1
                return None
            visited_pages.add(final)
            if charge is None:
                uncharged.add(final)
            return entry
        except engine.StopRun:
            raise
        except Exception as error:
            discovery["errors"].append({"page_url": url, "reason": str(error)})
            print(text("log.page_discovery_skipped") % (url, log_text.shown_text(str(error))), flush=True)
            return None

    def images(entry, origin, root):
        if entry["final_url"] in extracted:
            return
        extracted.add(entry["final_url"])
        for candidate in engine.page_image_candidates(entry["metadata"], entry["final_url"], options.name,
                                                       seen_urls, options.page_images, origin, root):
            discovery["additional_candidates"] += 1
            log_text.note_page_title(entry["metadata"], candidate, lambda url, description: usable_image(engine, url, description))
            yield candidate

    def has_page_candidates(entry, origin, root):
        # Saved/excluded history is ignored, so known galleries are not cut short.
        found = engine.page_image_candidates(entry["metadata"], entry["final_url"], options.name,
                                             set(), 1, origin, root)
        return next(iter(found), None) is not None

    def postpone(entry, requested):
        # A rejected continuation may still be a valid independent search seed.
        # Retain its metadata so that later seeds are not suppressed by 'visited'.
        deferred[engine.canonical_page_url(requested)] = entry
        deferred[entry["final_url"]] = entry

    def album(entry, root, origin, limit=-1, accepted=None):
        family = article_identity(engine, entry["metadata"], entry["final_url"])
        key = family[0] if family else entry["final_url"]
        queue = [(family[1] if family else 1, entry["final_url"], entry, origin)]
        scheduled = {entry["final_url"]}
        accepted = {} if accepted is None else accepted
        strict_targets = set()
        budgets.setdefault(key, 0)
        empty_streaks.setdefault(key, 0)
        if entry["final_url"] in uncharged:
            uncharged.discard(entry["final_url"])
            budgets[key] += 1
        while queue:
            _, _, current, current_origin = heapq.heappop(queue)
            if isinstance(current, str):
                requested = current
                # Another walk of the same gallery (e.g. from the other search engine) may
                # have stopped it meanwhile; the pages still queued here are dropped too.
                if key in stopped or 0 <= limit <= len(accepted):
                    return
                # Pages already read in this search cost no request and are not counted again.
                canonical = engine.canonical_page_url(requested)
                fetch = canonical not in deferred and canonical not in visited_pages
                if fetch and budgets[key] >= ALBUM_PAGE_LIMIT:
                    stopped.add(key)
                    print(text("log.pagination_page_limit") % (ALBUM_PAGE_LIMIT, entry["final_url"]), flush=True)
                    return
                current = load(current, revisit=True, charge=key)
                if current is None:
                    continue
                if listing_page(requested) or listing_page(current["final_url"]):
                    postpone(current, requested)
                    continue
                identity = (family[0], 1) if current["final_url"] == family[0] else article_identity(engine, current["metadata"], current["final_url"])
                if identity is None or identity[0] != family[0]:
                    postpone(current, requested)
                    continue
                common = declared_articles(engine, entry["metadata"]) & declared_articles(engine, current["metadata"])
                shared = any(article_scope(url) or any(key.lower() == 'p' and value for key, value in parse_qsl(urlsplit(url).query)) for url in common)
                total = page_total(entry["metadata"], family[1])
                counted = total is not None and total == page_total(current["metadata"], identity[1])
                forward = any(pager_link_to(engine, previous, current) for previous in accepted.values())
                backward = any(pager_link_to(engine, current, previous) for previous in accepted.values())
                continuation = forward and (backward or shared or counted)
                scoped = article_scope(family[0]) or shared or counted
                distinctive = specific_title(engine, entry["metadata"], family[1], options.name)
                if requested not in strict_targets and current["final_url"] not in strict_targets and not (continuation and (scoped or distinctive)):
                    postpone(current, requested)
                    continue
                if not same_article_titles(engine, entry["metadata"], current["metadata"], family[1], identity[1],
                                           continuation=continuation, scoped=scoped, page_family=family[0]):
                    postpone(current, requested)
                    continue
            accepted[current["final_url"]] = current
            yield from images(current, current_origin, root)
            if options.sibling_pages == 0 or key in stopped:
                continue
            if listing_page(current["final_url"]):
                if pagination_urls(engine, current["metadata"], current["final_url"], probe=True):
                    print(text("log.pagination_listing") % current["final_url"], flush=True)
                continue
            if current["final_url"] not in evaluated:
                evaluated.add(current["final_url"])
                found = has_page_candidates(current, current_origin, root)
                empty_streaks[key] = 0 if found else empty_streaks[key] + 1
            if empty_streaks[key] >= EMPTY_PAGE_LIMIT:
                stopped.add(key)
                print(text("log.pagination_empty_pages") % (EMPTY_PAGE_LIMIT, entry["final_url"]), flush=True)
                return
            strict_targets.update(pagination_urls(engine, current["metadata"], current["final_url"]))
            for url in pagination_urls(engine, current["metadata"], current["final_url"], probe=True):
                if (url not in visited_pages or url in deferred) and url not in scheduled:
                    scheduled.add(url)
                    position = 1 if url == family[0] else page_identity(url)[1]
                    heapq.heappush(queue, (position, url, url, "sibling_page"))

    for seed in seeds:
        yield {**seed, "discovery": "search"}
        if options.page_images == 0 or not seed.get("page_url"):
            continue
        try:
            entry = load(seed["page_url"], revisit=True)
            if entry is None:
                continue
            root = entry["final_url"]
            # Keep the original related-page rules, but page turns have their own traversal.
            page_turns = set(pagination_urls(engine, entry["metadata"], root, probe=True))
            links = engine.sibling_page_urls(entry["metadata"], root, options.name, -1)
            related = [url for url in links if url not in page_turns]
            if options.sibling_pages >= 0:
                related = related[:options.sibling_pages]
            yield from album(entry, root, "same_page")
            for url in related:
                child = load(url, revisit=True)
                if child is not None:
                    # Another article: its first page as in the original, plus up to the
                    # configured number of its own pages. Pages read here stay available, so
                    # the same gallery found later as a search result continues past them.
                    read = {}
                    yield from album(child, root, "sibling_page", related_pages, read)
                    postpone(child, url)
                    for final_url, item in read.items():
                        postpone(item, final_url)
        except engine.StopRun:
            raise
        except Exception as error:
            discovery["errors"].append({"page_url": seed["page_url"], "reason": str(error)})
            print(text("log.page_discovery_skipped") % (seed["page_url"], log_text.shown_text(str(error))), flush=True)


def install(engine, related_pages=RELATED_PAGES_DEFAULT):
    engine.SOURCE_METADATA_JS = "() => (" + PAGINATION_METADATA_JS + ")((" + engine.SOURCE_METADATA_JS + ")())"
    def expand(*args, **kwargs):
        return expanded_candidates(engine, *args, related_pages=related_pages, **kwargs)
    engine.expanded_candidates = expand
