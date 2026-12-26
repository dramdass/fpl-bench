# Does verifier feedback transfer across seasons?

**No improvement in this pre-registered experiment.** A learned, frozen policy
from one real football season lost to simple rules on a previously untouched
season. This is a narrow retrospective team clean-sheet proxy, not an official
FPL player benchmark, causal estimate of feedback in language models, or
prospective evaluation.

[Protocol](PREREGISTRATION.md) committed at
`1c0eb665584000d704650d37ec2f2c2d95e41485` before downloading the files.
The three CC0 [openfootball/football.json](https://github.com/openfootball/football.json)
seasons are 2022/23 (train), 2023/24 (validation, report only), and 2025/26
(test). "Untouched" means not previously evaluated by this program; it is a
public archive that may be known to humans or included in model pretraining.
2024/25 was excluded because it was used in the prior proxy experiment.
The archive's actual historic publication times are not verified.

On each matched fixture, all four policies see the last five completed
strictly earlier-day clean-sheet indicators for each side. Home always chooses
home; prior-rate chooses the side with more recent clean sheets, home on ties.
The learned policy uses each training fixture's independent home-vs-away reward
difference (four proxy points for a clean sheet), bins by difference in count
and chooses away only if the bin's observed average label is positive.
The placebo uses the same observations and model, with deterministic shuffled
training labels. This tests matched vs misaligned verifier supervision, not a
counterfactual LLM harness intervention. Both outcomes are identifiable in
this task, unlike normal partial-feedback problems.

## Results (frozen rule, no post-test fitting)

| Season | Common coverage | Home | Prior rate | Verified feedback | Shuffled feedback |
|---|---:|---:|---:|---:|---:|
| 2023/24 validation | 329/380 | 320 | 308 | 304 | 320 |
| 2025/26 test | 330/380 | 352 | 364 | 316 | 352 |

Test differences per fixture (33 archive matchday clusters; paired 10,000-draw
descriptive bootstrap):

- vs prior rate: **−0.145** (95% interval −0.339 to +0.048; 199 decisions differ).
- vs home and shuffled-feedback placebo: **−0.109** (−0.218 to 0.000;
  79 decisions differ). The placebo happened to choose home every time.
- Zero-reward decisions: 251/330 learned, 239/330 prior-rate, 242/330 home.

The only away-choice training bin had away recent clean-sheet count one lower
than home, with just +3 net labels in 68 cases. That fragile sign generalized
poorly. Validation also showed the learned rule trailing both fixed baselines
(304 vs 320 and 308); the preregistered validation was diagnostic, not a
selection gate. In a future pre-registered study, reject candidate promotion
unless it improves on a fixed baseline on matched validation support, with
coverage and a positive minimum improvement specified before scoring. This is
not a guarantee of held-out performance. This is a concrete example of a failure to transfer, not evidence that
learning from verified feedback is intrinsically harmful. A future study could
pre-register a better-specified inductive bias and untouched prospective tests;
do not tune against this test season or relabel it as held out again.

## Reproduce

No data files are tracked. Download the pinned CC0 input bytes into a temporary
directory, then run from the repository root:

```sh
tmp=$(mktemp -d)
rev=d2e7f3a19cc33c927bc094a6206e6251475cfa20
for season in 2022-23 2023-24 2025-26; do
  curl -fsS "https://raw.githubusercontent.com/openfootball/football.json/$rev/$season/en.1.json" -o "$tmp/$season.json"
done
curl -fsS https://raw.githubusercontent.com/openfootball/england/cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d/2025-26/1-premierleague.txt -o "$tmp/source.txt"
python examples/feedback-transfer/evaluate.py --train "$tmp/2022-23.json" \
  --validation "$tmp/2023-24.json" --test "$tmp/2025-26.json" \
  --test-text "$tmp/source.txt" --out "$tmp/report.json" \
  --local-trace-dir "$tmp/local" --trace-evidence "$tmp/evidence.json"
diff -u examples/feedback-transfer/aggregate-report.json "$tmp/report.json"
diff -u examples/feedback-transfer/trace-evidence.json "$tmp/evidence.json"
```

The test JSON has 27 short-form scores, independently corroborated against
full-time scores in the pinned upstream CC0 Football.TXT file before evaluation.
The source data and upstream text are CC0-1.0; see the prior [source rights
audit](../defence-choice/README.md). The input encoding amendment is recorded in the protocol, without changing
policy, dataset or outcome definition. All seasons have exactly 380 final
round-robin fixtures; Git blob hashes and SHA-256 receipts are in the report.

The optional local directory contains 1,320 partial candidate decision ATIF v1.8
traces (four per test fixture), plus 1,320 independent verifier receipts linked
by SHA-256. The candidate sees no target score. Local sensitive-style file modes
are 0700/0600. CI validates all traces against ATIF-evals v0.1.10 offline;
only aggregate counts and manifest digests are tracked, not match rows.

## Post-study example: validation promotion gate

This separate example was written after the experiment, so it is **not** a
pre-registered selection result. It illustrates how to prevent a fragile policy
from being promoted: require at least 80% matched validation coverage and
at least +0.05 points per matched fixture over **both** fixed baselines.
The frozen candidate rejects: coverage passes (329/380), improvement fails
(304 points vs 320 home and 308 prior-rate).

```sh
python examples/feedback-transfer/promotion_gate.py --train "$tmp/2022-23.json" \
  --validation "$tmp/2023-24.json" --out "$tmp/promotion.json"
diff -u examples/feedback-transfer/promotion-gate-report.json "$tmp/promotion.json"
```

The gate has no test-data argument, and verifies immutable role-specific
source blobs before loading training or validation facts. Freeze this contract
and thresholds before a future study, and reserve a genuinely untouched test
for any promoted candidate. Gate failure is a rejection, not an instruction
to tune on the existing held-out season. Passing validation would not guarantee
generalization.
