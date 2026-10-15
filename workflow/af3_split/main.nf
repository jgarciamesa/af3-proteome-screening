#!/usr/bin/env nextflow

nextflow.enable.dsl = 2

params.manifest = null
params.outdir = 'results/af3_split'
params.seed = 11
params.af3_script = '/app/alphafold/run_alphafold.py'
params.af3_model_dir = '/scratch/jgarc111/alphafold3/models'
params.af3_db_dir = '/data/alphafold/alphafold3/db_20250131'
params.af3_db_args = ''
params.af3_jackhmmer_n_cpu = null
params.stage = 'all'
params.publish_pair_jsons = true
params.archive_predictions = false
params.cpu_publish_mode = 'copy'

process AF3_DATA_PIPELINE {
    tag "$id"
    label 'af3_cpu'
    container '/packages/apps/simg/alphafold-3.0.1.sif'
    publishDir "${params.outdir}/precomputed", mode: params.cpu_publish_mode, failOnError: true, overwrite: true

    input:
    tuple val(id), path(json)
    path validator

    output:
    tuple val(id), path("${id}_data.json"), emit: data_json

    script:
    """
    test -r ${validator}
    python3 ${params.af3_script} \\
        --json_path=${json} \\
        --model_dir=${params.af3_model_dir} \\
        --output_dir=\$PWD \\
        --run_inference=false \\
        ${params.af3_db_args}${params.af3_jackhmmer_n_cpu != null ? " --jackhmmer_n_cpu=${params.af3_jackhmmer_n_cpu}" : ''}

    python3 ${validator} \\
        --data ${id}/${id}_data.json --input ${json}
    mv ${id}/${id}_data.json ${id}_data.json
    rmdir ${id}
    """
}

process MAKE_PAIR_JSON {
    tag "$pair_id"
    label 'af3_low'
    publishDir "${params.outdir}/pair_jsons", mode: 'copy', enabled: params.publish_pair_jsons

    input:
    tuple val(pair_id), path(viral_data), path(human_data)
    path merge_script

    output:
    tuple val(pair_id), path("${pair_id}.json"), emit: pair_json

    script:
    """
    python3 ${merge_script} \\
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
    publishDir "${params.outdir}/predictions", mode: 'copy', pattern: "${pair_id}/**", enabled: !params.archive_predictions
    publishDir "${params.outdir}/prediction_archives", mode: 'copy', pattern: "${pair_id}.tar.gz", enabled: params.archive_predictions

    input:
    tuple val(pair_id), path(json)

    output:
    tuple val(pair_id), path("${pair_id}/**"), emit: prediction
    tuple val(pair_id), path("${pair_id}.tar.gz"), optional: true, emit: archive

    script:
    """
    python3 ${params.af3_script} \\
        --json_path=${json} \\
        --model_dir=${params.af3_model_dir} \\
        --output_dir=\$PWD \\
        --run_data_pipeline=false \\
        --flash_attention_implementation=xla \\
        ${params.af3_db_args}

    if [[ "${params.archive_predictions}" == "true" ]]; then
        tar -czf ${pair_id}.tar.gz ${pair_id}
    fi
    """
}

workflow {
    if (params.manifest == null) {
        error "Set --manifest to the split workflow manifest TSV"
    }
    if (!['all', 'cpu', 'gpu'].contains(params.stage)) {
        error "Set --stage to one of: all, cpu, gpu"
    }
    if (!['copy', 'link'].contains(params.cpu_publish_mode)) {
        error "Set --cpu_publish_mode to copy or link; published data must survive work cleanup"
    }

    if (params.stage in ['all', 'cpu']) {
        viral_inputs = channel
            .fromPath(params.manifest)
            .splitCsv(header: true, sep: '\t')
            .ifEmpty { error "CPU manifest contains no chain inputs" }
            .map { row -> tuple(row.viral_id, file(row.viral_json)) }
            .unique { item -> item[0] }

        human_inputs = channel
            .fromPath(params.manifest)
            .splitCsv(header: true, sep: '\t')
            .ifEmpty { error "CPU manifest contains no chain inputs" }
            .map { row -> tuple(row.human_id, file(row.human_json)) }
            .unique { item -> item[0] }

        validator = file("${projectDir}/validate_precomputed.py", checkIfExists: true)
        data_jsons = AF3_DATA_PIPELINE(viral_inputs.mix(human_inputs), validator).data_json
    }

    if (params.stage == 'all') {
        pair_rows = channel
            .fromPath(params.manifest)
            .splitCsv(header: true, sep: '\t')
            .map { row -> tuple(row.human_id, row.id, row.viral_id) }

        pair_with_human = pair_rows
            .join(data_jsons, by: 0)
            .map { human_id, pair_id, viral_id, human_json -> tuple(viral_id, pair_id, human_json) }

        pair_inputs = pair_with_human
            .combine(data_jsons, by: 0)
            .map { viral_id, pair_id, human_json, viral_json -> tuple(pair_id, viral_json, human_json) }
    }

    if (params.stage == 'gpu') {
        pair_inputs = channel
            .fromPath(params.manifest)
            .splitCsv(header: true, sep: '\t')
            .map { row ->
                if (!row.viral_data_json || !row.human_data_json) {
                    error "GPU stage manifest must include viral_data_json and human_data_json columns"
                }
                tuple(row.id, file(row.viral_data_json), file(row.human_data_json))
            }
    }

    if (params.stage in ['all', 'gpu']) {
        merge_script = file("${projectDir}/merge_precomputed_json.py", checkIfExists: true)
        MAKE_PAIR_JSON(pair_inputs, merge_script)
        AF3_INFERENCE(MAKE_PAIR_JSON.out.pair_json)
    }
}
