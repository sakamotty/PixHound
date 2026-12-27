#!/bin/bash
# Fetch, stage and embed the Python runtime that runs the engine.
#   scripts/python-runtime.sh fetch <arm64|x86_64>   download pinned files (network)
#   scripts/python-runtime.sh stage <arm64|x86_64>   build the signed runtime (offline once fetched)
#   scripts/python-runtime.sh embed                  Xcode build phase: copy it into the app
# Downloads and staged runtimes live in .build/python-runtime, never in the repository.
set -euo pipefail

task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_work="${IMAGE_COLLECTOR_RUNTIME_WORK:-$task_root/.build/python-runtime}"
task_downloads="$task_work/downloads"
# shellcheck source=python-runtime.env
source "$task_root/scripts/python-runtime.env"
task_pbs_url="https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_RUNTIME_RELEASE}"
task_app_name="$(sed -n 's/^APP_DISPLAY_NAME = //p' "$task_root/Configuration/Branding.xcconfig")"

fail() { printf 'python-runtime: %s\n' "$*" >&2; exit 1; }

pbs_triple() {
  case "$1" in
    arm64) echo aarch64-apple-darwin ;;
    x86_64) echo x86_64-apple-darwin ;;
    *) fail "unsupported architecture: $1 (use arm64 or x86_64)" ;;
  esac
}

archive_name() { echo "cpython-${PYTHON_RUNTIME_VERSION}+${PYTHON_RUNTIME_RELEASE}-$(pbs_triple "$1")-$2"; }

# Download one pinned file once and check it against its recorded hash.
download() {
  local name="$1" expected="$2" target="$task_downloads/$1"
  mkdir -p -- "$task_downloads"
  if [[ ! -f "$target" ]]; then
    curl --fail --location --silent --show-error --output "$target.partial" "${task_pbs_url}/${name//+/%2B}"
    mv -- "$target.partial" "$target"
  fi
  local actual
  actual="$(shasum -a 256 "$target" | cut -d' ' -f1)"
  if [[ "$actual" != "$expected" ]]; then
    rm -f -- "$target"
    fail "SHA256 mismatch for $name (expected $expected, got $actual)"
  fi
}

hash_for() { local name="$1_$2"; printf '%s' "${!name}"; }

# A runtime for this Mac runs pip and reads archives; it is never embedded.
host_python() {
  local arch tool="$task_work/host"
  arch="$(uname -m)"
  if [[ ! -x "$tool/python/bin/python3" ]]; then
    local name
    name="$(archive_name "$arch" install_only_stripped.tar.gz)"
    download "$name" "$(hash_for PYTHON_RUNTIME_SHA256 "$arch")"
    rm -rf -- "$tool"; mkdir -p -- "$tool"
    tar -xzf "$task_downloads/$name" -C "$tool"
  fi
  echo "$tool/python/bin/python3"
}

# True when every pinned wheel is already downloaded, so staging needs no network.
wheels_present() {
  local hash
  for hash in $(grep -o 'sha256:[0-9a-f]*' "$task_root/scripts/python-requirements-$1.txt" | cut -d: -f2); do
    [[ -d "$task_downloads/wheels-$1" ]] || return 1
    shasum -a 256 "$task_downloads/wheels-$1/"*.whl 2>/dev/null | grep -q "^$hash " || return 1
  done
}

fetch() {
  local arch="$1" python
  download "$(archive_name "$arch" install_only_stripped.tar.gz)" "$(hash_for PYTHON_RUNTIME_SHA256 "$arch")"
  download "$(archive_name "$arch" pgo+lto-full.tar.zst)" "$(hash_for PYTHON_RUNTIME_FULL_SHA256 "$arch")"
  python="$(host_python)"
  wheels_present "$arch" && return
  "$python" -I -m pip download --quiet --disable-pip-version-check --require-hashes --only-binary=:all: \
    --platform "macosx_14_0_${arch}" --python-version "${PYTHON_RUNTIME_VERSION%.*}" --implementation cp \
    --dest "$task_downloads/wheels-$arch" -r "$task_root/scripts/python-requirements-$arch.txt"
}

