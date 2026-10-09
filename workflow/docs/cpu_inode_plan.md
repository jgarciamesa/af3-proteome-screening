# CPU inode investigation

Investigated 2026-10-09. Flat task/published outputs, automatic hard-link or copy
publication in CPU launchers, stable input timestamps, data validation, two CPU
retries, and successful-run cleanup are implemented. See the README for controls
and the cache migration caveat. Scratch-generated inputs, CPU batching, and
archived campaign handoffs below remain future work. The inventory describes
the original workflow to explain the savings; cluster execution is unverified.

The main opportunity is reducing per-chain Nextflow bookkeeping and duplicate
storage. The CPU process already declares only `<id>/<id>_data.json` as an
output. Removing MSA/template information from that JSON would discard data
needed for inference rather than solve the file-count problem.

## What creates files today

The local `proteome_data/` contains 20,416 JSONs, giving 20,417 unique-chain CPU
tasks including M029, assuming IDs remain distinct.

| Component | Full-run scale | Observation |
| --- | ---: | --- |
| Existing source JSONs | 20,416 files | Starting from the single proteome FASTA avoids needing these on the cluster. |
| Generated monomer inputs | 20,417 files | `make_inputs.py` writes a new JSON per chain even when using FASTA. |
| Nextflow work | 20,417 task directories plus task files | Scripts, logs, exit status, staged inputs, and outputs accumulate despite `scratch = true`. |
| CPU data in work | 20,417 files and chain directories | Required for ordinary Nextflow resume. |
| Published precomputed data | 20,417 copied files and chain directories | `publishDir mode: 'copy'` duplicates the work outputs. |

Directories and symlinks consume inodes too. Every additional per-chain file
or directory costs approximately 20,417 inodes at this scale. Exact work-file
counts depend on the executor, monitoring, failures, and attempts; the supplied
traces do not contain filesystem inventories. No cluster quota or cluster work
directory was inspected, so these are structural counts, not measured quota use.

Both CPU configs already use `scratch = true`. Nextflow uses node `$TMPDIR`
or a temporary fallback and copies declared outputs back to persistent work.
Confirm that the actual task scratch filesystem is node-local. AF3 Jackhmmer
also uses Python temporary directories, so check the temporary path **inside
Apptainer**, not just the submission shell. A shared `$TMPDIR` can still put
transient search files on the quota-limited filesystem.
Sources: [Nextflow scratch](https://docs.seqera.io/nextflow/reference/process/directives/scratch),
[AF3 3.0.1 Jackhmmer](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/src/alphafold3/data/tools/jackhmmer.py).

## Recommended changes, in order

1. **Flatten the persistent precomputed layout and optionally publish hard links.**
   Move each finished data JSON out of AF3's chain directory to a flat task
   output, and publish as `precomputed/<id>_data.json`. This removes approximately
   40,834 chain-directory inodes across work and results. Optional
   `publishDir mode: 'link'` saves another approximately 20,417 file inodes
   when work and results are on the same filesystem. Hard links survive removal
   of the work pathname; keep data immutable. Retain copy mode for different
   filesystems. Update `make_precomputed_manifest.py` to accept flat and legacy
   layouts before enabling this. Verify link behavior on the actual cluster.
   [Nextflow publishing modes](https://docs.seqera.io/nextflow/reference/process/directives/publish-dir)
   describes the supported publication options.

2. **Keep sequences in a manifest and generate input JSONs in task scratch.**
   Extend the manifest with sequences, avoiding 20,417 persistent generated
   monomer inputs and their per-task input staging links. Preserve the existing
   path-based input format for old manifests. This requires updating the
   CPU channels and ensuring cache identity includes sequence and seed values.
   Starting from FASTA alone does not accomplish this with today's generator.

3. **Batch short chains in one CPU task.**
   Generate a small input directory locally, run AF3 with `--input_dir`, and
   return the individual finished JSONs through one task. AF3 supports a
   directory of native input JSONs; a JSON array is interpreted as the Server
   dialect, so do not bundle native AF3 records by putting them in an array.
   [AF3 input loading](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/src/alphafold3/common/folding_input.py).
   This reduces task scripts/logs/directories, even if individual data JSONs
   remain. CPU/GPU channel wiring must emit one tuple per chain after batching.

   Start with two or three short chains per task and keep long chains separate.
   Successful task medians in the supplied traces are 43.8 minutes on Sol and
   35.9 on Phoenix; maxima are 142.1 and 106.6 minutes respectively. Phoenix
   has one failed task excluded from those timings. Ten median tasks would
   exceed the current 230-minute request. A trial target of 120–150 minutes
   estimated cumulative runtime leaves headroom, but needs cluster validation.
   Keep per-chain success/failure records in one batch status file. A failed
   batch otherwise loses normal per-chain retry granularity, and rerunning into
   nonempty AF3 output directories can produce timestamped output names.
   [AF3 runner](https://github.com/google-deepmind/alphafold3/blob/v3.0.1/run_alphafold.py).

4. **Process campaign chunks and archive completed handoffs.**
   Separate campaign size (e.g. 500 chains) from chains per Slurm task.
   A 500-chain archive can eventually reduce the durable human precompute
   collection to approximately 41 archives plus M029 and indexes. It does not
   remove work-directory files by itself. The GPU merge step needs an archive
   member index and selective reads/extraction, rather than unpacking the
   whole campaign onto shared storage. Keep M029's precompute reusable.

   Validate every expected ID, sequence, seed, data JSON, and archive member
   before retiring a completed chunk's work. Preserve database/container
   provenance and diagnostics. Ordinary `-resume` requires work outputs;
   restarting from an archive requires a separate validated handoff mechanism.
   [Nextflow caching](https://docs.seqera.io/nextflow/cache-and-resume).

## Measure before enabling changes

On the cluster, count each relevant directory separately without following
symlinks. This read-only example assumes the full CPU run; use smoke paths
when appropriate:

```bash
for dir in proteome_data workflow/input_jsons/split_full work_split_cpu_full results/af3_split_full/precomputed; do
    if [[ -d "$dir" ]]; then
        printf '%s: ' "$dir"
        find "$dir" -xdev -printf '%D:%i\n' | sort -u | wc -l
    fi
done
```

This GNU `find` command counts unique inodes within each directory tree;
hard-linked files shared between trees must be deduplicated across trees for
a combined total. Use the cluster's user/project file-quota command as well:
`df -i` measures filesystem-wide availability, not necessarily the user's quota.
Inventory representative successful and failed task directories to separate
`.command*` overhead from outputs and abandoned attempts.

For a smoke comparison, record peak and final quota counts, expected/observed
chain IDs, data equivalence, GPU handoff success, runtime, and restart behavior.
Nextflow is unavailable in this local workspace, so execution changes need a
cluster smoke test before adoption.

Lowering queue concurrency only reduces simultaneous temporary files; it does
not reduce accumulated task metadata. Job arrays still represent individual
tasks. Compressing each JSON individually saves bytes, not inodes. Symlink
publication still needs an inode and depends on retained work. Today's `--limit`
selects the first N proteins; real campaign chunking needs an offset or explicit
subset manifest with distinct run paths. Avoid `make clean` for selective CPU
cleanup: it also removes precomputed data, results, and resume state.
