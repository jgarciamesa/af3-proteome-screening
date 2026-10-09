#!/usr/bin/env python3
"""Create a GPU-stage manifest from a pair manifest and precomputed chain JSONs."""

import argparse
import csv
import io
from pathlib import Path
from make_inputs import write_if_changed


def precomputed_path(directory, chain_id):
    flat = directory / f"{chain_id}_data.json"
    legacy = directory / chain_id / f"{chain_id}_data.json"
    if flat.is_file():
        return flat
    if legacy.is_file():
        return legacy
    raise FileNotFoundError(f"Missing precomputed data JSON: {flat} (or {legacy})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Pair manifest from make_inputs.py")
    parser.add_argument("--precomputed-dir", required=True, help="Directory containing flat <id>_data.json or legacy <id>/<id>_data.json files")
    parser.add_argument("--out", required=True, help="Output TSV manifest for GPU-stage runs")
    args = parser.parse_args()

    precomputed_dir = Path(args.precomputed_dir)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    with Path(args.manifest).open() as in_fh, io.StringIO(newline="") as out_fh:
        reader = csv.DictReader(in_fh, delimiter="\t")
        fieldnames = list(reader.fieldnames or [])
        for field in ("viral_data_json", "human_data_json"):
            if field not in fieldnames:
                fieldnames.append(field)
        writer = csv.DictWriter(out_fh, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()

        count = 0
        for row in reader:
            viral_data = precomputed_path(precomputed_dir, row["viral_id"])
            human_data = precomputed_path(precomputed_dir, row["human_id"])
            row["viral_data_json"] = str(viral_data.resolve())
            row["human_data_json"] = str(human_data.resolve())
            writer.writerow(row)
            count += 1
        if not count:
            raise ValueError("Pair manifest contains no rows")
        text = out_fh.getvalue()
    write_if_changed(out, text)

    print(f"Wrote {count} GPU-stage manifest rows to {out}")


if __name__ == "__main__":
    main()
