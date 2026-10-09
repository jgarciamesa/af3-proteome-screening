"""Reproduce the matched smoke-test comparison; user confirmed four CPUs per task."""
import csv
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'workflow/scripts'))
from compare_cpu_runtimes import seconds

OUT = Path(__file__).resolve().parent
clusters = {}
for label, name in [('Sol', 'sol_nextflow_cpu_trace.txt'), ('Phoenix', 'phoenix_nextflow_cpu_trace.txt')]:
    with (ROOT / name).open() as fh:
        rows = list(csv.DictReader(fh, delimiter='\t'))
    clusters[label] = {re.search(r'\((.*)\)$', r['name'])[1]: r for r in rows}
common = sorted(p for p in clusters['Sol'].keys() & clusters['Phoenix'].keys()
                if p != 'm029' and all(clusters[c][p]['status'] == 'COMPLETED'
                                       and clusters[c][p]['exit'] == '0' for c in clusters))
pairs = []
for protein in common:
    pair = {'protein_id': protein}
    for cluster in clusters:
        row = clusters[cluster][protein]
        cpu = float(row['%cpu'].rstrip('%'))
        pair.update({f'{cluster}_job_id': row['native_id'],
                     f'{cluster}_trace_cpu_percent': cpu,
                     f'{cluster}_trace_efficiency_proxy_percent': cpu / 4,
                     f'{cluster}_runtime_minutes': seconds(row['realtime']) / 60,
                     f'{cluster}_submission_to_completion_minutes': seconds(row['duration']) / 60})
    pairs.append(pair)

def write_tsv(name, rows):
    with (OUT / name).open('w', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter='\t')
        writer.writeheader()
        writer.writerows(rows)

summary = []
for cluster in clusters:
    cpu = [r[f'{cluster}_trace_cpu_percent'] for r in pairs]
    runtime = [r[f'{cluster}_runtime_minutes'] for r in pairs]
    duration = [r[f'{cluster}_submission_to_completion_minutes'] for r in pairs]
    summary.append({'cluster': cluster, 'matched_successful_humans': len(pairs),
                    'cpus_per_task_user_confirmed': 4,
                    'mean_trace_cpu_percent': statistics.mean(cpu),
                    'median_trace_cpu_percent': statistics.median(cpu),
                    'mean_trace_efficiency_proxy_percent': statistics.mean(cpu) / 4,
                    'median_trace_efficiency_proxy_percent': statistics.median(cpu) / 4,
                    'mean_runtime_minutes': statistics.mean(runtime),
                    'median_runtime_minutes': statistics.median(runtime),
                    'sum_runtime_hours': sum(runtime) / 60,
                    'mean_submission_to_completion_minutes': statistics.mean(duration),
                    'mean_non_execution_minutes': statistics.mean(d-t for d, t in zip(duration, runtime))})
write_tsv('matched_humans.tsv', pairs)
write_tsv('summary.tsv', summary)
metadata = {'matched_humans': len(common), 'excluded_m029': True,
            'allocation': 'User confirmed both runs used four CPUs per task; no Slurm accounting export available.',
            'notes': ['Efficiency proxy = Nextflow trace %cpu / 4; not Slurm TotalCPU/(AllocCPUS*ElapsedRaw).',
                      'Statistics are per-task means/medians, not allocation-weighted whole-run efficiency.',
                      'Matched runtime sums exclude unsuccessful work.',
                      'Non-execution time is duration minus realtime, not pure queue wait.'],
            'excluded_humans': [{'protein_id': p, **{c: clusters[c][p] for c in clusters}}
                                for p in sorted(clusters['Sol']) if p != 'm029' and p not in common]}
(OUT / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
print(json.dumps(summary, indent=2))
print('Phoenix faster:', sum(r['Phoenix_runtime_minutes'] < r['Sol_runtime_minutes'] for r in pairs), 'of', len(pairs))
print('Phoenix higher CPU:', sum(r['Phoenix_trace_cpu_percent'] > r['Sol_trace_cpu_percent'] for r in pairs), 'of', len(pairs))
for cluster in clusters:
    human = [r for p, r in clusters[cluster].items() if p != 'm029']
    print(cluster, 'all human elapsed task hours including failures:', sum(seconds(r['realtime']) for r in human)/3600)
