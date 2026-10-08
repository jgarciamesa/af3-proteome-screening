#!/usr/bin/env python3
"""Compare matched AF3 CPU tasks in two Nextflow TSV traces; requires matplotlib."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import re
import statistics
import sys

UNITS = {'ms': .001, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}


def seconds(value):
    """Nextflow formatted durations, or raw milliseconds; missing stays missing."""
    value = (value or '').strip()
    if value in ('', '-', 'NA', 'null'):
        return None
    if re.fullmatch(r'\d+(?:\.\d+)?', value):
        return float(value) / 1000
    tokens = list(re.finditer(r'(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)', value))
    remainder = re.sub(r'(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)', '', value)
    if not tokens or remainder.strip():
        raise ValueError(f'Unrecognized Nextflow duration: {value!r}')
    return sum(float(t[1]) * UNITS[t[2]] for t in tokens)


def read_trace(path, process):
    tasks = {}
    counts = Counter()
    with path.open(newline='') as fh:
        reader = csv.DictReader(fh, delimiter='\t')
        required = {'name', 'status', 'exit', 'realtime'}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f'{path}: required columns: {sorted(required)}')
        for row in reader:
            name = row['name'].strip()
            match = re.fullmatch(r'(.+?)\s+\((.*)\)', name)
            proc = (row.get('process') or (match[1] if match else name)).split(':')[-1]
            if proc != process:
                continue
            counts['process_rows'] += 1
            status = row['status'].strip().upper()
            if status != 'COMPLETED' or row['exit'].strip() != '0':
                counts[f'excluded_{status or "UNKNOWN"}'] += 1
                continue
            runtime = seconds(row['realtime'])
            if runtime is None:
                counts['excluded_missing_realtime'] += 1
                continue
            protein = (row.get('tag') or (match[2] if match else '')).strip()
            if not protein or protein == '-':
                raise ValueError(f'{path}: cannot identify protein for {name!r}')
            if protein in tasks:
                raise ValueError(f'{path}: multiple successful tasks for {protein}; use one run trace')
            tasks[protein] = {
                'protein_id': protein, 'native_id': row.get('native_id', ''),
                'realtime_seconds': runtime,
                'duration_seconds': seconds(row.get('duration')),
                'cpus': row.get('cpus', ''), 'memory': row.get('memory', ''),
            }
            counts['included_successful'] += 1
    if not tasks:
        raise ValueError(f'{path}: no successful, uncached {process} tasks with realtime')
    return tasks, dict(counts)


def write_tsv(path, rows):
    with path.open('w', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter='\t')
        writer.writeheader()
        writer.writerows(rows)


def plot_comparison(pairs, outdir, labels):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    colors = ['#0072B2', '#D55E00']
    with plt.rc_context({'font.size': 10, 'pdf.fonttype': 42}):
        fig, axes = plt.subplots(1, 3, figsize=(13, 4.8), layout='constrained')
        for ax, field, title in zip(
            [axes[0], axes[2]], ['realtime', 'duration'],
            ['Task execution', 'Submission to completion'],
        ):
            tick_labels = []
            for index, label in enumerate(labels):
                values = [p[f'{label}_{field}_seconds'] / 60 for p in pairs
                          if p[f'{label}_{field}_seconds'] is not None]
                tick_labels.append(f'{label}\n(n={len(values)})')
                if values:
                    ax.boxplot([values], positions=[index + 1], widths=.4,
                               showfliers=False, medianprops={'color': 'black'})
                    # Deterministic offsets; show every observed task, including outliers.
                    positions = [index + 1 + .12 * math.sin(i * 2.4) for i in range(len(values))]
                    ax.scatter(positions, values, s=16, color=colors[index], alpha=.65)
                else:
                    ax.text(index + 1, .5, 'Unavailable', transform=ax.get_xaxis_transform(),
                            ha='center')
            ax.set(xticks=[1, 2], xticklabels=tick_labels, ylabel='Minutes per task', title=title)
            ax.set_ylim(bottom=0)
            ax.grid(axis='y', alpha=.2)
        x = [p[f'{labels[0]}_realtime_seconds'] / 60 for p in pairs]
        y = [p[f'{labels[1]}_realtime_seconds'] / 60 for p in pairs]
        upper = max(max(x), max(y), .001) * 1.08
        axes[1].scatter(x, y, s=24, color='#333333', alpha=.7)
        axes[1].plot([0, upper], [0, upper], '--', color='#777777', label='Equal runtime')
        axes[1].set(xlim=(0, upper), ylim=(0, upper),
                    xlabel=f'{labels[0]} execution (min)', ylabel=f'{labels[1]} execution (min)',
                    title='Same protein on both clusters')
        axes[1].set_aspect('equal', adjustable='box')
        axes[1].legend(loc='upper left', fontsize=8)
        fig.suptitle(f'AF3 CPU preparation — {len(pairs)} matched proteins')
        fig.supxlabel('Successful uncached tasks only; boxes: median and quartiles, whiskers: 1.5×IQR; dots: individual tasks', fontsize=9)
        for extension in ('png', 'pdf'):
            fig.savefig(outdir / f'cpu_runtime_comparison.{extension}', dpi=200, facecolor='white')
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sol-trace', type=Path, required=True)
    parser.add_argument('--phoenix-trace', type=Path, required=True)
    parser.add_argument('--outdir', type=Path, default=Path('summaries/cpu_runtime_comparison'))
    parser.add_argument('--process', default='AF3_DATA_PIPELINE')
    args = parser.parse_args()
    sol, sol_counts = read_trace(args.sol_trace, args.process)
    phoenix, phoenix_counts = read_trace(args.phoenix_trace, args.process)
    common = sorted(sol.keys() & phoenix.keys())
    if not common:
        raise ValueError('No matching protein IDs between traces')
    pairs = []
    for protein in common:
        pair = {'protein_id': protein}
        for label, tasks in [('Sol', sol), ('Phoenix', phoenix)]:
            pair.update({f'{label}_{key}': value for key, value in tasks[protein].items()
                         if key != 'protein_id'})
        denominator = pair['Phoenix_realtime_seconds']
        pair['Sol_over_Phoenix_runtime_ratio'] = (
            pair['Sol_realtime_seconds'] / denominator if denominator > 0 else None)
        pairs.append(pair)
    summary = []
    for label in ('Sol', 'Phoenix'):
        for metric in ('realtime', 'duration'):
            values = [p[f'{label}_{metric}_seconds'] for p in pairs
                      if p[f'{label}_{metric}_seconds'] is not None]
            summary.append({
                'cluster': label, 'metric': metric, 'matched_tasks_with_metric': len(values),
                'mean_minutes': statistics.mean(values) / 60 if values else None,
                'median_minutes': statistics.median(values) / 60 if values else None,
                'min_minutes': min(values) / 60 if values else None,
                'max_minutes': max(values) / 60 if values else None,
                'sum_task_hours': sum(values) / 3600 if values else None,
            })
    args.outdir.mkdir(parents=True, exist_ok=True)
    # Plot first so a missing dependency does not leave apparently complete reports.
    plot_comparison(pairs, args.outdir, ['Sol', 'Phoenix'])
    write_tsv(args.outdir / 'matched_tasks.tsv', pairs)
    write_tsv(args.outdir / 'summary.tsv', summary)
    metadata = {
        'traces': {'Sol': str(args.sol_trace.resolve()), 'Phoenix': str(args.phoenix_trace.resolve())},
        'process': args.process, 'row_counts': {'Sol': sol_counts, 'Phoenix': phoenix_counts},
        'matched_proteins': len(common), 'Sol_only': sorted(sol.keys() - phoenix.keys()),
        'Phoenix_only': sorted(phoenix.keys() - sol.keys()),
        'notes': [
            'Matched by protein ID; verify identical sequences, databases, container, and resources.',
            'Cached, failed, and missing-realtime rows excluded; includes M029 when matched.',
            'realtime is task execution; duration is submission to completion, including waiting.',
            'Sum of task times is not elapsed workflow time; tasks may overlap.',
            'Single-run differences do not establish hardware performance independently of load or caching.',
        ],
    }
    (args.outdir / 'comparison_metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(f'Matched proteins: {len(common)}; Sol-only: {len(metadata["Sol_only"])}; '
          f'Phoenix-only: {len(metadata["Phoenix_only"])}')
    print(f'{"Cluster":<10} {"Metric":<10} {"N":>5} {"Mean min":>10} {"Median min":>12}')
    for row in summary:
        if row['matched_tasks_with_metric']:
            print(f'{row["cluster"]:<10} {row["metric"]:<10} '
                  f'{row["matched_tasks_with_metric"]:>5} {row["mean_minutes"]:>10.2f} '
                  f'{row["median_minutes"]:>12.2f}')
    for label, counts in [('Sol', sol_counts), ('Phoenix', phoenix_counts)]:
        print(f'{label} trace accounting: {counts}')
    print(f'Graph and tables: {args.outdir.resolve()}')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, ImportError) as error:
        sys.exit(f'Error: {error}')
