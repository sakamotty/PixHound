ObjC.import('AppKit');

function run(argv) {
  const pid = Number(argv[0]);
  const action = argv[1];
  if (!Number.isSafeInteger(pid) || pid <= 0 || !['status', 'hide', 'show'].includes(action)) {
    throw new Error('invalid_browser_visibility_request');
  }
  const app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(pid);
  if (!app || app.isNil() || app.terminated) throw new Error('browser_process_unavailable');
  if (ObjC.unwrap(app.bundleIdentifier) !== 'com.google.Chrome' ||
      ObjC.unwrap(app.executableURL.path) !== '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome') {
    throw new Error('browser_process_identity_mismatch');
  }
  if (action === 'hide') app.hide;
  if (action === 'show') {
    app.unhide;
    app.activateWithOptions($.NSApplicationActivateIgnoringOtherApps);
  }
  if (action !== 'status') {
    for (let attempt = 0; attempt < 25 && Boolean(app.hidden) !== (action === 'hide'); attempt++) {
      $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.02));
    }
    if (Boolean(app.hidden) !== (action === 'hide')) throw new Error('browser_visibility_change_failed');
  }
  return JSON.stringify({pid: Number(app.processIdentifier), hidden: Boolean(app.hidden)});
}
