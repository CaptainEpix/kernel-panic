"""Read the local native mutex trials produced by scripts/workload.py."""

import argparse
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def read_run(run_id):
    if not re.fullmatch(r"r[0-9a-f]{12}", run_id):
        raise ValueError(f"Invalid native workload run ID: {run_id!r}")
    directory = ROOT / "artifacts" / "workloads" / run_id
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    if result["workload_id"] not in {"mutex_no_inherit", "mutex_inherit"}:
        raise ValueError(f"{run_id} does not use a codelab mutex workload")
    rows = []
    for trial in result["trials"]:
        row = {"trial": trial["trial"], "run_id": trial["run_id"], "verdict": trial["status"],
               "validity": trial["execution_validity"], "cleanup_verified": result["cleanup_verified"]}
        if (trial["execution_validity"] == "VALID" and trial["native_execution"]
                and trial["target_identity"]["verified_qnx_8_0"] and result["cleanup_verified"]):
            trace = directory / f"trial-{trial['trial']:03d}" / "events.jsonl"
            events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line.strip()]
            attempt = next(event for event in events if event["event"] == "MUTEX_ATTEMPT"
                           and event["worker_id"] == "high_waiter")
            acquired = next(event for event in events if event["event"] == "MUTEX_ACQUIRED"
                            and event["worker_id"] == "high_waiter")
            sample = next(event for event in events if event["event"] == "SCHED_OBSERVED"
                          and event["worker_id"] == "low_holder" and event["t_ns"] >= attempt["t_ns"])
            completion = [event["worker_id"] for event in events if event["event"] == "CPU_COMPLETE"]
            row.update(attempt_to_acquire_ns=acquired["t_ns"] - attempt["t_ns"],
                       owner_configured_priority=sample["requested_priority"],
                       owner_sampled_priority=sample["actual_priority"], cpu_completion_order=completion)
        rows.append(row)
    return {"run_id": run_id, "workload": result["workload_id"], "trials": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", nargs="+", help="Run IDs printed by workload.py, in comparison order")
    args = parser.parse_args()
    try:
        print(json.dumps([read_run(run_id) for run_id in args.run_ids], indent=2))
    except (OSError, ValueError, KeyError, StopIteration) as error:
        parser.exit(2, f"Could not read complete local trial data: {error or 'a required event is missing'}\n")


if __name__ == "__main__":
    main()
