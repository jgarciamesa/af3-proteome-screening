"""CPU storage safeguards without Slurm, Nextflow, databases, or model weights."""

import copy
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "af3_split"
sys.path.insert(0, str(SCRIPTS))
import make_inputs
import make_precomputed_manifest
import validate_precomputed


class CPUStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.input = self.root / "human.json"
        self.data = self.root / "human_data.json"
        make_inputs.write_monomer(self.input, "human", "ACDEF", 11)
        self.record = json.loads(self.input.read_text())
        self.record["version"] = 2
        self.record["sequences"][0]["protein"].update(
            unpairedMsa=">query\nACDEF\n", pairedMsa="", templates=[]
        )
        self.data.write_text(json.dumps(self.record))

    def test_identical_input_retains_inode_and_timestamp(self):
        os.utime(self.input, ns=(1_000_000_000, 1_000_000_000))
        before = self.input.stat()
        make_inputs.write_monomer(self.input, "human", "ACDEF", 11)
        after = self.input.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns),
                         (after.st_ino, after.st_mtime_ns))
        make_inputs.write_monomer(self.input, "human", "ACDEF", 12)
        self.assertEqual(json.loads(self.input.read_text())["modelSeeds"], [12])
        self.assertNotEqual(self.input.stat().st_mtime_ns, before.st_mtime_ns)

    def test_cleanup_supports_legacy_unlink_and_failed_replacement(self):
        unlink = Path.unlink

        def legacy_unlink(path):
            return unlink(path)

        with mock.patch.object(Path, "unlink", legacy_unlink):
            make_inputs.write_if_changed(self.input, "updated\n")
            self.assertEqual(self.input.read_text(), "updated\n")
            before = set(self.root.iterdir())
            with mock.patch.object(make_inputs.os, "replace", side_effect=OSError("replace failed")):
                with self.assertRaisesRegex(OSError, "replace failed"):
                    make_inputs.write_if_changed(self.input, "different\n")
            self.assertEqual(self.input.read_text(), "updated\n")
            self.assertEqual(set(self.root.iterdir()), before)

    def test_launcher_input_generation_preserves_manifest_and_all_inputs(self):
        viral = self.root / "viral.fasta"
        human = self.root / "human.fasta"
        viral.write_text(">viral\nACD\n")
        human.write_text(">human\nACDEF\n")
        manifest = self.root / "pairs.tsv"
        command = [sys.executable, str(SCRIPTS / "make_inputs.py"),
                   "--viral-fasta", str(viral), "--human-fasta", str(human),
                   "--outdir", str(self.root / "inputs"), "--manifest", str(manifest)]
        subprocess.run(command, check=True, capture_output=True)
        paths = list((self.root / "inputs").rglob("*.json")) + [manifest]
        for path in paths:
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        stats = [(p.stat().st_ino, p.stat().st_mtime_ns) for p in paths]
        subprocess.run(command, check=True, capture_output=True)
        self.assertEqual(stats, [(p.stat().st_ino, p.stat().st_mtime_ns) for p in paths])

    def test_validation_accepts_empty_msa_and_templates(self):
        validate_precomputed.validate(self.data, self.input)

    def test_validation_rejects_stale_incomplete_and_corrupt_outputs(self):
        for change in ("sequence", "name", "seed", "msa", "templates"):
            with self.subTest(change=change):
                record = copy.deepcopy(self.record)
                protein = record["sequences"][0]["protein"]
                if change == "sequence":
                    protein["sequence"] = "AAAAA"
                elif change == "name":
                    record["name"] = "other"
                elif change == "seed":
                    record["modelSeeds"] = [99]
                elif change == "msa":
                    del protein["unpairedMsa"]
                else:
                    protein["templates"] = [{"mmcif": "x", "queryIndices": [0]}]
                self.data.write_text(json.dumps(record))
                with self.assertRaises(ValueError):
                    validate_precomputed.validate(self.data, self.input)
        self.data.write_text("{truncated")
        with self.assertRaises(ValueError):
            validate_precomputed.validate(self.data, self.input)

    def test_flat_and_legacy_handoff(self):
        legacy = self.root / "viral" / "viral_data.json"
        legacy.parent.mkdir()
        legacy.write_text("{}")
        self.assertEqual(make_precomputed_manifest.precomputed_path(self.root, "human"), self.data)
        self.assertEqual(make_precomputed_manifest.precomputed_path(self.root, "viral"), legacy)
        manifest = self.root / "pairs.tsv"
        manifest.write_text("id\tviral_id\thuman_id\nviral__human\tviral\thuman\n")
        out = self.root / "gpu.tsv"
        subprocess.run([sys.executable, str(SCRIPTS / "make_precomputed_manifest.py"),
                        "--manifest", str(manifest), "--precomputed-dir", str(self.root),
                        "--out", str(out)], check=True, capture_output=True)
        with out.open() as fh:
            row = next(csv.DictReader(fh, delimiter="\t"))
        self.assertEqual(row["human_data_json"], str(self.data.resolve()))
        self.assertEqual(row["viral_data_json"], str(legacy.resolve()))
        before = out.read_bytes()
        self.data.unlink()
        result = subprocess.run([sys.executable, str(SCRIPTS / "make_precomputed_manifest.py"),
                                 "--manifest", str(manifest), "--precomputed-dir", str(self.root),
                                 "--out", str(out)], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(out.read_bytes(), before)
        with self.assertRaises(FileNotFoundError):
            make_precomputed_manifest.precomputed_path(self.root, "missing")

    def test_hardlinked_precompute_survives_work_unlink(self):
        published = self.root / "published.json"
        os.link(self.data, published)
        self.assertEqual(published.stat().st_ino, self.data.stat().st_ino)
        self.data.unlink()
        validate_precomputed.validate(published, self.input)


if __name__ == "__main__":
    unittest.main()
