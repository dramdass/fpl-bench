# FPL historical archive metadata audit

This is an eligibility audit, **not a historical FPL score**.

Three chronological late-season 2024/25 gameweeks (36–38) were selected.
Official deadline announcements, GitHub archive directory listings and the
last-touch commit for each file were inspected. No snapshot or outcome payload
was downloaded. The manifest contains source revisions, blob IDs, byte sizes
and commit times only. The report is reproducible offline:

```sh
python examples/historical-audit/audit.py
```

| Item | Count |
|---|---:|
| Gameweeks | 3 |
| Archive snapshot commit nominally before deadline | 3 |
| Outcome file commit nominally after deadline | 3 |
| Authenticated historical availability/finality | 0 |
| Eligible for scoring | 0 |

Git commit dates are asserted metadata, not independent proof of when the
snapshot became available or when outcomes became final. The archive
capture code uses a local-clock filename convention; we compare commit
timestamps with timezone-aware deadlines instead of assuming the filename's
timezone. The latest listed same-day nominally predeadline snapshot was
selected. The manifest includes exact archive and outcome source pins; use
GitHub directory and commit metadata endpoints to verify those entries.

## Rights and scope

The [Premier League terms](https://www.premierleague.com/en/terms-and-conditions)
reserve website/app database and intellectual property rights and limit
material reuse without approval. The [Vaastav repository license](https://github.com/vaastav/Fantasy-Premier-League/blob/master/LICENSE)
distinguishes code licensing from ownership of the supplied data.
The [data dictionary](https://github.com/vaastav/Fantasy-Premier-League/blob/master/DATA_DICTIONARY.md)
warns that the archived xP field may reflect post-match information.
The archive's repository license does not establish rights over the
upstream match data. No rights authorization, outcome finality or authenticated
predeadline capture was established, so no real official FPL decisions were
scored and no policy results are reported. Match data permission inquiries
are directed by the Premier League to its data licensing partner; no outreach
was made here.

A separate [CC0 match-results proxy](../defence-choice/README.md) explores a
narrow related decision task with legitimate data, not a replacement for
official FPL ground truth.

We also reviewed the [StatsBomb Public Data User Agreement](https://github.com/hudl/open-data/blob/4b73468fc5b0f1950f9f66fada70ad3a4f9327cb/LICENSE.pdf).
It permits research subject to conditions, limits commercial use of data and
derived analysis, and asks users to provide registration details and include
its logo in published analysis. No StatsBomb data was accessed or registration
submitted. The CC0 proxy uses a different, explicitly open match-results
source and no StatsBomb material.
