#!/bin/bash
#SBATCH -N 1
#SBATCH -c 2
#SBATCH -p htc
#SBATCH -q public
#SBATCH --time=0-03:50:00
#SBATCH --mem=8G
#SBATCH -o logs/af3_split_gpu.%j.out
#SBATCH -e logs/af3_split_gpu.%j.err
#SBATCH --export=ALL

set -euo pipefail

cd "${SLURM_SUBMIT_DIR}"
mkdir -p logs workflow/manifests results summaries

module load mamba/latest || true
module load apptainer || true
module load squashfs-4.6.1-gcc-11.2.0 || true
module load cuda-12.6.1-gcc-12.1.0 || true
module load openjdk-17.0.3_7-gcc-12.1.0 || true

export NXF_VER="${NXF_VER:-25.10.3}"
export NXF_OPTS="${NXF_OPTS:--Xms1g -Xmx4g}"
export NXF_SINGULARITY_CACHEDIR="${NXF_SINGULARITY_CACHEDIR:-/scratch/$USER/apptainer_cache}"
export NXF_APPTAINER_CACHEDIR="${NXF_APPTAINER_CACHEDIR:-/scratch/$USER/apptainer_cache}"
mkdir -p "$NXF_SINGULARITY_CACHEDIR" "$NXF_APPTAINER_CACHEDIR" workflow/bin

if [[ ! -x workflow/bin/nextflow ]]; then
    curl -fsSL https://get.nextflow.io -o workflow/bin/nextflow
    chmod +x workflow/bin/nextflow
fi

chmod +x workflow/af3_split/*.py
export PATH="$PWD/workflow/bin:$PATH"
hash -r
nextflow -version

RUN_SIZE="${RUN_SIZE:-smoke}"

if [[ "$RUN_SIZE" == "full" ]]; then
    manifest="workflow/manifests/m029_pairs_split_full.tsv"
    gpu_manifest="workflow/manifests/m029_pairs_split_full_precomputed.tsv"
    params="workflow/params/af3_split_gpu_full.yml"
    work_dir="work_split_gpu_full"
    outdir="results/af3_split_full"
    summary="summaries/m029_af3_scores_split_full.tsv"
else
    manifest="workflow/manifests/m029_pairs_split_smoke.tsv"
    gpu_manifest="workflow/manifests/m029_pairs_split_smoke_precomputed.tsv"
    params="workflow/params/af3_split_gpu_smoke.yml"
    work_dir="work_split_gpu_smoke"
    outdir="results/af3_split_smoke"
    summary="summaries/m029_af3_scores_split_smoke.tsv"
fi

python3 workflow/af3_split/make_precomputed_manifest.py \
    --manifest "$manifest" \
    --precomputed-dir "$outdir/precomputed" \
    --out "$gpu_manifest"

nextflow run workflow/af3_split/main.nf \
    -profile apptainer \
    -c workflow/conf/sol_split.config \
    -params-file "$params" \
    -work-dir "$work_dir" \
    -with-report "$outdir/nextflow_gpu_report.html" \
    -with-timeline "$outdir/nextflow_gpu_timeline.html" \
    -with-trace "$outdir/nextflow_gpu_trace.txt" \
    -resume

python3 workflow/scripts/summarize_af3_scores.py \
    --results "$outdir/predictions" "$outdir/prediction_archives" "$work_dir" \
    --manifest "$gpu_manifest" \
    --out "$summary"
