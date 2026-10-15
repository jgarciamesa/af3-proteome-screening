#!/bin/bash
#SBATCH -N 1
#SBATCH -c 2
#SBATCH -p public
#SBATCH --time=7-00:00:00
#SBATCH --mem=8G
#SBATCH -o logs/af3_split_cpu_phoenix.%j.out
#SBATCH -e logs/af3_split_cpu_phoenix.%j.err
#SBATCH --export=ALL

set -euo pipefail

while [[ $# -gt 0 ]]; do
    case "$1" in
        --human-fasta)
            HUMAN_FASTA="$2"
            shift 2
            ;;
        --human-json-dir)
            HUMAN_JSON_DIR="$2"
            shift 2
            ;;
        --run-size)
            RUN_SIZE="$2"
            shift 2
            ;;
        --limit)
            LIMIT="$2"
            shift 2
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 2
            ;;
    esac
done

cd "${SLURM_SUBMIT_DIR}"
mkdir -p logs workflow/input_jsons workflow/manifests results summaries

module load mamba/latest || true
module load openjdk-17.0.3_7-4s || true

if [[ ! -x /usr/bin/apptainer ]]; then
    echo "Expected /usr/bin/apptainer on Phoenix compute nodes, but it is not executable here." >&2
    exit 1
fi

source activate "${CPU_ENV_NAME:-af3}"

export PHOENIX_CPU_ENV_BIN="$CONDA_PREFIX/bin"
export PATH="/usr/bin:$PATH"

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
LIMIT="${LIMIT:-50}"

if [[ -n "${HUMAN_FASTA:-}" ]]; then
    human_input_args=(--human-fasta "$HUMAN_FASTA")
else
    human_input_args=(--human-json-dir "${HUMAN_JSON_DIR:-proteome_data}")
fi

if [[ "$RUN_SIZE" == "full" ]]; then
    input_dir="workflow/input_jsons/split_full"
    manifest="workflow/manifests/m029_pairs_split_full.tsv"
    params="workflow/params/af3_split_cpu_full.yml"
    work_dir="work_split_cpu_full"
    outdir="results/af3_split_full"
    limit_args=()
else
    input_dir="workflow/input_jsons/split_smoke"
    manifest="workflow/manifests/m029_pairs_split_smoke.tsv"
    params="workflow/params/af3_split_cpu_smoke.yml"
    work_dir="work_split_cpu_smoke"
    outdir="results/af3_split_smoke"
    limit_args=(--limit "$LIMIT")
fi

python3 workflow/af3_split/make_inputs.py \
    --viral-fasta M029.fasta \
    "${human_input_args[@]}" \
    --outdir "$input_dir" \
    --manifest "$manifest" \
    "${limit_args[@]}" \
    --seed 11

# Hard links avoid duplicate output inodes when persistent work/results share a filesystem.
# Leave scratch input staging as symlinks: node scratch can be a different filesystem.
mkdir -p "$work_dir" "$outdir/precomputed"
cpu_publish_mode="${CPU_PUBLISH_MODE:-auto}"
if [[ "$cpu_publish_mode" == "auto" ]]; then
    cpu_publish_mode=$(python3 - "$work_dir" "$outdir/precomputed" <<'PYMODE'
import os
import sys
print("link" if os.stat(sys.argv[1]).st_dev == os.stat(sys.argv[2]).st_dev else "copy")
PYMODE
    )
fi
if [[ "$cpu_publish_mode" != "copy" && "$cpu_publish_mode" != "link" ]]; then
    echo "CPU_PUBLISH_MODE must be auto, copy, or link" >&2
    exit 2
fi
echo "CPU publication mode: $cpu_publish_mode; cleanup: ${CPU_CLEANUP:-false}"

cpu_config="workflow/conf/phoenix_split_cpu.config"
cpu_report_prefix="${CPU_REPORT_PREFIX:-$outdir/nextflow_cpu}"
if [[ ! -r "$cpu_config" ]]; then
    echo "CPU config is not readable: $cpu_config" >&2
    exit 2
fi
mkdir -p "$(dirname "$cpu_report_prefix")"
resume_args=(-resume)
if [[ -n "${CPU_RESUME:-}" ]]; then
    resume_args+=("$CPU_RESUME")
fi
echo "CPU config: $cpu_config; reports: $cpu_report_prefix; resume: ${CPU_RESUME:-last run}"

nextflow run workflow/af3_split/main.nf \
    -profile apptainer \
    -c "$cpu_config" \
    -params-file "$params" \
    --manifest "${CPU_MANIFEST:-$manifest}" \
    --cpu_publish_mode "$cpu_publish_mode" \
    -work-dir "$work_dir" \
    -with-report "${cpu_report_prefix}_report.html" \
    -with-timeline "${cpu_report_prefix}_timeline.html" \
    -with-trace "${cpu_report_prefix}_trace.txt" \
    "${resume_args[@]}"

echo "CPU stage complete."
echo "Precomputed data: $outdir/precomputed"
echo "Pair manifest: ${CPU_MANIFEST:-$manifest}"
