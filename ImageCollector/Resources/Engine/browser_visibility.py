"""Change visibility only for the Chrome process identified by its own CDP connection."""
import json
from pathlib import Path
import subprocess

from localization import text


class BrowserVisibility:
    def __init__(self, context):
        self.browser = context.browser
        connection = self.browser.new_browser_cdp_session()
        try:
            processes = connection.send('SystemInfo.getProcessInfo')['processInfo']
            matches = [item['id'] for item in processes if item['type'] == 'browser']
            if len(matches) != 1 or isinstance(matches[0], bool) or not isinstance(matches[0], (int, float)) \
                    or int(matches[0]) != matches[0] or not 0 < matches[0] < 2 ** 31:
                raise RuntimeError(text('browser.visibility_failed'))
            self.pid = int(matches[0])
        finally:
            connection.detach()

    def request(self, action):
        try:
            if not self.browser.is_connected():
                raise RuntimeError(text('review.authentication_closed'))
            helper = Path(__file__).with_name('browser_visibility.js')
            result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', str(helper), str(self.pid), action],
                                    capture_output=True, text=True, check=True, timeout=8)
            status = json.loads(result.stdout)
            if status.get('pid') != self.pid or type(status.get('hidden')) is not bool:
                raise ValueError('invalid_visibility_response')
            if action != 'status' and status['hidden'] != (action == 'hide'):
                raise ValueError('visibility_not_changed')
            return status
        except Exception as error:
            raise RuntimeError(text('browser.visibility_failed')) from error
