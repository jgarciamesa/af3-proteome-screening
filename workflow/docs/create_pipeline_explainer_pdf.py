#!/usr/bin/env python3
"""Create a PDF explainer for the M029 AlphaFold3 split workflow."""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


OUT = Path("workflow/docs/m029_af3_split_pipeline_explainer.pdf")


def make_styles():
    base = getSampleStyleSheet()
    styles = {
        "Title": ParagraphStyle(
            "Title",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=21,
            leading=25,
            alignment=TA_CENTER,
            spaceAfter=12,
        ),
        "Subtitle": ParagraphStyle(
            "Subtitle",
            parent=base["Normal"],
            fontSize=11,
            leading=15,
            textColor=colors.HexColor("#3f4a5a"),
            alignment=TA_CENTER,
            spaceAfter=18,
        ),
        "H1": ParagraphStyle(
            "H1",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=colors.HexColor("#1f2937"),
            spaceBefore=4,
            spaceAfter=8,
        ),
        "H2": ParagraphStyle(
            "H2",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12.5,
            leading=15,
            textColor=colors.HexColor("#334155"),
            spaceBefore=8,
            spaceAfter=5,
        ),
        "Body": ParagraphStyle(
            "Body",
            parent=base["BodyText"],
            fontSize=9.3,
            leading=12.1,
            spaceAfter=6,
        ),
        "Small": ParagraphStyle(
            "Small",
            parent=base["BodyText"],
            fontSize=8.1,
            leading=10.2,
            textColor=colors.HexColor("#475569"),
            spaceAfter=4,
        ),
        "Mono": ParagraphStyle(
            "Mono",
            parent=base["Code"],
            fontName="Courier",
            fontSize=7.5,
            leading=9,
            backColor=colors.HexColor("#f6f8fa"),
            borderColor=colors.HexColor("#d0d7de"),
            borderWidth=0.4,
            borderPadding=5,
            spaceAfter=8,
        ),
        "Box": ParagraphStyle(
            "Box",
            parent=base["BodyText"],
            fontSize=8.8,
            leading=11.2,
            backColor=colors.HexColor("#f8fafc"),
            borderColor=colors.HexColor("#cbd5e1"),
            borderWidth=0.5,
            borderPadding=7,
            spaceAfter=7,
        ),
    }
    return styles


def p(text, style="Body"):
    return Paragraph(text, STYLES[style])


def bullet(text):
    return p(f"<bullet>&bull;</bullet>{text}", "Body")


def code(text):
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )
    return p(escaped, "Mono")


