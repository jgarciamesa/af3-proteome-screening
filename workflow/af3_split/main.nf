#!/usr/bin/env nextflow

nextflow.enable.dsl = 2

params.manifest = null
params.outdir = 'results/af3_true_split'
params.seed = 11
params.af3_script = '/app/alphafold/run_alphafold.py'
params.af3_model_dir = '/scratch/jgarc111/alphafold3/models'
params.af3_db_dir = '/data/alphafold/alphafold3/db_20250131'
params.af3_bin = "${projectDir}/../bin"
params.af3_db_args = ''

process AF3_DATA_PIPELINE {
    tag "$id"
    label 'af3_cpu'
    container '/packages/apps/simg/alphafold-3.0.1.sif'
    publishDir "${params.outdir}/precomputed", mode: 'copy'

    input:
    tuple val(id), path(json)

    output:
    tuple val(id), path("${id}/${id}_data.json"), emit: data_json

    script:
    """
    python3 ${params.af3_script} \\
        --json_path=${json} \\
        --model_dir=${params.af3_model_dir} \\
        --output_dir=\$PWD \\
        --run_inference=false \\
        ${params.af3_db_args}
    """
}

process MAKE_PAIR_JSON {
    tag "$pair_id"
    label 'af3_low'
    publishDir "${params.outdir}/pair_jsons", mode: 'copy'

    input:
    tuple val(pair_id), path(viral_data), path(human_data)

    output:
    tuple val(pair_id), path("${pair_id}.json"), emit: pair_json

    script:
    """
    ${params.af3_bin}/merge_precomputed_json.py \\
        --pair-id ${pair_id} \\
        --viral-data-json ${viral_data} \\
        --human-data-json ${human_data} \\
        --seed ${params.seed} \\
        --out ${pair_id}.json
    """
}

process AF3_INFERENCE {
    tag "$pair_id"
    label 'af3_gpu'
    container '/packages/apps/simg/alphafold-3.0.1.sif'
    publishDir "${params.outdir}/predictions", mode: 'copy'

    input:
    tuple val(pair_id), path(json)

    output:
    tuple val(pair_id), path("${pair_id}/**"), emit: prediction

    script:
    """
    python3 ${params.af3_script} \\
        --json_path=${json} \\
        --model_dir=${params.af3_model_dir} \\
        --output_dir=\$PWD \\
        --run_data_pipeline=false \\
        --flash_attention_implementation=xla \\
        ${params.af3_db_args}
    """
}

workflow {
    if (params.manifest == null) {
        error "Set --manifest to the split workflow manifest TSV"
    }

    viral_inputs = channel
        .fromPath(params.manifest)
        .splitCsv(header: true, sep: '\t')
        .map { row -> tuple(row.viral_id, file(row.viral_json)) }
        .unique { item -> item[0] }

    human_inputs = channel
        .fromPath(params.manifest)
        .splitCsv(header: true, sep: '\t')
        .map { row -> tuple(row.human_id, file(row.human_json)) }
        .unique { item -> item[0] }

    pair_rows = channel
        .fromPath(params.manifest)
        .splitCsv(header: true, sep: '\t')
        .map { row -> tuple(row.human_id, row.id, row.viral_id) }

    data_jsons = AF3_DATA_PIPELINE(viral_inputs.mix(human_inputs)).data_json

    pair_with_human = pair_rows
        .join(data_jsons, by: 0)
        .map { human_id, pair_id, viral_id, human_json -> tuple(viral_id, pair_id, human_json) }

    pair_with_both = pair_with_human
        .combine(data_jsons, by: 0)
        .map { viral_id, pair_id, human_json, viral_json -> tuple(pair_id, viral_json, human_json) }

    MAKE_PAIR_JSON(pair_with_both)
    AF3_INFERENCE(MAKE_PAIR_JSON.out.pair_json)
}