stamp_for() {
  { cat "$task_root/scripts/python-runtime.env" "$task_root/scripts/python-requirements-$1.txt" \
      "$task_root/scripts/python-runtime.sh" "$task_root/LICENSE"; echo "$task_app_name"; } | shasum -a 256 | cut -d' ' -f1
}

# Builds of the app may run at the same time; one at a time fills the shared work folder.
locked() {
  mkdir -p -- "$task_work"
  if [[ -z "${IMAGE_COLLECTOR_RUNTIME_LOCKED:-}" ]]; then
    IMAGE_COLLECTOR_RUNTIME_LOCKED=1 exec /usr/bin/lockf -k "$task_work/.lock" "$0" "$@"
  fi
}

stage() {
  local arch="$1" stamp target="$task_work/$1"
  stamp="$(stamp_for "$arch")"
  if [[ -f "$target/stamp" && "$(cat "$target/stamp")" == "$stamp" ]]; then return; fi
  fetch "$arch"
  local python short build
  python="$(host_python)"
  short="${PYTHON_RUNTIME_VERSION%.*}"
  # Build aside and replace the finished runtime only at the end.
  rm -rf -- "$task_work/stage-$arch."*
  build="$(mktemp -d "$task_work/stage-$arch.XXXXXX")"
  tar -xzf "$task_downloads/$(archive_name "$arch" install_only_stripped.tar.gz)" -C "$build"
  mv -- "$build/python" "$build/Python"
  local runtime="$build/Python" lib="$build/Python/lib/python$short"
  "$python" -I -m pip install --quiet --disable-pip-version-check --no-index --require-hashes --only-binary=:all: \
    --find-links "$task_downloads/wheels-$arch" --platform "macosx_14_0_${arch}" --python-version "$short" \
    --implementation cp --target "$lib/site-packages" -r "$task_root/scripts/python-requirements-$arch.txt"

  # Keep only what the engine needs. Tk, the test suite, pip and scripts with build paths go.
  rm -rf -- "$runtime/include" "$runtime/share" "$runtime/lib/pkgconfig" "$runtime/lib/"{tcl,tk,itcl,thread}* \
    "$runtime/lib/libtcl"* "$runtime/lib/libtk"* "$lib/"{test,idlelib,tkinter,turtledemo,ensurepip} \
    "$lib/config-$short-darwin" "$lib/lib-dynload/"{_tkinter,_test,_xxtestfuzz,xxsubtype,xxlimited}* \
    "$lib/site-packages/"pip* "$lib/site-packages/bin" "$lib/site-packages/PIL/"_imagingtk* \
    "$lib/site-packages/greenlet/tests"
  find "$runtime/bin" -mindepth 1 ! -name python3 ! -name "python$short" ! -name python -exec rm -f -- {} +
  find "$runtime" -name __pycache__ -type d -prune -exec rm -rf -- {} +
  find "$runtime" -name '*.pyc' -delete

  "$python" -I - "$task_root" "$build" "$task_downloads/$(archive_name "$arch" pgo+lto-full.tar.zst)" "$arch" "$task_app_name" <<'PY'
"""Collect license texts, sign every Mach-O file, and record what was built."""
import json, shutil, subprocess, sys, tarfile
from pathlib import Path
root, build, full, arch, app = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
runtime, licenses = build / 'Python', build / 'Licenses'
short = next((runtime / 'lib').glob('python3.*')).name
site = runtime / 'lib' / short / 'site-packages'
licenses.mkdir()
shutil.copy(root / 'LICENSE', licenses / 'LICENSE.txt')
components = [(app, 'MIT', 'LICENSE.txt')]
packages = {}

python = licenses / 'Python'
python.mkdir()
shutil.copy(runtime / 'lib' / short / 'LICENSE.txt', python / 'LICENSE.txt')
with tarfile.open(full, 'r:zst') as archive:
    for member in archive.getmembers():
        name = member.name
        if member.isfile() and (name.startswith('python/licenses/') or name == 'python/PYTHON.json'):
            data = archive.extractfile(member).read()
            target = python / ('python-build-standalone-PYTHON.json' if name.endswith('PYTHON.json')
                               else 'third-party/' + name.removeprefix('python/licenses/'))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
info = json.loads((python / 'python-build-standalone-PYTHON.json').read_text())
components.append(('CPython ' + info.get('python_version', ''), 'PSF-2.0', 'Python/LICENSE.txt'))
components.append(('Libraries built into CPython by python-build-standalone', 'see files', 'Python/third-party/'))

for meta in sorted(site.glob('*.dist-info')):
    fields = {}
    for line in (meta / 'METADATA').read_text(errors='replace').splitlines():
        if not line: break
        key, _, value = line.partition(': ')
        fields.setdefault(key, value)
    folder = licenses / f"{fields['Name']}-{fields['Version']}"
    for path in [*meta.glob('licenses/**/*'), *meta.glob('LICENSE*'), *meta.glob('AUTHORS*')]:
        if path.is_file():
            target = folder / path.relative_to(meta)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, target)
    packages[fields['Name']] = fields['Version']
    kind = fields.get('License-Expression') or fields.get('License') or 'see files'
    components.append((f"{fields['Name']} {fields['Version']}", kind.splitlines()[0], folder.name + '/'))
