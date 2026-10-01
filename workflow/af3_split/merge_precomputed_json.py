#!/usr/bin/env python3
"""Merge two AlphaFold3 precomputed monomer data JSONs into one pair JSON."""

import argparse
import copy
import json
from pathlib import Path


REUSABLE_PROTEIN_FIELDS = ("sequence", "unpairedMsa", "pairedMsa", "templates")


def read_protein(path):
    record = json.loads(Path(path).read_text())
    proteins = [entry["protein"] for entry in record.get("sequences", []) if "protein" in entry]
    if len(proteins) != 1:
        raise ValueError(f"{path} must contain exactly one protein entry")
    return proteins[0]


def prepared_chain(path, chain_id):
    source = read_protein(path)
    missing = [field for field in ("unpairedMsa", "templates") if field not in source]
    if missing:
        raise ValueError(
            f"{path} does not look like an AlphaFold3 data-pipeline output; "
            f"missing {', '.join(missing)}"
        )
    chain = {field: copy.deepcopy(source[field]) for field in REUSABLE_PROTEIN_FIELDS if field in source}
    chain["id"] = chain_id
    return {"protein": chain}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair-id", required=True)
    parser.add_argument("--viral-data-json", required=True)
    parser.add_argument("--human-data-json", required=True)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    pair = {
        "name": args.pair_id,
        "modelSeeds": [args.seed],
        "sequences": [
            prepared_chain(args.viral_data_json, "A"),
            prepared_chain(args.human_data_json, "B"),
        ],
        "dialect": "alphafold3",
        "version": 1,
    }
    Path(args.out).write_text(json.dumps(pair, indent=2) + "\n")


if __name__ == "__main__":
    main()
