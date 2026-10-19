"""Exercise actual launcher argument forwarding without Slurm or AlphaFold."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


LAUNCHER = Path(__file__).resolve().parents[1] / "run_cpu_split_on_phoenix.sbatch"


class LauncherTests(unittest.TestCase):
    def launch_arguments(self, overrides):
        script = LAUNCHER.read_text()
        fragment = "cpu_config=" + script.split("cpu_config=", 1)[1].split('echo "CPU stage complete."', 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "workflow/conf/phoenix_split_cpu.config"
            config.parent.mkdir(parents=True)
            config.write_text("// test\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("CPU_")}
            env.update(overrides)
            setup = '''
outdir='results/full space'
params='params.yml'
work_dir='work space'
cpu_publish_mode='link'
manifest="${CPU_MANIFEST:-original.tsv}"
nextflow() { printf '%s\\0' "$@" > captured.args; }
'''
            subprocess.run(["bash", "-ue", "-c", setup + fragment],
                           cwd=root, env=env, check=True, capture_output=True)
            return (root / "captured.args").read_bytes().decode().rstrip("\0").split("\0")

    def test_defaults_preserve_original_resume_and_report_paths(self):
        args = self.launch_arguments({})
        self.assertEqual(args[args.index("-c") + 1], "workflow/conf/phoenix_split_cpu.config")
        self.assertEqual(args[args.index("--manifest") + 1], "original.tsv")
        self.assertEqual(args[args.index("-with-trace") + 1], "results/full space/nextflow_cpu_trace.txt")
        self.assertEqual(args[-1], "-resume")

    def test_recovery_paths_and_specific_session_remain_single_arguments(self):
        args = self.launch_arguments({"CPU_REPORT_PREFIX": "summaries/recovery run/cpu",
                                     "CPU_MANIFEST": "remaining chains.tsv",
                                     "CPU_RESUME": "original-session-id"})
        self.assertEqual(args[args.index("-c") + 1], "workflow/conf/phoenix_split_cpu.config")
        self.assertEqual(args[args.index("--manifest") + 1], "remaining chains.tsv")
        self.assertEqual(args[args.index("-with-trace") + 1], "summaries/recovery run/cpu_trace.txt")
        self.assertEqual(args[-2:], ["-resume", "original-session-id"])

    def test_new_independent_rescue_session_and_separate_log(self):
        args = self.launch_arguments({'CPU_RESUME': 'none', 'CPU_REPORT_PREFIX': 'results/rescue normal'})
        self.assertNotIn('-resume', args)
        self.assertEqual(args[args.index('-log') + 1], 'results/rescue normal.log')

    def prepare_inputs(self, root, overrides):
        script = LAUNCHER.read_text()
        fragment = 'RUN_SIZE="${RUN_SIZE:' + script.split('RUN_SIZE="${RUN_SIZE:', 1)[1]
        fragment = fragment.split('# Hard links avoid', 1)[0]
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('CPU_', 'HUMAN_')) and k not in ('RUN_SIZE', 'LIMIT')}
        env.update({'RUN_SIZE': 'full', **overrides})
        return subprocess.run(['bash', '-ue', '-c', fragment], cwd=root,
                              env=env, capture_output=True, text=True)

    def existing_manifest(self, root, rows=True):
        (root / 'viral.json').write_text('{}')
        (root / 'human input.json').write_text('{}')
        manifest = root / 'remaining pairs.tsv'
        manifest.write_text('id\tviral_id\thuman_id\tviral_json\thuman_json\n' +
                            ('pair\tviral\thuman\tviral.json\thuman input.json\n' if rows else ''))
        return manifest

    def test_existing_manifest_skips_generation_without_raw_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.existing_manifest(root)
            before = (root / 'human input.json').stat().st_mtime_ns
            result = self.prepare_inputs(root, {'CPU_MANIFEST': manifest.name})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Validated 1 CPU manifest pairs.', result.stdout)
            self.assertEqual((root / 'human input.json').stat().st_mtime_ns, before)

    def test_missing_explicit_manifest_fails_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.prepare_inputs(Path(directory), {'CPU_MANIFEST': 'missing.tsv'})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Cannot use CPU manifest missing.tsv', result.stderr)

    def test_missing_monomer_input_fails_before_nextflow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.existing_manifest(root)
            (root / 'human input.json').unlink()
            result = self.prepare_inputs(root, {'CPU_MANIFEST': manifest.name})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Restore the original generated input JSONs', result.stderr)

    def test_empty_remaining_manifest_finishes_without_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.existing_manifest(root, rows=False)
            result = self.prepare_inputs(root, {'CPU_MANIFEST': manifest.name})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('nothing to submit', result.stdout)

    def test_fresh_run_still_generates_inputs_from_fasta(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'workflow/af3_split/make_inputs.py'
            source.parent.mkdir(parents=True)
            source.write_text((LAUNCHER.parent / 'af3_split/make_inputs.py').read_text())
            (root / 'M029.fasta').write_text('>M029\nACDEFGHIK\n')
            (root / 'human.fasta').write_text('>human\nLMNPQRSTV\n')
            result = self.prepare_inputs(root, {'HUMAN_FASTA': 'human.fasta'})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / 'workflow/manifests/m029_pairs_split_full.tsv').is_file())


if __name__ == "__main__":
    unittest.main()
