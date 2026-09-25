#!/usr/bin/env python3
"""Inspect recent failed Nextflow task work directories."""

import argparse
from pathlib import Path


TIMEOUT_HINTS = (
    "TIMEOUT",
    "CANCELLED",
    "DUE TO TIME LIMIT",
    "TIME LIMIT",
    "DUE TO JOB TIME LIMIT",
    "OUT_OF_MEMORY",
    "oom-kill",
)


def read_text(path, limit=12000):
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    if len(text) > limit:
        return text[-limit:]
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", default="work", help="Nextflow work directory")
    parser.add_argument("--limit", type=int, default=20, help="Maximum failed tasks to show")
    args = parser.parse_args()

    work = Path(args.work)
    failures = []
    for exitcode in work.glob("**/.exitcode"):
        code = read_text(exitcode, limit=100).strip()
        if code and code != "0":
            task_dir = exitcode.parent
            mtime = exitcode.stat().st_mtime
            err = read_text(task_dir / ".command.err")
            log = read_text(task_dir / ".command.log")
            out = read_text(task_dir / ".command.out")
            combined = "\n".join([err, log, out]).upper()
            timeout_like = any(hint in combined for hint in TIMEOUT_HINTS) or code in {"124", "137", "143"}
            failures.append((mtime, task_dir, code, timeout_like, err, out))

    failures.sort(reverse=True)
    if not failures:
        print(f"No failed tasks found under {work}")
        return

    for _, task_dir, code, timeout_like, err, out in failures[: args.limit]:
        print("=" * 80)
        print(f"task_dir: {task_dir}")
        print(f"exitcode: {code}")
        print(f"timeout_like: {timeout_like}")
        if err.strip():
            print("--- .command.err tail ---")
            print("\n".join(err.splitlines()[-80:]))
        if out.strip():
            print("--- .command.out tail ---")
            print("\n".join(out.splitlines()[-40:]))


if __name__ == "__main__":
    main()
