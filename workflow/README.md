# M029 AlphaFold3 Split Workflow on ASU Sol

This workflow screens the viral M029 protein against human proteome entries with
AlphaFold3 on ASU Sol. It uses a direct AlphaFold3/Nextflow workflow that splits
CPU-only data preparation from GPU inference and avoids recomputing M029 for
every human protein.

## Current Strategy

The maintained path is:

1. Build one AlphaFold3 monomer JSON for M029.
2. Build one AlphaFold3 monomer JSON for each human protein in `proteome_data/`.
3. Run the AlphaFold3 data pipeline once per unique chain on CPU.
4. Combine precomputed M029 and human chain data into two-chain pair JSONs.
5. Run AlphaFold3 inference on one A100 GPU per pair.
6. Summarize ipTM, pTM, ranking score, and related confidence fields into a TSV.

## Important Files

- `workflow/af3_split/main.nf`: Nextflow pipeline for the CPU/GPU split.
- `workflow/af3_split/make_inputs.py`: creates monomer JSON inputs and the pair manifest from either `proteome_data/*.json` or a multi-record human proteome FASTA.
- `workflow/af3_split/merge_precomputed_json.py`: combines precomputed chain JSONs into pair JSONs.
- `workflow/conf/sol_split.config`: Slurm, Apptainer, and resource configuration for Sol.
- `workflow/conf/sol_split_cpu.config`: CPU-stage Sol config without GPU container flags.
- `workflow/conf/phoenix_split_cpu.config`: CPU-stage Phoenix config without GPU container flags.
- `workflow/params/af3_split_smoke.yml`: parameters for the smoke run.
- `workflow/params/af3_split_full.yml`: parameters for the full run.
- `workflow/run_smoke_split_on_sol.sbatch`: Sol launcher for a limited test set.
- `workflow/run_full_split_on_sol.sbatch`: Sol launcher for all available proteome JSONs.
- `workflow/run_cpu_split_on_sol.sbatch`: CPU-only data-pipeline launcher.
- `workflow/run_cpu_split_on_phoenix.sbatch`: Phoenix CPU-only data-pipeline launcher.
- `workflow/run_gpu_split_on_sol.sbatch`: GPU-only inference launcher from precomputed data.
- `workflow/scripts/summarize_af3_scores.py`: collects AF3 confidence metrics into a TSV.
- `workflow/docs/m029_af3_split_pipeline_explainer.pdf`: detailed technical/scientific explanation.

## Sol Paths

These paths are encoded in the parameter/config files:

- AlphaFold3 database: `/data/alphafold/alphafold3/db_20250131`
- AlphaFold3 model directory: `/scratch/jgarc111/alphafold3/models`
- AlphaFold3 container: `/packages/apps/simg/alphafold-3.0.1.sif`

The config explicitly binds `/data/alphafold` and `/scratch/jgarc111` into the
Apptainer container so the direct AlphaFold3 runner can see the ASU databases and
model weights.

## Resource Settings

The current Sol settings are:

| Process | Role | CPU | Memory | GPU |
| --- | --- | ---: | ---: | ---: |
| `AF3_DATA_PIPELINE` | per-chain database/MSA/template prep | 4 | 24 GB | none |
| `MAKE_PAIR_JSON` | merge precomputed chains | 1 | 4 GB | none |
| `AF3_INFERENCE` | per-pair AF3 model inference | 4 | 24 GB | 1 A100 |

These settings come from smoke-run profiling. A 2-core/16 GB CPU data-pipeline
test improved CPU efficiency but slowed tasks and reached the full memory
request, so 4 cores/24 GB is the safer full-screen setting. Sol GPU jobs require
at least 24 GB requested memory.

## Run The Smoke Test

From the project root on Sol:

```bash
sbatch workflow/run_smoke_split_on_sol.sbatch
```

By default, the launchers read existing single-protein JSONs from `proteome_data/`.
To start from one large human proteome FASTA instead, pass `HUMAN_FASTA` at
submission time:

```bash
HUMAN_FASTA=/path/to/human_proteome.fasta sbatch workflow/run_smoke_split_on_sol.sbatch
```

For a non-default JSON directory, use:

```bash
HUMAN_JSON_DIR=/path/to/proteome_jsons sbatch workflow/run_smoke_split_on_sol.sbatch
```

The smoke launcher currently controls the sample count with `--limit` in:

```bash
workflow/run_smoke_split_on_sol.sbatch
```

Change that value when moving between 10, 50, or larger test runs.

