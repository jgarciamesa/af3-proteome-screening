#!/usr/bin/env python3
"""Collect AlphaFold3 confidence scores from nf-core/proteinfold outputs."""

import argparse
import csv
import json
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--results",
        required=True,
        nargs="+",
        help="One or more directories to search for AlphaFold3 output JSON files",
    )
    parser.add_argument("--manifest", required=True, help="Manifest written by make_af3_pair_fastas.py")
    parser.add_argument("--out", required=True, help="Output TSV summary")
    args = parser.parse_args()

    manifest = {}
    with Path(args.manifest).open() as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            manifest[row["id"]] = row

    candidates = []
    for root in args.results:
        root_path = Path(root)
        if not root_path.exists():
            continue
        candidates.extend(root_path.rglob("*summary_confidences*.json"))
        candidates.extend(root_path.rglob("*confidences*.json"))
        candidates.extend(root_path.rglob("*_data.json"))

    by_sample = {}
    for path in sorted(set(candidates)):
        path_text = str(path)
        sample_id = next((sample for sample in manifest if sample.lower() in path_text.lower()), "")
        if not sample_id:
            continue
        priority = 0
        if "summary_confidences" in path.name:
            priority = 3
        elif "confidences" in path.name:
            priority = 2
        elif path.name.endswith("_data.json"):
            priority = 1
        if sample_id not in by_sample or priority > by_sample[sample_id][0]:
            by_sample[sample_id] = (priority, path)

    rows = []
    for sample_id, (_, confidence_file) in sorted(by_sample.items()):
        try:
            record = json.loads(confidence_file.read_text())
        except json.JSONDecodeError:
            continue
        row = {
            "id": sample_id,
            "human_id": manifest.get(sample_id, {}).get("human_id", ""),
            "viral_id": manifest.get(sample_id, {}).get("viral_id", ""),
            "confidence_json": str(confidence_file),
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
