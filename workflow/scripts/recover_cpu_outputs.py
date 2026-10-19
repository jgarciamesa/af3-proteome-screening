#!/usr/bin/env python3
"""Validate interrupted CPU outputs; optionally publish them without overwriting.

Use a saved Nextflow --trace to discover exit-zero interrupted tasks, or pass
an existing --candidates inventory. --validation-failures instead targets exit-1
tasks with log evidence that AF3 completed before our identity validator failed.
The default only writes an audit TSV.
--publish explicitly enables publication of valid outputs.
This does not edit Nextflow's cache or mark tasks as successful in its database.
"""

import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
import csv
import errno
import json
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "af3_split"))
from validate_precomputed import validate


class Progress:
    """Dependency-free terminal bar, with readable periodic lines in job logs."""

    def __init__(self, label, total, enabled=True):
        self.label, self.total, self.done = label, total, 0
        self.enabled = enabled
        self.started = time.monotonic()
        self.updated = -float("inf")
        self.terminal = sys.stderr.isatty()
        self.render(force=True)
        if self.enabled and self.terminal and not self.total:
            print(file=sys.stderr, flush=True)

    def render(self, force=False):
        if not self.enabled:
            return
        now = time.monotonic()
        if not force and now - self.updated < (0.5 if self.terminal else 5):
            return
        elapsed = now - self.started
        fraction = self.done / self.total if self.total else 1
        eta = elapsed * (self.total - self.done) / self.done if self.done else None
        bar = "#" * int(24 * fraction) + "-" * (24 - int(24 * fraction))
        eta_text = f"{eta / 60:.1f} min" if eta is not None else "estimating"
        line = (f"{self.label} [{bar}] {self.done}/{self.total} "
                f"({100 * fraction:.1f}%) elapsed {elapsed / 60:.1f} min, ETA {eta_text}")
        print(("\r" if self.terminal else "") + line + ("\033[K" if self.terminal else ""),
              end="" if self.terminal else "\n", file=sys.stderr, flush=True)
        self.updated = now

    def advance(self):
        self.done += 1
        self.render(force=self.done == self.total)
        if self.enabled and self.terminal and self.done == self.total:
            print(file=sys.stderr, flush=True)


def parallel_results(function, items, workers, progress):
    """Bound in-flight JSON loads; write audits and publish only in the parent."""
    if workers == 1:
        for item in items:
            yield function(item)
            progress.advance()
        return
    # Spawn rather than fork: workers do not inherit large parsed JSON objects.
    with ProcessPoolExecutor(max_workers=workers,
                             mp_context=multiprocessing.get_context("spawn")) as pool:
        remaining = iter(items)
        pending = set()
        for _ in range(workers):
            try:
                pending.add(pool.submit(function, next(remaining)))
            except StopIteration:
                break
        while pending:
            finished, pending = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
            progress.render()
            for future in finished:
                yield future.result()
                progress.advance()
                try:
                    pending.add(pool.submit(function, next(remaining)))
                except StopIteration:
                    pass


def file_signature(data, source):
    """Detect changed/replaced files before reusing a validation in this run."""
    signature = []
    for path in (data, source):
        stat = Path(path).stat()
        signature.append((stat.st_dev, stat.st_ino, stat.st_size,
                          stat.st_mtime_ns, stat.st_ctime_ns))
    return tuple(signature)


def validate_stable(data, source, normalization_audit=None):
    before = file_signature(data, source)
    validate(data, source, normalization_audit=normalization_audit)
    if before != file_signature(data, source):
        raise ValueError(f"Files changed during validation: {data}")
    return before


def validation_failure_evidence(directory, chain):
    """Require AF3 completion followed by our exact old identity-check error."""
    if (directory / ".exitcode").read_text().strip() != "1":
        return False
    text = (directory / ".command.log").read_text(errors="replace")
    completed = f"Done processing fold input {chain}."
    failed = f"ValueError: {chain}/{chain}_data.json: protein identity differs from input"
    return completed in text and failed in text and text.rfind(failed) > text.rfind(completed)


