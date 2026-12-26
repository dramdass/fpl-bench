# Pre-registered season-transfer study

Question: can verified past decision outcomes improve a fixed, explainable
defence-choice policy on a different, untouched season? This is a retrospective
club-level clean-sheet proxy, not official FPL, LLM self-improvement or live
prospective results. No raw data will be redistributed.

Source: CC0 openfootball/football.json immutable revision
d2e7f3a19cc33c927bc094a6206e6251475cfa20. Only tree metadata inspected before
this commit. Fixed blobs:

| Role | Season | Git blob SHA-1 |
|---|---|---|
| Train | 2022-23 | 0b6230e60d8cd7402810a5f515f6762d8b385b74 |
| Validation (diagnostic only) | 2023-24 | f62b11dfaf06cffd1236c2777caebb880a0cfea1 |
| Test | 2025-26 | 41e223ee5954e6b634beb4bc70d7188b3183c665 |

Do not open match payloads until this protocol is committed. Each season
must have all 380 unique fixtures and final scores across 20 teams; otherwise
abort without scoring. Do not reuse 2024-25 (previous proxy study).

Use five strictly earlier calendar-day results within each season for each
club (reset histories across seasons); discard fixtures without both histories.
All policies receive identical counts, no team identities or target result.
Known fixture identity is assumed; historical availability of archive itself
is unverified. Independently calculate outcome of choosing home or away: four
points if chosen club concedes zero goals.

Policies fixed in advance:
- Home (always home).
- Prior rate (same as previous study: choose away only if last-five clean-sheet
  count is greater; symmetric shrinkage cancels, ties home).
- Verified-feedback rule: training labels are independent away-minus-home
  reward, in clean-sheet units -1, 0, +1. Feature d = away-count minus
  home-count. For each integer bin d from -5 to 5, estimate conditional mean
  label as sum(labels)/(count+10) (ten zero pseudolabels fixed in advance).
  Choose away iff this mean is strictly positive; otherwise home. Empty bins
  choose home. Fit once on training, no validation/test fitting; past observed
  scores update counts, not policy table. Note: zero-centred shrinkage does not
  change sign; this deliberately tests a sign rule, not calibration.
- Misaligned-feedback placebo: exact same training observations, fit and
  action rule; shuffle training labels with random.Random(20261225), then fit.
  This tests correct pairing of evidence and verifier labels, not an LLM
  reasoning intervention. One fixed permutation, not a formal permutation test.

Validation is reported as-is, not used for selection. Primary test contrasts
verified-feedback minus prior rate and verified-feedback minus home; placebo
contrast diagnostic. Report full matched coverage, policy disagreements,
aggregate reward/fixture, paired difference and deterministic 10,000-draw
matchday-cluster bootstrap descriptive 95% intervals (seed 20261225, identical
cluster draws per contrast). No significance claim or model tuning after test.
Report fitted table counts/label sums and failure/zero-reward counts; note
if learned and prior-rate choose the same actions (no evidence of improvement).

Persist optional local-only candidate ATIF v1.8 traces and independent
verifier receipts for all held-out candidates; track only aggregate digests.
No model/GPU or live FPL account use.

## Source normalization amendment (before any policy scoring)

The frozen test JSON has 353 documented dictionary scores and 27 integer-pair
short scores; the strict loader rejected it. Do not silently assume the
short score is full-time. Corroborate those 27 pairs against the corresponding
upstream CC0 Football.TXT file `2025-26/1-premierleague.txt`, England repo
revision `cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d`, blob
`918adf1c0af4f613c73530cb528ab0df72461cfb`, uniquely joined by normalized
ordered club pair (strip only FC/AFC prefix/suffix). Require all 27 to match
the upstream full-time score, otherwise stop. This is an encoding clarification
only, not a change to season, selection, estimator or scoring protocol.
