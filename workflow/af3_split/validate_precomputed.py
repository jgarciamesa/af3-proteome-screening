#!/usr/bin/env python3
"""Validate a CPU data JSON against its original monomer before publication."""

import argparse
import json
from pathlib import Path


def validate(data_path, input_path):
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
    if not original.get("sequence") or any(
        protein.get(field) != original.get(field) for field in ("id", "sequence")
    ):
        raise ValueError(f"{data_path}: protein identity differs from input")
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
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--input", required=True)
    args = parser.parse_args()
    validate(args.data, args.input)


if __name__ == "__main__":
    main()
