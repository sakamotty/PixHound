"""Prepare preview events with the adapter's formatter, never Swift's C varargs."""
import argparse
import json
from pathlib import Path
import sys


def states(strings, timeout, attempts):
    result = []
    for stage in range(3):
        host = "photos.example.test" if stage == 2 else "slow.example.test"
        events = []
        if stage == 2:
            events.append({"event": "activity", "state": "host_skipped",
                           "message": strings["activity.host_skipped"],
                           "detail": strings["activity.host_skipped_detail"] % "slow.example.test"})
        events.append({"event": "activity", "state": "retrying" if stage == 1 else "downloading",
                       "message": strings["activity.retrying" if stage == 1 else "activity.downloading"],
                       "detail": strings["activity.download_detail"] % (host, attempts if stage == 1 else 1, attempts, timeout)})
        result.append([json.dumps(event, ensure_ascii=False) for event in events])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.engine))
    import image_download
    import localization
    args.output.mkdir(parents=True, exist_ok=True)
    for language in ("ja", "en"):
        payload = states(localization.load_strings(language), image_download.TIMEOUT_SECONDS, image_download.MAX_ATTEMPTS)
        (args.output / f"waiting-preview-{language}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
