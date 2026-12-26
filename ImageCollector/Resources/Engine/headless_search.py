"""Recognize visible DuckDuckGo access checks in the opt-in headless prototype."""
from localization import JAPANESE, text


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


def install(engine):
    """Keep the upstream candidate generator; stop on checks it could otherwise miss."""
    original_check = engine.check_duckduckgo_access
    original_candidates = engine.duckduckgo_image_candidates

    def stop(page):
        # The headless bridge emits its localized error and raises StopRun, without awaiting input.
        engine.ask(JAPANESE['review.question.authentication_duckduckgo'], page=page, authentication=True)
        raise engine.StopRun(text('review.headless_authentication'))

    def check(page):
        try:
            original_check(page)
        except engine.AccessBlocked:
            stop(page)
        if page.evaluate(VISIBLE_ACCESS_CHECK_JS):
            stop(page)

    def candidates(page, *args, **kwargs):
        check(page)
        try:
            yield from original_candidates(page, *args, **kwargs)
        except engine.StopRun:
            raise
        except Exception:
            # A challenge can appear after SafeSearch was checked, during the initial tile wait.
            # Recheck the rendered page before reporting the original timeout or selector error.
            try:
                check(page)
            except engine.StopRun:
                raise
            except Exception:
                pass
            raise

    engine.check_duckduckgo_access = check
    engine.duckduckgo_image_candidates = candidates
