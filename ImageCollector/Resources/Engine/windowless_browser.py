"""Embedded browser: native windows are created only for explicit inspection."""
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
import time
import uuid

from browser_session import HiddenBrowserSession, SessionPage
from browser_visibility import BrowserVisibility
from localization import text


def windowless_profile(profile):
    return Path(profile) / 'windowless'


def embedded_executable():
    return Path(__file__).resolve().parents[2] / 'Frameworks/Browser.app/Contents/MacOS/Electron'


def cleanup_windowless_cache(profile):
    """Remove only the same two disposable caches, in Electron's actual layout."""
    root = windowless_profile(profile)
    result = {'removed': [], 'errors': [], 'skipped_reason': None}
    if Path(profile).is_symlink() or root.is_symlink():
        result['skipped_reason'] = text('browser.cache_profile_symlink')
        return result
    if not root.is_dir():
        return result
    locks = [root / name for name in ('SingletonLock', 'SingletonSocket', 'SingletonCookie')]
    for attempt in range(11):
        if not any(path.exists() or path.is_symlink() for path in locks):
            break
        if attempt == 10:
            result['skipped_reason'] = text('browser.cache_locked')
            return result
        time.sleep(.1)
    for name in ('Cache', 'Code Cache'):
        target = root / name
        try:
            if target.is_symlink():
                raise OSError(text('browser.cache_symlink'))
            if not target.exists():
                continue
            if not target.is_dir():
                raise OSError(text('browser.cache_not_directory'))
            shutil.rmtree(target)
            result['removed'].append(name)
        except OSError as error:
            result['errors'].append({'path': name, 'reason': str(error)})
    return result


class HostControl:
    def __init__(self, path, token):
        self.path, self.token = str(path), token
        self.pid = None
        self.connected = False

    def request(self, command, **values):
        deadline = time.monotonic() + 5
        while True:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('host_request_timeout')
                    connection.settimeout(remaining)
                    connection.connect(self.path)
                    payload = {'token': self.token, 'command': command, **values}
                    connection.sendall(json.dumps(payload).encode() + b'\n')
                    response = b''
                    while b'\n' not in response:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError('host_request_timeout')
                        connection.settimeout(remaining)
                        block = connection.recv(4096)
                        if not block or len(response) + len(block) > 8192:
                            raise ValueError('invalid_host_response')
                        response += block
                    result = json.loads(response.split(b'\n', 1)[0])
                    if not isinstance(result, dict) or result.get('ok') is not True:
                        raise ValueError('host_request_failed')
                    if command != 'quit':
                        if type(result.get('pid')) is not int or result['pid'] <= 0 or type(result.get('hidden')) is not bool:
                            raise ValueError('invalid_host_status')
                        if any(type(result.get(key)) is not int or result[key] < 0 for key in ('windows', 'pages')):
                            raise ValueError('invalid_host_counts')
                        if self.pid is not None and result['pid'] != self.pid:
                            raise ValueError('host_identity_changed')
                    self.connected = True
                    return result
            except (FileNotFoundError, ConnectionRefusedError):
                if self.connected or time.monotonic() >= deadline:
                    raise RuntimeError(text('browser.visibility_failed'))
                time.sleep(.01)
            except (OSError, ValueError, TypeError) as error:
                raise RuntimeError(text('browser.visibility_failed')) from error


class WindowlessBrowserSession(HiddenBrowserSession):
    def __init__(self, launch, args, options):
        environment = options.get('env') if options.get('env') is not None else os.environ
        executable = environment.get('IMAGE_COLLECTOR_BROWSER_EXECUTABLE') or str(embedded_executable())
        executable = str(Path(executable).expanduser().resolve())
        if not Path(executable).is_file() or not os.access(executable, os.X_OK):
            raise RuntimeError(text('browser.windowless_runtime_missing'))
        self._temporary = tempfile.TemporaryDirectory(prefix='ic-host-', dir='/private/tmp')
        self.visibility = HostControl(Path(self._temporary.name) / 'host.sock', secrets.token_hex(24))
        launch_options = {**options, 'executable_path': str(Path(__file__).with_name('windowless-launcher.sh')),
                          'headless': False, 'env': {**environment,
                          'IMAGE_COLLECTOR_BROWSER_EXECUTABLE': executable,
                          'IMAGE_COLLECTOR_WINDOWLESS_SOCKET': self.visibility.path,
                          'IMAGE_COLLECTOR_WINDOWLESS_TOKEN': self.visibility.token,
                          'IMAGE_COLLECTOR_BROWSER_TITLE': text('browser.windowless_title')}}
        launch_args = list(args)
        if launch_args:
            launch_args[0] = str(windowless_profile(launch_args[0]))
        else:
            launch_options['user_data_dir'] = str(windowless_profile(launch_options['user_data_dir']))
        self._pages, self._ids = [], {}
        self._timeout = None
        self._context = None
        self.headless, self.closed, self.generation = False, False, 0
        try:
            self._context = launch(*launch_args, **launch_options)
            self.pid = BrowserVisibility(self._context).pid
            self.visibility.pid = self.pid
            state = self.visibility.request('status')
            if not state['hidden'] or state.get('windows') != 0 or state.get('isolated_storage') is not True or len(self._context.pages) != 1:
                raise RuntimeError(text('browser.visibility_failed'))
            self._register(self._context.pages[0], 'initial')
        except BaseException:
            try:
                if self._context is not None:
                    try:
                        self._context.close()
                    except Exception:
                        try:
                            self.visibility.request('quit')
                        except Exception:
                            pass
            finally:
                self._temporary.cleanup()
            raise

    def _register(self, page, id):
        wrapped = SessionPage(self, page)
        self._pages.append(wrapped)
        self._ids[wrapped] = id
        return wrapped

    @property
    def pages(self):
        return [page for page in self._pages if not page.is_closed()]

    @property
    def hidden(self):
        # A user may close the native presentation outside Python's calls.
        return self.closed or self.visibility.request('status')['hidden']

    def new_page(self):
        id = uuid.uuid4().hex
        with self._context.expect_page() as created:
            self.visibility.request('new_page', id=id)
        return self._register(created.value, id)

    def switch(self, background, target):
        if self.closed or target.context is not self or target.is_closed():
            raise RuntimeError(text('review.authentication_closed'))
        state = self.visibility.request('hide' if background else 'show', id=self._ids[target])
        if state['hidden'] is not background:
            raise RuntimeError(text('browser.visibility_failed'))
        if not background:
            target.bring_to_front()

    def set_hidden(self, background):
        if not background:
            raise ValueError('a page must be selected for inspection')
        if not self.visibility.request('hide')['hidden']:
            raise RuntimeError(text('browser.visibility_failed'))

    def close(self):
        if not self.closed:
            try:
                super().close()
            except BaseException:
                try:
                    self.visibility.request('quit')
                except Exception:
                    pass
                raise
            finally:
                self._temporary.cleanup()
