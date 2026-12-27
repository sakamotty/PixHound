"""Recognize visible DuckDuckGo access checks in the opt-in headless prototype."""
import re
from browser_session import HiddenBrowserSession, SessionPage
from localization import JAPANESE, text
import log_text


VISIBLE_ACCESS_CHECK_JS = r"""() => {
  const visible = element => {
    if (!element.getClientRects().length) return false;
    for (let node = element; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    }
    return true;
  };
  // These are visible challenge tiles, never search-result tiles or hidden application state.
  const tiles = Array.from(document.querySelectorAll('.anomaly-modal__box[data-testid^="anomaly-modal-tile-"]')).filter(visible);
  const inViewport = element => {
    const box = element.getBoundingClientRect();
    return visible(element) && box.bottom > 0 && box.right > 0 && box.top < innerHeight && box.left < innerWidth;
  };
  const body = document.body?.innerText || '';
  const notice = body.includes('残念ながら、ボットもDuckDuckGoを使用しています。') &&
    body.includes('この検索がボットにより行われていないことを確認するため、次のチャレンジを完了してください。');
  return {visible_tiles: tiles.length, viewport_tiles: tiles.filter(inViewport).length, japanese_notice: notice,
    result_tiles: document.querySelectorAll('figure:has(figcaption a[href])').length};
}"""


# DuckDuckGo's own "no images" heading for exactly this search, in the image results, with no result tiles.
NO_IMAGES_JS = r"""name => {
  if (document.querySelector('figure:has(figcaption a[href])')) return false;
  const visible = element => {
    if (!element.getClientRects().length) return false;
    for (let node = element; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden' ||
          style.visibility === 'collapse' || style.opacity === '0') return false;
    }
    return true;
  };
  const plain = value => (value || '').replace(/\s+/g, ' ').trim();
  const query = plain(name);
  const wanted = [query + 'の画像は見つかりませんでした', 'No images found for ' + query];
  return Array.from(document.querySelectorAll('[data-testid="zci-images"] h2'))
    .some(heading => visible(heading) && wanted.includes(plain(heading.innerText)));
}"""


class SearchRestart(Exception):
    """Unwind locators from the previous browser process after a manual confirmation."""


class NotReady(Exception):
    pass


