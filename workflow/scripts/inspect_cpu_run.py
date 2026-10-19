#!/usr/bin/env python3
"""Read a CPU campaign's trace, publications, task logs, and Slurm accounting.

Run on the cluster from the campaign directory. No jobs are submitted, cancelled,
or modified. Only --outdir is written. Published files are inventoried, not parsed.
"""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import getpass
import json
from pathlib import Path
import re
import shutil
import subprocess


def rows(path):
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def summarize(trace, expected):
    by_chain = defaultdict(list)
    for row in trace:
        match = re.fullmatch(r"AF3_DATA_PIPELINE \((.+)\)", row.get("name", ""))
        if match:
            by_chain[match[1]].append(row)
    attempts = [row for group in by_chain.values() for row in group]
    successful = {
        chain for chain, group in by_chain.items()
        if any(r.get("status") in {"COMPLETED", "CACHED"}
               and r.get("exit") == "0" for r in group)
    }
    return {
        "expected_chains": len(expected),
        "trace_attempt_records": len(attempts),
        "trace_attempt_statuses": dict(Counter(r.get("status", "") for r in attempts)),
        "unique_chains_in_trace": len(by_chain),
        "unique_successful_chains_in_trace": len(successful),
        "chains_with_multiple_trace_attempts": sum(len(g) > 1 for g in by_chain.values()),
        "expected_chains_without_trace_success": len(expected - successful),
        "expected_chains_absent_from_trace": len(expected - by_chain.keys()),
        "note": "Trace can omit submitted/aborted jobs. Publications may include earlier runs.",
    }, by_chain, successful


def command(args, output):
    if not shutil.which(args[0]):
        output.write_text(f"Unavailable: {args[0]}\n")
        return
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=90)
        output.write_text(result.stdout)
        if result.returncode or result.stderr:
            output.with_suffix(output.suffix + ".stderr").write_text(result.stderr)
    except (OSError, subprocess.TimeoutExpired) as error:
        # The accounting reader still needs an output file when a query fails.
        output.write_text("")
        output.with_suffix(output.suffix + ".stderr").write_text(str(error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--trace", default="results/af3_split_full/nextflow_cpu_trace.txt")
    parser.add_argument("--manifest", default="workflow/manifests/m029_pairs_split_full.tsv")
    parser.add_argument("--work", default="work_split_cpu_full")
    parser.add_argument("--precomputed", default="results/af3_split_full/precomputed")
    parser.add_argument("--driver-job", default="21799307")
    parser.add_argument("--nextflow-log", help="Execution log; defaults to the trace's matching report-prefix log or .nextflow.log")
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    args.outdir.mkdir(parents=True, exist_ok=False)
    out = args.outdir.resolve()
    # Snapshot the trace before reading it; leave original reports untouched.
    shutil.copy2(root / args.trace, out / "trace.tsv")
    trace = rows(out / "trace.tsv")
    expected = set()
    for row in rows(root / args.manifest):
        expected.update((row["viral_id"], row["human_id"]))
    summary, by_chain, successful = summarize(trace, expected)
    published = set()
    directory = root / args.precomputed
    for path in directory.glob("*_data.json"):
        if path.is_file() and path.stat().st_size:
            published.add(path.name[:-len("_data.json")])
    for path in directory.glob("*/*_data.json"):
        if path.is_file() and path.stat().st_size:
            published.add(path.name[:-len("_data.json")])
    summary.update({
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "expected_chains_with_nonempty_published_files": len(expected & published),
        "expected_chains_without_published_files": len(expected - published),
        "trace_successes_without_published_files": len(successful - published),
        "expected_published_chains_without_trace_success": len((expected & published) - successful),
        "publication_note": "Filename/size inventory only; does not validate JSON or establish cache reuse.",
    })
    (out / "missing_publications.txt").write_text("".join(c + "\n" for c in sorted(expected - published)))
    logs = []
    job_ids = {r["native_id"] for r in trace if r.get("native_id", "").isdigit()}
    # The execution log also records jobs which never reached the trace.
    if args.nextflow_log:
        log_path = root / args.nextflow_log
    else:
        # New launchers write distinct execution logs for independent runs.
        trace_path = root / args.trace
        matching = trace_path.with_name(trace_path.name.removesuffix("_trace.txt") + ".log")
        log_path = matching if matching.is_file() else root / ".nextflow.log"
    if log_path.is_file():
        log = log_path.read_text(errors="replace")
        job_ids.update(re.findall(r"\bjobId:\s*(\d+)", log))
        shutil.copy2(log_path, out / "nextflow.log")
    failed = []
    for chain, group in sorted(by_chain.items()):
        for row in group:
            if row.get("status") in {"COMPLETED", "CACHED"} and row.get("exit") == "0":
                continue
            failed.append(row)
            task_hash = row.get("hash", "")
            if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]+", task_hash):
                continue
            for task in sorted((root / args.work).glob(task_hash + "*")):
                logs.append(f"\n=== {chain}: {task} ===\n")
                for name in (".command.run", ".command.err", ".command.log", ".exitcode"):
                    path = task / name
                    if path.is_file():
                        text = path.read_text(errors="replace")
                        if name == ".command.run":
                            text = "\n".join(l for l in text.splitlines() if l.startswith("#SBATCH"))
                        else:
                            text = "\n".join(text.splitlines()[-100:])
                        logs.append(f"--- {name} ---\n{text}\n")
    (out / "failed_task_logs.txt").write_text("".join(logs))
    with (out / "unsuccessful_attempts.tsv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(trace[0]) if trace else ["name"], delimiter="\t")
        writer.writeheader()
        writer.writerows(failed)
    command(["squeue", "-u", getpass.getuser(), "-o", "%i|%j|%T|%M|%R"], out / "squeue.txt")
    command(["scontrol", "show", "partition", "htc"], out / "partition.txt")
    job_ids.add(args.driver_job)
    fields = "JobID,JobName%100,State%40,ExitCode,AllocCPUS,Elapsed,Timelimit,ReqMem,MaxRSS,NodeList,Submit"
    # Bounded batches avoid oversized command lines and retain .batch/.extern rows.
    ids = sorted(job_ids, key=int)
    accounting = []
    for start in range(0, len(ids), 500):
        part = out / f"accounting_{start // 500:03d}.psv"
        command(["sacct", "-P", "--units=K", "-j", ",".join(ids[start:start + 500]),
                 "--format=" + fields], part)
        text = part.read_text()
        if text.startswith("JobID|"):
            accounting.extend(csv.DictReader(text.splitlines(), delimiter="|"))
    summary["slurm_top_level_states"] = dict(Counter(
        r["State"] for r in accounting if "." not in r["JobID"] and r["JobID"] != args.driver_job))
    summary["slurm_oom_job_or_step_ids"] = [r["JobID"] for r in accounting if "OUT_OF_MEMORY" in r["State"]]
    summary["slurm_accounting_note"] = "Only discovered job IDs; check accounting_*.stderr for query failures."
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"\nDiagnostic files: {out}")


if __name__ == "__main__":
    main()
