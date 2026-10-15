"""Recovery must reject stale outputs and preserve existing publications."""

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from recover_cpu_outputs import recover, remaining_manifest


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.published = self.root / "published"
        self.row = {"chain": "human", "native_id": "123", "workdir": str(self.work)}
        self.original = {"name": "human", "modelSeeds": [11], "dialect": "alphafold3",
                         "sequences": [{"protein": {"id": "A", "sequence": "ACDEF"}}]}
        (self.work / "human.json").write_text(json.dumps(self.original))
        self.output = json.loads(json.dumps(self.original))
        self.output["sequences"][0]["protein"].update(unpairedMsa="", pairedMsa="", templates=[])
        self.data = self.work / "human_data.json"
        self.data.write_text(json.dumps(self.output))
        (self.work / ".exitcode").write_text("0\n")

    def test_dry_run_then_exclusive_publication(self):
        result = recover(self.row, self.published)
        self.assertEqual(result["status"], "validated_candidate")
        self.assertFalse(self.published.exists())
        result = recover(self.row, self.published, publish=True)
        self.assertEqual(result["status"], "published")
        destination = self.published / self.data.name
        before = destination.read_bytes()
        self.assertEqual(recover(self.row, self.published, True)["status"], "already_published_valid")
        self.assertEqual(destination.read_bytes(), before)

    def test_rejects_stale_seed_and_nonzero_exit(self):
        self.output["modelSeeds"] = [99]
        self.data.write_text(json.dumps(self.output))
        self.assertEqual(recover(self.row, self.published, True)["status"], "unavailable_or_invalid")
        self.assertFalse(self.published.exists())
        (self.work / ".exitcode").write_text("1\n")
        self.assertIn("exit code zero", recover(self.row, self.published)["error"])

    def test_invalid_existing_publication_is_never_replaced(self):
        self.published.mkdir()
        destination = self.published / self.data.name
        destination.write_text("{broken")
        self.assertEqual(recover(self.row, self.published, True)["status"], "unavailable_or_invalid")
        self.assertEqual(destination.read_text(), "{broken")

    def test_missing_staged_output_is_not_claimed_as_recoverable(self):
        self.data.unlink()
        self.assertEqual(recover(self.row, self.published)["status"], "unavailable_or_invalid")

    def test_remaining_manifest_requires_valid_outputs_for_both_chains(self):
        recover(self.row, self.published, publish=True)
        manifest = self.root / "pairs.tsv"
        fields = ["id", "viral_id", "viral_json", "human_id", "human_json"]
        original_path = str(self.work / "human.json")
        with manifest.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
            writer.writeheader()
            writer.writerow(dict(zip(fields, ["pair", "human", original_path, "human", original_path])))
        summary = remaining_manifest(manifest, self.published, self.root / "none.tsv", self.root / "valid.tsv")
        self.assertEqual(summary["remaining_manifest_rows"], 0)
        # A nonempty, parseable result with the wrong seed must be recomputed.
        wrong = json.loads(json.dumps(self.output))
        wrong["modelSeeds"] = [99]
        (self.published / self.data.name).unlink()
        (self.published / self.data.name).write_text(json.dumps(wrong))
        summary = remaining_manifest(manifest, self.published, self.root / "pending.tsv", self.root / "invalid.tsv")
        self.assertEqual(summary["remaining_manifest_rows"], 1)
        with (self.root / "pending.tsv").open() as handle:
            row = next(csv.DictReader(handle, delimiter="\t"))
        self.assertEqual(row["human_json"], original_path)


if __name__ == "__main__":
    unittest.main()