class HeadlessSearch:
    def __init__(self, engine, emit=None):
        self.engine = engine
        self.emit = emit
        self.original_check = engine.check_duckduckgo_access
        self.original_candidates = engine.duckduckgo_image_candidates
        self.original_prepare = engine.prepare_image_search
        self.original_safesearch = engine.duckduckgo_safesearch
        self.original_page_check = engine.check_access
        self.searches = {}
        self.validating = False
        self.last_readiness = None

    def access_state(self, page):
        try:
            self.original_check(page)
        except self.engine.AccessBlocked:
            try:
                self.original_page_check(page)
            except self.engine.AccessBlocked:
                return {'reason': 'access_page'}
            return {'reason': 'access_text'}
        evidence = page.evaluate(VISIBLE_ACCESS_CHECK_JS)
        reason = 'access_tiles' if evidence['visible_tiles'] else 'access_notice' if evidence['japanese_notice'] else 'ready'
        return {'reason': reason, **evidence}

    def blocked(self, page):
        return self.access_state(page)['reason'] != 'ready'

    def record(self, page, stage, reason, **details):
        managed = isinstance(page, SessionPage)
        mode = ('headless' if page.context.headless else 'visible') if managed else 'unmanaged'
        if managed and isinstance(page.context, HiddenBrowserSession):
            try:
                if page.context.hidden:
                    mode = 'hidden'
            except Exception:
                mode = 'unavailable'  # A diagnostic IPC failure must not change readiness.
        diagnostic = {'kind': 'browser_resume', 'stage': stage, 'mode': mode, 'reason': reason,
                      'generation': page.context.generation if managed else 0, **details}
        self.last_readiness = diagnostic
        if self.emit is not None:
            try:
                message = text('headless.check') % (text('headless.stage.' + stage),
                          text('headless.mode.' + mode), text('headless.reason.' + reason))
                self.emit('log', message=message, diagnostic=diagnostic)
            except Exception:
                pass  # Diagnostics must not change the validation or stop a search.
        return reason == 'ready'

    def check(self, page):
        state = self.access_state(page)
        if state['reason'] != 'ready':
            if self.validating:
                raise NotReady()
            self.record(page, 'access_detected', **state)
            self.engine.ask(JAPANESE['review.question.authentication_duckduckgo'], page=page, authentication=True)
            if isinstance(page, SessionPage) and isinstance(page.context, HiddenBrowserSession):
                return True  # The same page is still alive; its locators and authenticated state remain valid.
            # Restart through the original preparation/generator, never through stale locators.
            raise SearchRestart()

    def ready(self, page, stage='resume'):
        """The user's Continue is accepted only for the original query and SafeSearch."""
        if page not in self.searches:
            return self.record(page, stage, 'no_search')
        name, safesearch = self.searches[page]
        details = {}
        step = 'page'
        try:
            if page.is_closed():
                return self.record(page, stage, 'page_closed')
            state = self.access_state(page)
            reason = state.pop('reason')
            details.update(state)
            if reason != 'ready':
                return self.record(page, stage, reason, **details)
            expected = self.engine.urllib.parse.urlsplit(self.engine.duckduckgo_url(name, safesearch))
            actual = self.engine.urllib.parse.urlsplit(page.url)
            query = self.engine.urllib.parse.parse_qs(actual.query)
            checks = {'scheme_matches': actual.scheme == 'https', 'host_matches': actual.hostname == expected.hostname,
                      'query_matches': query.get('q') == [name], 'image_tab_matches': query.get('ia') == ['images']}
            details.update(checks)
            if not all(checks.values()):
                return self.record(page, stage, 'url_mismatch', **details)
            self.validating = True
            step = 'safesearch'
            self.original_safesearch(page, safesearch)
            return self.record(page, stage, 'ready', **details)
        except self.engine.StopRun:
            raise
        except NotReady:
            return self.record(page, stage, 'access_during_validation', **details)
        except Exception as error:
            reason = 'page_error' if step == 'page' else 'safesearch_error'
            if step == 'safesearch' and isinstance(error, ValueError):
                if str(error) == JAPANESE['log.reason.duckduckgo_safesearch_unreadable']:
                    reason = 'safesearch_unreadable'
                else:
                    parts = JAPANESE['log.reason.duckduckgo_safesearch_mismatch'].split('%s')
                    if re.fullmatch(re.escape(parts[0]) + r'[^\n]*' + re.escape(parts[1]), str(error)):
                        reason = 'safesearch_mismatch'
            details['error_kind'] = ('value_error' if isinstance(error, ValueError) else
                                     'timeout' if type(error).__name__ == 'TimeoutError' else 'other')
            return self.record(page, stage, reason, **details)
        finally:
            self.validating = False

    def prepare(self, page, source, name, *args, **kwargs):
        if source == 'duckduckgo':
            self.searches[page] = (name, kwargs.get('safesearch', 'off'))
        while True:
            try:
                return self.original_prepare(page, source, name, *args, **kwargs)
            except SearchRestart:
                continue

    def note_no_images(self, page, error):
        """Only the warning shown at the end changes; the error itself is raised and recorded as it is."""
        try:
            if type(error).__name__ == 'TimeoutError' and page in self.searches and \
                    page.evaluate(NO_IMAGES_JS, self.searches[page][0]) is True:
                log_text.note_no_images(str(error))
        except Exception:
            pass  # An unreadable page keeps the original error.

    def candidates(self, page, maximum, known_urls=None):
        log_text.note_no_images(None)
        # Preserve the same seen set across process restarts, including when the caller omitted it.
        seen = known_urls if known_urls is not None else set()
        while True:
            try:
                self.check(page)
                yield from self.original_candidates(page, maximum, seen)
                return
            except SearchRestart:
                continue
            except self.engine.StopRun:
                raise
            except Exception as error:
                # A challenge can appear after preparation, during the initial tile wait.
                try:
                    if self.check(page):
                        continue  # A late tile timeout ended the generator before the manual check completed.
                except SearchRestart:
                    continue
                except self.engine.StopRun:
                    raise
                except Exception:
                    pass
                else:
                    self.note_no_images(page, error)
                raise


def install(engine, emit=None):
    controller = HeadlessSearch(engine, emit)
    engine.check_duckduckgo_access = controller.check
    engine.duckduckgo_image_candidates = controller.candidates
    engine.prepare_image_search = controller.prepare
    return controller