driver = site / 'playwright' / 'driver'
node = licenses / 'Playwright-driver'
node.mkdir()
for path in [driver / 'LICENSE', *(driver / 'package').glob('*LICENSE*'), driver / 'package' / 'NOTICE',
             driver / 'package' / 'ThirdPartyNotices.txt']:
    if path.is_file():
        shutil.copy(path, node / ('Node.js-LICENSE' if path == driver / 'LICENSE' else path.name))
components.append(('Node.js and Playwright driver (inside playwright)', 'see files', 'Playwright-driver/'))
(licenses / 'README.txt').write_text(
    f'Third-party software bundled with {app}. {app} itself is MIT licensed; every\n'
    'component below keeps its own license, whose full text is in the listed path.\n\n'
    + '\n'.join(f'{name}\t{kind}\t{path}' for name, kind, path in components) + '\n')

signed = 0
for path in sorted(p for p in runtime.rglob('*') if p.is_file() and not p.is_symlink()):
    with path.open('rb') as handle:
        magic = handle.read(4)
    if magic in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xce\xfa\xed\xfe'):
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none', str(path)],
                       check=True, capture_output=True)
        signed += 1
(runtime / 'embedded-runtime.json').write_text(json.dumps(
    {'python': info.get('python_version'), 'architecture': arch, 'packages': packages, 'signed_files': signed},
    indent=2) + '\n')
PY
  echo "$stamp" > "$build/Python/embedded-runtime.stamp"
  echo "$stamp" > "$build/stamp"
  rm -rf -- "$target"
  mv -- "$build" "$target"
}

embed() {
  : "${TARGET_BUILD_DIR:?run from Xcode}" "${UNLOCALIZED_RESOURCES_FOLDER_PATH:?run from Xcode}"
  local arch
  read -r -a task_archs <<< "${ARCHS:-}"
  [[ "${#task_archs[@]}" -eq 1 ]] || fail "build one architecture at a time (ARCHS=${ARCHS:-}); the embedded Python is per architecture. Use ARCHS=arm64 or ARCHS=x86_64."
  arch="${task_archs[0]}"
  stage "$arch"
  local resources="$TARGET_BUILD_DIR/$UNLOCALIZED_RESOURCES_FOLDER_PATH" stamp
  stamp="$(cat "$task_work/$arch/stamp")"
  if [[ -f "$resources/Python/embedded-runtime.stamp" && "$(cat "$resources/Python/embedded-runtime.stamp")" == "$stamp" && -d "$resources/Licenses" ]]; then
    return
  fi
  rm -rf -- "$resources/Python" "$resources/Licenses"
  ditto "$task_work/$arch/Python" "$resources/Python"
  ditto "$task_work/$arch/Licenses" "$resources/Licenses"
}

case "${1:-}" in
  host) locked "$@"; host_python ;;
  fetch) locked "$@"; fetch "${2:?architecture}" ;;
  stage) locked "$@"; stage "${2:?architecture}" ;;
  embed) locked "$@"; embed ;;
  *) fail "usage: $0 fetch|stage <arm64|x86_64> | embed" ;;
esac
