#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_work="/private/tmp/ImageCollector-public-duplicate-review-check"
task_name="$(sed -n 's/^APP_DISPLAY_NAME = //p' "$task_root/Configuration/Branding.xcconfig")"
task_python="${IMAGE_COLLECTOR_TEST_PYTHON:-$task_root/build/${task_name}.app/Contents/Resources/Python/bin/python3}"
if [[ ! -x "$task_python" ]]; then
  printf 'Python for the fixture not found: %s\nRun ./scripts/build.sh first, or set IMAGE_COLLECTOR_TEST_PYTHON.\n' "$task_python" >&2
  exit 1
fi
task_derived="${IMAGE_COLLECTOR_UI_DERIVED_DATA:-${task_work}/UIBuild}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p -- "$task_work"
trap '/bin/rm -f -- "$task_work/enabled"' EXIT
# Reset only self-owned fixtures; never use a real photo folder or Chrome profile.
"$task_python" -B - "$task_root" "$task_work" "$task_python" <<'PY'
import json, shlex, shutil, subprocess, sys
from pathlib import Path
source, work, python = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
assert work == Path('/private/tmp/ImageCollector-public-duplicate-review-check') and not work.is_symlink()
for name in ('parent', 'cache'):
    directory = work / name
    if directory.exists(): shutil.rmtree(directory)
wrapper = work / 'fixture-python'
fixture = source / 'Tests/duplicate_review_fixture.py'
wrapper.write_text('''#!/bin/bash
set -euo pipefail
if [[ "$#" -ge 2 && "$1" == -u && "$2" == */bootstrap.py ]]; then
  task_engine="$(dirname -- "$2")"
  shift 2
  exec ''' + shlex.quote(python) + ' -B -u ' + shlex.quote(str(fixture)) + ''' "$task_engine" "$@"
fi
exec ''' + shlex.quote(python) + ''' "$@"
''')
wrapper.chmod(0o755)
settings = {'mode': 'general', 'query': '', 'engine': 'duckduckgo', 'count': -1,
            'maximumCandidates': 12, 'pageImages': 0, 'siblingPages': 0,
            'parentDirectory': str(work / 'parent'), 'openPreview': False}
subprocess.run(['/usr/bin/defaults', 'write', 'test.imagecollector.public.live', 'searchConfiguration', '-data', json.dumps(settings).encode().hex()], check=True)
subprocess.run(['/usr/bin/defaults', 'write', 'test.imagecollector.public.live', 'review.sidebarVisible', '-bool', 'true'], check=True)
subprocess.run(['/usr/bin/defaults', 'write', 'test.imagecollector.public.live', 'review.detailsVisible', '-bool', 'false'], check=True)
subprocess.run(['/usr/bin/defaults', 'write', 'test.imagecollector.public.live', 'review.detailsHeight', '-float', '105'], check=True)
subprocess.run(['/usr/bin/defaults', 'delete', 'test.imagecollector.public.live', 'searchHistory'], stderr=subprocess.DEVNULL)
subprocess.run(['/usr/bin/defaults', 'write', 'test.imagecollector.public.live', 'searchHistory.enabled', '-bool', 'true'], check=True)
PY
touch "$task_work/enabled"
# IMAGE_COLLECTOR_UI_LANGUAGE=en checks the English screens; the TEST_RUNNER_ prefix passes it to the test.
export TEST_RUNNER_IMAGE_COLLECTOR_UI_LANGUAGE="${IMAGE_COLLECTOR_UI_LANGUAGE:-ja}"
xcodebuild -project "$task_root/PixHound.xcodeproj" -scheme ImageCollectorUITests \
  -derivedDataPath "$task_derived" -destination "platform=macOS,arch=$(uname -m)" \
  -parallel-testing-enabled NO ONLY_ACTIVE_ARCH=YES APP_BUNDLE_IDENTIFIER=test.imagecollector.public.live \
  -only-testing:ImageCollectorUITests/LiveSearchTests/testDeterministicDuplicateReview "$@" test
