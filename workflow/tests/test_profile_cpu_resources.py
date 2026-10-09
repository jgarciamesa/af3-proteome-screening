"""Resource accounting regression tests: no live Slurm or plotting required."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import profile_cpu_resources as profile


class AccountingTests(unittest.TestCase):
    def records(self, state='COMPLETED', elapsed='600', total='00:20:00'):
        return [
            {'JobID': '101', 'State': state, 'ExitCode': '0:0', 'AllocCPUS': '4',
             'NNodes': '1', 'ElapsedRaw': elapsed, 'TotalCPU': total,
             'ReqMem': '24Gn', 'AllocTRES': 'cpu=4,mem=24G,node=1',
             'MaxRSS': '', 'NodeList': 'node1', 'Submit': '2026-10-08T10:00:00'},
            {'JobID': '101.batch', 'State': state, 'ExitCode': '0:0',
             'TotalCPU': '00:20:00', 'MaxRSS': '22020096K'},
            {'JobID': '101.extern', 'State': 'COMPLETED', 'ExitCode': '0:0',
             'TotalCPU': '00:10:00', 'MaxRSS': '999999999K'},
        ]

    def test_efficiency_and_no_parent_step_double_counting(self):
        result = profile.accounting('101', self.records())
        self.assertEqual(result['cpu_efficiency_percent'], 50)
        self.assertEqual(result['total_cpu_seconds'], 1200)
        self.assertEqual(result['max_step_rss_gib'], 21)
        self.assertEqual(result['rss_over_allocation_percent'], 87.5)
        self.assertEqual(result['rss_accounting_source'], '101.batch')

    def test_per_cpu_memory_and_batch_cpu_fallback(self):
        records = self.records(total='00:00:00')
        records[0]['AllocTRES'] = ''
        records[0]['ReqMem'] = '6Gc'
        result = profile.accounting('101', records)
        self.assertEqual(result['allocated_memory_gib'], 24)
        self.assertEqual(result['cpu_efficiency_percent'], 50)
        self.assertEqual(result['cpu_accounting_source'], '101.batch')

    def test_missing_data_is_not_zero(self):
        result = profile.accounting('missing', [])
        for field in ('cpu_efficiency_percent', 'max_step_rss_gib', 'allocated_memory_gib'):
            self.assertIsNone(result[field])
        self.assertIsNone(profile.memory_gib('-'))

    def test_oom_and_incomplete_jobs(self):
        self.assertTrue(profile.accounting('101', self.records(state='OUT_OF_MEMORY'))['oom'])
        self.assertIsNone(profile.accounting('101', self.records(state='RUNNING'))['cpu_efficiency_percent'])

    def test_memory_and_cpu_time_units(self):
        self.assertEqual(profile.memory_gib('24576 MB'), 24)
        self.assertEqual(profile.memory_gib('25769803776'), 24)
        self.assertEqual(profile.memory_gib('25165824', bare_unit='K'), 24)
        self.assertEqual(profile.cpu_seconds('1-01:02:03.5'), 90123.5)
        self.assertEqual(profile.cpu_seconds('20:30.5'), 1230.5)

    def test_cached_exclusion_retries_and_successful_summary(self):
        base = {'protein_id': 'long', 'native_id': '101', 'status': 'COMPLETED',
                'exit': '0', 'realtime': '10m', 'peak_rss': '-', '%cpu': '200'}
        failed = dict(base, native_id='102', status='FAILED', exit='137')
        oom_records = self.records(state='OUT_OF_MEMORY')
        for row in oom_records:
            row['JobID'] = row['JobID'].replace('101', '102')
            row['MaxRSS'] = '25165824K'
        cached = dict(base, status='CACHED')
        output = profile.join_rows([base, failed, cached], {'long': 2500},
                                  {'101': self.records(), '102': oom_records})
        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]['trace_cpu_percent'], 200)
        self.assertEqual(output[0]['cpu_efficiency_percent'], 50)
        summary = profile.bin_summary(output)[0]
        self.assertEqual(summary['attempts'], 2)
        self.assertEqual(summary['unique_proteins'], 1)
        self.assertEqual(summary['oom_attempts'], 1)
        self.assertEqual(summary['successful_attempts'], 1)
        self.assertEqual(summary['max_successful_rss_gib'], 21)

    def test_duplicate_allocation_records_rejected(self):
        records = self.records()
        with self.assertRaises(ValueError):
            profile.accounting('101', records + [records[0]])

    def test_pipe_delimited_accounting_export(self):
        text = '|'.join(profile.SACCT_FIELDS) + '\n'
        text += '|'.join(self.records()[0].get(k, '') for k in profile.SACCT_FIELDS) + '\n'
        self.assertEqual(profile.read_sacct(text)['101'][0]['AllocCPUS'], '4')


if __name__ == '__main__':
    unittest.main()
