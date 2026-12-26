"""Hold a per-cache lock, check the runtime's packages, then run the bridge."""
import argparse
import fcntl
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import signal
import subprocess
import sys
from localization import text

PACKAGES = ("Pillow", "playwright")


def runtime_matches():
    """The embedded runtime records the versions it was built with; another Python only needs the packages."""
    try:
        record = json.loads((Path(sys.prefix) / "embedded-runtime.json").read_text())
        expected = record["packages"]
    except (OSError, ValueError, KeyError, TypeError):
        expected = {name: None for name in PACKAGES}
    try:
        installed = {name: version(name) for name in expected}
        return all(want is None or installed[name] == want for name, want in expected.items())
    except PackageNotFoundError:
        return False


def interpreter_flags():
    """Pass this interpreter's isolation on to the bridge."""
    flags = sys.flags
    return [flag for flag, enabled in (("-E", flags.ignore_environment), ("-s", flags.no_user_site),
                                       ("-B", flags.dont_write_bytecode)) if enabled]


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--cache", required=True, type=Path)
    options, arguments = parser.parse_known_args()
    lock = (options.cache / "runtime.lock").open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(text("runtime.already_running"), file=sys.stderr)
        return 2
    child = None
    cancelled = False

    def stop(signum, frame):
        nonlocal cancelled
        cancelled = True
        if child is not None and child.poll() is None:
            try:
                child.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    try:
        if not runtime_matches():
            print(text("runtime.packages_missing"), file=sys.stderr)
            return 2
        if cancelled:
            return 1
        command = [sys.executable, *interpreter_flags(), "-u", str(Path(__file__).with_name("bridge.py")),
                   "--cache", str(options.cache), *arguments]
        child = subprocess.Popen(command)
        if cancelled:
            # A stop that arrived while the bridge was starting is passed on now.
            child.send_signal(signal.SIGINT)
        result = child.wait()
        if cancelled and result == 0:
            return 1
        return result if result > 0 else (1 if result else 0)
    finally:
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
