#!/bin/bash
#SBATCH -N 1
#SBATCH -c 2
#SBATCH -p htc
#SBATCH -q public
#SBATCH --time=0-03:50:00
#SBATCH --mem=8G
#SBATCH -o logs/af3_split_smoke.%j.out
#SBATCH -e logs/af3_split_smoke.%j.err
#SBATCH --export=ALL

set -euo pipefail

cd "${SLURM_SUBMIT_DIR}"
mkdir -p logs workflow/input_jsons workflow/manifests results summaries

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

if [[ -n "${HUMAN_FASTA:-}" ]]; then
    human_input_args=(--human-fasta "$HUMAN_FASTA")
else
    human_input_args=(--human-json-dir "${HUMAN_JSON_DIR:-proteome_data}")
fi

python3 workflow/af3_split/make_inputs.py \
    --viral-fasta M029.fasta \
    "${human_input_args[@]}" \
    --outdir workflow/input_jsons/split_smoke \
    --manifest workflow/manifests/m029_pairs_split_smoke.tsv \
    --limit 10 \
    --seed 11

set +e
nextflow run workflow/af3_split/main.nf \
    -profile apptainer \
    -c workflow/conf/sol_split.config \
    -params-file workflow/params/af3_split_smoke.yml \
    -work-dir work_split_smoke \
    -with-report results/af3_split_smoke/nextflow_report.html \
    -with-timeline results/af3_split_smoke/nextflow_timeline.html \
    -with-trace results/af3_split_smoke/nextflow_trace.txt \
    -resume
nf_status=$?
set -e

if [[ "$nf_status" -ne 0 ]]; then
    echo "Nextflow failed with exit status $nf_status"
    echo "Recent failed task stderr/stdout:"
    find work_split_smoke -path '*/.exitcode' -type f -print0 \
        | xargs -0 grep -l -E '^(1|2|126|127|137|139)$' \
        | tail -5 \
        | while read -r exitcode_file; do
            task_dir=$(dirname "$exitcode_file")
            echo "===== $task_dir/.exitcode ====="
            cat "$task_dir/.exitcode" || true
            echo "===== $task_dir/.command.err ====="
            tail -120 "$task_dir/.command.err" || true
            echo "===== $task_dir/.command.out ====="
            tail -80 "$task_dir/.command.out" || true
        done
    exit "$nf_status"
fi

python3 workflow/scripts/summarize_af3_scores.py \
    --results results/af3_split_smoke work_split_smoke \
    --manifest workflow/manifests/m029_pairs_split_smoke.tsv \
    --out summaries/m029_af3_scores_split_smoke.tsv
