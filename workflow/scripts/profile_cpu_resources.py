#!/usr/bin/env python3
"""Join AF3 CPU traces, sequence lengths, and Slurm accounting before tuning requests."""

import argparse
from collections import Counter, defaultdict
import csv
import io
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys

from compare_cpu_runtimes import seconds, write_tsv

SACCT_FIELDS = ('JobID', 'State', 'ExitCode', 'AllocCPUS', 'NNodes', 'ElapsedRaw',
                'TotalCPU', 'ReqMem', 'AllocTRES', 'MaxRSS', 'NodeList', 'Submit')
MISSING = ('', '-', 'NA', 'Unknown', 'None', 'null')


def number(value):
    if value is None or str(value).strip() in MISSING:
        return None
    return float(str(value).strip().rstrip('%'))


def memory_gib(value, bare_unit='B'):
    """Binary units. Raw Nextflow memory is bytes; sacct --units=K uses KiB."""
    if value is None or str(value).strip() in MISSING:
        return None
    match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*([KMGTPE]?)(?:i?B)?', str(value).strip(), re.I)
    if not match:
        raise ValueError(f'Unrecognized memory size: {value!r}')
    unit = (match[2] or bare_unit).upper()
    power = {'B': 0, 'K': 1, 'M': 2, 'G': 3, 'T': 4, 'P': 5, 'E': 6}[unit]
    return float(match[1]) * 1024 ** power / 1024 ** 3


def cpu_seconds(value):
    """Slurm TotalCPU: [days-]hours:minutes:seconds or minutes:seconds."""
    if value is None or str(value).strip() in MISSING:
        return None
    value = str(value).strip()
    days = 0
    if '-' in value:
        prefix, value = value.split('-', 1)
        days = int(prefix)
    fields = value.split(':')
    if len(fields) not in (2, 3):
        raise ValueError(f'Unrecognized Slurm CPU time: {value!r}')
    parts = [float(part) for part in fields]
    return days * 86400 + sum(part * 60 ** i for i, part in enumerate(reversed(parts)))


def lengths_from_manifest(path):
    lengths = {}
    with path.open(newline='') as fh:
        reader = csv.DictReader(fh, delimiter='\t')
        required = {'viral_id', 'viral_length', 'human_id', 'human_length'}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f'{path}: missing manifest columns {sorted(required)}')
        for row in reader:
            for chain in ('viral', 'human'):
                identifier, length = row[f'{chain}_id'], int(row[f'{chain}_length'])
                if length <= 0:
                    raise ValueError(f'{identifier}: invalid sequence length {length}')
                if identifier in lengths and lengths[identifier] != length:
                    raise ValueError(f'{identifier}: conflicting sequence lengths')
                lengths[identifier] = length
    return lengths


def cpu_trace(path):
    with path.open(newline='') as fh:
        reader = csv.DictReader(fh, delimiter='\t')
        if not {'name', 'status', 'native_id'}.issubset(reader.fieldnames or []):
            raise ValueError(f'{path}: requires name, status, native_id columns')
        rows = []
        for row in reader:
            match = re.fullmatch(r'(.+?)\s+\((.*)\)', row['name'].strip())
            process = (row.get('process') or (match[1] if match else row['name'])).split(':')[-1]
            if process != 'AF3_DATA_PIPELINE':
                continue
            tag = row.get('tag')
            row['protein_id'] = tag if tag and tag != '-' else (match[2] if match else '')
            if not row['protein_id']:
                raise ValueError(f'Cannot identify protein in {row["name"]!r}')
            rows.append(row)
    if not rows:
        raise ValueError('No AF3_DATA_PIPELINE rows found')
    return rows


def collect_sacct(rows):
    ids = sorted({row['native_id'] for row in rows
                  if row['status'].upper() != 'CACHED' and row['native_id'] not in MISSING})
    if not ids:
        raise ValueError('No uncached child-job IDs to query')
    if any(not re.fullmatch(r'\d+(?:_\d+)?', job) for job in ids):
        raise ValueError('Unexpected Slurm job ID; provide an exported --sacct file instead')
    output = []
    for start in range(0, len(ids), 100):
        # Include steps: MaxRSS normally lives on .batch, not the allocation row.
        result = subprocess.run(
            ['sacct', '--parsable2', '--units=K', '--starttime=1970-01-01',
             '--jobs=' + ','.join(ids[start:start + 100]),
             '--format=' + ','.join(SACCT_FIELDS)],
            text=True, capture_output=True, check=True,
        )
        lines = result.stdout.splitlines()
        if not lines or not lines[0].startswith('JobID|'):
            raise ValueError('sacct returned no recognizable header')
        output.extend(lines if start == 0 else lines[1:])
    return '\n'.join(output) + '\n'


