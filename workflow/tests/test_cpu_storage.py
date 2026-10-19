"""CPU storage safeguards without Slurm, Nextflow, databases, or model weights."""

import copy
import csv
import json
import os
import shutil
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

    def test_selenocysteine_normalization_is_positional_and_directional(self):
        original = json.loads(self.input.read_text())
        original['sequences'][0]['protein']['sequence'] = 'AUUXX'
        self.input.write_text(json.dumps(original))
        self.record['sequences'][0]['protein']['sequence'] = 'AXXXX'
        self.data.write_text(json.dumps(self.record))
        before = self.data.read_bytes()
        changes = []
        validate_precomputed.validate(self.data, self.input, normalization_audit=changes)
        self.assertEqual(changes, ['2:U>X', '3:U>X'])
        self.assertEqual(self.data.read_bytes(), before)
        # X is not a wildcard; ordinary substitutions and reversing X->U fail.
        for observed in ('AXAXX', 'AXXUX', 'AXXX', 'AXXXXX', 'AUUAA'):
            with self.subTest(observed=observed):
                self.record['sequences'][0]['protein']['sequence'] = observed
                self.data.write_text(json.dumps(self.record))
                with self.assertRaises(ValueError):
                    validate_precomputed.validate(self.data, self.input)

    def test_normalization_does_not_relax_other_identity_or_output_checks(self):
        original = json.loads(self.input.read_text())
        original['sequences'][0]['protein']['sequence'] = 'ACUEF'
        self.input.write_text(json.dumps(original))
        base = copy.deepcopy(self.record)
        base['sequences'][0]['protein']['sequence'] = 'ACXEF'
        for change in ('id', 'seed', 'name', 'modifications', 'msa', 'templates'):
            with self.subTest(change=change):
                record = copy.deepcopy(base)
                protein = record['sequences'][0]['protein']
                if change == 'id':
                    protein['id'] = 'B'
                elif change == 'seed':
                    record['modelSeeds'] = [99]
                elif change == 'name':
                    record['name'] = 'other'
                elif change == 'modifications':
                    protein['modifications'] = [{'ptmType': 'SEC', 'ptmPosition': 3}]
                else:
                    del protein[{'msa': 'unpairedMsa', 'templates': 'templates'}[change]]
                self.data.write_text(json.dumps(record))
                changes = []
                with self.assertRaises(ValueError):
                    validate_precomputed.validate(self.data, self.input, normalization_audit=changes)
                self.assertEqual(changes, [])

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

    def test_cpu_shell_uses_staged_validator_and_fails_before_search_if_missing(self):
        task = self.root / "task"
        task.mkdir()
        shutil.copy2(self.input, task / "human.json")
        shutil.copy2(SCRIPTS / "validate_precomputed.py", task / "validate_precomputed.py")
        runner = task / "mock_af3.py"
        runner.write_text(
            "import argparse, json\nfrom pathlib import Path\n"
            "p=argparse.ArgumentParser(); p.add_argument('--json_path'); p.add_argument('--output_dir')\n"
            "p.add_argument('--jackhmmer_n_cpu', type=int)\n"
            "a,_=p.parse_known_args(); r=json.loads(Path(a.json_path).read_text())\n"
            "Path('observed_workers.txt').write_text(str(a.jackhmmer_n_cpu))\n"
            "r['sequences'][0]['protein'].update(unpairedMsa='', pairedMsa='', templates=[])\n"
            "d=Path(a.output_dir)/r['name']; d.mkdir()\n"
            "(d/(r['name']+'_data.json')).write_text(json.dumps(r))\n"
        )
        section = (SCRIPTS / "main.nf").read_text().split("process AF3_DATA_PIPELINE {", 1)[1]
        script = section.split('    """', 2)[1]
        replacements = {"validator": "validate_precomputed.py", "id": "human",
                        "json": "human.json", "params.af3_script": "mock_af3.py",
                        "params.af3_model_dir": "unused", "params.af3_db_args": ""}
        for key, value in replacements.items():
            script = script.replace("${" + key + "}", value)
        thread_expression = '${params.af3_jackhmmer_n_cpu != null ? " --jackhmmer_n_cpu=${params.af3_jackhmmer_n_cpu}" : \'\'}'
        script = script.replace(thread_expression, " --jackhmmer_n_cpu=2")
        script = script.replace("\\\\", "\\").replace("\\$", "$")
        subprocess.run(["bash", "-ue", "-c", script], cwd=task, check=True, capture_output=True)
        self.assertEqual((task / "observed_workers.txt").read_text(), "2")
        validate_precomputed.validate(task / "human_data.json", task / "human.json")
        self.assertFalse((task / "human").exists())
        (task / "human_data.json").unlink()
        (task / "validate_precomputed.py").unlink()
        failed = subprocess.run(["bash", "-ue", "-c", script], cwd=task, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((task / "human").exists())


if __name__ == "__main__":
    unittest.main()
