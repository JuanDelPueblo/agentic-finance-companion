# Missing-context clarification (priority 1)

The backend checks for missing information before creating a financial-state snapshot or
calling the planner. It supports three confirmed USD totals: income still expected this
month, essential bills still unpaid, and total cash usable now. Zero is a valid answer;
`null` means unanswered. Amounts are nonnegative strings with two decimals, up to twelve
integer digits.

## API flow

1. Authenticate and `POST /api/plans` with `{"note": "My aid has not arrived."}`.
2. If information is missing, the response has `updated: false`, a `clarification` object
   containing `as_of_date`, `context_hash`, and `questions`, and the last valid `plan`
   when one exists. `plan` is `null` if no valid plan exists yet. No new plan or financial
   snapshot is saved while questions remain.
3. Submit `POST /api/plans/clarifications`, copying the date and hash from that response
   and sending the same note:

   ```json
   {
     "as_of_date": "2026-12-13",
     "context_hash": "COPY_THE_64_CHARACTER_HASH_FROM_THE_RESPONSE",
     "note": "My aid has not arrived.",
     "answers": {
       "remaining_income": "600.00",
       "remaining_essential_bills": null,
       "available_cash": null
     }
   }
   ```

   All three answer keys are required. Non-null values merge into saved answers for
   this context; null values preserve existing applicable answers. The endpoint returns
   the merged `ConfirmedAnswers`. It does not call the LLM or generate a plan.
4. Retry `POST /api/plans` with the same note. The detector sees the saved answers and
   may ask about another unresolved field. Once there are no questions, the backend
   computes remaining-month amounts and generates/validates the plan. `clarification`
   is then null.

The backend derives user identity from authentication, never from request JSON. Answers
are stored in the existing `UserContext` table with `context_key=planning_clarification`
and `source=user`; no database migration is needed. Answer submissions for one user are
serialized with a user-row lock to preserve partial updates.

## Freshness and calculations

The context hash includes the planning date, cash summaries, historical/month-to-date
activity, and note. Confirmed answers are excluded. Changed context invalidates previous
answers, including confirmed zero. Dates follow the existing API convention of UTC.
Answer submission returns 409 for a different date or a changed hash. Clients should
request a plan again rather than resubmit stale answers.

Posted income is not added to cash again. Confirmed remaining income replaces the
historical estimate; without a confirmation, the fallback is the lowest recent monthly
income minus already-posted income, floored at zero. Confirmed cash replaces linked cash,
including unlinked/restricted-fund adjustments. It is not added to linked balances.

A confirmed unpaid-bill total replaces the historical bill estimate in one aggregate
`REMAINING_ESSENTIAL_BILLS` category: the backend does not invent a breakdown. Without
that answer, each historical essential category is reduced by posted payments in that
category, floored at zero. `estimated_shortfall` uses these provisional remaining totals.
`shortfall` stays null until all three totals have been confirmed by the user. Confirmed
zero amounts count as answers. This deliberately keeps the confirmed result unknown even
when linked cash is visible but the total usable cash has not been confirmed. A plan
using estimates must say so in its summary and cite `estimated_shortfall` when discussing
a provisional gap. Cash runway
uses historical full-month essential spending, not the shrinking unpaid portion of this
month. Calculations use Decimal and all generated plans pass the existing validator.

Both planning and answer submission check bank readiness first. An unhealthy connection
returns 409 with instructions to reconnect. A disconnected bank returns 409 with
instructions to link it again. Incomplete history returns a separate loading message.
No detector or planner call is made while a bank connection needs attention.

A detector refusal, invalid output, or provider outage returns 503 and cannot bypass
clarification. Missing answers alone do not force a question; the model considers the
summaries and note. The detector's accuracy must therefore be measured, not assumed.

This scope covers monthly totals. It cannot guarantee bills are payable before an aid
arrival date, discover unlinked accounts without evidence, or perform currency conversion.
Unknown-currency counts are included as uncertainty signals. Confirmations expire
conservatively whenever the context changes.

## Evaluation

From `backend`, configure `.env` with either `LLM_PROVIDER=openai` plus `OPENAI_API_KEY`,
or `LLM_PROVIDER=anthropic` plus `ANTHROPIC_API_KEY`. Optional `LLM_MODEL` overrides the
adapter's default.

