#!/usr/bin/env python3
"""Create monomer AlphaFold3 JSONs and a pair manifest for the split workflow."""

import argparse
import csv
import json
import io
import os
import re
import tempfile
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


def read_multi_fasta(path):
    header = None
    seq = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if header is not None:
                sequence = "".join(seq)
                if sequence:
                    yield sanitize(header), sequence
            header = line[1:].split()[0]
            seq = []
        else:
            seq.append(re.sub(r"[^A-Za-z]", "", line).upper())
    if header is not None:
        sequence = "".join(seq)
        if sequence:
            yield sanitize(header), sequence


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


def write_if_changed(path, text):
    """Keep identical inputs' timestamps intact for Nextflow's default cache."""
    if path.exists() and path.read_bytes() == text.encode():
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as fh:
        temporary = Path(fh.name)
        try:
            fh.write(text)
            fh.close()
            os.replace(temporary, path)
        finally:
            # Python <3.8 has no Path.unlink(missing_ok=...). After a successful
            # replacement the temporary pathname is already gone.
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def write_monomer(path, name, sequence, seed):
    record = {
        "name": name,
        "modelSeeds": [seed],
        "sequences": [{"protein": {"id": "A", "sequence": sequence}}],
        "dialect": "alphafold3",
        "version": 1,
    }
    write_if_changed(path, json.dumps(record, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viral-fasta", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--human-json-dir", help="Directory of single-protein AlphaFold3 JSON files")
    source.add_argument("--human-fasta", help="Multi-record FASTA containing human proteome sequences")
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

    if args.human_json_dir:
        human_records = [
            protein_from_af3_json(path)
            for path in sorted(Path(args.human_json_dir).glob("*.json"))
        ]
        source_description = f"JSON files from {args.human_json_dir}"
    else:
        human_records = list(read_multi_fasta(args.human_fasta))
        source_description = f"FASTA records from {args.human_fasta}"

    if args.limit is not None:
        human_records = human_records[: args.limit]
    if not human_records:
        raise ValueError(f"No human protein sequences found in {source_description}")

    manifest = Path(args.manifest)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with io.StringIO(newline="") as fh:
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
        seen_human_ids = {}
        for human_id, human_seq in human_records:
            if human_id in seen_human_ids:
                seen_human_ids[human_id] += 1
                human_id = sanitize(f"{human_id}_{seen_human_ids[human_id]}")
            else:
                seen_human_ids[human_id] = 1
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
        manifest_text = fh.getvalue()
    write_if_changed(manifest, manifest_text)

    print(f"Wrote M029 monomer JSON: {viral_json}")
    print(f"Wrote {len(human_records)} human monomer JSONs to {humans}")
    print(f"Human input source: {source_description}")
    print(f"Wrote split workflow manifest: {manifest}")


if __name__ == "__main__":
    main()
