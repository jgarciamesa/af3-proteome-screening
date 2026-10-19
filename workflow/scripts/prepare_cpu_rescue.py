#!/usr/bin/env python3
"""Prepare targeted CPU rescue manifests from a completed trace and saved logs.

Never modify original inputs or submit jobs. Template-parser failures require
explicit --allow-no-templates to create separate inputs disabling template search.
"""

import argparse
from collections import Counter, defaultdict
import copy
import csv
import hashlib
import json
from pathlib import Path
import re


def read_tsv(path):
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        return reader.fieldnames, list(reader)


def failed_chains(trace, logs):
    _, attempts = read_tsv(trace)
    groups = defaultdict(list)
    for row in attempts:
        match = re.fullmatch(r"AF3_DATA_PIPELINE \(([A-Za-z0-9_.-]+)\)", row.get("name", ""))
        if match:
            groups[match[1]].append(row)
    sections = re.split(r"\n=== (.*?): (.*?) ===\n", logs.read_text())
    task_logs = {}
    for index in range(1, len(sections), 3):
        chain, directory, text = sections[index:index + 3]
        work = Path(directory)
        task_logs[(chain, work.parent.name + "/" + work.name[:6])] = text
    failures = {}
    for chain, group in groups.items():
        if any(r["status"] in {"COMPLETED", "CACHED"} and r["exit"] == "0" for r in group):
            continue
        last = max(group, key=lambda r: int(r["task_id"]))
        text = task_logs.get((chain, last["hash"]), "")
        if not text:
            raise ValueError(f"Missing final-attempt log for {chain}")
        if "oom_kill event" in text:
            cause = "out_of_memory"
        elif (f"ValueError: {chain}/{chain}_data.json: protein identity differs from input" in text
              and f"Done processing fold input {chain}." in text):
            cause = "protein_identity_validation"
        elif "StopIteration" in text and "convert_stockholm_to_a3m" in text:
            cause = "empty_stockholm_template_search"
        elif last["exit"] == "140" and "#SBATCH --signal B:USR2@30" in text:
            cause = "time_limit_signal"
        else:
            raise ValueError(f"Unclassified final failure for {chain}; review it before retrying")
        failures[chain] = cause
    if not failures:
        raise ValueError("Trace has no unresolved CPU chains")
    return failures


def prepare(manifest, trace, logs, outdir, allow_no_templates=False, exclude_identity=False):
    if outdir.exists():
        raise ValueError(f"Output directory already exists: {outdir}; choose a fresh directory")
    failures = failed_chains(trace, logs)
    excluded_identity = 0
    if exclude_identity:
        excluded_identity = sum(cause == "protein_identity_validation" for cause in failures.values())
        failures = {chain: cause for chain, cause in failures.items() if cause != "protein_identity_validation"}
    if not failures:
        raise ValueError("No unresolved chains remain after excluding identity-validation failures")
    fields, pairs = read_tsv(manifest)
    required = {"human_id", "human_json", "viral_id", "viral_json", "human_length", "total_length"}
    if not required.issubset(fields or []):
        raise ValueError("Original manifest is missing required chain, input-path, or length columns")
    human_ids = {r["human_id"] for r in pairs}
    missing = failures.keys() - human_ids
    if missing:
        raise ValueError(f"Unresolved chains absent from original human manifest: {sorted(missing)}")
    if not allow_no_templates and "empty_stockholm_template_search" in failures.values():
        raise ValueError("Template-parser failures need --allow-no-templates: creates new inputs "
                         "with templates=[] while retaining MSA searches and original sequences")

    # Preflight everything before creating output files. Paths in the original
    # manifest are interpreted from the campaign launch directory, like Nextflow.
    inputs = {}
    viral_paths = set()
    for row in pairs:
        chain = row["human_id"]
        if chain not in failures:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", chain) or chain in {".", ".."}:
            raise ValueError(f"Unsafe chain ID: {chain}")
        source = Path(row["human_json"])
        if chain in inputs and inputs[chain][0] != source:
            raise ValueError(f"Conflicting source inputs for {chain}")
        raw = source.read_bytes()
        record = json.loads(raw)
        entries = record.get("sequences", [])
        if record.get("name") != chain or len(entries) != 1 or "protein" not in entries[0]:
            raise ValueError(f"Wrong original input identity for {chain}: {source}")
        protein = entries[0]["protein"]
        if not protein.get("sequence") or len(protein["sequence"]) != int(row["human_length"]):
            raise ValueError(f"Original sequence length differs from manifest for {chain}")
        if failures[chain] == "empty_stockholm_template_search" and protein.get("templates") is not None:
            raise ValueError(f"Unexpected pre-existing templates for {chain}; review before replacing")
        inputs[chain] = source, record, hashlib.sha256(raw).hexdigest()
        viral_paths.add(row["viral_json"])
    for value in viral_paths:
        if not Path(value).is_file():
            raise ValueError(f"Missing shared viral input: {value}")

    outdir.mkdir(parents=True)
    prepared = {}
    for chain, (source, record, digest) in inputs.items():
        if failures[chain] == "empty_stockholm_template_search":
            changed = copy.deepcopy(record)
            changed["sequences"][0]["protein"]["templates"] = []
            path = outdir / "no_templates" / f"{chain}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(changed, indent=2) + "\n")
            prepared[chain] = str(path.resolve())

    selected = {"normal": [], "identity": [], "no_templates": [], "highmem": []}
    audit = []
    for original in pairs:
        chain = original["human_id"]
        if chain not in failures:
            continue
        row = dict(original)
        cause = failures[chain]
        group = "highmem" if cause in {"out_of_memory", "time_limit_signal"} else "normal"
        if chain in prepared:
            row["human_json"] = prepared[chain]
        selected[group].append(row)
        if cause == "protein_identity_validation":
            selected["identity"].append(row)
        elif cause == "empty_stockholm_template_search":
            selected["no_templates"].append(row)
        audit.append(dict(chain=chain, cause=cause, resource_group=group,
                          original_input=original["human_json"], retry_input=row["human_json"],
                          original_sha256=inputs[chain][2],
                          templates_disabled=chain in prepared, human_length=row["human_length"],
                          pair_length=row["total_length"],
                          pair_exceeds_default_5120_bucket=int(row["total_length"]) > 5120))
    for group, rows in selected.items():
        with (outdir / f"{group}.tsv").open("x", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
    with (outdir / "preparation_audit.tsv").open("x", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(audit[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(audit)
    summary = dict(unresolved_human_chains=len(failures), causes=dict(Counter(failures.values())),
                   identity_chains_excluded=excluded_identity,
                   manifest_rows={k: len(v) for k, v in selected.items()},
                   note="normal includes identity and no_templates; do not submit all three manifests",
                   no_templates="Explicitly skips structural template search; MSA search remains enabled")
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--trace", required=True, type=Path)
    parser.add_argument("--failed-task-logs", required=True, type=Path)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--allow-no-templates", action="store_true")
    parser.add_argument("--exclude-identity", action="store_true",
                        help="Leave identity-validation failures out when their separate retry is already running")
    args = parser.parse_args()
    try:
        summary = prepare(args.manifest, args.trace, args.failed_task_logs,
                          args.outdir, args.allow_no_templates, args.exclude_identity)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(summary, indent=2))
    print(f"Rescue manifests: {args.outdir.resolve()}")


if __name__ == "__main__":
    main()
