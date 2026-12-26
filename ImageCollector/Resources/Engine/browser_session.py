"""Keep engine page references stable while reopening its dedicated Chrome."""
from localization import text
from browser_visibility import BrowserVisibility


class SessionPage:
    def __init__(self, session, page):
        self.context = session
        self._page = page
        self._pending_url = None
        self._closed = False

    @property
    def url(self):
        return self._pending_url or self._page.url

    def is_closed(self):
        return self._closed or self.context.closed or self._page.is_closed()

    def close(self):
        if not self.is_closed():
            self._page.close()
        self._closed = True

    def goto(self, url, **options):
        self._pending_url = None
        return self._page.goto(url, **options)

    def _ready(self):
        if self._pending_url is not None:
            url, self._pending_url = self._pending_url, None
            if url != 'about:blank':
                self._page.goto(url, wait_until='domcontentloaded', timeout=20000)
        return self._page

    def __getattr__(self, name):
        return getattr(self._ready(), name)


class BrowserSession:
    def __init__(self, launch, args, options):
        self._launch = launch
        self._args = args
        self._options = dict(options)
        self._context = None
        self._pages = []
        self._timeout = None
        self.headless = True
        self.closed = False
        self.generation = 0
        self._open(True)
        self.pages

    def _open(self, headless):
        # Reuse the same profile in place. Never export or copy cookies or other credentials.
        self._context = self._launch(*self._args, **{**self._options, 'headless': headless})
        self.headless = headless
        if self._timeout is not None:
            self._context.set_default_timeout(self._timeout)

    @property
    def pages(self):
        if not self.closed and self._context is not None:
            for page in self._context.pages:
                if not any(item._page is page for item in self._pages):
                    self._pages.append(SessionPage(self, page))
        return [page for page in self._pages if not page.is_closed()]

    def new_page(self):
        page = SessionPage(self, self._context.new_page())
        self._pages.append(page)
        return page

    def set_default_timeout(self, timeout):
        self._timeout = timeout
        self._context.set_default_timeout(timeout)

    def switch(self, headless, target):
        if self.closed or target.context is not self or target.is_closed():
            raise RuntimeError(text('review.authentication_closed'))
        if self.headless == headless:
            return
        pages = self.pages
        urls = [page.url for page in pages]
        previous = self._context
        previous.close()  # Release the profile lock before opening the next process.
        self._context = None
        self._open(headless)
        initial = list(self._context.pages)
        for index, (page, url) in enumerate(zip(pages, urls)):
            page._page = initial[index] if index < len(initial) else self._context.new_page()
            page._pending_url = url
        self.generation += 1
        target._ready()

    def close(self):
        if not self.closed:
            self.closed = True
            context, self._context = self._context, None
            if context is not None:
                context.close()

    def __getattr__(self, name):
        return getattr(self._context, name)


class HiddenBrowserSession(BrowserSession):
    """One headed browser process; show/hide without closing pages or restarting it."""
    def __init__(self, launch, args, options):
        self._context = launch(*args, **{**options, 'headless': False})
        self._pages = []
        self._timeout = None
        self.headless = False
        self.hidden = False
        self.closed = False
        self.generation = 0
        try:
            self.visibility = BrowserVisibility(self._context)
            self.pid = self.visibility.pid
            self.pages
            self.visibility.request('hide')
            self.hidden = True
        except BaseException:
            try:
                self._context.close()
            except Exception:
                pass
            raise

    def new_page(self):
        page = super().new_page()
        if self.hidden:
            self.visibility.request('hide')
        return page

    def switch(self, background, target):
        if self.closed or target.context is not self or target.is_closed():
            raise RuntimeError(text('review.authentication_closed'))
        self.set_hidden(background)
        if not background:
            target.bring_to_front()

    def set_hidden(self, background):
        # Hiding the process also works after the user closes the inspected source tab.
        self.visibility.request('hide' if background else 'show')
        self.hidden = background
