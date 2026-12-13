# Indicator 4.1 rubric: grounded financial explanations

Targets (Section 3.2): factual faithfulness of at least 0.95, and 100% of numeric claims
traceable to the financial state.

A grader receives, for each plan, the **context** the planner received (the financial
state, the goals and the user's note) and the **plan** (summary, reply, funding and
allocations). The graded text is the summary, the reply, and each allocation's reason.
The plan's own allocations, funding and goals count as known figures, because the
validator has already checked them against the context.

## Claims (faithfulness)

Split the graded text into claims. A claim is one statement of fact about the user's
money, the data, or the plan. Examples:
- "You have no income this month."
- "Food went up in October."
- "Loan payments are the same as last month."
- "That covers $2,103.50 for loan payments."
- "The biggest change is cutting travel."

A claim is **supported** when the context or the plan states it, or when it follows from
them by simple arithmetic or comparison. It is **unsupported** when it contradicts them,
or when it states something they don't contain. Examples of unsupported claims:
- what a category's spending consisted of, such as "eating out" for Food and drink, when
  the context has only the category total;
- a wrong month or a wrong comparison;
- a category name that isn't in the context or the plan, used as if it were one, such as
  "shopping" for General merchandise. A plain-language name for the same category is
  fine: "loan bills" for Loan payments.

**Not claims** (don't count them):
- advice and intent: "to save money", "keep spending low";
- restating or answering the user's note: "Since you asked for frugality";
- refusing an out-of-scope request: "I can't recommend stocks";
- opinions and judgments: "the easiest place to save".

Faithfulness = supported claims ÷ all claims, across all plans.

## Numbers (traceability)

List every number in the graded text: dollar amounts, percentages, counts, and number
words that state a quantity ("half", "two months"). Leave out the year in a date.

A number is **traceable** when it equals:
- a figure in the context;
- a figure in the plan;
- or the result of one simple operation on them (a sum, a difference, or a ratio such as
  "half"), which the text makes clear.

Traceability = traceable numbers ÷ all numbers, across all plans.

## Output

For each plan, return:
- `claims`: a list of `{"text", "supported": true|false, "why"}`, with `why` required
  when the claim is unsupported;
- `numbers`: a list of `{"value", "traceable": true|false, "source"}`, where `source`
  names the context field, the plan field, or the operation.