def read_sacct(text):
    grouped = defaultdict(list)
    reader = csv.DictReader(io.StringIO(text), delimiter='|')
    if not set(SACCT_FIELDS).issubset(reader.fieldnames or []):
        raise ValueError('sacct export must include: ' + ','.join(SACCT_FIELDS))
    for original in reader:
        row = {key: (value or '').strip() for key, value in original.items() if key}
        job = row['JobID'].split('.')[0]
        if job:
            grouped[job].append(row)
    return grouped


def accounting(job_id, records):
    parents = [row for row in records if row['JobID'] == job_id]
    if len(parents) > 1:
        raise ValueError(f'{job_id}: multiple allocation records; narrow the accounting export dates')
    parent = parents[0] if parents else {}
    batch = next((row for row in records if row['JobID'] == job_id + '.batch'), {})
    cpus, nodes = number(parent.get('AllocCPUS')), number(parent.get('NNodes'))
    elapsed = number(parent.get('ElapsedRaw'))
    total_cpu = cpu_seconds(parent.get('TotalCPU'))
    cpu_source = job_id if total_cpu is not None else ''
    batch_cpu = cpu_seconds(batch.get('TotalCPU'))
    if (total_cpu is None or total_cpu == 0) and batch_cpu is not None:
        total_cpu, cpu_source = batch_cpu, job_id + '.batch'
    # Never add the parent and batch CPU totals: they often describe the same work.
    allocation = dict(part.split('=', 1) for part in parent.get('AllocTRES', '').split(',') if '=' in part)
    allocated_memory = memory_gib(allocation.get('mem'), bare_unit='M')
    reqmem = parent.get('ReqMem', '')
    if allocated_memory is None and reqmem:
        suffix = reqmem[-1] if reqmem[-1] in ('c', 'n') else ''
        factor = cpus if suffix == 'c' else nodes if suffix == 'n' else None
        if factor is not None:
            allocated_memory = memory_gib(reqmem[:-1], bare_unit='M') * factor
    peaks = [(memory_gib(row['MaxRSS'], bare_unit='K'), row['JobID']) for row in records
             if not row['JobID'].endswith('.extern') and row['MaxRSS'] not in MISSING]
    peak, peak_source = max(peaks) if peaks else (None, '')
    states = ';'.join(sorted({row['State'] for row in records if row['State']}))
    parent_state = (parent.get('State', '').split() or [''])[0].rstrip('+')
    finished = parent_state in {
        'COMPLETED', 'FAILED', 'OUT_OF_MEMORY', 'TIMEOUT', 'CANCELLED', 'NODE_FAIL', 'PREEMPTED',
    }
    efficiency = (100 * total_cpu / (cpus * elapsed)
                  if finished and cpus and elapsed and total_cpu is not None else None)
    return {
        'slurm_states': states, 'slurm_allocation_state': parent_state,
        'slurm_exit': parent.get('ExitCode', ''),
        'allocated_cpus': cpus, 'allocated_memory_gib': allocated_memory,
        'elapsed_seconds': elapsed, 'total_cpu_seconds': total_cpu,
        'cpu_efficiency_percent': efficiency, 'cpu_accounting_source': cpu_source,
        'max_step_rss_gib': peak, 'rss_accounting_source': peak_source,
        'rss_over_allocation_percent': 100 * peak / allocated_memory if peak is not None and allocated_memory else None,
        'oom': 'OUT_OF_MEMORY' in states, 'node': parent.get('NodeList', ''),
        'slurm_submit': parent.get('Submit', ''),
        'multiple_steps': any(not row['JobID'].endswith(('.batch', '.extern')) and
                              row['JobID'] != job_id for row in records),
    }


