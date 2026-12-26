"""Opt-in startup timing probe; records only the dedicated browser's window visibility."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ImageCollector/Resources/Engine'))
import browser_launch


def main():
    if sys.platform != 'darwin':
        raise SystemExit('This probe requires macOS')
    from playwright import sync_api
    environment = {**os.environ, 'DEVELOPER_DIR': os.environ.get('DEVELOPER_DIR', '/Applications/Xcode.app/Contents/Developer')}
    with tempfile.TemporaryDirectory(prefix='ImageCollector-startup-probe-') as directory:
        work = Path(directory)
        observer = work / 'window-observer'
        subprocess.run(['/usr/bin/xcrun', 'swiftc', str(ROOT / 'Tests/BrowserStartupObserver.swift'), '-o', str(observer)],
                       env=environment, check=True, capture_output=True, text=True)
        reports = []
        with browser_launch.dedicated_chrome_launch(hidden=True), sync_api.sync_playwright() as playwright:
            for index in range(3):
                trial = work / str(index)
                trial.mkdir()
                monitor = subprocess.Popen([str(observer), str(trial)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                context = None
                try:
                    deadline = time.monotonic() + 5
                    while not (trial / 'ready').exists():
                        if monitor.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError('Window observer did not become ready')
                        time.sleep(.01)
                    (trial / 'begin').write_text('begin')
                    context = playwright.chromium.launch_persistent_context(str(trial / 'profile'), channel='chrome',
                        headless=False, viewport={'width': 1440, 'height': 900}, args=['--mute-audio'])
                    (trial / 'pid').write_text(str(context.pid))
                    context.pages[0].wait_for_timeout(250)
                    status = context.visibility.request('status')
                    assert status['hidden'] is True
                    (trial / 'done').write_text('done')
                    monitor.communicate(timeout=5)
                    assert monitor.returncode == 0
                    report = json.loads((trial / 'report.json').read_text())
                    report.update(trial=index + 1, native_hidden=status['hidden'])
                    reports.append(report)
                    print(json.dumps(report, ensure_ascii=False), flush=True)
                finally:
                    if context is not None:
                        context.close()
                    if monitor.poll() is None:
                        monitor.terminate()
                        monitor.communicate(timeout=5)
        return reports


if __name__ == '__main__':
    main()
