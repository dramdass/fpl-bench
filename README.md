# FPL Bench

Experimental decision environment. The initial milestone is a reproducible
synthetic one-gameweek replay, not a trained agent, simulator of all real FPL
rules, advice for a real team, or a performance result. No live FPL calls.

All tracked fixture data is fictional and constructed for this example; it
contains no real players, teams, manager entries, league results or account
data. Rules are independently implemented from publicly described game
mechanics, with the limitations below. This project is not affiliated with,
endorsed by, or an official product of the Premier League; Fantasy Premier
League and related marks belong to their respective owners.

The code and fictional fixtures in this repository are available under the
[Apache-2.0 license](LICENSE). Third-party sources and trademarks retain their own
rights; no third-party dataset is redistributed.

## Run

Python 3.12+; zero runtime dependencies. The commands create new files and
refuse to overwrite prior runs.

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked fpl-bench offer fixtures/visible/week10.json fixtures/visible/actions.json runs/candidates.json
uv run --locked fpl-bench trace fixtures/visible/week10.json runs/candidates.json runs/trace.json
uv run --locked fpl-bench verify fixtures/visible/week10.json runs/candidates.json fixtures/verifier/week10-outcome.json runs/report.json
```

The synthetic report yields:

| Candidate | Net points |
|---|---:|
| Hold | 32 |
| Captain change | 37 |
| Transfer | 46 |
| Unaffordable transfer | rejected |

These are constructed examples, not forecasts or historical results. Agents
provide actions in the same JSON contract; the environment does not select a
strategy. The verifier recomputes legality, transfer cost and realized points
from the independent postdeadline outcome rather than trusting candidate claims.

## Independent candidate interface

The benchmark owns rules, synthetic observations, outcomes and scoring;
an optional separate contestant process owns policy decisions. Generate only
eligible predeadline observations for a policy:

```sh
uv run --locked fpl-bench suite-inputs fixtures/suite/visible/manifest.json runs/policy-inputs.json
```

The `fpl-policy-inputs/v1` bundle maps normalized observation digests to
visible documents. It contains no oracle files, case IDs, outcome labels or
family names. A contestant emits `fpl-policies/v1` (named policies mapping
each observation digest to an action). Missing actions remain explicit.
Pass the resulting JSON to `suite-submit`, then run `suite-trace` and
`suite-score` from the benchmark checkout in a separate process.

## Grouped policy benchmark

The candidate interface accepts arbitrary named policies that map observation
SHA-256 to one legal proposal. Repeated outcomes use the same receipt; a
policy cannot choose an action after seeing which result materialized.

```sh
uv run --locked fpl-bench suite-submit fixtures/suite/visible/manifest.json fixtures/suite/visible/policies.json runs/suite-submission.json
uv run --locked fpl-bench suite-trace fixtures/suite/visible/manifest.json runs/suite-submission.json runs/suite-traces
uv run --locked fpl-bench suite-score fixtures/suite/visible/manifest.json runs/suite-submission.json fixtures/suite/verifier/manifest.json runs/suite-report.json
```

Nine synthetic inputs include six eligible observations and three rejected
inputs (future-dated, incomplete, stale evidence). Eleven distinct outcome
cases cover budget/sell price, banked and paid transfers, captain fallback,
keeper/card participation, double/blank aggregate outcomes and chip use.
The three example action policies are fixtures, not trained or optimized
agents. Hold and captain score all eleven; transfer scores ten and rejects
one over-budget action. Report coverage separates illegal and missing actions;
common-support observation mean weights each observation once rather than
overweighting repeated outcomes. Reported receipt digests join directly to
the separate ATIF traces. Repeated identical oracle outcomes are rejected.
The oracle manifest also binds every outcome digest to the visible manifest.

All observations and actions are synthetic; the scores are correctness tests,
not evidence that any method wins at FPL. The candidate process may be run
with only the visible directory; for untrusted policies, use
`run-policy --container-image` (isolated OCI container) rather than
`--trusted-local` (see below).

## Policy runner: isolated OCI container vs. trusted local subprocess

A policy executable reads one visible input JSON bundle (`fpl-policy-inputs/v1`)
from standard input and emits one named `fpl-policies/v1` JSON object on
standard output. `fpl-bench run-policy` fails closed unless you explicitly choose
**either** `--container-image <image>` (recommended OS-isolated mode) **or**
`--trusted-local` (mutually exclusive).

### Isolated OCI container mode (`--container-image`)

Build the minimal non-root (`uid 65532`) Python 3.13 policy image and run a
policy with `--network=none`, `--read-only`, `--cap-drop=ALL`,
`--security-opt=no-new-privileges:true`, `--user=65532:65532`, `--ipc=none`,
bounded `--tmpfs=/tmp` (`noexec,nosuid,nodev`), PID/memory/CPU caps, zero host
environment leakage, and forced `rm -f` PID-namespace cleanup on timeout or
output overflow (supports `--container-runtime docker` or `podman`; prefer
`@sha256:...` digest-pinned image references):

```sh
docker build -f docker/Dockerfile.policy -t fpl-policy:local .
uv run --locked fpl-bench run-policy --container-image fpl-policy:local --timeout 5 \
  fixtures/suite/visible/manifest.json abstain runs/abstain-policy.json runs/abstain-run.json \
  -- python3 -c 'import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"abstain":{}}}))'
