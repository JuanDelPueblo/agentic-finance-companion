# Flagging the plan after events (indicator 3.2)

`app/planning/replan.py` checks every Plaid sync and goal change against the latest plan.
It compares the bank data from just before the event with the bank data just after it. The
event is material when:

- the plan is for an earlier month;
- the goals changed;
- the money left after the plan's remaining spending moved by at least USD 50.00 or 10% of
  the plan's spending without savings, whichever is larger.

That money is cash plus expected income, less what each planned category hasn't spent yet.
Planned activity leaves it unchanged. Paying the budgeted rent lowers cash and the remaining
rent by the same amount, and the usual paycheck raises cash by what it lowers expected
income. Overdrawn balances stay negative in this check.

A material event saves its reason in `user_context` (`pending_plan_update`).
`GET /api/plans/latest` returns it as `pending_update`, and the Plan screen asks the user to
make a new plan. No plan is made automatically. A new transaction makes the user's earlier
answers to the planner's questions stale (see `../missing_context/README.md`), so the user
usually has to answer them again first.

## Known limits

- For a user who expects income, an unexpected payment smaller than that income looks like
  the income arriving. A tax refund or a smaller paycheck isn't flagged.
- Each event is compared only with the moment before it, so many small purchases that add
  up are never flagged.

## Evaluation

```sh
cd backend
python -m evals.replanning.run --database-url postgresql+psycopg://USER:PASSWORD@HOST/x_test \
  --output evals/replanning/results.json
```

`events.json` has 3 synthetic profiles, each with 3 months of history and a fixed plan, and
60 labeled events. The runner gives each event its own user, applies the event, and calls
the production check. No LLM is called, and every write is rolled back.

The 40 development events found two bugs, which were fixed. Overdrawn cash counted as zero,
so paying a bill from an overdrawn account looked like money gained. The threshold also
used all the plan's funding, so a plan that put spare cash into savings got a very high
threshold. The rule was then frozen, and the 20 held-out events were labeled before they
were run.

| Set | Material events flagged | Immaterial events flagged |
|---|---:|---:|
| Held-out | 10 of 10 | 0 of 10 |
| Development | 18 of 20 | 0 of 20 |

The targets are at least 95% and at most 5%. The development set misses the tax refund and
the smaller paycheck described above. The held-out set is small, so these results hold for
these profiles, not in general. The third part of indicator 3.2, that every plan shown
passes the validator, holds for every plan: the planner shows only validated plans (4.2).
