"""Export the allowlisted recorded viewer for a static web server."""

import argparse
import json
from pathlib import Path

try:
    from . import recorded_demo
except ImportError:
    import recorded_demo


def fields(record, *names):
    return {name: record[name] for name in names if name in record}


def playback_capture(row):
    capture = row["capture"]
    result = capture["result"]
    cases = []
    for case in result["evaluation_cases"]:
        trials = []
        for trial in case["trials"]:
            playback = fields(trial, "run_id", "native_execution", "execution_validity", "status",
                              "cleanup_verified", "native_output", "worker_events")
            playback["target_identity"] = fields(trial["target_identity"], "sysname", "release",
                                                  "verified_qnx_8_0")
            trials.append(playback)
        cases.append({**fields(case, "case_id", "title"), "trials": trials})
    return {
        "title": row["title"],
        "capture": {
            **fields(capture, "recording_id", "provenance", "recording", "campaign_credit"),
            "result": {
                **fields(result, "evaluation_scope", "overall_result", "cleanup_verified", "cancelled"),
                "evaluation_cases": cases,
            },
        },
    }


def export_viewer(destination):
    recordings = recorded_demo.curated_recordings()
    if not recordings:
        raise ValueError("No verified curated recordings were found. Use the complete source tree.")
    assets = {("index.html" if route == "/" else name): recorded_demo.frontend.WEB_ROOT / name
              for route, (name, _) in recorded_demo.ASSETS.items()}
    entries = {name: source.read_bytes() for name, source in assets.items()}
    entries["recordings.json"] = (json.dumps(
        {"recordings": [playback_capture(row) for row in recordings]},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ) + "\n").encode("utf-8")
    if destination.is_symlink() or (destination.exists() and (
        not destination.is_dir() or any(entry.name not in entries or entry.is_symlink()
                                        or not entry.is_file() for entry in destination.iterdir())
    )):
        raise ValueError("Use a new directory or an existing preview export directory.")
    destination.mkdir(parents=True, exist_ok=True)
    for name, body in entries.items():
        (destination / name).write_bytes(body)
    return len(recordings)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        count = export_viewer(args.destination)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Export failed: {error}\n")
    print(f"Exported {count} verified historical QNX recordings to {args.destination}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