```sh
.venv/bin/python -m evals.missing_context.run --detector both
```

The runner uses the same production detector against the existing 30 distinct synthetic
profiles. It sends only each profile's input to the model; expected labels and withheld
answers stay local. It compares field-key sets, reporting micro precision and recall,
TP/FP/FN, exact matches, errors, model/provider, prompt version/hash, and fixture hash.
Targets are precision >= 0.75 and recall >= 0.90 on at least 30 profiles. The numeric-only
baseline is a comparison, not a substitute for the hosted detector.

Reports default to ignored `backend/local/missing-context.json`; use `--output` to change
that path. The command exits nonzero if production targets fail or any profile fails.
Credential/account-limit errors stop further calls and mark remaining profiles as not run.
Any errors make `metrics_valid` false: failed calls are not valid evidence of detector
accuracy. Rerun after changes to the prompt, model, fixtures, or context logic.

## Local validation

```sh
TEST_DATABASE_URL=postgresql+psycopg://USER@HOST/finance_test .venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Tests cover ask/answer/retry, partial answer merging, confirmed zero, user isolation,
stale submissions, detector failures, cutoffs, deterministic arithmetic and scoring.
Database tests need a disposable database whose name ends in `_test`; the suite rebuilds
that database's schema. Hosted calls are mocked in tests, so they need no paid API credits.
The generated backend OpenAPI contract documents the nullable plan and clarification
response. Frontend contract generation and UI integration belong to the frontend team.

## Recorded evaluation

The [2026-12-13 Anthropic report](results/anthropic-2026-12-13.json) records a live run
using `claude-haiku-5-5`, prompt version 1, and context version 2 on all 30 existing
seeded profiles. All calls completed without provider errors.

| Detector | Precision | Recall | TP / FP / FN | Exact profile matches |
|---|---:|---:|---|---:|
| Production LLM | 93.55% | 100% | 29 / 2 / 0 | 28/30 |
| Numeric rules baseline | 100% | 51.72% | 15 / 0 / 14 | 17/30 |

The production detector passed both targets. It asked two unnecessary available-cash
questions (`complete_known_zero_cash` and `bills_off_account_rent`), and missed no labeled
gaps. These results apply to this fixed synthetic set; they are not a claim about general
production accuracy. The report preserves exact predictions, timing, configuration,
and fixture/prompt hashes so subsequent runs can be compared without changing labels.

Local validation completed with 124 backend tests passing and 2 skipped, using isolated
PostgreSQL. Backend lint, formatting, and whitespace checks also passed.

The recorded detector evaluation above used context version 2. The later connection and
shortfall-uncertainty changes use context version 3 and validator version 4. They do not
change the detector prompt, input summaries, or the recorded field-key predictions.

The connection and uncertainty follow-up passed the full backend suite with 141 tests
passing and 2 skipped. Backend lint, formatting, and whitespace checks also passed.

## Follow-up live verification

The [context version 3 detector run](results/anthropic-2026-12-13-context-v3.json)
completed on 2026-12-13 with the same Anthropic model and unchanged labeled profiles.
Precision was 93.55% and recall was 100%. There were 29 true positives, 2 false positives,
0 false negatives, 28/30 exact matches, and no API errors. The unnecessary questions in
this run concerned available cash in `income_gig_other_account` and
`bills_off_account_rent`. Aggregate scores matched the previous run, although one
false-positive profile changed. The rules baseline remained at 100% precision and
51.72% recall with 17/30 exact matches.

The [live planning report](results/planning-followups-2026-12-13.json) exercises the actual
`create_plan` route function using synthetic data in an isolated PostgreSQL database.
Both the detector and planner use real Anthropic calls. HTTP authentication is covered
separately by the backend integration suite. Context version 3 and validator version 4
were used.

| Case | Unpaid essentials | Remaining income | Usable cash | Confirmed gap | Estimated gap | Allocated |
|---|---:|---:|---:|---:|---:|---:|
| All totals confirmed | $800 | $400 | $250 confirmed | $150 | $150 | $650 |
| Usable cash unconfirmed | $800 | $400 | $250 linked balance | Unknown | $150 | $650 |

Both generated plans passed the real deterministic validator. The estimated case kept
`shortfall` null and explicitly disclosed estimates in the summary. This checks both
remaining-month arithmetic and uncertainty handling without using real user bank data.
