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
    parser.add_argument("--results", required=True, help="nf-core/proteinfold output directory")
    parser.add_argument("--manifest", required=True, help="Manifest written by make_af3_pair_fastas.py")
    parser.add_argument("--out", required=True, help="Output TSV summary")
    args = parser.parse_args()

    manifest = {}
    with Path(args.manifest).open() as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            manifest[row["id"]] = row

    confidence_files = sorted(Path(args.results).rglob("*confidence*.json"))
    if not confidence_files:
        confidence_files = sorted(Path(args.results).rglob("*summary_confidences*.json"))

    rows = []
    for confidence_file in confidence_files:
        try:
            record = json.loads(confidence_file.read_text())
        except json.JSONDecodeError:
            continue
        sample_id = next((sample for sample in manifest if sample in str(confidence_file)), "")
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
