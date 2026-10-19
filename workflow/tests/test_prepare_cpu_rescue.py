"""Rescue preparation must select unresolved chains and preserve originals."""

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_cpu_rescue import failed_chains, prepare


class RescuePreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.trace = self.root / 'trace.tsv'
        self.logs = self.root / 'logs.txt'
        self.manifest = self.root / 'full.tsv'
        self.out = self.root / 'rescue'
        self.originals = {}
        pairs = []
        for chain in ('viral', 'identity', 'parser', 'memory', 'long', 'success'):
            record = {'name': chain, 'dialect': 'alphafold3', 'modelSeeds': [11], 'version': 1,
                      'sequences': [{'protein': {'id': 'A', 'sequence': 'ACDU'}}]}
            path = self.root / f'{chain}.json'
            path.write_text(json.dumps(record))
            self.originals[path] = path.read_bytes()
            if chain != 'viral':
                pairs.append(dict(id='pair_'+chain, human_id=chain, viral_id='viral',
                                  human_json=str(path), viral_json=str(self.root/'viral.json'),
                                  human_length='4', total_length='8'))
        with self.manifest.open('w', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(pairs[0]), delimiter='\t')
            writer.writeheader()
            writer.writerows(pairs)
        trace = []
        logs = []
        messages = {
            'identity': 'Done processing fold input identity.\nValueError: identity/identity_data.json: protein identity differs from input',
            'parser': 'convert_stockholm_to_a3m\nStopIteration',
            'memory': 'error: Detected 2 oom_kill events in StepId=123.batch.',
            'long': '#SBATCH --signal B:USR2@30',
            'success': '',
        }
        for index, (chain, text) in enumerate(messages.items(), 1):
            trace.append(dict(task_id=str(index), hash=f'ab/{index:06x}', name=f'AF3_DATA_PIPELINE ({chain})',
                              status='COMPLETED' if chain=='success' else 'FAILED',
                              exit='0' if chain=='success' else ('140' if chain=='long' else '1')))
            logs.append(f'\n=== {chain}: /work/ab/{index:06x}abcdef ===\n{text}\n')
        with self.trace.open('w', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(trace[0]), delimiter='\t')
            writer.writeheader()
            writer.writerows(trace)
        self.logs.write_text(''.join(logs))

    def test_targeted_groups_and_only_template_input_changes(self):
        summary = prepare(self.manifest, self.trace, self.logs, self.out, allow_no_templates=True)
        self.assertEqual(summary['manifest_rows'], dict(normal=2, identity=1, no_templates=1, highmem=2))
        for path, original in self.originals.items():
            self.assertEqual(path.read_bytes(), original)
        with (self.out/'normal.tsv').open() as handle:
            rows = {r['human_id']: r for r in csv.DictReader(handle, delimiter='\t')}
        self.assertEqual(rows['identity']['human_json'], str(self.root/'identity.json'))
        changed = json.loads(Path(rows['parser']['human_json']).read_text())
        original = json.loads((self.root/'parser.json').read_text())
        self.assertEqual(changed['sequences'][0]['protein'].pop('templates'), [])
        self.assertEqual(changed, original)
        self.assertNotIn('unpairedMsa', changed['sequences'][0]['protein'])
        with self.assertRaisesRegex(ValueError, 'already exists'):
            prepare(self.manifest, self.trace, self.logs, self.out, True)

    def test_requires_explicit_no_template_choice(self):
        with self.assertRaisesRegex(ValueError, '--allow-no-templates'):
            prepare(self.manifest, self.trace, self.logs, self.out)
        self.assertFalse(self.out.exists())

    def test_already_running_identity_retry_is_excluded(self):
        summary = prepare(self.manifest, self.trace, self.logs, self.out, True, exclude_identity=True)
        self.assertEqual(summary['identity_chains_excluded'], 1)
        self.assertEqual(summary['unresolved_human_chains'], 3)
        self.assertEqual(summary['manifest_rows'], dict(normal=1, identity=0, no_templates=1, highmem=2))

    def test_missing_original_fails_before_any_output_is_written(self):
        (self.root/'identity.json').unlink()
        with self.assertRaises(FileNotFoundError):
            prepare(self.manifest, self.trace, self.logs, self.out, True)
        self.assertFalse(self.out.exists())

    def test_unknown_failure_is_not_silently_retried(self):
        self.logs.write_text(self.logs.read_text().replace('convert_stockholm_to_a3m\nStopIteration', 'unknown failure'))
        with self.assertRaisesRegex(ValueError, 'Unclassified'):
            failed_chains(self.trace, self.logs)

    def test_later_success_excludes_previously_failed_chain(self):
        with self.trace.open('a') as handle:
            handle.write('10\tab/abcdef\tAF3_DATA_PIPELINE (identity)\tCOMPLETED\t0\n')
        self.assertNotIn('identity', failed_chains(self.trace, self.logs))


if __name__ == '__main__':
    unittest.main()
