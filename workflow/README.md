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
- `workflow/af3_split/make_inputs.py`: creates monomer JSON inputs and the pair manifest.
- `workflow/af3_split/merge_precomputed_json.py`: combines precomputed chain JSONs into pair JSONs.
- `workflow/conf/sol_split.config`: Slurm, Apptainer, and resource configuration for Sol.
- `workflow/params/af3_split_smoke.yml`: parameters for the smoke run.
- `workflow/params/af3_split_full.yml`: parameters for the full run.
- `workflow/run_smoke_split_on_sol.sbatch`: Sol launcher for a limited test set.
- `workflow/run_full_split_on_sol.sbatch`: Sol launcher for all available proteome JSONs.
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

## Expected Outputs

Smoke run outputs:

- `workflow/input_jsons/split_smoke/monomers/m029.json`
- `workflow/input_jsons/split_smoke/monomers/humans/*.json`
- `workflow/manifests/m029_pairs_split_smoke.tsv`
- `results/af3_split_smoke/precomputed/*/*_data.json`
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
