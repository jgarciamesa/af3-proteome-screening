#!/usr/bin/env python3
"""Collect AlphaFold3 confidence scores from split workflow outputs."""

import argparse
import csv
import json
import tarfile
from pathlib import Path


SCORE_KEYS = [
    "iptm",
    "ptm",
    "ranking_score",
    "fraction_disordered",
    "has_clash",
    "chain_iptm",
    "chain_ptm",
]


def find_value(record, key):
    if isinstance(record, dict):
        if key in record:
            return record[key]
        for value in record.values():
            found = find_value(value, key)
            if found is not None:
                return found
    elif isinstance(record, list):
        for value in record:
            found = find_value(value, key)
            if found is not None:
                return found
    return None


def as_cell(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return value


def candidate_priority(name):
    if "summary_confidences" in name:
        return 3
    if "confidences" in name:
        return 2
    if name.endswith("_data.json"):
        return 1
    return 0


def sample_for_path(path_text, manifest):
    return next((sample for sample in manifest if sample.lower() in path_text.lower()), "")


def load_json_from_tar(path, member_name):
    with tarfile.open(path, "r:*") as tar:
        extracted = tar.extractfile(member_name)
        if extracted is None:
            raise FileNotFoundError(f"{member_name} not found in {path}")
        return json.loads(extracted.read().decode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--results",
        required=True,
        nargs="+",
        help="One or more directories to search for AlphaFold3 output JSON files",
    )
    parser.add_argument("--manifest", required=True, help="Manifest written by make_inputs.py or make_precomputed_manifest.py")
    parser.add_argument("--out", required=True, help="Output TSV summary")
    args = parser.parse_args()

    manifest = {}
    with Path(args.manifest).open() as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            manifest[row["id"]] = row

    candidates = []
    archive_candidates = []
    for root in args.results:
        root_path = Path(root)
        if not root_path.exists():
            continue
        candidates.extend(root_path.rglob("*summary_confidences*.json"))
        candidates.extend(root_path.rglob("*confidences*.json"))
        candidates.extend(root_path.rglob("*_data.json"))
        archive_candidates.extend(root_path.rglob("*.tar.gz"))
        archive_candidates.extend(root_path.rglob("*.tgz"))

    by_sample = {}
    for path in sorted(set(candidates)):
        path_text = str(path)
        sample_id = sample_for_path(path_text, manifest)
        if not sample_id:
            continue
        priority = candidate_priority(path.name)
        if sample_id not in by_sample or priority > by_sample[sample_id][0]:
            by_sample[sample_id] = (priority, path, None)

    for archive in sorted(set(archive_candidates)):
        sample_id = sample_for_path(str(archive), manifest)
        if not sample_id:
            continue
        try:
            with tarfile.open(archive, "r:*") as tar:
                members = [member.name for member in tar.getmembers() if member.isfile()]
        except tarfile.TarError:
            continue
        for member in members:
            name = Path(member).name
            priority = candidate_priority(name)
            if priority == 0:
                continue
            if sample_id not in by_sample or priority > by_sample[sample_id][0]:
                by_sample[sample_id] = (priority, archive, member)

    rows = []
    for sample_id, (_, confidence_file, archive_member) in sorted(by_sample.items()):
        try:
            if archive_member:
                record = load_json_from_tar(confidence_file, archive_member)
                confidence_path = f"{confidence_file}!{archive_member}"
            else:
                record = json.loads(confidence_file.read_text())
                confidence_path = str(confidence_file)
        except json.JSONDecodeError:
            continue
        row = {
            "id": sample_id,
            "human_id": manifest.get(sample_id, {}).get("human_id", ""),
            "viral_id": manifest.get(sample_id, {}).get("viral_id", ""),
            "confidence_json": confidence_path,
        }
        for key in SCORE_KEYS:
            row[key] = as_cell(find_value(record, key))
        rows.append(row)

    fieldnames = ["id", "viral_id", "human_id"] + SCORE_KEYS + ["confidence_json"]
    with Path(args.out).open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} score rows to {args.out}")


if __name__ == "__main__":
    main()
