"""Configure only this process's dedicated Chrome, without editing its bundle."""
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
import json
import sys


def has_saved_window_placement(profile):
    """Let Chrome restore its own bounds, retaining maximization on first use."""
    try:
        preferences = json.loads((Path(profile) / 'Default' / 'Preferences').read_text())
        bounds = preferences['browser']['window_placement']
        return (all(type(bounds[key]) is int for key in ('left', 'top', 'right', 'bottom'))
                and bounds['right'] > bounds['left'] and bounds['bottom'] > bounds['top'])
    except (OSError, ValueError, TypeError, KeyError):
        return False


@contextmanager
def dedicated_chrome_launch(*, headless=False, manual_auth=False, hidden=False, windowless=False):
    if sys.platform != 'darwin':
        yield
        return
    api = import_module('playwright.sync_api')
    original_factory = api.sync_playwright
    launcher = str(Path(__file__).with_name('chrome-launcher.sh'))

    @contextmanager
    def configured_factory():
        with original_factory() as playwright:
            chromium = playwright.chromium
            original_launch = chromium.launch_persistent_context

            def launch(*args, **options):
                if options.get('channel') == 'chrome' and options.get('executable_path') is None:
                    options['executable_path'] = launcher
                    # Playwright adds --no-sandbox unless asked otherwise; this Chrome opens arbitrary sites.
                    options['chromium_sandbox'] = True
                    profile = args[0] if args else options.get('user_data_dir')
                    if headless or hidden or windowless:
                        options['headless'] = not (hidden or windowless)
                        # Keep responsive search controls and image tiles in a stable desktop layout.
                        options['no_viewport'] = False
                        options['viewport'] = {'width': 1440, 'height': 900}
                        options['args'] = [arg for arg in options.get('args', []) if arg != '--start-maximized']
                    elif '--start-maximized' in options.get('args', []) and has_saved_window_placement(profile):
                        options['args'] = [arg for arg in options['args'] if arg != '--start-maximized']
                    if windowless:
                        from windowless_browser import WindowlessBrowserSession
                        return WindowlessBrowserSession(original_launch, args, options)
                    if hidden:
                        from browser_session import HiddenBrowserSession
                        return HiddenBrowserSession(original_launch, args, options)
                    if headless and manual_auth:
                        from browser_session import BrowserSession
                        return BrowserSession(original_launch, args, options)
                return original_launch(*args, **options)

            chromium.launch_persistent_context = launch
            try:
                yield playwright
            finally:
                chromium.launch_persistent_context = original_launch

    api.sync_playwright = configured_factory
    try:
        yield
    finally:
        api.sync_playwright = original_factory