uv run --locked fpl-bench suite-submit fixtures/suite/visible/manifest.json runs/abstain-policy.json runs/abstain-submission.json
uv run --locked fpl-bench suite-score fixtures/suite/visible/manifest.json runs/abstain-submission.json fixtures/suite/verifier/manifest.json runs/abstain-report.json
```

### Bounded policy subprocess (`--trusted-local`, trusted local only)

For local development with trusted code when a container runtime is unavailable:

```sh
uv run --locked fpl-bench run-policy --trusted-local --timeout 2 \
  fixtures/suite/visible/manifest.json abstain runs/abstain-policy.json runs/abstain-run.json \
  -- "$(pwd)/.venv/bin/python" -c 'import sys,json;json.load(sys.stdin);print(json.dumps({"schema":"fpl-policies/v1","policies":{"abstain":{}}}))'
uv run --locked fpl-bench suite-submit fixtures/suite/visible/manifest.json runs/abstain-policy.json runs/abstain-submission.json
uv run --locked fpl-bench suite-score fixtures/suite/visible/manifest.json runs/abstain-submission.json fixtures/suite/verifier/manifest.json runs/abstain-report.json
```

In both modes, only the verified eligible observations are sent, without oracle
paths or inherited credential environment variables. Each run validates exactly
one named policy and records input/output digests, elapsed time, isolation
metadata, and coverage. A timeout, invalid output, nonzero exit, launch failure
or output limit produces an empty action map plus explicit execution status;
scoring records missing actions, not fabricated zeros. The `--trusted-local`
subprocess mode deliberately does **not** claim an OS security sandbox (hostile
code may access host files, network, or call `setsid()`); use
`--container-image` for untrusted policies. No raw child stdout/stderr is
persisted in the execution report.

JSON loaders reject duplicate keys, nonfinite numbers, oversized files,
non-regular files and unsupported nested structures. Visible documents are
read once, validated and retained in memory. Oracle duplicate checking uses
normalized player outcome labels, not publication timestamps or row order.

## Boundary and lineage

```text
season rules + player/state evidence (visible, <= deadline)
    -> arbitrary candidate action -> pure transition -> candidate receipt
                     |                                   |
                     +-> ATIF-v1.8 decision trace        |
                                                         v
