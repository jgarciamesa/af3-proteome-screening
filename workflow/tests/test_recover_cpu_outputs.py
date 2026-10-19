"""Recovery must reject stale outputs and preserve existing publications."""

import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from recover_cpu_outputs import (Progress, candidates_from_trace, check_publication,
                                 file_signature, finish_publication, recover, remaining_manifest)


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

    def validation_failed_task(self):
        self.original['sequences'][0]['protein']['sequence'] = 'ACUEF'
        (self.work / 'human.json').write_text(json.dumps(self.original))
        self.output['sequences'][0]['protein']['sequence'] = 'ACXEF'
        self.data.write_text(json.dumps(self.output))
        nested = self.work / 'human' / 'human_data.json'
        nested.parent.mkdir()
        self.data.rename(nested)
        (self.work / '.exitcode').write_text('1\n')
        (self.work / '.command.log').write_text(
            'Done processing fold input human.\n'
            'ValueError: human/human_data.json: protein identity differs from input\n')
        return nested

    def test_validation_failed_nested_output_can_be_kept_without_rerunning(self):
        nested = self.validation_failed_task()
        before = nested.read_bytes()
        self.assertEqual(recover(self.row, self.published)['status'], 'unavailable_or_invalid')
        result = recover(self.row, self.published, validation_failures=True)
        self.assertEqual(result['status'], 'validated_candidate')
        self.assertEqual(result['normalizations'], '3:U>X')
        self.assertFalse(self.published.exists())
        result = recover(self.row, self.published, publish=True, validation_failures=True)
        self.assertEqual(result['status'], 'published')
        self.assertEqual((self.published / 'human_data.json').read_bytes(), before)
        self.assertEqual((self.work / '.exitcode').read_text(), '1\n')
        # Rerunning recovery must not overwrite the existing publication.
        result = recover(self.row, self.published, publish=True, validation_failures=True)
        self.assertEqual(result['status'], 'already_published_valid')

    def test_failed_output_requires_specific_completion_and_validator_evidence(self):
        self.validation_failed_task()
        for text in ('RuntimeError: Jackhmmer failed\n',
                     'Done processing fold input human.\nStopIteration\n',
                     'ValueError: human/human_data.json: protein identity differs from input\n',
                     'ValueError: human/human_data.json: protein identity differs from input\n'
                     'Done processing fold input human.\n'):
            with self.subTest(text=text):
                (self.work / '.command.log').write_text(text)
                result = recover(self.row, self.published, publish=True, validation_failures=True)
                self.assertEqual(result['status'], 'unavailable_or_invalid')
                self.assertFalse(self.published.exists())

    def test_normalized_candidate_still_rejects_other_mutations_and_missing_outputs(self):
        nested = self.validation_failed_task()
        self.output['sequences'][0]['protein']['sequence'] = 'AAXEF'
        nested.write_text(json.dumps(self.output))
        result = recover(self.row, self.published, publish=True, validation_failures=True)
        self.assertEqual(result['status'], 'unavailable_or_invalid')
        self.assertFalse(self.published.exists())
        nested.unlink()
        result = recover(self.row, self.published, validation_failures=True)
        self.assertIn('node scratch', result['error'])

    def test_cli_validation_failure_discovery_audit_and_publication(self):
        self.validation_failed_task()
        task = self.root / 'work_tree' / 'ab' / '123456abcdef'
        task.parent.mkdir(parents=True)
        shutil.copytree(self.work, task)
        trace = self.root / 'failed.tsv'
        trace.write_text('name\thash\tnative_id\tstatus\texit\n'
                         'AF3_DATA_PIPELINE (human)\tab/123456\t123\tFAILED\t1\n')
        self.assertEqual(candidates_from_trace(trace, self.root / 'work_tree'), [])
        self.assertEqual(len(candidates_from_trace(trace, self.root / 'work_tree', validation_failures=True)), 1)
        script = Path(__file__).resolve().parents[1] / 'scripts/recover_cpu_outputs.py'
        audit = self.root / 'normalization.tsv'
        result = subprocess.run([sys.executable, str(script), '--trace', str(trace),
                                 '--work', str(self.root / 'work_tree'), '--validation-failures',
                                 '--precomputed', str(self.published), '--audit', str(audit), '--publish'],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with audit.open() as handle:
            row = next(csv.DictReader(handle, delimiter='\t'))
        self.assertEqual(row['normalizations'], '3:U>X')
        self.assertEqual(row['status'], 'published')

    def test_cli_manifest_fallback_recovers_with_dangling_staged_input(self):
        self.validation_failed_task()
        original = self.root / 'original input.json'
        shutil.copy2(self.work / 'human.json', original)
        task = self.root / 'work_tree' / 'ab' / '123456abcdef'
        task.parent.mkdir(parents=True)
        shutil.copytree(self.work, task)
        (task / 'human.json').unlink()
        (task / 'human.json').symlink_to(self.root / 'missing.json')
        trace = self.root / 'failed.tsv'
        trace.write_text('name\thash\tnative_id\tstatus\texit\n'
                         'AF3_DATA_PIPELINE (human)\tab/123456\t123\tFAILED\t1\n')
        manifest = self.root / 'original.tsv'
        manifest.write_text('viral_id\thuman_id\tviral_json\thuman_json\n'
                            'human\thuman\toriginal input.json\toriginal input.json\n')
        script = Path(__file__).resolve().parents[1] / 'scripts/recover_cpu_outputs.py'
        audit = self.root / 'fallback.tsv'
        result = subprocess.run([sys.executable, str(script), '--trace', str(trace),
                                 '--work', str(self.root / 'work_tree'), '--validation-failures',
                                 '--input-manifest', str(manifest), '--precomputed', str(self.published),
                                 '--audit', str(audit), '--publish'], cwd=self.root,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with audit.open() as handle:
            row = next(csv.DictReader(handle, delimiter='\t'))
        self.assertEqual(row['status'], 'published')
        self.assertEqual(Path(row['input']).resolve(), original.resolve())
        self.assertEqual(row['normalizations'], '3:U>X')
        self.assertTrue((task / 'human.json').is_symlink())
        self.assertFalse((task / 'human.json').exists())

    def test_manifest_fallback_does_not_replace_present_staged_input(self):
        wrong = self.root / 'wrong.json'
        wrong.write_text('{}')
        row = {**self.row, 'input': str(wrong)}
        self.assertEqual(recover(row, self.published)['status'], 'validated_candidate')
        self.original['modelSeeds'] = [99]
        (self.work / 'human.json').write_text(json.dumps(self.original))
        # An available but mismatched staged input must still fail validation.
        row['input'] = str(self.root / 'missing.json')
        self.assertEqual(recover(row, self.published)['status'], 'unavailable_or_invalid')

    def test_manifest_fallback_keeps_identity_and_output_checks(self):
        nested = self.validation_failed_task()
        staged = self.work / 'human.json'
        original = self.root / 'original.json'
        staged.rename(original)
        row = {**self.row, 'input': str(original)}
        nested.unlink()
        result = recover(row, self.published, validation_failures=True)
        self.assertIn('node scratch', result['error'])
        self.original['name'] = 'other'
        original.write_text(json.dumps(self.original))
        result = recover(row, self.published, validation_failures=True)
        self.assertIn('Original input name differs', result['error'])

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

    def make_interrupted_trace(self):
        task = self.root / "work_tree" / "ab" / "123456abcdef"
        task.parent.mkdir(parents=True)
        shutil.copytree(self.work, task)
        failed = task.parent / "fedcbabcdef"
        shutil.copytree(self.work, failed)
        (failed / ".exitcode").write_text("1\n")
        trace = self.root / "trace.tsv"
        fields = ["name", "hash", "native_id", "status", "exit"]
        rows = [
            ["AF3_DATA_PIPELINE (human)", "ab/123456", "123", "ABORTED", "-"],
            ["AF3_DATA_PIPELINE (human)", "ab/123456", "123", "ABORTED", "-"],
            ["AF3_DATA_PIPELINE (failed)", "ab/fedcba", "124", "FAILED", "1"],
            ["AF3_DATA_PIPELINE (completed)", "ab/123456", "125", "COMPLETED", "0"],
        ]
        with trace.open("w", newline="") as handle:
            writer = csv.writer(handle, delimiter="\t")
            writer.writerow(fields)
            writer.writerows(rows)
        return trace, task

    def test_trace_discovers_only_unique_exit_zero_interrupted_tasks(self):
        trace, task = self.make_interrupted_trace()
        candidates = candidates_from_trace(trace, self.root / "work_tree")
        self.assertEqual(candidates, [{"chain": "human", "native_id": "123", "workdir": str(task.resolve())}])

    def test_ambiguous_trace_hash_does_not_select_a_directory(self):
        trace, task = self.make_interrupted_trace()
        shutil.copytree(task, task.parent / "123456fffffff")
        with self.assertRaisesRegex(ValueError, "Ambiguous task hash"):
            candidates_from_trace(trace, self.root / "work_tree")

    def test_cli_recovers_from_trace_without_candidate_inventory(self):
        trace, _ = self.make_interrupted_trace()
        script = Path(__file__).resolve().parents[1] / "scripts/recover_cpu_outputs.py"
        audit = self.root / "audit.tsv"
        result = subprocess.run([sys.executable, str(script), "--trace", str(trace),
                                 "--work", str(self.root / "work_tree"),
                                 "--precomputed", str(self.published), "--audit", str(audit), "--publish"],
                                capture_output=True, text=True, check=True)
        self.assertIn('"published": 1', result.stdout)
        self.assertTrue((self.published / "human_data.json").is_file())
        with audit.open() as handle:
            self.assertEqual(len(list(csv.DictReader(handle, delimiter="\t"))), 1)

    def test_missing_inventory_reports_actionable_error_without_traceback(self):
        script = Path(__file__).resolve().parents[1] / "scripts/recover_cpu_outputs.py"
        result = subprocess.run([sys.executable, str(script), "--candidates", str(self.root / "missing.tsv"),
                                 "--audit", str(self.root / "audit.tsv")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Cannot read recovery inputs", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.root / "audit.tsv").exists())

    def test_parallel_cli_publication_and_manifest_match_serial_validation(self):
        trace, task = self.make_interrupted_trace()
        manifest = self.root / "pairs.tsv"
        fields = ["id", "viral_id", "viral_json", "human_id", "human_json"]
        with manifest.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
            writer.writeheader()
            for human in ("human", "missing"):
                writer.writerow({"id": "pair_" + human, "viral_id": "human",
                                 "viral_json": str(task / "human.json"), "human_id": human,
                                 "human_json": str(task / (human + ".json"))})
        script = Path(__file__).resolve().parents[1] / "scripts/recover_cpu_outputs.py"
        pending = self.root / "pending.tsv"
        publication_audit = self.root / "publications.tsv"
        result = subprocess.run([
            sys.executable, str(script), "--trace", str(trace), "--work", str(self.root / "work_tree"),
            "--precomputed", str(self.published), "--audit", str(self.root / "audit.tsv"),
            "--publish", "--workers", "2", "--manifest", str(manifest),
            "--remaining-manifest", str(pending), "--publication-audit", str(publication_audit)],
            capture_output=True, text=True, check=True,
            env={**os.environ, "SLURM_CPUS_PER_TASK": "3"})
        self.assertIn("Recovering outputs", result.stderr)
        self.assertIn("Checking publications", result.stderr)
        self.assertIn("2/2", result.stderr)
        self.assertIn("ETA", result.stderr)
        serial_pending = self.root / "serial_pending.tsv"
        summary = remaining_manifest(manifest, self.published, serial_pending,
                                     self.root / "serial_publications.tsv")
        self.assertEqual(summary["remaining_manifest_rows"], 1)
        self.assertEqual(pending.read_text(), serial_pending.read_text())
        with publication_audit.open() as handle:
            statuses = {r["chain"]: r["status"] for r in csv.DictReader(handle, delimiter="\t")}
        self.assertEqual(statuses, {"human": "validated_published", "missing": "needs_work"})

    def test_worker_count_cannot_oversubscribe_slurm_allocation(self):
        script = Path(__file__).resolve().parents[1] / "scripts/recover_cpu_outputs.py"
        result = subprocess.run([
            sys.executable, str(script), "--trace", str(self.root / "unused.tsv"),
            "--audit", str(self.root / "unused_audit.tsv"), "--workers", "2"],
            capture_output=True, text=True, env={**os.environ, "SLURM_CPUS_PER_TASK": "2"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("one CPU reserved", result.stderr)
        self.assertFalse((self.root / "unused_audit.tsv").exists())

    def test_cached_validation_is_reused_only_while_files_are_unchanged(self):
        recover(self.row, self.published, publish=True)
        destination = self.published / self.data.name
        source = self.work / "human.json"
        signature = file_signature(destination, source)
        payload = ("human", str(source), self.published, signature)
        with mock.patch("recover_cpu_outputs.validate_stable", side_effect=AssertionError("unnecessary parse")):
            self.assertEqual(check_publication(payload)["status"], "validated_published")
        # Replacing the output invalidates the signature and must revalidate it.
        destination.unlink()
        wrong = json.loads(json.dumps(self.output))
        wrong["modelSeeds"] = [99]
        destination.write_text(json.dumps(wrong))
        self.assertEqual(check_publication(payload)["status"], "needs_work")

    def test_changed_input_before_publication_is_rejected(self):
        result = recover(self.row, self.published)
        self.original["modelSeeds"] = [99]
        (self.work / "human.json").write_text(json.dumps(self.original))
        result = finish_publication(self.row, result, self.published, {})
        self.assertEqual(result["status"], "unavailable_or_invalid")
        self.assertFalse(self.published.exists())

    def test_progress_reports_completion(self):
        output = io.StringIO()
        with redirect_stderr(output):
            progress = Progress("Validation", 2)
            progress.advance()
            progress.advance()
        self.assertIn("Validation", output.getvalue())
        self.assertIn("2/2 (100.0%)", output.getvalue())
        self.assertIn("ETA", output.getvalue())

    def test_publication_audit_is_retained_if_validation_is_interrupted(self):
        manifest = self.root / "pairs.tsv"
        manifest.write_text("id\tviral_id\tviral_json\thuman_id\thuman_json\n"
                            f"pair\thuman\t{self.work / 'human.json'}\thuman\t{self.work / 'human.json'}\n")
        def interrupted(*args):
            yield {"chain": "human", "input": "input.json", "data": "data.json",
                   "status": "validated_published", "error": ""}
            raise RuntimeError("interrupted")
        audit, pending = self.root / "audit.tsv", self.root / "pending.tsv"
        with mock.patch("recover_cpu_outputs.parallel_results", side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                remaining_manifest(manifest, self.published, pending, audit)
        with audit.open() as handle:
            self.assertEqual(len(list(csv.DictReader(handle, delimiter="\t"))), 1)
        self.assertFalse(pending.exists())


if __name__ == "__main__":
    unittest.main()