## Run The Full Proteome

After smoke testing:

```bash
sbatch workflow/run_full_split_on_sol.sbatch
```

For very large campaigns, consider chunking the proteome so the parent Nextflow
driver does not have to remain alive for the entire full-screen runtime under
`htc` walltime limits.

## Run CPU And GPU Stages Separately

The split workflow supports three stages:

- `all`: run CPU data pipeline, pair JSON generation, GPU inference, and summary.
- `cpu`: run only AF3 data-pipeline jobs and publish precomputed chain JSONs.
- `gpu`: consume precomputed chain JSONs, run inference, and summarize scores.

Run CPU precompute on Sol:

```bash
# smoke, default 50 samples
sbatch workflow/run_cpu_split_on_sol.sbatch

# smoke from one multi-record human FASTA
HUMAN_FASTA=/path/to/human_proteome.fasta sbatch workflow/run_cpu_split_on_sol.sbatch

# full dataset
RUN_SIZE=full sbatch workflow/run_cpu_split_on_sol.sbatch
```

For the smoke CPU launcher, change the sample count without editing the file:

```bash
LIMIT=500 sbatch workflow/run_cpu_split_on_sol.sbatch
```

The CPU stage writes:

- `results/af3_split_smoke/precomputed/`
- `workflow/manifests/m029_pairs_split_smoke.tsv`

The CPU launcher uses `workflow/conf/sol_split_cpu.config`, which does not pass
Apptainer's `--nv` flag. That makes it the safer starting point if you adapt the
CPU stage for a separate CPU-only cluster. On a different cluster, update the
module names, container path, database/model paths, queue/QOS values, and bind
mounts, then copy the resulting `precomputed/` directory and manifest back to
Sol with `scp -r ... sol:/scratch/jgarc111/af3-cribbs/...`.

For Phoenix, use the existing `af3` mamba environment. It should provide
Python and `squashfs-tools`:

```bash
module load mamba/latest
source activate af3
```

The Phoenix CPU launcher assumes `/usr/bin/apptainer` is available on compute
nodes, defaults to the image `/home/jgarc111/alphafold-3.0.1.sif`, loads
`mamba/latest` and `openjdk-17.0.3_7-4s`, activates the `af3` environment,
and runs the CPU stage:

```bash
sbatch workflow/run_cpu_split_on_phoenix.sbatch
```

The Phoenix CPU Nextflow driver uses the `public` partition and requests seven
days (`7-00:00:00`) so it can
supervise the full campaign. Individual CPU tasks retain their 230-minute limit.

Set these environment variables if Phoenix paths differ from Sol:

```bash
AF3_CONTAINER=/path/to/alphafold-3.0.1.sif \
PHOENIX_APPTAINER_RUN_OPTIONS="--bind /path/to/db:/data/alphafold --bind /path/to/scratch:/scratch/jgarc111" \
sbatch workflow/run_cpu_split_on_phoenix.sbatch
```

After moving those files back to Sol from a CPU-only cluster, run the GPU stage:

```bash
# smoke
sbatch workflow/run_gpu_split_on_sol.sbatch

# full dataset
RUN_SIZE=full sbatch workflow/run_gpu_split_on_sol.sbatch
```

The GPU launcher creates a handoff manifest with explicit precomputed paths:

- `workflow/manifests/m029_pairs_split_smoke_precomputed.tsv`
- `workflow/manifests/m029_pairs_split_full_precomputed.tsv`

## Inode Mitigation

For the CPU-stage file inventory and proposed reductions, see
[CPU inode investigation](docs/cpu_inode_plan.md). The CPU process already
publishes only one data JSON per chain; persistent Nextflow task files,
generated monomer inputs, per-chain directories, and copied outputs are the
remaining targets. The plan covers flat outputs, optional hard links, inputs
generated in scratch, small CPU batches, and archived campaign handoffs.

The separate Sol/Phoenix CPU launchers now:

- Allow up to 1,000 outstanding Nextflow executor tasks (`queueSize = 1000`).
  Pending and running jobs share this limit; Slurm account/QOS limits and
  available resources determine actual running concurrency. The submission
  rate remains 20 jobs per second (`submitRateLimit = '20 sec'`).
- Validate each data JSON against the original chain name, sequence, chain ID,
  and seed, including reusable MSA/template fields, before declaring success.
  Publication errors fail the workflow, preventing successful-run cleanup.
- Stage the validator and pair-merge helper from the workflow checkout as
  Nextflow file inputs. Helpers no longer depend on a cluster-specific
  `af3_bin` path; a missing validator fails before expensive searches start.