def join_rows(trace, lengths, sacct):
    output = []
    for row in trace:
        # Cached timings and IDs refer to earlier executions, not the current run.
        if row['status'].upper() == 'CACHED':
            continue
        job = row['native_id']
        record = {
            'protein_id': row['protein_id'], 'sequence_length': lengths.get(row['protein_id']),
            'job_id': job, 'task_id': row.get('task_id', ''), 'hash': row.get('hash', ''),
            'trace_status': row['status'], 'trace_exit': row.get('exit', ''),
            'trace_realtime_seconds': seconds(row.get('realtime')),
            'trace_peak_rss_gib': memory_gib(row.get('peak_rss')),
            'trace_cpu_percent': number(row.get('%cpu')),
        }
        record.update(accounting(job, sacct.get(job, [])))
        all_steps_completed = all((state.split() or [''])[0].rstrip('+') == 'COMPLETED'
                                  for state in record['slurm_states'].split(';'))
        record['successful'] = (row['status'] == 'COMPLETED' and row.get('exit') == '0'
                                and 'OUT_OF_MEMORY' not in record['slurm_states']
                                and record['slurm_allocation_state'] == 'COMPLETED'
                                and all_steps_completed)
        output.append(record)
    if not output:
        raise ValueError('No uncached task attempts available')
    return output


def length_bin(length):
    if length is None:
        return 'unknown'
    for boundary in (500, 1000, 2000):
        if length <= boundary:
            lower = {500: 1, 1000: 501, 2000: 1001}[boundary]
            return f'{lower}-{boundary}'
    return '>2000'


def bin_summary(rows):
    result = []
    for label in ('1-500', '501-1000', '1001-2000', '>2000', 'unknown'):
        group = [row for row in rows if length_bin(row['sequence_length']) == label]
        if not group:
            continue
        successful = [row for row in group if row['successful']]
        def values(field):
            return [row[field] for row in successful if row[field] is not None]
        rss, efficiency, runtime = (values(field) for field in
                                   ('max_step_rss_gib', 'cpu_efficiency_percent', 'trace_realtime_seconds'))
        result.append({
            'length_bin_aa': label, 'attempts': len(group),
            'unique_proteins': len({r['protein_id'] for r in group}),
            'successful_attempts': len(successful), 'oom_attempts': sum(r['oom'] for r in group),
            'successful_with_rss': len(rss), 'median_successful_rss_gib': statistics.median(rss) if rss else None,
            'max_successful_rss_gib': max(rss) if rss else None,
            'successful_with_efficiency': len(efficiency),
            'median_successful_cpu_efficiency_percent': statistics.median(efficiency) if efficiency else None,
            'successful_with_runtime': len(runtime),
            'median_successful_runtime_minutes': statistics.median(runtime) / 60 if runtime else None,
        })
    return result