def candidates_from_trace(trace, work, show_progress=False, validation_failures=False):
    """Discover unique interrupted task directories without a local inventory.

    Eligibility (exit zero, or narrowly identified validator failure) only makes
    a candidate. recover() validates the JSON against its original input.
    """
    work = work.resolve()
    if not work.is_dir():
        raise ValueError(f"Work directory is missing: {work}")
    with trace.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        required = {"name", "hash", "native_id", "status", "exit"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Trace requires columns: {', '.join(sorted(required))}")
        records = list(reader)
    candidates, seen = [], set()
    progress = Progress("Discovering tasks", len(records), show_progress)
    for row in records:
        progress.advance()
        match = re.fullmatch(r"AF3_DATA_PIPELINE \(([A-Za-z0-9_.-]+)\)", row["name"])
        if not match or (row["status"] in {"COMPLETED", "CACHED"} and row["exit"] == "0"):
            continue
        task_hash = row["hash"]
        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]+", task_hash):
            continue
        matches = sorted(path for path in work.glob(task_hash + "*") if path.is_dir())
        if len(matches) > 1:
            raise ValueError(f"Ambiguous task hash {task_hash}: multiple work directories")
        if not matches or matches[0] in seen:
            continue
        directory = matches[0]
        try:
            if validation_failures:
                if (row["status"] != "FAILED" or row["exit"] != "1"
                        or not validation_failure_evidence(directory, match[1])):
                    continue
            elif (directory / ".exitcode").read_text().strip() != "0":
                continue
        except OSError:
            continue
        seen.add(directory)
        candidates.append({"chain": match[1], "native_id": row["native_id"],
                           "workdir": str(directory)})
    return candidates


def publish_exclusive(source, destination):
    """Prefer a hard link; use exclusive copy across filesystems/without links."""
    try:
        os.link(source, destination)
    except OSError as error:
        if error.errno not in {errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP}:
            raise
        # Never truncate an existing result. Remove incomplete copies on error.
        with destination.open("xb") as handle:
            try:
                with source.open("rb") as incoming:
                    shutil.copyfileobj(incoming, handle)
            except BaseException:
                destination.unlink()
                raise


