"""Recognize visible DuckDuckGo access checks in the opt-in headless prototype."""
from localization import JAPANESE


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
  if (Array.from(document.querySelectorAll('.anomaly-modal__box[data-testid^="anomaly-modal-tile-"]')).some(visible)) return true;
  const body = document.body?.innerText || '';
  return body.includes('残念ながら、ボットもDuckDuckGoを使用しています。') &&
    body.includes('この検索がボットにより行われていないことを確認するため、次のチャレンジを完了してください。');
}"""


class SearchRestart(Exception):
    """Unwind locators from the previous browser process after a manual confirmation."""


class NotReady(Exception):
    pass


class HeadlessSearch:
    def __init__(self, engine):
        self.engine = engine
        self.original_check = engine.check_duckduckgo_access
        self.original_candidates = engine.duckduckgo_image_candidates
        self.original_prepare = engine.prepare_image_search
        self.original_safesearch = engine.duckduckgo_safesearch
        self.searches = {}
        self.validating = False

    def blocked(self, page):
        try:
            self.original_check(page)
        except self.engine.AccessBlocked:
            return True
        return bool(page.evaluate(VISIBLE_ACCESS_CHECK_JS))

    def check(self, page):
        if self.blocked(page):
            if self.validating:
                raise NotReady()
            self.engine.ask(JAPANESE['review.question.authentication_duckduckgo'], page=page, authentication=True)
            # Restart through the original preparation/generator, never through stale locators.
            raise SearchRestart()

    def ready(self, page):
        """The user's Continue is accepted only for the original query and SafeSearch."""
        if page not in self.searches:
            return False
        name, safesearch = self.searches[page]
        try:
            if page.is_closed() or self.blocked(page):
                return False
            expected = self.engine.urllib.parse.urlsplit(self.engine.duckduckgo_url(name, safesearch))
            actual = self.engine.urllib.parse.urlsplit(page.url)
            query = self.engine.urllib.parse.parse_qs(actual.query)
            if actual.scheme != 'https' or actual.hostname != expected.hostname or query.get('q') != [name] \
                    or query.get('ia') != ['images']:
                return False
            self.validating = True
            self.original_safesearch(page, safesearch)
            return True
        except self.engine.StopRun:
            raise
        except Exception:
            return False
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

    def candidates(self, page, maximum, known_urls=None):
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
            except Exception:
                # A challenge can appear after preparation, during the initial tile wait.
                try:
                    self.check(page)
                except SearchRestart:
                    continue
                except self.engine.StopRun:
                    raise
                except Exception:
                    pass
                raise


def install(engine):
    controller = HeadlessSearch(engine)
    engine.check_duckduckgo_access = controller.check
    engine.duckduckgo_image_candidates = controller.candidates
    engine.prepare_image_search = controller.prepare
    return controller