- Retry each CPU task up to twice (three total attempts), then fail the run.
  Retries retain the existing CPU/memory/time requests; persistent OOM or timeout
  failures still need investigation. Failed/interrupted runs retain work/cache
  for `-resume`, and regenerating identical inputs/manifests preserves timestamps.
- Publish flat `precomputed/<id>_data.json` outputs. The GPU handoff generator
  supports both flat and legacy `<id>/<id>_data.json` layouts; flat takes priority.
- Select hard-link publication when persistent work/results share a filesystem,
  and copies otherwise. Set `CPU_PUBLISH_MODE=copy` if the filesystem disallows
  hard links. Scratch input staging remains symlinks because node scratch may
  be a separate filesystem.
- Enable `cleanup = true` by default in the CPU configs, removing work only
  after the entire run and publication finish successfully. Durable copied or
  hard-linked precomputed outputs survive. Successful-run task logs are removed;
  published Nextflow trace/report/timeline files remain. This does not reduce
  peak inode use during an unfinished run.

To retain successful CPU work and ordinary resume state for debugging:

```bash
CPU_CLEANUP=false sbatch workflow/run_cpu_split_on_sol.sbatch
# The same variables are supported by run_cpu_split_on_phoenix.sbatch.
CPU_PUBLISH_MODE=copy sbatch workflow/run_cpu_split_on_sol.sbatch
```

All-stage and GPU launchers keep their existing cleanup/retry configurations.
The CPU process's flat output and validation also apply to all-stage runs.
Changing the CPU task script/output layout invalidates old task cache matches:
the first run after this upgrade recomputes old CPU tasks. To resume an existing
unfinished campaign without recomputing, finish it with its original workflow
version and apply this upgrade to the next campaign. After successful cleanup,
rerunning the CPU launcher recomputes chains; use the GPU launcher for the next
stage. Automatic reuse of published precompute after cleanup is not implemented.

Proteome-scale AF3 runs can create many files. To reduce inode pressure:

1. Run in chunks, for example 500 or 1000 pairs per chunk.
2. Use CPU/GPU stages separately so the CPU work directories can be cleaned once
   precomputed JSONs are safely copied.
3. In GPU-stage parameter files, `archive_predictions: true` stores each pair's
   prediction directory as one tarball under `prediction_archives/`.
4. In GPU-stage parameter files, `publish_pair_jsons: false` avoids keeping
   reproducible pair JSONs as durable outputs.
5. After validating a chunk summary row count, clean that chunk's Nextflow work
   directory if resume is no longer needed.

The all-in-one smoke/full launchers keep unarchived prediction directories for
debuggability. The separate GPU launcher uses the more inode-conscious settings.

## Clean Up A Run

After all workflow jobs have finished, run from the project root:

```bash
make -n clean  # preview
make clean
```

This removes all smoke/full run artifacts: Nextflow work directories, results
(including precomputed chain data and predictions), summaries, Slurm logs,
generated input JSONs/manifests, and Nextflow cache/logs. Resume is no longer
available after cleanup. Copy any outputs you need before cleaning, and finish
the GPU stage before deleting CPU precomputed data.

Source FASTA files, `proteome_data/`, container images, model files, and workflow
code/tools are preserved.

## Expected Outputs

Smoke run outputs:

- `workflow/input_jsons/split_smoke/monomers/m029.json`
- `workflow/input_jsons/split_smoke/monomers/humans/*.json`
- `workflow/manifests/m029_pairs_split_smoke.tsv`
- `results/af3_split_smoke/precomputed/*_data.json`
- `results/af3_split_smoke/pair_jsons/*.json`
- `results/af3_split_smoke/predictions/<pair_id>/`
- `results/af3_split_smoke/nextflow_trace.txt`
- `summaries/m029_af3_scores_split_smoke.tsv`

Full run outputs use the same pattern with `split_full` and
`af3_split_full`.

## Validate A Run

Confirm task counts:

```bash
awk -F '\t' '
NR==1 { for (i=1; i<=NF; i++) h[$i]=i; next }
{
  split($h["name"], a, " \\(")
  count[a[1]]++
}
END { for (p in count) print p, count[p] }
' results/af3_split_smoke/nextflow_trace.txt | sort
```

For a 50-sample smoke run, expected counts are:

```text
AF3_DATA_PIPELINE 51
AF3_INFERENCE 50
MAKE_PAIR_JSON 50
```

