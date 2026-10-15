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
manifest='original.tsv'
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


if __name__ == "__main__":
    unittest.main()