def table(rows, widths=None, small=False):
    data = [[p(str(cell), "Small" if small else "Body") for cell in row] for row in rows]
    tbl = Table(data, colWidths=widths, hAlign="LEFT", repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


def header_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawString(0.72 * inch, 0.45 * inch, "M029 AlphaFold3 split workflow")
    canvas.drawRightString(7.78 * inch, 0.45 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build_story():
    story = []

    # Page 1
    story += [
        p("M029 AlphaFold3 Split Workflow", "Title"),
        p(
            "A technical and scientific guide to screening M029 against the human proteome on ASU Sol",
            "Subtitle",
        ),
        p("Purpose", "H1"),
        p(
            "This workflow screens one viral protein, M029, against many human proteins using "
            "AlphaFold3 complex prediction. Each target prediction asks whether a two-chain "
            "complex, chain A as M029 and chain B as one human protein, receives meaningful "
            "model confidence. The main screening outputs are ipTM, pTM, ranking score, local "
            "confidence, and the paths to the AF3 confidence JSON files.",
        ),
        p(
            "The maintained workflow runs the AF3 data pipeline once per unique chain and "
            "runs GPU inference only after precomputed chain data have been merged into pair "
            "JSONs. This is the central performance strategy: M029 is prepared once, each "
            "human chain is prepared once, and each M029-human pair gets a short GPU "
            "inference task. The CPU and GPU portions can run in one Nextflow invocation, or "
            "as separate submissions when CPU capacity is better on another cluster.",
        ),
        p("Pipeline At A Glance", "H1"),
        table(
            [
                ["Stage", "Runs on", "Main command", "Scientific role"],
                [
                    "Input generation",
                    "Login/driver job",
                    "make_inputs.py",
                    "Create monomer AF3 JSONs and a manifest for M029-human pairs.",
                ],
                [
                    "AF3_DATA_PIPELINE",
                    "CPU Slurm jobs",
                    "run_alphafold.py --run_inference=false",
                    "Search databases and build per-chain MSA/template features.",
                ],
                [
                    "MAKE_PAIR_JSON",
                    "Small CPU jobs",
                    "merge_precomputed_json.py",
                    "Combine precomputed M029 and human chain data into two-chain inputs.",
                ],
                [
                    "AF3_INFERENCE",
                    "GPU Slurm jobs",
                    "run_alphafold.py --run_data_pipeline=false",
                    "Predict structures and confidence metrics from precomputed features.",
                ],
                [
                    "Summary extraction",
                    "Driver job",
                    "summarize_af3_scores.py",
                    "Collect ipTM, pTM, ranking score, and confidence JSON paths.",
                ],
            ],
            widths=[1.35 * inch, 1.15 * inch, 2.0 * inch, 2.35 * inch],
            small=True,
        ),
        PageBreak(),
    ]

    # Page 2
    story += [
        p("Biological Question And Inputs", "H1"),
        p(
            "The biological question is a high-throughput protein interaction triage question: "
            "which human proteins receive confident AF3 complex predictions with M029? The "
            "screen should be interpreted as a computational prioritization experiment, not as "
            "direct evidence of binding. A high-confidence prediction can nominate a candidate "
            "interaction, but experimental context such as expression, localization, post-"
            "translational modification, stoichiometry, and competition with native partners "
            "still matters.",
        ),
        p("Input Files", "H2"),
        bullet("<b>M029.fasta</b>: a single FASTA record for the viral chain."),
        bullet(
            "<b>proteome_data/*.json</b>: optional single-chain AlphaFold3 JSON files generated from "
            "the human proteome. Each contains one protein sequence."
        ),
        bullet(
            "<b>Human proteome FASTA</b>: optional multi-record FASTA input. "
            "<b>make_inputs.py</b> can split it into one AlphaFold3 monomer JSON per human protein "
            "at the start of the workflow."
        ),
        bullet(
            "<b>workflow/manifests/*split*.tsv</b>: a table connecting each pair ID to "
            "the M029 monomer JSON and one human monomer JSON."
        ),
        p("Pair Naming", "H2"),
        p(
            "Pairs are named as a sanitized lowercase ID such as "
            "<b>m029__sp_a0a024r1r8_tma7b_human</b>. This name becomes the AF3 JSON name, "
            "the output directory name, and the primary key in the final summary table.",
        ),
        code(
            "id\\tviral_id\\thuman_id\\tviral_json\\thuman_json\n"
            "m029__sp_a0a024r1r8_tma7b_human\\tm029\\tsp_a0a024r1r8_tma7b_human\\t.../m029.json\\t.../human.json"
        ),
        p("Large FASTA Conversion", "H2"),
        p(
            "When the human proteome is available as one large FASTA, the launcher can pass "
            "<b>HUMAN_FASTA=/path/to/human_proteome.fasta</b>. The input-generation step reads "
            "each FASTA record, sanitizes the record ID, writes one monomer AF3 JSON per protein, "
            "and then writes the same pair manifest used by the downstream CPU and GPU stages."
        ),
        p("Why Monomer JSONs First?", "H2"),
        p(
            "AF3 can accept JSONs that already contain precomputed sequence-search and template "
            "information. By creating monomer inputs first, the workflow can ask AF3 to perform "
            "database work once for M029 and once for each unique human chain. This creates a "
            "reusable chain-level cache inside the Nextflow work graph.",
        ),
        p("Separate Submission Mode", "H2"),
        p(
            "For a CPU-only cluster, the <b>cpu</b> stage produces the monomer data JSONs and "
            "the original pair manifest. After those files are copied back to Sol, "
            "<b>make_precomputed_manifest.py</b> creates a GPU-stage manifest with explicit "
            "<b>viral_data_json</b> and <b>human_data_json</b> columns. The <b>gpu</b> stage then "
            "skips the data pipeline entirely and starts from those precomputed JSON files.",
        ),
        PageBreak(),
    ]

    # Page 3
    story += [
        p("Stage 1: AF3 Data Pipeline", "H1"),
        p(
            "The AF3 data pipeline is the CPU-heavy portion. It reads a one-chain AF3 JSON, "
            "searches large sequence and structure databases, and writes an enriched "
            "<b>*_data.json</b>. In this workflow the process is named "
            "<b>AF3_DATA_PIPELINE</b> and uses the ASU AlphaFold3 Apptainer image.",
        ),
        code(
            "python3 /app/alphafold/run_alphafold.py \\\n"
            "    --json_path=<monomer.json> \\\n"
            "    --model_dir=/scratch/jgarc111/alphafold3/models \\\n"
            "    --output_dir=$PWD \\\n"
            "    --run_inference=false \\\n"
            "    <explicit ASU database paths>"
        ),
        p("Scientific Work Performed", "H2"),
        bullet(
            "<b>MSA construction</b>: homologous sequences are identified to provide "
            "evolutionary constraints on residue positions."
        ),
        bullet(
            "<b>Template lookup</b>: experimentally determined structures are searched for "
            "structural priors where available."
        ),
        bullet(
            "<b>Feature serialization</b>: AF3 stores reusable chain-level data in JSON fields "
            "such as <b>unpairedMsa</b>, <b>pairedMsa</b>, and <b>templates</b>."
        ),
        p("Why This Is The Bottleneck", "H2"),
        p(
            "On the 50-sample split smoke runs, the data pipeline dominated runtime. One "
            "representative 4-core CPU configuration averaged about 18 minutes per chain. The "
            "2-core test improved CPU efficiency but increased average data-pipeline runtime "
            "to about 26 minutes and exhausted the 16 GB memory request. The selected setting "
            "is therefore 4 CPU cores and 24 GB per data-pipeline task.",
        ),
        table(
            [
                ["Configuration", "Observation", "Decision"],
                [
                    "12 CPU / 32 GB",
                    "Low CPU efficiency; over-requested cores.",
                    "Rejected for routine runs.",
                ],
                [
                    "4 CPU / 24 GB",
                    "Good runtime, sane memory headroom.",
                    "Selected for full-screen runs.",
                ],
                [
                    "2 CPU / 16 GB",
                    "Higher CPU efficiency, slower tasks, memory at limit.",
                    "Rejected for production scale.",
                ],
            ],
            widths=[1.45 * inch, 3.05 * inch, 2.0 * inch],
            small=True,
        ),
        PageBreak(),
    ]

    # Page 4
    story += [
        p("Stage 2: Reusing M029 And Building Pair JSONs", "H1"),
        p(
            "The key optimization is avoiding repeated M029 data-pipeline work. In a combined "
            "data-pipeline-plus-inference run, each M029-human pair would pay for both M029 and the human chain. In "
            "the split workflow, M029 is a unique input to <b>AF3_DATA_PIPELINE</b>, so "
            "Nextflow computes it once. Its resulting data JSON is then combined with every "
            "human data JSON.",
        ),
        p("Nextflow Join Logic", "H2"),
        p(
            "The workflow creates one channel of pair rows, one channel of all precomputed data "
            "JSONs, joins each human ID to its data JSON, and then uses a keyed combine to fan "
            "out the single M029 data JSON to every pair. This is why the 50-sample run produced "
            "51 data-pipeline tasks, 50 pair-JSON tasks, and 50 inference tasks.",
        ),
        code(
            "if (params.stage in ['all', 'cpu']) {\n"
            "    data_jsons = AF3_DATA_PIPELINE(viral_inputs.mix(human_inputs), validator).data_json\n"
            "}\n\n"
            "if (params.stage == 'all') {\n"
            "    pair_inputs = pair_rows.join(data_jsons, by: 0).combine(data_jsons, by: 0)\n"
            "}\n\n"
            "if (params.stage == 'gpu') {\n"
            "    pair_inputs = precomputed_manifest_rows\n"
            "}"
        ),
        p("Pair JSON Assembly", "H2"),
        p(
            "<b>merge_precomputed_json.py</b> reads one precomputed M029 monomer data JSON and "
            "one precomputed human monomer data JSON. It copies reusable protein fields, sets "
            "M029 to chain A, sets the human protein to chain B, and writes a two-chain AF3 JSON."
        ),
        code(
            "{\n"
            "  \"name\": \"m029__human_id\",\n"
            "  \"modelSeeds\": [11],\n"
            "  \"sequences\": [\n"
            "    {\"protein\": {\"id\": \"A\", \"sequence\": \"...\", \"unpairedMsa\": \"...\", \"templates\": [...] }},\n"
            "    {\"protein\": {\"id\": \"B\", \"sequence\": \"...\", \"unpairedMsa\": \"...\", \"templates\": [...] }}\n"
            "  ],\n"
            "  \"dialect\": \"alphafold3\",\n"
            "  \"version\": 1\n"
            "}"
        ),
        PageBreak(),
    ]

    # Page 5
    story += [
        p("Stage 3: AF3 GPU Inference", "H1"),
        p(
            "GPU inference is the neural network prediction stage. Because the pair JSON already "
            "contains precomputed MSA and template information, the command disables the data "
            "pipeline and runs structure generation directly. On the 50-sample smoke run, "
            "inference averaged about one minute per pair on one A100. In separate GPU-stage "
            "runs, pair JSON publishing is disabled by default and prediction directories are "
            "published as tarballs to reduce inode pressure."
        ),
        code(
            "python3 /app/alphafold/run_alphafold.py \\\n"
            "    --json_path=<pair.json> \\\n"
            "    --model_dir=/scratch/jgarc111/alphafold3/models \\\n"
            "    --output_dir=$PWD \\\n"
            "    --run_data_pipeline=false \\\n"
            "    --flash_attention_implementation=xla \\\n"
            "    <explicit ASU database paths>"
        ),
        p("What AF3 Predicts", "H2"),
        p(
            "AlphaFold3 generalizes the AF2 family of models to a broader set of biomolecular "
            "systems. For this project it is used in protein-protein complex mode. It predicts "
            "atomic coordinates and confidence values for the M029-human two-chain system. AF3 "
            "uses a modern architecture that includes diffusion-style structure generation, "
            "which differs from the older AF2 structure module but preserves the central idea "
            "that sequence, template, and learned structural priors inform a predicted 3D model."
        ),
        p("Why GPU Time Is Short Here", "H2"),
        p(
            "The expensive database searches have already happened. The GPU job only needs to "
            "load the model, featurize the precomputed pair input, run inference for one seed, "
            "write structures, and write confidence JSON files. The selected resource request is "
            "4 CPU cores, 24 GB memory, and one A100. The 24 GB memory request is required by "
            "Sol GPU job policy, even though observed host memory use is lower."
        ),
        p("Outputs", "H2"),
        table(
            [
                ["Output", "Meaning"],
                ["*_model.cif", "Predicted structure for the top-ranked sample."],
                ["*_summary_confidences.json", "Compact confidence metrics, including ipTM, pTM, and ranking score."],
                ["*_confidences.json", "Detailed per-residue and confidence information."],
                ["ranking_scores.csv", "AF3 ranking scores for generated samples."],
                ["prediction_archives/<pair_id>.tar.gz", "Optional archive containing the per-pair prediction directory."],
                ["summaries/*.tsv", "Project-level table collecting scores across all pairs."],
            ],
            widths=[2.05 * inch, 4.45 * inch],
            small=True,
        ),
        PageBreak(),
    ]

    # Page 6
    story += [
        p("Files Generated At Each Step", "H1"),
        p(
            "The workflow creates a small set of durable project files and many task-local files "
            "inside Nextflow work directories. The durable files are the ones to keep, summarize, "
            "or copy between systems. The work directories are mainly for provenance, debugging, "
            "and Nextflow resume."
        ),
        table(
            [
                ["Step", "Generated files", "Purpose"],
                [
                    "Input generation",
                    "workflow/input_jsons/split_*/monomers/m029.json; workflow/input_jsons/split_*/monomers/humans/*.json; workflow/manifests/m029_pairs_split_*.tsv",
                    "Create single-chain AF3 JSON inputs from either proteome_data/*.json or one multi-record human FASTA, then write a manifest linking each M029-human pair to its component monomers.",
                ],
                [
                    "AF3_DATA_PIPELINE",
                    "results/af3_split_*/precomputed/<chain_id>/<chain_id>_data.json",
                    "Store chain-level AF3 data-pipeline outputs: sequence, MSAs, templates, and related precomputed fields.",
                ],
                [
                    "CPU/GPU handoff",
                    "workflow/manifests/m029_pairs_split_*_precomputed.tsv",
                    "Add explicit viral_data_json and human_data_json paths so the GPU stage can run independently.",
                ],
                [
                    "MAKE_PAIR_JSON",
                    "results/af3_split_*/pair_jsons/<pair_id>.json",
                    "Create two-chain AF3 inputs that reuse M029 and human precomputed features. Separate GPU runs avoid publishing these files by default.",
                ],
                [
                    "AF3_INFERENCE",
                    "results/af3_split_*/predictions/<pair_id>/* or results/af3_split_*/prediction_archives/<pair_id>.tar.gz",
                    "Write AF3 structure predictions, confidence JSONs, ranking scores, and model files for each pair. Archives reduce durable file count.",
                ],
                [
                    "Summary extraction",
                    "summaries/m029_af3_scores_split_*.tsv",
                    "Collect one row per pair with ipTM, pTM, ranking_score, chain-level scores, and confidence JSON path.",
                ],
                [
                    "Nextflow provenance",
                    "results/af3_split_*/nextflow_trace.txt; nextflow_report.html; nextflow_timeline.html; work_split_*/*/*/.command.*",
                    "Record runtimes, Slurm job IDs, resource use, command scripts, stdout/stderr, and resume metadata.",
                ],
            ],
            widths=[1.2 * inch, 2.9 * inch, 2.4 * inch],
            small=True,
        ),
        p("Most Useful Files For Analysis", "H2"),
        bullet(
            "<b>summaries/m029_af3_scores_split_*.tsv</b> is the primary screening table. "
            "It is the file to rank by ipTM, pTM, and ranking score."
        ),
        bullet(
            "<b>results/.../predictions/<pair_id>/<pair_id>_summary_confidences.json</b>, or "
            "the same file inside <b>prediction_archives/<pair_id>.tar.gz</b>, is the source "
            "JSON for scalar confidence metrics."
        ),
        bullet(
            "<b>results/.../predictions/<pair_id>/<pair_id>_model.cif</b> and related CIF files "
            "are the structures to inspect for candidate interfaces."
        ),
        bullet(
            "<b>results/.../nextflow_trace.txt</b> is the best file for measuring runtime by "
            "pipeline section and retrieving Slurm child job IDs for <b>seff</b>."
        ),
        PageBreak(),
    ]

    # Page 7
    story += [
        p("Interpreting Confidence Metrics", "H1"),
        p(
            "The workflow summarizes AF3 confidence metrics into a TSV table. These metrics are "
            "model confidence values, not experimental binding measurements. They are best used "
            "to prioritize candidates for deeper computational inspection and experimental "
            "follow-up."
        ),
        table(
            [
                ["Metric", "Interpretation in this screen", "Caution"],
                [
                    "ipTM",
                    "Confidence in inter-chain placement and interface geometry. This is the most relevant first-pass interaction score.",
                    "A high value suggests confident geometry, not proven binding affinity.",
                ],
                [
                    "pTM",
                    "Confidence in the global fold or topology of the predicted structure.",
                    "Can be high even if the interface is not biologically meaningful.",
                ],
                [
                    "ranking_score",
                    "AF3's model-ranking score used to select the preferred sample.",
                    "Useful for sorting, but should be considered with ipTM, pTM, and structure inspection.",
                ],
                [
                    "fraction_disordered",
                    "Fraction of the prediction AF3 regards as disordered.",
                    "High disorder can complicate interface interpretation.",
                ],
                [
                    "chain_iptm / chain_ptm",
                    "Chain-level confidence summaries.",
                    "Helpful for diagnosing whether one chain is driving uncertainty.",
                ],
            ],
            widths=[1.35 * inch, 3.0 * inch, 2.15 * inch],
            small=True,
        ),
        p("Practical Triage", "H2"),
        bullet("Start by sorting candidates by ipTM, then inspect pTM and ranking_score."),
        bullet("Flag candidates with high ipTM but poor global confidence for manual inspection."),
        bullet("Look at predicted interfaces, not only scalar scores."),
        bullet("Rerun top candidates with multiple seeds if they become high-priority hits."),
        p(
            "For broad proteome screening, one seed per pair is a pragmatic first-pass setting. "
            "More seeds can improve robustness for shortlisted hits but would increase inference "
            "cost and output volume."
        ),
        PageBreak(),
    ]

    # Page 8
    story += [
        p("Sol Execution, Scaling, And Validation", "H1"),
        p("Current Sol Resource Model", "H2"),
        table(
            [
                ["Process", "Partition/QOS", "CPU", "Memory", "GPU", "Role"],
                ["AF3_DATA_PIPELINE", "htc/public", "4", "24 GB", "none", "Per-chain CPU database searches."],
                ["MAKE_PAIR_JSON", "htc/public", "1", "4 GB", "none", "Fast JSON merge."],
                ["AF3_INFERENCE", "htc/public", "4", "24 GB", "1 A100", "Per-pair model inference."],
            ],
            widths=[1.6 * inch, 1.0 * inch, 0.55 * inch, 0.75 * inch, 0.75 * inch, 1.85 * inch],
            small=True,
        ),
        p("Observed 50-Sample Smoke Behavior", "H2"),
        table(
            [
                ["Section", "Tasks", "Typical result"],
                ["AF3_DATA_PIPELINE", "51", "M029 once plus 50 human chains."],
                ["MAKE_PAIR_JSON", "50", "One pair JSON for each M029-human pair."],
                ["AF3_INFERENCE", "50", "One GPU prediction per pair."],
                ["Summary rows", "50", "One score row per pair, plus header."],
            ],
            widths=[1.8 * inch, 0.8 * inch, 3.9 * inch],
            small=True,
        ),
        p("Validation Checks", "H2"),
        code(
            "column -t -s $'\\t' results/af3_split_smoke/nextflow_trace.txt | less -S\n"
            "awk -F '\\t' 'NR>1 {split($4,a,\" \\\\\\\\(\"); count[a[1]]++} END {for (p in count) print p, count[p]}' \\\n"
            "  results/af3_split_smoke/nextflow_trace.txt | sort\n"
            "wc -l summaries/m029_af3_scores_split_smoke.tsv\n"
            "seff <child_job_id>"
        ),
        p("Scaling Strategy", "H2"),
        p(
            "The full proteome should be launched in chunks rather than as one monolithic job if "
            "the Nextflow driver is constrained by wall time. A 500-sample chunk is a good next "
            "step because it tests scheduler pressure, filesystem behavior, and summary merging "
            "without committing to the entire proteome at once."
        ),
        p("Inode Strategy", "H2"),
        bullet("Prefer separate CPU and GPU stages for large runs so CPU work directories can be cleaned after precomputed JSONs are copied and verified."),
        bullet("Use GPU-stage archives to store each pair prediction as one tarball rather than many durable files."),
        bullet("Keep Nextflow work directories only until resume is no longer needed for that chunk."),
        PageBreak(),
    ]

    # Page 9
    story += [
        p("Limitations, Follow-Up, And References", "H1"),
        p("Scientific Limitations", "H2"),
        bullet("AF3 confidence is not direct evidence of binding affinity or viral-host interaction in cells."),
        bullet("Protein expression, localization, PTMs, membranes, cofactors, and native competitors are not modeled by this screen."),
        bullet("Single-seed predictions are appropriate for screening but top hits should be rerun with more seeds."),
        bullet("Interfaces should be inspected structurally, especially for low-complexity or disordered regions."),
        p("Computational Limitations", "H2"),
        bullet("The CPU data pipeline remains the dominant cost because every human protein still needs database searches."),
        bullet("M029 reuse removes the repeated viral-chain cost but does not remove per-human MSA/template work."),
        bullet("Chunking is safer for full-scale execution under htc wall-time limits."),
        p("Recommended Next Steps", "H2"),
        bullet("Run a 500-pair chunk with the selected resources: data pipeline 4 CPU / 24 GB, inference 4 CPU / 24 GB / 1 A100."),
        bullet("Merge summaries across chunks and rank by ipTM, then ranking_score and pTM."),
        bullet("Rerun top candidates with more seeds and inspect CIF structures and confidence plots."),
        bullet("Compare prioritized hits with external biological knowledge, localization, and experimental feasibility."),
        p("Key Local Files", "H2"),
        code(
            "workflow/af3_split/main.nf\n"
            "workflow/af3_split/make_inputs.py\n"
            "workflow/af3_split/make_precomputed_manifest.py\n"
            "workflow/af3_split/merge_precomputed_json.py\n"
            "workflow/conf/sol_split.config\n"
            "workflow/conf/sol_split_cpu.config\n"
            "workflow/run_smoke_split_on_sol.sbatch\n"
            "workflow/run_full_split_on_sol.sbatch\n"
            "workflow/run_cpu_split_on_sol.sbatch\n"
            "workflow/run_gpu_split_on_sol.sbatch\n"
            "workflow/scripts/summarize_af3_scores.py"
        ),
        p("References", "H2"),
        p(
            "AlphaFold3 paper: Abramson et al., Nature 2024, "
            "https://www.nature.com/articles/s41586-024-07487-w",
            "Small",
        ),
        p(
            "AlphaFold3 GitHub documentation: input/output and performance notes, "
            "https://github.com/google-deepmind/alphafold3",
            "Small",
        ),
        p(
            "ASU Research Computing AlphaFold documentation, "
            "https://docs.rc.asu.edu/alphafold",
            "Small",
        ),
    ]
    return story


STYLES = make_styles()


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(OUT),
        pagesize=letter,
        rightMargin=0.7 * inch,
        leftMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.7 * inch,
        title="M029 AlphaFold3 Split Workflow Explainer",
        author="Codex",
    )
    doc.build(build_story(), onFirstPage=header_footer, onLaterPages=header_footer)
    print(OUT)


if __name__ == "__main__":
    main()