independent outcome (after deadline, verifier only) -> deterministic report
```

Evidence records include an observation timestamp and SHA-256 of each normalized
input object. The output receipts bind the entire visible fixture; the report
binds visible, candidate and outcome content. Duplicate JSON keys, missing or
duplicate outcome labels, future-dated evidence, mismatched ancestry and altered
transition receipts fail closed. The candidate command has no outcome argument
and operates with a standalone copy of the visible directory. Tests exercise
that path. The standalone `suite-inputs`/`suite-submit` workflow and
`--trusted-local` subprocess mode provide a **data/API boundary**, not an OS
security sandbox: for untrusted agents, use `run-policy --container-image`
(non-root, `--network=none`, `--read-only`, `--cap-drop=ALL`, no oracle access)
or an equivalent isolated execution environment, then score elsewhere.
Hashes establish content identity, not authenticity of a claimed observation
time; real ingest needs trusted timestamps and append-only capture.

The ATIF-v1.8 trace is explicitly marked partial (candidate decisions only).
No outcome is embedded and no ATIF-v2 schema is claimed. Validate with the
public pinned ATIF-evals v0.1.12. The independent replay report is separate;
do not substitute the decision trace for ground truth.

## Implemented rules and limitations

- 15 players, position quotas, 11 starters, bench partition, club cap,
  legal formation, distinct starter captain/vice.
- Prices in integer tenths of millions; half-profit sale rule; check funding;
  free transfer rollover capped by season configuration and per-transfer hits.
- Normal, Triple Captain and Bench Boost points, consumed chip inventory.
- Oracle supplies realized aggregate points, minutes, appearance and card
  status. Substitutions preserve formation and bench order; the goalkeeper
  is handled separately. Captain fallback uses minutes, not card status.
  The verifier treats no-appearance card recipients as participants for
  substitution, not captaincy. Missing starters without a legal bench
  replacement contribute zero. Bench Boost counts all players once.
  Multiple absences select the largest legal replacement set, breaking ties
  by bench priority; historical FPL match-level parity remains unverified.
- Optional `chip_reset_after` season-rule field refreshes the supported TC/BB
  inventory at the next gameweek, discarding unused first-period chips. For
  2026/27, configure 19 (fresh second set at GW20). Legacy synthetic rules
  omit this field. No Wildcard or Free Hit semantics, no live pricing,
  official scoring event calculation, mini-league/rival objectives or multiweek
  planning yet. Config is synthetic and real season rules remain unverified.

## Rule evidence

The Premier League's [FPL rules explanation](https://www.premierleague.com/en/news/4661029/fpl-rules-copilot)
and [official FAQs](https://fantasy.premierleague.com/help/faqs), reviewed
December 25, 2026 (2026/27 season), distinguish minutes-based captain fallback
from appearance/card-based substitution eligibility. They describe goalkeeper
substitution separately and require priority-order outfield substitutions
that preserve legal formation. The synthetic oracle records both appearance
and card flags to avoid inferring participation from minutes alone. Official
published explanations do not specify a complete multi-absence tie-break
algorithm; test against historical results before treating the synthetic
selection procedure as exact FPL parity.

Additional verifier fixtures cover keeper absence, vice fallback, both
captains missing, zero-minute card and multiple absences. They are separated
from visible observations. The tests enumerate 196,608 availability/bench
order states, checking formation, identity, keeper eligibility and retaining
participating starters. None are historical results.

## Local as-of evidence receipt

Use `fpl-asof/v1` for prospectively captured or locally supplied historical
normalized evidence. The manifest lists each rules/state/players record with
season, gameweek, source revision, observed and available timestamps, filename,
and SHA-256 of the **original bytes**. Select one snapshot per kind: newest
observation, then newest availability, strictly before the declared deadline.
Conflicting identical-time records fail closed. Same-deadline, late-arriving
and other-context records are excluded before opening their payloads. A missing
kind is reported, not guessed. Selection verifies the chosen bytes and emits
only record identity, provenance, digests and coverage, not player data.

```sh
uv run --locked fpl-bench asof-select fixtures/asof/manifest.json runs/asof-receipt.json --synthetic-visible-out runs/asof-visible.json
uv run --locked fpl-bench offer runs/asof-visible.json fixtures/visible/actions.json runs/asof-candidates.json
```

The fixture has seven manifest records: four eligible snapshots, two later than
or equal to the cutoff, and one other season. Three latest kinds are selected.
The excluded file names intentionally do not exist. A synthetic manifest may
materialize a validated visible observation; actual data manifests (set
`synthetic: false`) are **audit only** and cannot materialize a scored fixture.
An independent oracle must bind the newly materialized observation digest.
Never reuse an earlier outcome receipt against a different observation.

Availability timestamps are source assertions, not cryptographic proof of
when information was published. For real historical work capture a trusted
source clock, append-only receipt and pinned source revision; retain raw
evidence in a private rights-cleared local store. Do not publish source
records, private IDs or receipt details. No third-party match data has been
downloaded or redistributed; the archival dataset license does not itself
grant redistribution rights. See the [Vaastav license](https://github.com/vaastav/Fantasy-Premier-League/blob/master/LICENSE)
for its distinction between source code and underlying data ownership. This
contract does not certify real historical scoring or rights.

The [official 2026/27 chip explanation](https://www.premierleague.com/en/news/4362085/how-to-use-your-fpl-chips)
and [official help](https://fantasy.premierleague.com/en/help) establish the two
chip periods and expiry; use the captured deadline for each actual week
rather than hardcoding a wall-clock date.

## Real-data research (separate from FPL scorer)

[Defence-choice proxy](examples/defence-choice/README.md) compares two
fixed policies on 109 held-out actual match results from a pinned CC0 source.
It is a club-level clean-sheet proxy, not a player or official FPL score.
The paired interval includes zero. The
[historical FPL metadata audit](examples/historical-audit/README.md) reports
zero eligible official FPL scoring observations because rights, historical
availability and outcome finality remain unverified.

## Next phases

1. Validate official season rules beyond this slice, including Wildcard,
   Free Hit, event-derived points, double/blank fixtures and
   historical multi-absence substitution parity.
2. Append-only time-stamped real evidence stores and separate verifier-only
   ingest with coverage manifests, identity joins and deduplication.
3. Baseline historical chronological replay (hold, captain, legal one transfer),
   compare against arbitrary agent actions under matched cutoffs; report
   missingness, regret and uncertainty, not merely point totals.
4. Sandboxed candidate harness with no future data access and deterministic
   action validation; record full ATIF tool trajectories.
5. Multiweek rollouts with state carry, rival objectives and skill/strategy
   learning only after stable baseline scoring. Live execution remains out of scope.

### Future historical benchmark sources

- [Vaastav data dictionary](https://github.com/vaastav/Fantasy-Premier-League/blob/master/DATA_DICTIONARY.md):
  same-gameweek xP/ep_this has uncertain or post-gameweek capture timing.
  Never expose those values as predeadline inputs.
- [fplcache](https://github.com/Randdalf/fplcache) archives timestamped bootstrap
  snapshots. Match the latest provably predeadline capture to finalized
  results using season-scoped player IDs; pin revisions and audit coverage.
- [OpenFPL paper](https://arxiv.org/abs/2508.09992) and
  [implementation](https://github.com/daniegr/OpenFPL), plus
  [Dastan comparison](https://github.com/qazybekb/smartplayfpl-dastan), are
  forecasting baseline candidates. Compare matched rows, exact cutoffs,
  season splits and common support; keep forecast accuracy separate
  from decision utility. No baseline performance claim is made here.

### Model and decision-policy comparison protocol

Use the same eligible observations, rules, deadlines, action schema, oracle
cases and scenario draws for every contender. Freeze the prompt/harness,
tool permissions, compute/token budget and available forecasts. Compare one
factor at a time:

- decision model/provider with the same forecast and harness;
- deterministic optimizer/search or hand-written policy against the same
  model and inputs;
- prediction model with the decision policy held constant;
- harness or tool access with model and forecast fixed.

Record model/version, policy/harness revision, seed, prompt and input hashes,
compute/token/cost budgets and actual usage and latency, alongside ATIF
decision traces. Report legality and missing-action coverage, matched
common-support net points and uncertainty grouped by observation. Evaluate
rank or mini-league objectives only when a verified real environment and
opponent data support them. The current synthetic fixture policies do not
measure model quality, latency, cost or rank.

Historical results may have been memorized by pretrained models even with
a correct data cutoff. Keep prospective tasks frozen before live deadlines
and synthetic counterfactuals as separate evaluation arms; do not call
historic replay proof of forward-looking skill. First gate is simulator
parity, then timestamp/coverage audit, then matched baseline comparisons,
then isolated candidate execution and prospective policy learning.

### Gym, benchmark, agent

The benchmark owns independent scoring and immutable factual outcome labels.
The separate [FPL Gym](https://github.com/dramdass/fpl-gym) exposes a reset/step
interaction contract (observation, action, transition, reward, termination) over
pinned FPL Bench, allowing decision transformers, RL, classical search and LLM
policies to share the same environment. The present single-gameweek contextual
task comes first.
A sequential season gym needs historical state-transition parity, including
chip and price rules, and an isolated agent boundary. Hypothetical simulator
rollouts may guide search but never substitute for independent outcome labels.

[Verified-feedback transfer experiment](examples/feedback-transfer/README.md):
a pre-registered cross-season comparison on a real CC0 team-level clean-sheet
proxy. The learned rule underperformed both fixed baselines on 330 held-out
fixtures. This negative result is retained, not tuned away; it is not official
FPL or an LLM self-improvement test.
