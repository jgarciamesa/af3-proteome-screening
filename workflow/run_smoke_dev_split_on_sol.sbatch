#!/bin/bash
#SBATCH -N 1
#SBATCH -c 2
#SBATCH -p htc
#SBATCH -q public
#SBATCH --time=0-03:50:00
#SBATCH --mem=8G
#SBATCH -o logs/proteinfold_dev_split_smoke.%j.out
#SBATCH -e logs/proteinfold_dev_split_smoke.%j.err
#SBATCH --export=NONE

set -euo pipefail

cd "${SLURM_SUBMIT_DIR}"
mkdir -p logs workflow/input_fastas workflow/samplesheets workflow/manifests results summaries workflow/bin

module load mamba/latest || true
module load apptainer || true
module load squashfs-4.6.1-gcc-11.2.0 || true
module load cuda-12.6.1-gcc-12.1.0 || true
module load openjdk-17.0.3_7-gcc-12.1.0 || true

export NXF_VER="${NXF_VER:-25.10.3}"
export NXF_OPTS="${NXF_OPTS:--Xms1g -Xmx4g}"
export NXF_ASSETS="$PWD/workflow/nextflow-assets-dev-split"
export NXF_SINGULARITY_CACHEDIR="${NXF_SINGULARITY_CACHEDIR:-/scratch/$USER/apptainer_cache}"
export NXF_APPTAINER_CACHEDIR="${NXF_APPTAINER_CACHEDIR:-/scratch/$USER/apptainer_cache}"
mkdir -p "$NXF_SINGULARITY_CACHEDIR" "$NXF_APPTAINER_CACHEDIR" "$NXF_ASSETS"

cat > workflow/bin/jq <<'PYJQ'
#!/usr/bin/env python3
import json
import sys
from pathlib import Path
args = sys.argv[1:]
raw = False
if args and args[0] == "-r":
    raw = True
    args = args[1:]
if len(args) != 2 or args[0] != ".name":
    print("This lightweight jq shim only supports: jq -r '.name' <json>", file=sys.stderr)
    sys.exit(127)
value = json.loads(Path(args[1]).read_text()).get("name")
if value is None:
    sys.exit(1)
print(value if raw else json.dumps(value))
PYJQ
chmod +x workflow/bin/jq workflow/bin/extract_metrics.py

if [[ ! -x workflow/bin/nextflow ]]; then
    curl -fsSL https://get.nextflow.io -o workflow/bin/nextflow
    chmod +x workflow/bin/nextflow
fi

export PATH="$PWD/workflow/bin:$PATH"
hash -r
nextflow -version

if ! command -v mksquashfs >/dev/null 2>&1; then
    echo "ERROR: mksquashfs is not available, but Apptainer needs it to pull nf-core containers." >&2
    module avail squashfs 2>&1 || true
    exit 1
fi

apptainer exec \
    --bind "$PWD/workflow/bin/jq:/usr/bin/jq" \
    --bind "$PWD/workflow/bin/extract_metrics.py:/usr/bin/extract_metrics.py" \
    /packages/apps/simg/alphafold-3.0.1.sif \
    /bin/bash -lc '/usr/bin/jq -r .name proteome_data/sp_Q07021_C1QBP_HUMAN.json && /usr/bin/extract_metrics.py --name TEST_PREFLIGHT'

python3 workflow/scripts/make_af3_pair_fastas.py \
    --viral-fasta M029.fasta \
    --human-json-dir proteome_data \
    --outdir workflow/input_fastas/dev_split_smoke \
    --samplesheet workflow/samplesheets/m029_pairs_dev_split_smoke.csv \
    --manifest workflow/manifests/m029_pairs_dev_split_smoke.tsv \
    --limit 10

python3 workflow/scripts/check_af3_paths.py

NFCORE_PROTEINFOLD_BIN="$NXF_ASSETS/nf-core/proteinfold/bin"
echo "Refreshing isolated dev split nf-core/proteinfold checkout in $NXF_ASSETS"
rm -rf "$NXF_ASSETS/nf-core/proteinfold"
nextflow pull nf-core/proteinfold -r master
echo "Finished pulling nf-core/proteinfold master"

NFCORE_PROTEINFOLD_BIN="$NXF_ASSETS/nf-core/proteinfold/bin"
if [[ -d "$NFCORE_PROTEINFOLD_BIN" ]]; then
    echo "Patching dev split extract_metrics.py helper"
    if [[ ! -f "$NFCORE_PROTEINFOLD_BIN/extract_metrics.py.nf-core-original" ]]; then
        cp "$NFCORE_PROTEINFOLD_BIN/extract_metrics.py" \
            "$NFCORE_PROTEINFOLD_BIN/extract_metrics.py.nf-core-original"
    fi
    cp workflow/bin/extract_metrics.py "$NFCORE_PROTEINFOLD_BIN/extract_metrics.py"
    chmod +x "$NFCORE_PROTEINFOLD_BIN/extract_metrics.py"
fi

set +e
nextflow run nf-core/proteinfold \
    -r master \
    -profile apptainer \
    -c workflow/conf/sol_dev_split.config \
    -params-file workflow/params/af3_sol_dev_split_smoke.yml \
    -work-dir work_dev_split_smoke \
    -with-report results/proteinfold_af3_dev_split_smoke/nextflow_report.html \
    -with-timeline results/proteinfold_af3_dev_split_smoke/nextflow_timeline.html \
    -with-trace results/proteinfold_af3_dev_split_smoke/nextflow_trace.txt \
    -resume
nf_status=$?
set -e

if [[ "$nf_status" -ne 0 ]]; then
    echo "Nextflow failed with exit status $nf_status"
    echo "Recent failed task stderr/stdout:"
    if [[ -d work_dev_split_smoke ]]; then
        find work_dev_split_smoke -path '*/.exitcode' -type f -print0 \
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
    fi
    exit "$nf_status"
fi

python3 workflow/scripts/summarize_af3_scores.py \
    --results results/proteinfold_af3_dev_split_smoke work_dev_split_smoke \
    --manifest workflow/manifests/m029_pairs_dev_split_smoke.tsv \
    --out summaries/m029_af3_scores_dev_split_smoke.tsv
