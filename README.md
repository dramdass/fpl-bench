# FPL agent v2

Private experimental decision environment. The initial milestone is a reproducible
synthetic one-gameweek replay, not a trained agent, simulator of all real FPL
rules, advice for a real team, or a performance result. No live FPL calls.

## Run

Python 3.12+; zero runtime dependencies. The commands create new files and
refuse to overwrite prior runs.

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked fpl-replay offer fixtures/visible/week10.json fixtures/visible/actions.json runs/candidates.json
uv run --locked fpl-replay trace fixtures/visible/week10.json runs/candidates.json runs/trace.json
uv run --locked fpl-replay verify fixtures/visible/week10.json runs/candidates.json fixtures/verifier/week10-outcome.json runs/report.json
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
that path. The separation is a **data/API boundary**, not an OS security sandbox:
for real untrusted agents mount only visible inputs read-only in an isolated
execution environment, with no network or oracle access, then score elsewhere.
Hashes establish content identity, not authenticity of a claimed observation
time; real ingest needs trusted timestamps and append-only capture.

The ATIF-v1.8 trace is explicitly marked partial (candidate decisions only).
No outcome is embedded and no ATIF-v2 schema is claimed. Validate with the
public pinned ATIF-evals v0.1.6. The independent replay report is separate;
do not substitute the decision trace for ground truth.

## Implemented rules and limitations

- 15 players, position quotas, 11 starters, bench partition, club cap,
  legal formation, distinct starter captain/vice.
- Prices in integer tenths of millions; half-profit sale rule; check funding;
  free transfer rollover capped by season configuration and per-transfer hits.
- Normal, Triple Captain and Bench Boost points, consumed chip inventory.
- Oracle supplies realized aggregate player points/minutes. This slice rejects
  non-playing starters rather than inventing autosubs or vice fallback.
- No Wildcard or Free Hit semantics, no half-season chip resets, no live pricing,
  official scoring event calculation, mini-league/rival objectives or multiweek
  planning yet. Config is synthetic and real season rules remain unverified.

## Next phases

1. Validate official season rules and add autosubs, vice fallback, Wildcard,
   Free Hit, chip windows, event-derived points, double/blank fixtures.
2. Append-only time-stamped real evidence stores and separate verifier-only
   ingest with coverage manifests, identity joins and deduplication.
3. Baseline historical chronological replay (hold, captain, legal one transfer),
   compare against arbitrary agent actions under matched cutoffs; report
   missingness, regret and uncertainty, not merely point totals.
4. Sandboxed candidate harness with no future data access and deterministic
   action validation; record full ATIF tool trajectories.
5. Multiweek rollouts with state carry, rival objectives and skill/strategy
   learning only after stable baseline scoring. Live execution remains out of scope.
