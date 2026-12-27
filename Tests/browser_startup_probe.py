"""Opt-in startup timing probe; records only the dedicated browser's window visibility."""
import json
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ImageCollector/Resources/Engine'))
import browser_launch
from browser_visibility import BrowserVisibility


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=int, default=3)
    parser.add_argument('--baseline', action='store_true', help='Positive control: intentionally show the owned blank window')
    parser.add_argument('--pulse-ms', type=int, choices=[16, 33, 50], help='Self-authored short-window positive control')
    parser.add_argument('--windowless', action='store_true', help='Use the embedded browser prototype')
    options = parser.parse_args()
    if not 1 <= options.trials <= 100:
        parser.error('--trials must be between 1 and 100')
    if options.baseline and options.pulse_ms:
        parser.error('Choose either --baseline or --pulse-ms')
    if options.windowless and (options.baseline or options.pulse_ms):
        parser.error('--windowless is a separate browser measurement')
    if sys.platform != 'darwin':
        raise SystemExit('This probe requires macOS')
    from playwright import sync_api
    environment = {**os.environ, 'DEVELOPER_DIR': os.environ.get('DEVELOPER_DIR', '/Applications/Xcode.app/Contents/Developer')}
    with tempfile.TemporaryDirectory(prefix='ImageCollector-startup-probe-') as directory:
        work = Path(directory)
        observer = work / 'window-observer'
        subprocess.run(['/usr/bin/xcrun', 'swiftc', str(ROOT / 'Tests/BrowserStartupObserver.swift'), '-o', str(observer)],
                       env=environment, check=True, capture_output=True, text=True)
        pulse = work / 'pulse-window'
        if options.pulse_ms:
            subprocess.run(['/usr/bin/xcrun', 'swiftc', str(ROOT / 'Tests/StartupPulseWindow.swift'), '-o', str(pulse)],
                           env=environment, check=True, capture_output=True, text=True)
        reports = []
        with browser_launch.dedicated_chrome_launch(hidden=not options.baseline, windowless=options.windowless), sync_api.sync_playwright() as playwright:
            for index in range(options.trials):
                trial = work / str(index)
                trial.mkdir()
                monitor = subprocess.Popen([str(observer), str(trial)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                context = None
                pulse_process = None
                try:
                    deadline = time.monotonic() + 5
                    while not (trial / 'ready').exists():
                        if monitor.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError('Window observer did not become ready')
                        time.sleep(.01)
                    (trial / 'begin').write_text('begin')
                    if options.pulse_ms:
                        pulse_process = subprocess.Popen([str(pulse), str(trial), str(options.pulse_ms)],
                                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                        pulse_process.communicate(timeout=5)
                        assert pulse_process.returncode == 0
                        monitor.communicate(timeout=5)
                        assert monitor.returncode == 0
                        report = json.loads((trial / 'report.json').read_text())
                        report.update(json.loads((trial / 'pulse.json').read_text()))
                        report.update(trial=index + 1, pulse_ms=options.pulse_ms)
                        reports.append(report)
                        print(json.dumps(report, ensure_ascii=False), flush=True)
                        continue
                    context = playwright.chromium.launch_persistent_context(str(trial / 'profile'), channel='chrome',
                        headless=False, viewport={'width': 1440, 'height': 900}, args=['--mute-audio'])
                    visibility = BrowserVisibility(context) if options.baseline else context.visibility
                    (trial / 'pid').write_text(str(visibility.pid))
                    if options.baseline:
                        context.pages[0].wait_for_timeout(250)
                        visibility.request('hide')
                    context.pages[0].wait_for_timeout(250)
                    status = visibility.request('status')
                    assert status['hidden'] is True
                    (trial / 'done').write_text('done')
                    monitor.communicate(timeout=5)
                    assert monitor.returncode == 0
                    report = json.loads((trial / 'report.json').read_text())
                    report.update(trial=index + 1, native_hidden=status['hidden'], baseline=options.baseline)
                    if options.windowless:
                        report['native_windows'] = status['windows']
                        assert status['windows'] == 0
                        assert 'first_window_ms' not in report
                        assert report['browser_became_frontmost'] is False
                        assert report['original_focus_at_end'] is True
                    reports.append(report)
                    print(json.dumps(report, ensure_ascii=False), flush=True)
                    assert not report['window_list_unavailable'] and report['samples'] > 0
                    assert report['onscreen_samples'] > 0 if options.baseline else report['onscreen_samples'] == 0
                finally:
                    if pulse_process is not None and pulse_process.poll() is None:
                        pulse_process.terminate()
                        pulse_process.communicate(timeout=5)
                    if context is not None:
                        context.close()
                    if monitor.poll() is None:
                        monitor.terminate()
                        monitor.communicate(timeout=5)
        return reports


if __name__ == '__main__':
    main()
