# Real match-results experiment: defence-choice proxy

**This is not an official FPL benchmark.** It is a small retrospective,
fixture-conditioned task next to FPL Bench: select one of two clubs in a known
fixture as a hypothetical defensive unit; award four points if that club
concedes zero goals. Four points mirrors one component of goalkeeper/defender
FPL scoring, but the proxy is team-level and does not account for player
minutes, selections, prices, bonus points, captaincy, transfers or chips.
No individual player, actual FPL squad or official FPL outcome is evaluated.

## Reproduce

Source: [openfootball/football.json](https://github.com/openfootball/football.json),
[CC0-1.0](https://github.com/openfootball/football.json/blob/d2e7f3a19cc33c927bc094a6206e6251475cfa20/LICENSE.md),
revision `d2e7f3a19cc33c927bc094a6206e6251475cfa20`, file
`2024-25/en.1.json`. The upstream [openfootball England data](https://github.com/openfootball/england)
also declares CC0. The data file is not stored in this project.

From the repository root:

```sh
tmp=$(mktemp -d)
curl -fsS https://raw.githubusercontent.com/openfootball/football.json/d2e7f3a19cc33c927bc094a6206e6251475cfa20/2024-25/en.1.json -o "$tmp/matches.json"
python examples/defence-choice/evaluate.py "$tmp/matches.json" \
  --sha256 c3d18f552d83382cd4b6b21127adbbfe38e7f8618ddc979fb5404f2df07d0a75 \
  --out "$tmp/report.json"
diff -u examples/defence-choice/aggregate-report.json "$tmp/report.json"
```

The script requires the pinned byte digest before evaluating. The method and
split were committed at `712dd9d` before downloading the chosen season file.
No search over hyperparameters, datasets or cutoffs was performed.

## Fixed comparison

- **Home:** always choose the home club.
- **Prior-rate:** choose the club with the higher last-five-match clean-sheet
  rate, using fixed shrinkage toward one-third (three pseudo-observations).
  On ties choose home. Require five previous completed matches for each club.
- Both observe only strictly earlier calendar-day scores. Same-day results,
  target lineup and target scores are not available to either decision.
- Development period: before March 1, 2025. Held-out period: March 1 onward.
  The prior-rate policy can update from completed earlier-day results,
  including previous held-out dates; no future scores enter the feature.
- Compare both on identical eligible fixtures. For uncertainty, resample
  paired outcomes by archive matchday group (10,000 deterministic bootstrap
  draws). This small cluster interval is descriptive, not a guarantee.

## Observed results

380 actual 2024/25 Premier League fixtures. Before cutoff, 221/271 had five
prior observations for both clubs (50 excluded). All 109 held-out fixtures
were eligible, spread over 11 matchday groups.

| Held-out | Home | Prior-rate |
|---|---:|---:|
| Matched fixtures | 109 | 109 |
| Clean sheets selected | 30 | 33 |
| Proxy points | 120 | 132 |
| Points per fixture | 1.101 | 1.211 |

The policies disagreed on 40 fixtures. Paired difference was **+0.110 points
per fixture**, with 95% paired matchday-cluster bootstrap interval
**−0.150 to +0.404**. The interval includes zero; this is not persuasive
evidence of superiority. See [aggregate-report.json](aggregate-report.json)
for exact values and matchday-level coverage. The fixture-conditioned
retrospective design uses the known match pair and calendar date; it does not
verify the actual pre-match historical publication time of this archive or
the schedule as it stood at a true FPL deadline. It is a replay of previously
observable score facts, not a frozen prospective test.

No match-level records or team selections are redistributed. The open dataset
supplies club results, not player participation, prices or FPL labels.
The [official-data archive audit](../historical-audit/README.md) explains why
a genuine FPL historical outcome benchmark is still gated.

## Optional local ATIF audit

Add `--local-trace-dir "$tmp/local"` and `--trace-evidence "$tmp/trace-evidence.json"`
to a fresh run. The 218 candidate-only ATIF v1.8 traces (two per matched fixture)
contain prior clean-sheet indicators and the chosen side, **not target goals
or reward**. Each target result and deterministic proxy score is written to a
separate local verifier receipt joined by trace SHA-256. These are retrospective
decision records, not live model trajectories or a substitute for official FPL
outcome evaluation. The files use owner-only permissions and are not committed.
Validate the directory with ATIF-evals v0.1.10; the candidate capture is expressly
partial and must not be presented as a complete verifier-backed run.

Only [trace-evidence.json](trace-evidence.json), which contains counts and
manifest digests, is tracked. This is reproducible with the same input bytes
and can be checked against a regenerated local evidence summary without
redistributing match-level data.

## Portable outcome-only receipt bridge

For trusted local evidence generated above (also works with the
[season-transfer experiment](../feedback-transfer/README.md)), adapt it using
the original verifier's independently supplied file SHA-256. Use the locked
ATIF-evals v0.1.10 environment, separate from any active collector:

```sh
git clone --branch v0.1.10 https://github.com/dramdass/atif-evals ../atif-evals-v0.1.10
uv --directory ../atif-evals-v0.1.10 sync --locked --python 3.13.13
python=../atif-evals-v0.1.10/.venv/bin/python
"$python" examples/defence-choice/portable_receipts.py "$tmp/local" \
  --legacy-receipt-sha256 "$trusted_legacy_digest" --out "$tmp/portable"
```

The adapter pins the source and candidate directories with the shared no-follow POSIX reader, rejects non-regular inputs and census changes.
It verifies the legacy receipt bytes, one-to-one decision and trace
identity, and recomputes each reward using the existing
`independent_reward` function. It creates new owner-only candidate copies
with a stable decision ID and origin trace digest. The separately emitted
portable receipt file labels selected clean sheet as passed and zero reward as
failed. A trusted verifier/operator must communicate the portable receipt-file
digest independently of the candidate channel; the adapter reports it locally.
This binds content, not authenticity, and cannot prove that the original
outcome facts came from an independent authority.

```sh
"$python" -m atif_evals join-decision-receipts "$tmp/portable/traces" \
  --receipts "$tmp/portable/verifier-receipts.json" \
  --receipt-sha256 "$trusted_portable_digest"
```

See [the Evals contract](https://github.com/dramdass/atif-evals/tree/v0.1.10/examples/decision-receipts).
Analytics v0.3.6 exposes the same local join with `diagnose-receipts`.
The report is aggregate-only and all captures are still partial, never eligible
as full trajectories. No changes to the original immutable experiment artifacts,
FPL rules, verifier or official-data rights boundary.
