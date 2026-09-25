#!/usr/bin/env python3
"""Check AlphaFold3 paths used by the Sol nf-core/proteinfold launchers."""

from pathlib import Path
import sys


PATHS = [
    "/data/alphafold/alphafold3/db_20250131/bfd-first_non_consensus_sequences.fasta",
    "/data/alphafold/alphafold3/db_20250131/mgy_clusters_2022_05.fa",
    "/data/alphafold/alphafold3/db_20250131/mmcif_files",
    "/data/alphafold/alphafold3/db_20250131/uniref90_2022_05.fa",
    "/data/alphafold/alphafold3/db_20250131/pdb_seqres_2022_09_28.fasta",
    "/data/alphafold/alphafold3/db_20250131/uniprot_all_2021_04.fa",
    "/data/alphafold/alphafold3/db_20250131/rnacentral_active_seq_id_90_cov_80_linclust.fasta",
    "/data/alphafold/alphafold3/db_20250131/nt_rna_2023_02_23_clust_seq_id_90_cov_80_rep_seq.fasta",
    "/data/alphafold/alphafold3/db_20250131/rfam_14_9_clust_seq_id_90_cov_80_rep_seq.fasta",
    "/scratch/jgarc111/alphafold3/models/af3.bin",
    "/packages/apps/simg/alphafold-3.0.1.sif",
]


def main():
    missing = [path for path in PATHS if not Path(path).exists()]
    if missing:
        print("Missing AlphaFold3 paths:", file=sys.stderr)
        for path in missing:
            print(f"  {path}", file=sys.stderr)
        print(
            "\nInspect /data/alphafold/alphafold3/db_20250131 and update "
            "workflow/params/af3_sol_*.yml with the actual filenames.",
            file=sys.stderr,
        )
        return 1
    print("AlphaFold3 database, model, and container paths are present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
