# M029 AlphaFold3 Proteinfold Workflow on ASU Sol

This directory wraps `nf-core/proteinfold` 2.0.0 for M029-versus-human-proteome
AlphaFold3 inference on Sol.

## What It Does

1. Reads the single viral sequence from `M029.fasta`.
2. Reads each single-chain AlphaFold3 JSON in `proteome_data/`.
3. Builds one two-chain FASTA per viral-human pair.
4. Writes an nf-core/proteinfold samplesheet.
5. Runs `nf-core/proteinfold` 2.0.0 in `alphafold3` mode on Sol with Apptainer.
6. Collects pTM, ipTM, ranking score, and related confidence fields into a TSV.

## Important Note About Split MSA

`nf-core/proteinfold` 2.0.0 documents AlphaFold3 support, but its mode table lists
AlphaFold3 as not supporting the pipeline's split-MSA mode. The setup here follows
the recommended Nextflow command for `nf-core/proteinfold` 2.0.0 and routes the
AlphaFold3 run process to one A100 GPU. If a later proteinfold release adds
AlphaFold3 CPU data-pipeline and GPU inference splitting, the same generated inputs
and samplesheets should still be reusable.

## Sol Paths

These are encoded in `workflow/params/`:

- AlphaFold3 database: `/data/alphafold/alphafold3/db_20250131`
- AlphaFold3 weights: `/scratch/jgarc111/alphafold3/models/af3.bin`
- ASU AF3 container path used by Research Computing docs:
  `/packages/apps/simg/alphafold-3.0.1.sif`

The nf-core run uses the `apptainer` profile. The Sol config enables NVIDIA
passthrough with `--nv` and requests the `htc` partition with `public` QOS.
AlphaFold3 inference tasks request one A100 and 12 CPU cores so four jobs can
pack onto Sol nodes with four A100s and 48 cores.
Only the AlphaFold3 inference process is forced to use ASU's local AF3
container. Small nf-core helper steps use the pipeline's own containers because
they need utilities such as BioPython that are not present in the AF3 SIF.
The launch scripts set `NXF_VER=25.10.3` and install a project-local Nextflow
launcher at `workflow/bin/nextflow` if needed. This avoids Sol module wrappers
silently launching an older Nextflow version, which can fail while resolving the
`nf-schema@2.6.1` plugin used by current nf-core pipelines.
They also check for `mksquashfs`, which Apptainer needs when converting
nf-core Docker images into local SIF images.
On Sol this is provided by `squashfs-4.6.1-gcc-11.2.0`.

## Run The 10-Pair Smoke Test

From the project root on Sol:

```bash
sbatch workflow/run_smoke_on_sol.sbatch
```

Expected generated files:

- `workflow/input_fastas/smoke/*.fasta`
- `workflow/samplesheets/m029_pairs_smoke.csv`
- `workflow/manifests/m029_pairs_smoke.tsv`
- `results/proteinfold_af3_smoke/`
- `summaries/m029_af3_scores_smoke.tsv`

## Run The Full Proteome

After the smoke test succeeds:

```bash
sbatch workflow/run_full_on_sol.sbatch
```

Expected summary:

- `summaries/m029_af3_scores_full.tsv`

## Dev Split CPU/GPU Workflow

`nf-core/proteinfold` 2.0.0 runs AlphaFold3 as a single process. The dev branch
documents AlphaFold3 as split into a CPU data-pipeline step and a GPU inference
step. To test that path without disturbing the working 2.0.0 scripts:

```bash
sbatch workflow/run_smoke_dev_split_on_sol.sbatch
```

If the smoke test succeeds:

```bash
sbatch workflow/run_full_dev_split_on_sol.sbatch
```

These scripts use `nf-core/proteinfold -r master`, write to
`results/proteinfold_af3_dev_split_*`, use separate work directories
`work_dev_split_*`, and summarize scores to
`summaries/m029_af3_scores_dev_split_*.tsv`.

The completed smoke test showed that the dev branch still ran AlphaFold3 data
pipeline and inference inside one `RUN_ALPHAFOLD3` task for this setup, so it did
not avoid recomputing M029 for every pair.

## Experimental True Split Workflow

The direct-AF3 workflow in `workflow/af3_split/main.nf` is an experimental path
for the optimization we actually want:

1. `AF3_DATA_PIPELINE` runs `run_alphafold.py --run_inference=false` on CPU.
2. M029 is precomputed once, and each human protein is precomputed once.
3. `MAKE_PAIR_JSON` combines precomputed M029 and human chain data into pair JSONs.
4. `AF3_INFERENCE` runs `run_alphafold.py --run_data_pipeline=false` on one A100.

The true-split Sol config requests 4 CPU cores and 24 GB for
`AF3_DATA_PIPELINE`. A 2-core/16 GB smoke test improved CPU efficiency but slowed
the data-pipeline tasks and reached the full memory request, so 4 cores/24 GB is
the better full-screen setting. GPU inference requests 4 CPU cores, 24 GB, and
one A100 because Sol GPU jobs need at least 24 GB of requested memory, while the
smoke run showed each inference task needed about one minute and little host CPU.

Smoke test on Sol:

```bash
sbatch workflow/run_smoke_true_split_on_sol.sbatch
```

Inspect whether the split worked:

```bash
column -t -s $'\t' results/af3_true_split_smoke/nextflow_trace.txt | less -S
grep -R "Processing chain A took" work_true_split_smoke/*/*/.command.out | wc -l
```

For a 10-pair smoke test, M029 should have one CPU data-pipeline task, not one
repeated task per pair. Treat this workflow as validation-stage until its scores
are compared against the known-good nf-core run.

## Manual Nextflow Command

The smoke launcher runs this core command after generating the samplesheet:

```bash
nextflow run nf-core/proteinfold \
    -r 2.0.0 \
    -profile apptainer \
    -c workflow/conf/sol.config \
    -params-file workflow/params/af3_sol_smoke.yml \
    -resume
```

For the full run, use `workflow/params/af3_sol_full.yml` instead.
