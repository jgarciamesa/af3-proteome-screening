#!/usr/bin/env python3
"""Validate a CPU data JSON against its original monomer before publication."""

import argparse
import json
from pathlib import Path


def sequence_normalizations(original, observed):
    """Allow only positional U->X, as AF3 3.0.1 normalizes selenocysteine.

    See ProteinChain.sequence/to_ccd_sequence and process_protein_chain in
    google-deepmind/alphafold3 tag v3.0.1. X is not a general wildcard.
    Return one-based positions for an audit; never rewrite either JSON.
    """
    if not isinstance(original, str) or not original or not isinstance(observed, str):
        raise ValueError("missing or invalid protein sequence")
    if len(original) != len(observed):
        raise ValueError("protein sequence length differs from input")
    changes = []
    for position, (before, after) in enumerate(zip(original, observed), start=1):
        if before == after:
            continue
        if (before, after) != ("U", "X"):
            raise ValueError(f"unexpected protein substitution at residue {position}: {before}->{after}")
        changes.append(f"{position}:U>X")
    return changes


def validate(data_path, input_path, *, normalization_audit=None):
    data = json.loads(Path(data_path).read_text())
    source = json.loads(Path(input_path).read_text())
    for field in ("name", "modelSeeds", "dialect"):
        if data.get(field) != source.get(field):
            raise ValueError(f"{data_path}: {field} differs from input")
    entries = data.get("sequences", [])
    originals = source.get("sequences", [])
    if len(entries) != 1 or len(originals) != 1:
        raise ValueError(f"{data_path}: expected exactly one chain")
    protein = entries[0].get("protein", {})
    original = originals[0].get("protein", {})
    if not original.get("id") or protein.get("id") != original.get("id"):
        raise ValueError(f"{data_path}: protein identity differs from input (chain ID)")
    try:
        changes = sequence_normalizations(original.get("sequence"), protein.get("sequence"))
    except ValueError as error:
        raise ValueError(f"{data_path}: protein identity differs from input ({error})") from error
    if protein.get("modifications", []) != original.get("modifications", []):
        raise ValueError(f"{data_path}: protein modifications differ from input")
    for field in ("unpairedMsa", "pairedMsa"):
        if not isinstance(protein.get(field), str):
            raise ValueError(f"{data_path}: missing or invalid {field}")
    templates = protein.get("templates")
    if not isinstance(templates, list):
        raise ValueError(f"{data_path}: missing or invalid templates")
    for template in templates:
        if not isinstance(template, dict) or not isinstance(template.get("mmcif"), str):
            raise ValueError(f"{data_path}: invalid template mmcif")
        query, target = template.get("queryIndices"), template.get("templateIndices")
        if (not isinstance(query, list) or not isinstance(target, list)
                or len(query) != len(target)
                or any(not isinstance(index, int) for index in query + target)):
            raise ValueError(f"{data_path}: invalid template indices")
    if normalization_audit is not None:
        normalization_audit.extend(changes)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--input", required=True)
    args = parser.parse_args()
    validate(args.data, args.input)


if __name__ == "__main__":
    main()
