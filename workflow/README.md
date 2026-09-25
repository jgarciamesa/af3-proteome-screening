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