That means M029 was precomputed once, each human protein was precomputed once,
and each pair was inferred once.

Summarize runtimes by section:

```bash
python3 - <<'PY'
import csv, re, statistics
from collections import defaultdict
from pathlib import Path

trace = Path("results/af3_split_smoke/nextflow_trace.txt")

def seconds(value):
    total = 0.0
    units = {"ms":0.001, "s":1, "sec":1, "m":60, "min":60, "h":3600, "d":86400}
    for n, u in re.findall(r"([\d.]+)\s*([A-Za-z]+)", value or ""):
        total += float(n) * units.get(u.lower(), 0)
    return total

rows = list(csv.DictReader(trace.open(), delimiter="\t"))
groups = defaultdict(list)
for row in rows:
    proc = row.get("name", "").split(" (")[0]
    groups[proc].append(seconds(row.get("realtime") or row.get("duration") or ""))

print(f"{'section':24s} {'n':>5s} {'total_min':>10s} {'avg_min':>10s} {'median':>10s} {'max_min':>10s}")
for proc, ds in sorted(groups.items(), key=lambda kv: sum(kv[1]), reverse=True):
    print(f"{proc[:24]:24s} {len(ds):5d} {sum(ds)/60:10.1f} {statistics.mean(ds)/60:10.1f} {statistics.median(ds)/60:10.1f} {max(ds)/60:10.1f}")
PY
```

Check representative child jobs:

```bash
seff <AF3_DATA_PIPELINE_child_job_id>
seff <AF3_INFERENCE_child_job_id>
```

## Compare CPU Runtime On Sol And Phoenix

Save each cluster's `results/af3_split_smoke/nextflow_cpu_trace.txt` under a
distinct name before another run overwrites it (and before `make clean`). For an
all-stage Sol run, use `nextflow_trace.txt` instead; the script selects only
`AF3_DATA_PIPELINE` tasks.

Copy both traces to one machine, then run:

```bash
# Install in your chosen Python environment if matplotlib is not available.
python3 -m pip install matplotlib

python3 workflow/scripts/compare_cpu_runtimes.py \
    --sol-trace /path/to/sol_cpu_trace.txt \
    --phoenix-trace /path/to/phoenix_cpu_trace.txt \
    --outdir summaries/cpu_runtime_comparison
```

The comparison uses successful, uncached tasks with matching protein IDs,
including M029. Failed attempts, cached results, missing execution times, and
unmatched proteins are reported in `comparison_metadata.json`. Multiple successful
entries for the same protein are rejected; provide a single-run trace per cluster.
Matching IDs do not prove identical sequences: use the same input dataset,
container, databases, CPU count, and memory request on both clusters.

Outputs:

- `cpu_runtime_comparison.png` and `.pdf`: execution-time distributions, a
  paired scatter plot, and submission-to-completion distributions.
- `matched_tasks.tsv`: per-protein timings, job IDs, resource fields when
  available, and Sol/Phoenix execution-time ratios (above 1 means Phoenix was faster).
- `summary.tsv`: counts, mean/median/min/max minutes, and summed task-hours for
  the matched tasks.
- `comparison_metadata.json`: source paths, exclusions, unmatched IDs, and
  interpretation notes.