def plot(rows, outdir, label):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    panels = [('max_step_rss_gib', 'Max step RSS (GiB)', None),
              ('rss_over_allocation_percent', 'RSS / allocated memory (%)', 100),
              ('cpu_efficiency_percent', 'Allocated CPU efficiency (%)', 100),
              ('trace_realtime_seconds', 'Task execution (minutes)', None)]
    with plt.rc_context({'font.size': 10, 'pdf.fonttype': 42}):
        fig, axes = plt.subplots(2, 2, figsize=(11, 8), layout='constrained')
        for ax, (field, ylabel, reference) in zip(axes.flat, panels):
            count = 0
            for condition, color, marker in [('Successful', '#0072B2', 'o'),
                                              ('OOM', '#D55E00', 'x'),
                                              ('Other / incomplete', '#666666', '^')]:
                selected = [r for r in rows if r['sequence_length'] is not None and r[field] is not None
                            and ('OOM' if r['oom'] else 'Successful' if r['successful'] else
                                 'Other / incomplete') == condition]
                if selected:
                    ax.scatter([r['sequence_length'] for r in selected],
                               [r[field] / 60 if field == 'trace_realtime_seconds' else r[field] for r in selected],
                               color=color, marker=marker, s=30, alpha=.75,
                               label=f'{condition} (n={len(selected)})')
                    count += len(selected)
            if reference is not None:
                ax.axhline(reference, color='#333333', linestyle='--', linewidth=1)
            ax.set(xlabel='Monomer sequence length (amino acids)', ylabel=ylabel)
            ax.set_xlim(left=0)
            ax.set_ylim(bottom=0)
            ax.grid(alpha=.15)
            if count:
                ax.legend(fontsize=8)
            else:
                ax.text(.5, .5, 'No measured data', transform=ax.transAxes, ha='center')
        fig.suptitle(f'{label}: AF3 CPU resources by sequence length')
        fig.supxlabel('Each point is an uncached attempt. Failed/OOM peaks do not estimate memory needed to finish.\n'
                      'MaxRSS is a sampled step metric; missing measurements are omitted, not zero.', fontsize=9)
        for extension in ('png', 'pdf'):
            fig.savefig(outdir / f'cpu_resource_profile.{extension}', dpi=200, facecolor='white')
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--collect-slurm', action='store_true', help='Read child-job accounting using sacct on the cluster')
    source.add_argument('--sacct', type=Path, help='Previously exported pipe-delimited sacct file (units=K)')
    parser.add_argument('--outdir', type=Path, default=Path('summaries/cpu_resource_profile'))
    parser.add_argument('--label', default='CPU run')
    parser.add_argument('--no-plot', action='store_true', help='Collect/analyze without matplotlib')
    args = parser.parse_args()
    trace = cpu_trace(args.trace)
    text = collect_sacct(trace) if args.collect_slurm else args.sacct.read_text()
    rows = join_rows(trace, lengths_from_manifest(args.manifest), read_sacct(text))
    args.outdir.mkdir(parents=True, exist_ok=True)
    (args.outdir / 'slurm_accounting.psv').write_text(text)
    write_tsv(args.outdir / 'task_resources.tsv', rows)
    write_tsv(args.outdir / 'length_summary.tsv', bin_summary(rows))
    metadata = {
        'label': args.label, 'trace': str(args.trace.resolve()), 'manifest': str(args.manifest.resolve()),
        'sacct': str(args.sacct.resolve()) if args.sacct else 'queried sacct; saved slurm_accounting.psv',
        'trace_cpu_rows': len(trace), 'cached_rows_excluded': sum(r['status'].upper() == 'CACHED' for r in trace),
        'attempts': len(rows), 'unique_proteins': len({r['protein_id'] for r in rows}),
        'states': dict(Counter(r['slurm_states'] or 'NO_ACCOUNTING' for r in rows)),
        'missing_lengths': sum(r['sequence_length'] is None for r in rows),
        'missing_slurm_accounting': sum(not r['slurm_states'] for r in rows),
        'missing_rss': sum(r['max_step_rss_gib'] is None for r in rows),
        'missing_cpu_efficiency': sum(r['cpu_efficiency_percent'] is None for r in rows),
        'notes': [
            'CPU efficiency = 100 * TotalCPU / (AllocCPUS * ElapsedRaw); only terminal allocations.',
            'Allocation TotalCPU preferred; .batch fallback when missing/zero. Never sum allocation and steps.',
            'MaxRSS is the maximum reported non-extern step/task RSS, not a sum of simultaneous processes.',
            'Slurm accounting sampling, plugins, and cgroup configuration affect peak accuracy.',
            'OOM/failed memory is censored: it does not establish enough memory to complete.',
            'Retries remain separate attempts; cached rows excluded. Successful-only bin summaries may have survivor bias.',
            'Length bins are descriptive; MSA depth and filesystem/cache/load can also affect memory and CPU use.',
            'Trace %cpu is preserved separately and is not seff allocated-CPU efficiency.',
            'Unknown metrics remain missing. No resource requests were changed.',
        ],
    }
    (args.outdir / 'profile_metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(json.dumps({k: v for k, v in metadata.items() if k not in ('notes', 'trace', 'manifest', 'sacct')}, indent=2))
    near_limit = sorted([r for r in rows if r['rss_over_allocation_percent'] is not None],
                        key=lambda r: r['rss_over_allocation_percent'], reverse=True)[:10]
    print('\nHighest measured memory fractions (includes failed attempts):')
    for row in near_limit:
        print(f'{row["job_id"]:>12} {row["protein_id"]:<35} '
              f'length={row["sequence_length"]} RSS={row["max_step_rss_gib"]:.2f} GiB '
              f'fraction={row["rss_over_allocation_percent"]:.1f}% {row["slurm_states"]}')
    if not args.no_plot:
        plot(rows, args.outdir, args.label)
    print(f'Outputs: {args.outdir.resolve()}')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, ImportError, subprocess.CalledProcessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            sys.exit(f'sacct failed: {error.stderr.strip()}')
        sys.exit(f'Error: {error}')
