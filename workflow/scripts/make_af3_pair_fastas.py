#!/usr/bin/env python3
"""Create M029-human pair FASTAs and nf-core/proteinfold samplesheets."""

import argparse
import csv
import json
import re
from pathlib import Path


def read_single_fasta(path):
    header = None
    chunks = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if header is not None:
                raise ValueError(f"{path} must contain exactly one FASTA record")
            header = line[1:].split()[0]
        else:
            chunks.append(re.sub(r"[^A-Za-z]", "", line).upper())
    if header is None or not chunks:
        raise ValueError(f"{path} does not contain a FASTA sequence")
    return sanitize(header), "".join(chunks)


def sanitize(value):
    value = re.sub(r"[^A-Za-z0-9_.-]", "_", str(value))
    return value[:100] or "seq"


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viral-fasta", required=True)
    parser.add_argument("--human-json-dir", required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--samplesheet", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--limit", type=int, help="Write only the first N pairs for a smoke test")
    args = parser.parse_args()

    viral_id, viral_sequence = read_single_fasta(args.viral_fasta)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    human_files = sorted(Path(args.human_json_dir).glob("*.json"))
    if args.limit is not None:
        human_files = human_files[: args.limit]
    if not human_files:
        raise ValueError(f"No JSON files found in {args.human_json_dir}")

    with Path(args.samplesheet).open("w", newline="") as sample_fh, Path(args.manifest).open(
        "w", newline=""
    ) as manifest_fh:
        sample_writer = csv.writer(sample_fh)
        manifest_writer = csv.writer(manifest_fh, delimiter="\t")
        sample_writer.writerow(["id", "fasta"])
        manifest_writer.writerow(
            ["id", "viral_id", "human_id", "viral_length", "human_length", "total_length", "fasta"]
        )

        for human_json in human_files:
            human_id, human_sequence = protein_from_af3_json(human_json)
            pair_id = sanitize(f"{viral_id}__{human_id}")
            fasta_path = outdir / f"{pair_id}.fasta"
            fasta_path.write_text(
                f">{viral_id}\n{viral_sequence}\n>{human_id}\n{human_sequence}\n"
            )
            sample_writer.writerow([pair_id, str(fasta_path.resolve())])
            manifest_writer.writerow(
                [
                    pair_id,
                    viral_id,
                    human_id,
                    len(viral_sequence),
                    len(human_sequence),
                    len(viral_sequence) + len(human_sequence),
                    str(fasta_path.resolve()),
                ]
            )

    print(f"Wrote {len(human_files)} paired FASTAs to {outdir}")
    print(f"Wrote samplesheet: {args.samplesheet}")
    print(f"Wrote manifest: {args.manifest}")


if __name__ == "__main__":
    main()
