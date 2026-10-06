#!/usr/bin/env python3
"""Create a GPU-stage manifest from a pair manifest and precomputed chain JSONs."""

import argparse
import csv
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Pair manifest from make_inputs.py")
    parser.add_argument("--precomputed-dir", required=True, help="Directory containing per-chain <id>/<id>_data.json files")
    parser.add_argument("--out", required=True, help="Output TSV manifest for GPU-stage runs")
    args = parser.parse_args()

    precomputed_dir = Path(args.precomputed_dir)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    with Path(args.manifest).open() as in_fh, out.open("w", newline="") as out_fh:
        reader = csv.DictReader(in_fh, delimiter="\t")
        fieldnames = list(reader.fieldnames or [])
        for field in ("viral_data_json", "human_data_json"):
            if field not in fieldnames:
                fieldnames.append(field)
        writer = csv.DictWriter(out_fh, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()

        count = 0
        for row in reader:
            viral_data = precomputed_dir / row["viral_id"] / f"{row['viral_id']}_data.json"
            human_data = precomputed_dir / row["human_id"] / f"{row['human_id']}_data.json"
            missing = [str(path) for path in (viral_data, human_data) if not path.exists()]
            if missing:
                raise FileNotFoundError(
                    "Missing precomputed data JSON(s) for "
                    f"{row['id']}: {', '.join(missing)}"
                )
            row["viral_data_json"] = str(viral_data.resolve())
            row["human_data_json"] = str(human_data.resolve())
            writer.writerow(row)
            count += 1

    print(f"Wrote {count} GPU-stage manifest rows to {out}")


if __name__ == "__main__":
    main()
