#!/usr/bin/env python3
"""Copy each eval run's trace next to its results, so a failed grader can be explained.

The eval runner writes traces into temporary folders and deletes them unless it is run
with --keep-temp. Run with --keep-temp, then:

    python3 evals/save_traces.py evals/results/<run>/aggregate-result.json

Each trace lands in evals/results/<run>/traces/<case>-<arm>-<n>.jsonl (results/ is git-ignored).
"""
import json
import os
import shutil
import sys


def main(path):
    with open(path, encoding="utf-8") as f:
        result = json.load(f)
    out = os.path.join(os.path.dirname(os.path.abspath(path)), "traces")
    os.makedirs(out, exist_ok=True)
    saved = missing = 0
    for case in result.get("cases", []):
        for arm, runs in (case.get("arms") or {}).items():
            for n, run in enumerate(runs, 1):
                src = run.get("tracePath")
                if src and os.path.exists(src):
                    shutil.copy(src, os.path.join(out, f"{case['name']}-{arm}-{n}.jsonl"))
                    saved += 1
                else:
                    missing += 1
    print(f"saved {saved} trace(s) to {out}" + (f"; {missing} missing (run with --keep-temp)" if missing else ""))
    return 1 if missing and not saved else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
