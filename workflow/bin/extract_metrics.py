#!/usr/bin/env python3
"""Lightweight replacement for nf-core/proteinfold extract_metrics.py for AF3.

nf-core/proteinfold 2.0.0 calls extract_metrics.py inside RUN_ALPHAFOLD3 after
AlphaFold3 has already produced its JSON and CIF outputs. The upstream helper can
fail on AF3 CIF files while trying to read pLDDT as if structures were PDBs.

This shim keeps the Nextflow task moving and writes the MSA placeholder required
by the following `mv <name>_msa.tsv <name>_alphafold3_msa.tsv` command. Detailed
confidence extraction is handled afterwards by workflow/scripts/summarize_af3_scores.py.
"""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--jsons", nargs="*", default=[])
    parser.add_argument("--structs", nargs="*", default=[])
    args = parser.parse_args()

    # generate_report.py expects the MSA TSV to contain whitespace-separated ints.
    Path(f"{args.name}_msa.tsv").write_text("0\n")
    Path(f"{args.name}_plddt.tsv").write_text(
        "name\tmodel\tmean_plddt\tstatus\n" f"{args.name}\tNA\tNA\tskipped\n"
    )
    Path(f"{args.name}_0_pae.tsv").write_text(
        "name\tmodel\tchain_i\tchain_j\tpae\tstatus\n"
        f"{args.name}\t0\tNA\tNA\tNA\tskipped\n"
    )
    metric_files = {
        "ptm": "name\tmodel\tptm\tstatus\n",
        "iptm": "name\tmodel\tiptm\tstatus\n",
        "chain_iptm": "name\tmodel\tchain_i\tchain_j\tchain_iptm\tstatus\n",
        "chain_pair_iptm": "name\tmodel\tchain_i\tchain_j\tchain_pair_iptm\tstatus\n",
        "chain_pair_pae_min": "name\tmodel\tchain_i\tchain_j\tpae_min\tstatus\n",
    }
    for suffix, header in metric_files.items():
        value_cols = "\t".join(["NA"] * (len(header.rstrip("\n").split("\t")) - 3))
        Path(f"{args.name}_{suffix}.tsv").write_text(
            header + f"{args.name}\t0\t{value_cols}\tskipped\n"
        )
    Path(f"{args.name}_extract_metrics_note.txt").write_text(
        "Skipped nf-core extract_metrics.py for AlphaFold3 CIF outputs. "
        "Use summaries/m029_af3_scores_*.tsv for confidence metrics.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
