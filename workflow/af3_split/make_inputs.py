#!/usr/bin/env python3
"""Create monomer AlphaFold3 JSONs and a pair manifest for the split workflow."""

import argparse
import csv
import json
import re
from pathlib import Path


def sanitize(value):
    value = re.sub(r"[^A-Za-z0-9_.-]", "_", str(value)).strip("._-")
    return (value or "seq").lower()[:100]


def read_single_fasta(path):
    header = None
    seq = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if header is not None:
                raise ValueError(f"{path} must contain exactly one FASTA record")
            header = line[1:].split()[0]
        else:
            seq.append(re.sub(r"[^A-Za-z]", "", line).upper())
    if header is None or not seq:
        raise ValueError(f"{path} does not contain a FASTA sequence")
    return sanitize(header), "".join(seq)


def protein_from_af3_json(path):
    record = json.loads(Path(path).read_text())
    proteins = [entry["protein"] for entry in record.get("sequences", []) if "protein" in entry]
    if len(proteins) != 1:
        raise ValueError(f"{path} must contain exactly one protein entry")
    protein = proteins[0]
    sequence = protein.get("sequence", "").upper()
    if not sequence:
        raise ValueError(f"{path} contains an empty protein sequence")
    return sanitize(record.get("name") or Path(path).stem), sequence


def write_monomer(path, name, sequence, seed):
    record = {
        "name": name,
        "modelSeeds": [seed],
        "sequences": [{"protein": {"id": "A", "sequence": sequence}}],
        "dialect": "alphafold3",
        "version": 1,
    }
    path.write_text(json.dumps(record, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viral-fasta", required=True)
    parser.add_argument("--human-json-dir", required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args()

    outdir = Path(args.outdir)
    monomers = outdir / "monomers"
    humans = monomers / "humans"
    humans.mkdir(parents=True, exist_ok=True)

    viral_id, viral_seq = read_single_fasta(args.viral_fasta)
    viral_json = monomers / f"{viral_id}.json"
    write_monomer(viral_json, viral_id, viral_seq, args.seed)

    human_files = sorted(Path(args.human_json_dir).glob("*.json"))
    if args.limit is not None:
        human_files = human_files[: args.limit]
    if not human_files:
        raise ValueError(f"No JSON files found in {args.human_json_dir}")

    manifest = Path(args.manifest)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with manifest.open("w", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "id",
                "viral_id",
                "human_id",
                "viral_length",
                "human_length",
                "total_length",
                "viral_json",
                "human_json",
            ]
        )
        for human_file in human_files:
            human_id, human_seq = protein_from_af3_json(human_file)
            human_json = humans / f"{human_id}.json"
            write_monomer(human_json, human_id, human_seq, args.seed)
            pair_id = sanitize(f"{viral_id}__{human_id}")
            writer.writerow(
                [
                    pair_id,
                    viral_id,
                    human_id,
                    len(viral_seq),
                    len(human_seq),
                    len(viral_seq) + len(human_seq),
                    str(viral_json.resolve()),
                    str(human_json.resolve()),
                ]
            )

    print(f"Wrote M029 monomer JSON: {viral_json}")
    print(f"Wrote {len(human_files)} human monomer JSONs to {humans}")
    print(f"Wrote split workflow manifest: {manifest}")


if __name__ == "__main__":
    main()
