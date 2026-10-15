#!/usr/bin/env python3
"""Validate interrupted CPU outputs; optionally publish them without overwriting.

Use salvage_candidates.tsv from the Phoenix failure review. The default only
writes an audit TSV. --publish explicitly enables publication of valid outputs.
This does not edit Nextflow's cache or mark tasks as successful in its database.
"""

import argparse
from collections import Counter
import csv
import errno
import json
import os
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "af3_split"))
from validate_precomputed import validate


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


def recover(row, published_dir, publish=False):
    result = {"chain": row["chain"], "native_id": row["native_id"],
              "workdir": row["workdir"], "data": "", "status": "", "error": ""}
    try:
        chain = row["chain"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", chain) or chain in {".", ".."}:
            raise ValueError("Unsafe chain ID")
        work = Path(row["workdir"])
        if not work.is_absolute():
            raise ValueError("Expected an absolute Phoenix work directory")
        if (work / ".exitcode").read_text().strip() != "0":
            raise ValueError("Task does not have exit code zero on disk")
        source = work / f"{chain}.json"
        if json.loads(source.read_text()).get("name") != chain:
            raise ValueError("Original input name differs from candidate chain")
        destination = published_dir / f"{chain}_data.json"
        legacy = published_dir / chain / f"{chain}_data.json"
        existing = next((p for p in (destination, legacy) if p.exists()), None)
        if existing is not None:
            validate(existing, source)
            result.update(data=str(existing), status="already_published_valid")
        else:
            data = work / f"{chain}_data.json"
            validate(data, source)
            result.update(data=str(data), status="validated_candidate")
            if publish:
                published_dir.mkdir(parents=True, exist_ok=True)
                publish_exclusive(data, destination)
                result.update(data=str(destination), status="published")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result.update(status="unavailable_or_invalid", error=str(error))
    return result


def remaining_manifest(manifest, precomputed, remaining, audit):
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
    checks = []
    valid = set()
    for chain, source in sorted(sources.items()):
        flat = precomputed / f"{chain}_data.json"
        legacy = precomputed / chain / f"{chain}_data.json"
        data = flat if flat.exists() else legacy
        result = {"chain": chain, "input": source, "data": str(data), "status": "", "error": ""}
        try:
            if json.loads(Path(source).read_text()).get("name") != chain:
                raise ValueError("Input name differs from manifest chain")
            validate(data, source)
            valid.add(chain)
            result["status"] = "validated_published"
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            result.update(status="needs_work", error=str(error))
        checks.append(result)
    pending = [r for r in pairs if r["viral_id"] not in valid or r["human_id"] not in valid]
    # Do not replace a previous manifest or audit; callers should use fresh names.
    with audit.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(checks[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(checks)
    with remaining.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(pending)
    return {"validated_published_chains": len(valid), "chains_needing_work": len(sources) - len(valid),
            "remaining_manifest_rows": len(pending)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--precomputed", type=Path,
                        default=Path("results/af3_split_full/precomputed"))
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--manifest", type=Path, help="Original pair manifest; paths are relative to the campaign launch directory")
    parser.add_argument("--remaining-manifest", type=Path)
    parser.add_argument("--publication-audit", type=Path)
    args = parser.parse_args()
    manifest_args = (args.manifest, args.remaining_manifest, args.publication_audit)
    if any(manifest_args) and not all(manifest_args):
        parser.error("Use --manifest, --remaining-manifest, and --publication-audit together")
    outputs = [args.audit] + ([args.remaining_manifest, args.publication_audit] if args.manifest else [])
    if len(set(p.resolve() for p in outputs)) != len(outputs) or any(p.exists() for p in outputs):
        parser.error("Audit and manifest output paths must be distinct and must not already exist")
    if args.manifest and args.remaining_manifest.resolve() == args.manifest.resolve():
        parser.error("The remaining manifest must not replace the original manifest")
    with args.candidates.open(newline="") as handle:
        candidates = list(csv.DictReader(handle, delimiter="\t"))
    fields = ["chain", "native_id", "workdir", "data", "status", "error"]
    counts = Counter()
    # Refuse to replace an earlier audit. Flush each row so interrupted checks
    # retain useful evidence; campaign inputs/work/cache are never modified.
    with args.audit.open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        for row in candidates:
            result = recover(row, args.precomputed, args.publish)
            writer.writerow(result)
            handle.flush()
            counts[result["status"]] += 1
    print(json.dumps(dict(counts), indent=2))
    print(f"Audit: {args.audit.resolve()}")
    if args.manifest:
        summary = remaining_manifest(args.manifest, args.precomputed,
                                     args.remaining_manifest, args.publication_audit)
        print(json.dumps(summary, indent=2))
        print(f"Remaining manifest: {args.remaining_manifest.resolve()}")
        if not args.publish:
            print("Dry run: remaining manifest reflects existing publications; candidates were not published.")
    if counts["unavailable_or_invalid"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
