"""Campaign counts must distinguish retry attempts from successful chains."""

import sys
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from inspect_cpu_run import command, summarize


class CampaignCountsTests(unittest.TestCase):
    def test_failed_attempt_then_success_counts_chain_once(self):
        trace = [
            {"name": "AF3_DATA_PIPELINE (a)", "status": "FAILED", "exit": "1"},
            {"name": "AF3_DATA_PIPELINE (a)", "status": "COMPLETED", "exit": "0"},
            {"name": "AF3_DATA_PIPELINE (b)", "status": "FAILED", "exit": "1"},
            {"name": "AF3_DATA_PIPELINE (b)", "status": "ABORTED", "exit": "-"},
            {"name": "AF3_DATA_PIPELINE (c)", "status": "CACHED", "exit": "0"},
            {"name": "MAKE_PAIR_JSON (a__b)", "status": "COMPLETED", "exit": "0"},
        ]
        counts, _, successful = summarize(trace, {"a", "b", "c", "d"})
        self.assertEqual(successful, {"a", "c"})
        self.assertEqual(counts["trace_attempt_records"], 5)
        self.assertEqual(counts["expected_chains_without_trace_success"], 2)
        self.assertEqual(counts["expected_chains_absent_from_trace"], 1)
        self.assertEqual(counts["chains_with_multiple_trace_attempts"], 2)

    def test_missing_trace_records_do_not_imply_unsubmitted(self):
        counts, _, _ = summarize([], {"a", "b"})
        self.assertEqual(counts["expected_chains_absent_from_trace"], 2)
        self.assertIn("omit submitted/aborted", counts["note"])

    def test_accounting_timeout_retains_readable_output_and_diagnostic(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "accounting.psv"
            with mock.patch("inspect_cpu_run.shutil.which", return_value="/bin/sacct"), \
                    mock.patch("inspect_cpu_run.subprocess.run", side_effect=subprocess.TimeoutExpired("sacct", 90)):
                command(["sacct"], output)
            self.assertEqual(output.read_text(), "")
            self.assertIn("timed out", output.with_suffix(".psv.stderr").read_text())


if __name__ == "__main__":
    unittest.main()