Nextflow's `realtime` measures task execution; `duration` measures time from
submission to completion, including waiting. The latter helps distinguish
execution performance from scheduling delays; it is not a pure queue-time
measurement. Summed task-hours are not total elapsed workflow time because jobs
run concurrently. The script supports formatted durations and raw milliseconds.
See the [Nextflow trace field definitions](https://docs.seqera.io/nextflow/reference/config/trace).

A single comparison reflects those runs' filesystem/cache conditions and cluster
load. Use repeated runs of the same sample set for a stronger performance comparison.

## Investigate CPU Memory And Efficiency Before Tuning

The saved 50-human smoke-test comparison, source traces, and accounting-export
commands are documented in [CPU smoke efficiency](docs/cpu_smoke_efficiency/README.md).

Use the full run's child-job accounting instead of a few `seff` reports. After
the CPU jobs finish, run on the cluster (change `--label` for Sol):

```bash
python3 workflow/scripts/profile_cpu_resources.py \
    --trace results/af3_split_smoke/nextflow_cpu_trace.txt \
    --manifest workflow/manifests/m029_pairs_split_smoke.tsv \
    --collect-slurm \
    --label Phoenix \
    --outdir summaries/phoenix_cpu_resources
```

The script reads `sacct` for the trace's **child** IDs, including job steps;
it does not submit jobs or change requests. It saves the accounting export,
per-attempt `task_resources.tsv`, `length_summary.tsv`, metadata, and PNG/PDF
plots of sequence length against memory, memory/allocation fraction, CPU
efficiency, and runtime. M029 is included. Failed/OOM attempts have distinct
markers and are retained; cached tasks are excluded. Missing metrics stay
missing. Resource allocations come from Slurm, without assuming 4 cores/24 GB.

If matplotlib is unavailable on the cluster, add `--no-plot`, copy the trace,
manifest, and saved `slurm_accounting.psv` to a machine with matplotlib, and run:

```bash
python3 workflow/scripts/profile_cpu_resources.py \
    --trace /path/to/phoenix_cpu_trace.txt \
    --manifest /path/to/m029_pairs_split_smoke.tsv \
    --sacct /path/to/slurm_accounting.psv \
    --label Phoenix \
    --outdir summaries/phoenix_cpu_resources
```

For manual accounting exports, use the trace's child IDs, **retain step rows**,
and use exactly these columns and units:

```bash
sacct --parsable2 --units=K --jobs=CHILD_ID_1,CHILD_ID_2 \
    --format=JobID,State,ExitCode,AllocCPUS,NNodes,ElapsedRaw,TotalCPU,ReqMem,AllocTRES,MaxRSS,NodeList,Submit \
    > slurm_accounting.psv
```

Interpretation:

- Allocated CPU efficiency is `100 * TotalCPU / (AllocCPUS * ElapsedRaw)`.
  At 4 allocated cores, 50% represents about 2 cores busy on average, not proof
  that a 2-core request would have the same runtime. Trace `%cpu` is a different
  measurement and is retained separately.
- Slurm `MaxRSS` is the largest sampled non-extern step/task RSS. The script
  does not sum unrelated maxima or parent/step CPU records. For this workflow's
  single-node batch jobs it is useful evidence, but plugin/cgroup settings and
  sampling affect whether it captures the whole process tree's true peak.
- Near-limit RSS indicates little measured headroom. `OUT_OF_MEMORY`, cgroup
  OOM messages, and killed subprocesses establish stronger evidence. OOM/failed
  peaks do not establish how much memory a successful run would need; successful
  summaries alone can hide the hardest sequences.
- Compare long sequences with short sequences on the same nodes and allocation;
  also check MSA depth and MSA/template-stage timings in `.command.err` or
  `.command.log`. High memory and low efficiency can coexist with I/O waits,
  serial work, or excessive search concurrency. Overall efficiency cannot
  distinguish these causes.

Use the table's `hash` to find the task's directory beneath
`work_split_cpu_smoke/`. For representative long/short tasks, inspect the actual
generated submission directives, HMMER commands, and errors:

```bash
rg '^#SBATCH' work_split_cpu_smoke/XX/TASK_PREFIX*/.command.run
rg -n -i -- 'out.of.memory|oom|killed|--cpu|deduplicat|took|Launching subprocess' \
    work_split_cpu_smoke/XX/TASK_PREFIX*/.command.err \
    work_split_cpu_smoke/XX/TASK_PREFIX*/.command.log
```

The current AF3 CPU command does not set `--jackhmmer_n_cpu`. Upstream AF3 3.0.1
defaults this to `min(multiprocessing.cpu_count(), 8)` and runs four protein
database searches concurrently. Check the installed container's source/help
and logged commands: default thread counts need not match the Slurm allocation.
This is a hypothesis to verify, not a reason to change requests immediately.
See [AF3 3.0.1 thread defaults](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/run_alphafold.py),
[search concurrency](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/src/alphafold3/data/pipeline.py),
[performance notes](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/docs/performance.md),
and [Slurm accounting definitions](https://slurm.schedmd.com/sacct.html).

Preserve these diagnostic files before `make clean`. Decide on memory tiers or
a controlled CPU/thread benchmark only after reviewing the measured failures,
headroom, and stage timings. No workflow resource requests are changed by this
diagnostic script.

## Score Table

The summary table contains one row per pair:

- `id`
- `viral_id`
- `human_id`
- `iptm`
- `ptm`
- `ranking_score`
- `fraction_disordered`
- `has_clash`
- `chain_iptm`
- `chain_ptm`
- `confidence_json`

For screening, start with `iptm`, then inspect `pTM`, `ranking_score`, and the
structure/confidence outputs for high-priority candidates. These are model
confidence metrics, not direct experimental binding measurements.
