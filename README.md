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
- Oracle supplies realized aggregate points, minutes, appearance and card
  status. Substitutions preserve formation and bench order; the goalkeeper
  is handled separately. Captain fallback uses minutes, not card status.
  The verifier treats no-appearance card recipients as participants for
  substitution, not captaincy. Missing starters without a legal bench
  replacement contribute zero. Bench Boost counts all players once.
  Multiple absences select the largest legal replacement set, breaking ties
  by bench priority; historical FPL match-level parity remains unverified.
- No Wildcard or Free Hit semantics, no half-season chip resets, no live pricing,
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

## Next phases

1. Validate official season rules beyond this slice, including Wildcard,
   Free Hit, chip windows, event-derived points, double/blank fixtures and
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
