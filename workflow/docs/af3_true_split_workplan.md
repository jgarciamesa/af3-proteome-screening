# AlphaFold3 True Split Workplan

## Goal

Run the M029-vs-human-proteome screen without keeping a GPU allocated while
AlphaFold3 performs CPU-only database searches, and avoid recomputing M029's
data-pipeline results for every pair.

## Design

1. Build AlphaFold3 monomer input JSONs.
   - One JSON for M029.
   - One JSON for each human proteome entry.
   - Use one seed, matching the current production workflow.

2. Run the AlphaFold3 data pipeline only on CPU.
   - Call `run_alphafold.py` with `--run_inference=false`.
   - Run M029 once.
   - Run each human protein once.
   - Publish the resulting `*_data.json` files.

3. Assemble pair JSONs from precomputed chain data.
   - Read M029's precomputed data JSON.
   - Read each human protein's precomputed data JSON.
   - Copy the chain sequence plus reusable data-pipeline fields:
     `unpairedMsa`, `pairedMsa`, and `templates`.
   - Set chain IDs to `A` for M029 and `B` for the human protein.

4. Run AlphaFold3 inference only on GPU.
   - Call `run_alphafold.py` with `--run_data_pipeline=false`.
   - Request one A100 GPU per pair.
   - Keep one seed per pair.

5. Summarize outputs.
   - Reuse the existing `workflow/scripts/summarize_af3_scores.py` where possible.
   - Keep the nf-core workflow as the known-good baseline until this split workflow
     has passed smoke validation.

## Validation Plan

1. Run a 10-pair smoke test.
2. Confirm the trace has separate CPU data-pipeline tasks and GPU inference tasks.
3. Confirm M029 data pipeline appears once.
4. Compare at least one split-run pair against the known-good nf-core output:
   - `iptm`
   - `ptm`
   - `ranking_score`
   - model completion
5. Scale to 50 pairs before launching proteome-wide chunks.

## Important Caveat

This workflow relies on AlphaFold3's documented support for precomputed input
JSONs. It should be treated as a new workflow that needs smoke-test validation,
not as a drop-in replacement for the already working nf-core path.
