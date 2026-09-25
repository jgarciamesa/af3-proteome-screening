#!/usr/bin/env python3
"""Create one AlphaFold 3 viral-human complex JSON input per human protein."""

import argparse
import csv
import json
import re
from pathlib import Path


def read_single_fasta(path):
    header = None
    sequence = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if header is not None:
                raise ValueError("The viral FASTA must contain exactly one record")
            header = line[1:].split()[0]
        else:
            sequence.append(re.sub(r"[^A-Za-z]", "", line).upper())
    if header is None or not sequence:
        raise ValueError("The viral FASTA does not contain a sequence")
    return header, "".join(sequence)


def protein_sequence(record, source):
    proteins = [entry["protein"] for entry in record.get("sequences", []) if "protein" in entry]
    if len(proteins) != 1:
        raise ValueError(f"{source} must contain exactly one protein chain")
    sequence = proteins[0].get("sequence", "").upper()
    if not sequence:
        raise ValueError(f"{source} has an empty protein sequence")
    return sequence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viral-fasta", required=True)
    parser.add_argument("--human-json-dir", required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--seeds", default="1", help="Comma-separated AF3 model seeds")
    parser.add_argument("--limit", type=int, help="Create only this many pairs for a smoke test")
    args = parser.parse_args()

    viral_name, viral_sequence = read_single_fasta(args.viral_fasta)
    viral_name = re.sub(r"[^a-z0-9_.-]", "_", viral_name.lower())
    seeds = [int(seed) for seed in args.seeds.split(",") if seed.strip()]
    if not seeds:
        raise ValueError("At least one model seed is required")

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    human_files = sorted(Path(args.human_json_dir).glob("*.json"))
    if not human_files:
        raise ValueError("No human AlphaFold 3 JSON files were found")
    if args.limit is not None:
        human_files = human_files[:args.limit]

    with (outdir / "manifest.tsv").open("w", newline="") as manifest:
        writer = csv.writer(manifest, delimiter="\t")
        writer.writerow(["job_id", "viral_id", "human_id", "viral_length", "human_length", "total_tokens"])
        for human_file in human_files:
            human_record = json.loads(human_file.read_text())
            human_name = str(human_record.get("name", human_file.stem))
            human_sequence = protein_sequence(human_record, human_file)
            job_id = f"{viral_name}__{human_name.lower()}"
            job = {
                "name": job_id,
                "modelSeeds": seeds,
                "sequences": [
                    {"protein": {"id": "A", "sequence": viral_sequence}},
                    {"protein": {"id": "B", "sequence": human_sequence}},
                ],
                "dialect": "alphafold3",
                "version": 1,
            }
            (outdir / f"{job_id}.json").write_text(json.dumps(job, indent=2) + "\n")
            writer.writerow([job_id, viral_name, human_name, len(viral_sequence), len(human_sequence), len(viral_sequence) + len(human_sequence)])

    print(f"Created {len(human_files)} AF3 complex inputs in {outdir}")


if __name__ == "__main__":
    main()