# Sol versus Phoenix CPU smoke-test efficiency

Both runs used four CPUs per task, confirmed by the user. Sources are the two
CPU traces in the project root. The comparison excludes M029 and pairs the same
49 human proteins that completed successfully on both clusters.

| Metric | Sol | Phoenix |
| --- | ---: | ---: |
| Successful human jobs / submitted human jobs | 50 / 50 | 49 / 50 |
| Matched successful humans | 49 | 49 |
| Mean Nextflow CPU usage | 290.8% | 347.2% |
| Mean trace-based allocation efficiency estimate | 72.7% | 86.8% |
| Median trace-based allocation efficiency estimate | 83.5% | 90.6% |
| Mean execution minutes, matched humans | 40.86 | 39.54 |
| Median execution minutes, matched humans | 43.80 | 36.10 |
| Summed execution hours, matched humans | 33.37 | 32.29 |
| Mean submission-to-completion minutes | 46.04 | 39.99 |
| Mean duration minus execution minutes | 5.18 | 0.45 |

The efficiency estimate is Nextflow `%cpu` divided by four. For example, 320%
CPU usage corresponds to an estimated 80% utilization of four allocated CPUs.
These are unweighted averages of task trace measurements, not exact Slurm
allocation efficiency or allocation-weighted whole-campaign efficiency.

Phoenix's mean estimate is higher by 14.1 percentage points. It has higher
trace CPU usage for 43/49 matched humans, but shorter execution time for only
23/49. Its mean execution time is 3.2% shorter; its median is 17.6% shorter.
This is one run on each cluster, without isolating node, filesystem, caching,
or scheduling conditions. Duration minus realtime includes waiting and other
non-execution overhead; it is not a direct queue-wait measurement. Summed task
hours are not workflow wall-clock time because tasks run concurrently.

Phoenix job 21768965 (`sp_a1kz92_pxdnl_human`) failed with exit 1 after
2h 31m 40s, without CPU/RSS measurements. Its Sol counterpart completed.
No OOM cause is inferred from that exit code. The failed task is excluded
from the matched comparison. Including all human attempts, execution totals
are 35.74 task-hours on Sol and 34.82 on Phoenix; these totals include unequal
completion outcomes and are not a successful-output efficiency comparison.

No Slurm accounting exports are available locally. Exact accounting efficiency
is `100 * TotalCPU / (AllocCPUS * ElapsedRaw)` using consistent child-job/step
records. Run `collect_sol_accounting.sh` on Sol and
`collect_phoenix_accounting.sh` on Phoenix to export all 51 child jobs on each
cluster, including M029 and the failed Phoenix task. Those scripts only read
`sacct`; they do not submit or change jobs. Save the resulting PSV files for
comparison with `workflow/scripts/profile_cpu_resources.py`.

Files: `summary.tsv`, `matched_humans.tsv`, and `metadata.json`. Reproduce with
`python3 workflow/docs/cpu_smoke_efficiency/analyze.py` from the project root.

Nextflow metric definitions:
https://docs.seqera.io/nextflow/reference/config/trace
