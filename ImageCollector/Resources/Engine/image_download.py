"""Per-run timeout limits around the unchanged engine's image downloader."""
from __future__ import annotations

from contextlib import contextmanager
from types import FunctionType, SimpleNamespace
import urllib.error
import urllib.parse
import urllib.request

from localization import text

TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 2
HOST_TIMEOUT_LIMIT = 2


class HostSkipped(Exception):
    pass


class EndRetries(Exception):
    def __init__(self, error):
        self.error = error


class ImageDownloads:
    def __init__(self, engine, activity, emit):
        self.original = engine.download
        self.activity = activity
        self.emit = emit
        self.timeouts = {}

    @staticmethod
    def host(url):
        return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")

    def skipped_reason(self, url):
        host = self.host(url)
        if self.timeouts.get(host, 0) >= HOST_TIMEOUT_LIMIT:
            return text("reason.timeout_host") % host
        return None

    def announce_skip(self, url):
        self.activity("host_skipped", text("activity.host_skipped"), text("activity.host_skipped_detail") % self.host(url))
        self.emit("log", message=self.skipped_reason(url))

    @staticmethod
    def is_timeout(error):
        return isinstance(error, TimeoutError) or (
            isinstance(error, urllib.error.URLError) and isinstance(error.reason, TimeoutError))

    def download(self, url, referer):
        reason = self.skipped_reason(url)
        if reason:
            self.announce_skip(url)
            raise HostSkipped(reason)
        host = self.host(url)
        attempt, only_timeouts = 0, True

        @contextmanager
        def open_image(request, timeout):
            nonlocal attempt, only_timeouts
            attempt += 1
            self.activity("downloading" if attempt == 1 else "retrying",
                          text("activity.downloading" if attempt == 1 else "activity.retrying"),
                          text("activity.download_detail") % (host, attempt, MAX_ATTEMPTS, TIMEOUT_SECONDS))
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                    yield response
            except (TimeoutError, urllib.error.URLError) as error:
                only_timeouts = only_timeouts and self.is_timeout(error)
                if attempt >= MAX_ATTEMPTS:
                    # The engine catches network errors to retry them. This private exception ends
                    # its retries early, then the outer wrapper raises the original error unchanged.
                    raise EndRetries(error) from None
                raise

        # Give only this call a request facade. Keep the original URL, redirect, MIME, size,
        # byte-reading and retry checks, and never replace urllib's process-wide opener/functions.
        original = self.original
        if isinstance(original, FunctionType):
            namespace = {**original.__globals__, "urllib": SimpleNamespace(
                error=urllib.error, parse=urllib.parse,
                request=SimpleNamespace(**{**vars(urllib.request), "urlopen": open_image}))}
            original = FunctionType(original.__code__, namespace, original.__name__, original.__defaults__, original.__closure__)
        try:
            try:
                data = original(url, referer)
            except EndRetries as end:
                raise end.error from None
        except (TimeoutError, urllib.error.URLError) as error:
            if only_timeouts and self.is_timeout(error):
                self.timeouts[host] = self.timeouts.get(host, 0) + 1
                if self.skipped_reason(url):
                    self.announce_skip(url)
            else:
                self.timeouts.pop(host, None)
            raise
        except Exception:
            self.timeouts.pop(host, None)
            raise
        self.timeouts.pop(host, None)
        return data