def manifest_inputs(path):
    """Read original chain input locations relative to the launch directory."""
    inputs = {}
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        required = {"viral_id", "human_id", "viral_json", "human_json"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("Input manifest requires viral_id, human_id, viral_json, human_json")
        for row in reader:
            for kind in ("viral", "human"):
                chain, value = row[f"{kind}_id"], row[f"{kind}_json"]
                if not chain or not value:
                    raise ValueError("Input manifest has an empty chain ID or JSON path")
                source = str(Path(value).absolute())
                if chain in inputs and inputs[chain] != source:
                    raise ValueError(f"Conflicting input paths for chain {chain}")
                inputs[chain] = source
    return inputs


def recover(row, published_dir, publish=False, validation_failures=False):
    result = {"chain": row["chain"], "native_id": row["native_id"],
              "workdir": row["workdir"], "data": "", "status": "", "error": "",
              "normalizations": "", "input": ""}
    try:
        chain = row["chain"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", chain) or chain in {".", ".."}:
            raise ValueError("Unsafe chain ID")
        work = Path(row["workdir"])
        if not work.is_absolute():
            raise ValueError("Expected an absolute Phoenix work directory")
        if validation_failures:
            if not validation_failure_evidence(work, chain):
                raise ValueError("Task lacks evidence of completed AF3 followed by identity-validator failure")
        elif (work / ".exitcode").read_text().strip() != "0":
            raise ValueError("Task does not have exit code zero on disk")
        source = work / f"{chain}.json"
        if not source.is_file() and row.get("input"):
            source = Path(row["input"])
        result["input"] = str(source)
        if not source.is_file():
            raise FileNotFoundError(
                f"Original input JSON is missing or unreadable: {source}. "
                "Use --input-manifest with the unchanged original manifest if the staged input is absent."
            )
        if json.loads(source.read_text()).get("name") != chain:
            raise ValueError("Original input name differs from candidate chain")
        destination = published_dir / f"{chain}_data.json"
        legacy = published_dir / chain / f"{chain}_data.json"
        existing = next((p for p in (destination, legacy) if p.exists()), None)
        normalizations = []
        if existing is not None:
            signature = validate_stable(existing, source, normalizations)
            result.update(data=str(existing), status="already_published_valid", _signature=signature)
        else:
            data = work / f"{chain}_data.json"
            if validation_failures and not data.is_file():
                data = work / chain / f"{chain}_data.json"
            if validation_failures and not data.is_file():
                raise FileNotFoundError(
                    f"Completed JSON is absent from persistent work: {work}. "
                    "It may have remained in node scratch; changing validation cannot recover a deleted file."
                )
            signature = validate_stable(data, source, normalizations)
            result.update(data=str(data), status="validated_candidate", _signature=signature)
            if publish:
                published_dir.mkdir(parents=True, exist_ok=True)
                publish_exclusive(data, destination)
                result.update(data=str(destination), status="published",
                              _signature=file_signature(destination, source))
        result["normalizations"] = ";".join(normalizations)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result.update(status="unavailable_or_invalid", error=str(error))
    return result


def recover_task(payload):
    row, published_dir, validation_failures = payload
    return row, recover(row, published_dir, publish=False, validation_failures=validation_failures)


def finish_publication(row, result, precomputed, verified):
    """Serialize publication so duplicate candidates cannot race each other."""
    source = Path(result["input"])
    destination = precomputed / f"{row['chain']}_data.json"
    try:
        if destination.exists():
            # Audit the file actually kept, which may differ from this attempt's
            # candidate. Normalized outputs must not be rewritten to the source.
            normalizations = []
            signature = validate_stable(destination, source, normalizations)
            result["normalizations"] = ";".join(normalizations)
            result.update(data=str(destination), status="already_published_valid", _signature=signature)
        else:
            data = Path(result["data"])
            if file_signature(data, source) != result["_signature"]:
                raise ValueError(f"Files changed before publication: {data}")
            precomputed.mkdir(parents=True, exist_ok=True)
            publish_exclusive(data, destination)
            result.update(data=str(destination), status="published",
                          _signature=file_signature(destination, source))
    except (OSError, ValueError) as error:
        result.update(status="unavailable_or_invalid", error=str(error))
        result.pop("_signature", None)
    return result


def check_publication(payload):
    chain, source, precomputed, verified_signature = payload
    flat = precomputed / f"{chain}_data.json"
    legacy = precomputed / chain / f"{chain}_data.json"
    data = flat if flat.exists() else legacy
    result = {"chain": chain, "input": source, "data": str(data), "status": "", "error": ""}
    try:
        # Missing publications need work; avoid loading thousands of inputs for them.
        if not data.is_file():
            raise FileNotFoundError(f"Missing published data: {data}")
        if json.loads(Path(source).read_text()).get("name") != chain:
            raise ValueError("Input name differs from manifest chain")
        if verified_signature is None or file_signature(data, source) != verified_signature:
            validate_stable(data, source)
        result["status"] = "validated_published"
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result.update(status="needs_work", error=str(error))
    return result


def remaining_manifest(manifest, precomputed, remaining, audit, workers=1,
                       show_progress=False, verified=None):
    """Exclude a pair only when both published monomers validate against inputs.

    Keep the original input path strings so completed tasks can still match the
    original Nextflow cache. No Nextflow database records are fabricated.
    """
    with manifest.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fields = reader.fieldnames
        pairs = list(reader)
    if not pairs:
        raise ValueError("Original manifest is empty")
    sources = {}
    for row in pairs:
        for kind in ("viral", "human"):
            chain, source = row[f"{kind}_id"], row[f"{kind}_json"]
            if chain in sources and sources[chain] != source:
                raise ValueError(f"Conflicting input paths for {chain}")
            sources[chain] = source
    valid = set()
    verified = verified or {}
    tasks = [(chain, source, precomputed, verified.get(chain)) for chain, source in sorted(sources.items())]
    progress = Progress("Checking publications", len(tasks), show_progress)
    # Stream the audit during validation so a slow phase no longer looks idle.
    with audit.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["chain", "input", "data", "status", "error"], delimiter="\t")
        writer.writeheader()
        for result in parallel_results(check_publication, tasks, workers, progress):
            if result["status"] == "validated_published":
                valid.add(result["chain"])
            writer.writerow(result)
            handle.flush()
    pending = [r for r in pairs if r["viral_id"] not in valid or r["human_id"] not in valid]
    with remaining.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(pending)
    return {"validated_published_chains": len(valid), "chains_needing_work": len(sources) - len(valid),
            "remaining_manifest_rows": len(pending)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--candidates", type=Path, help="Previously generated candidate inventory TSV")
    inputs.add_argument("--trace", type=Path, help="Saved Nextflow trace from the interrupted campaign")
    parser.add_argument("--work", type=Path, default=Path("work_split_cpu_full"),
                        help="Original work directory, used with --trace")
    parser.add_argument("--precomputed", type=Path,
                        default=Path("results/af3_split_full/precomputed"))
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--validation-failures", action="store_true",
                        help="Recover exit-1 tasks with logs proving AF3 finished before our identity check failed")
    parser.add_argument("--workers", type=int, default=1,
                        help="Validation processes (default: 1); reserve one allocated CPU for coordination")
    parser.add_argument("--no-progress", action="store_true", help="Disable progress bars and periodic log updates")
    parser.add_argument("--manifest", type=Path, help="Original pair manifest; paths are relative to the campaign launch directory")
    parser.add_argument("--input-manifest", type=Path,
                        help="Unchanged original manifest supplying input JSONs when staged task inputs are absent")
    parser.add_argument("--remaining-manifest", type=Path)
    parser.add_argument("--publication-audit", type=Path)
    args = parser.parse_args()
    budgets = []
    if os.environ.get("SLURM_CPUS_PER_TASK"):
        try:
            budgets.append(int(os.environ["SLURM_CPUS_PER_TASK"]))
        except ValueError:
            parser.error("SLURM_CPUS_PER_TASK must be an integer")
    if hasattr(os, "sched_getaffinity"):
        budgets.append(len(os.sched_getaffinity(0)))
    budgets.append(os.cpu_count() or 1)
    cpu_budget = max(1, min(budgets))
    worker_limit = max(1, cpu_budget - 1)
    if not 1 <= args.workers <= worker_limit:
        parser.error(f"--workers must be between 1 and {worker_limit} for {cpu_budget} available CPUs "
                     "(one CPU reserved for coordination when using multiprocessing)")
    manifest_args = (args.manifest, args.remaining_manifest, args.publication_audit)
    if any(manifest_args) and not all(manifest_args):
        parser.error("Use --manifest, --remaining-manifest, and --publication-audit together")
    outputs = [args.audit] + ([args.remaining_manifest, args.publication_audit] if args.manifest else [])
    if len(set(p.resolve() for p in outputs)) != len(outputs) or any(p.exists() for p in outputs):
        parser.error("Audit and manifest output paths must be distinct and must not already exist")
    if args.manifest and args.remaining_manifest.resolve() == args.manifest.resolve():
        parser.error("The remaining manifest must not replace the original manifest")
    try:
        if args.trace:
            candidates = candidates_from_trace(args.trace, args.work, not args.no_progress,
                                               validation_failures=args.validation_failures)
            kind = "identity-validation-failed" if args.validation_failures else "exit-zero interrupted"
            print(f"Discovered {len(candidates)} unique {kind} task candidates "
                  f"across {len({r['chain'] for r in candidates})} chains.", flush=True)
            if args.validation_failures and not candidates:
                raise ValueError("No identity-validation-failed tasks found; check the trace, work directory, "
                                 "and retained .command.log/.exitcode files")
        else:
            with args.candidates.open(newline="") as handle:
                reader = csv.DictReader(handle, delimiter="\t")
                if not {"chain", "native_id", "workdir"}.issubset(reader.fieldnames or []):
                    raise ValueError("Candidate inventory requires chain, native_id, and workdir columns")
                candidates = list(reader)
        input_manifest = args.input_manifest or args.manifest
        if input_manifest:
            sources = manifest_inputs(input_manifest)
            for row in candidates:
                if row["chain"] not in sources:
                    raise ValueError(f"Candidate chain {row['chain']} is absent from input manifest")
                row["input"] = sources[row["chain"]]
    except (OSError, ValueError) as error:
        parser.error(f"Cannot read recovery inputs: {error}")
    candidates = list({(r["chain"], str(Path(r["workdir"]).resolve())): r for r in candidates}.values())
    print(f"Validation workers: {args.workers}; available CPUs: {cpu_budget}", flush=True)
    fields = ["chain", "native_id", "workdir", "input", "data", "status", "error", "normalizations"]
    counts = Counter()
    valid_chains = set()
    verified = {}
    progress = Progress("Recovering outputs", len(candidates), not args.no_progress)
    # Refuse to replace an earlier audit. Flush each row so interrupted checks
    # retain useful evidence; campaign inputs/work/cache are never modified.
    with args.audit.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        tasks = [(row, args.precomputed, args.validation_failures) for row in candidates]
        for row, result in parallel_results(recover_task, tasks, args.workers, progress):
            if args.publish and result["status"] == "validated_candidate":
                result = finish_publication(row, result, args.precomputed, verified)
            signature = result.pop("_signature", None)
            if signature is not None and result["status"] in {"published", "already_published_valid"}:
                verified[row["chain"]] = signature
            writer.writerow(result)
            handle.flush()
            counts[result["status"]] += 1
            if result["status"] in {"published", "already_published_valid", "validated_candidate"}:
                valid_chains.add(result["chain"])
    print(json.dumps(dict(counts), indent=2), flush=True)
    print(f"Unique chains with valid outputs: {len(valid_chains)} "
          f"of {len({r['chain'] for r in candidates})} candidate chains.", flush=True)
    print(f"Audit: {args.audit.resolve()}", flush=True)
    if args.manifest:
        summary = remaining_manifest(args.manifest, args.precomputed,
                                     args.remaining_manifest, args.publication_audit,
                                     workers=args.workers, show_progress=not args.no_progress,
                                     verified=verified)
        print(json.dumps(summary, indent=2))
        print(f"Remaining manifest: {args.remaining_manifest.resolve()}")
        if not args.publish:
            print("Dry run: remaining manifest reflects existing publications; candidates were not published.")
    if counts["unavailable_or_invalid"] and (
        not args.validation_failures or len(valid_chains) < len({r["chain"] for r in candidates})
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
