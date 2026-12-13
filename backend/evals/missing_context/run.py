"""Score the production detector and a simple rules baseline on labeled synthetic profiles.

From backend: python -m evals.missing_context.run --detector both
Use --output to choose where the JSON report is written.
The hosted detector uses the configured provider and API key. Labels and withheld answers
are never sent to it. Exit status is nonzero if targets fail or any detector call fails.
"""

import argparse
import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.core.db import Settings
from app.llm import DEFAULT_MODELS
from app.planning.context import CONTEXT_VERSION
from app.planning.missing_context import (
    CLARIFICATION_PROMPT,
    PROMPT_VERSION,
    detect_missing_context,
)
from app.planning.schemas import ClarificationContext, ConfirmedAnswers, MissingContextField

PROFILES = Path(__file__).with_name("profiles.json")
PRECISION_TARGET = 0.75
RECALL_TARGET = 0.90


class Profile(BaseModel):
    id: str
    input: ClarificationContext
    expected_missing_fields: list[MissingContextField]
    withheld_answers: dict[MissingContextField, str]
    case: str


def load_profiles(path: Path = PROFILES) -> list[Profile]:
    """Validate fixture inputs separately from labels; no labels enter detector context."""
    data = json.loads(path.read_text())
    profiles = []
    for row in data["profiles"]:
        record = dict(row)
        inputs = dict(record["input"])
        inputs.setdefault("as_of_date", data.get("as_of_date"))
        inputs.setdefault("currency", data.get("currency", "USD"))
        record["input"] = inputs
        profile = Profile.model_validate(record)
        expected = set(profile.expected_missing_fields)
        if len(expected) != len(profile.expected_missing_fields):
            raise ValueError(f"Duplicate labels in {profile.id}")
        if expected != set(profile.withheld_answers):
            raise ValueError(f"Withheld answers must match labels in {profile.id}")
        for field in expected:
            if getattr(profile.input.confirmed, field) is not None:
                raise ValueError(f"Confirmed field labeled missing in {profile.id}")
        answers = profile.input.confirmed.model_dump()
        answers.update(profile.withheld_answers)
        ConfirmedAnswers.model_validate(answers)
        profiles.append(profile)
    if len({profile.id for profile in profiles}) != len(profiles):
        raise ValueError("Profile IDs must be unique")
    return profiles


def baseline(context: ClarificationContext) -> set[str]:
    """Numeric-only comparison baseline; intentionally does not interpret user notes."""
    fields = set()
    if (
        context.confirmed.remaining_income is None
        and context.month_to_date.posted_income_count == 0
    ):
        fields.add("remaining_income")
    if context.confirmed.remaining_essential_bills is None and not any(
        category in context.month_to_date.spending_by_category
        for category in ("RENT_AND_UTILITIES", "LOAN_PAYMENTS")
    ):
        fields.add("remaining_essential_bills")
    if context.confirmed.available_cash is None and (
        context.linked_cash.amount is None
        or context.linked_cash.missing_balance_accounts > 0
        or context.linked_cash.unknown_currency_accounts > 0
    ):
        fields.add("available_cash")
    return fields


def score(rows: list[dict]) -> dict:
    """Micro-average field-key precision/recall; errors cannot produce a passing run."""
    tp = sum(len(set(row["expected"]) & set(row["predicted"])) for row in rows)
    fp = sum(len(set(row["predicted"]) - set(row["expected"])) for row in rows)
    fn = sum(len(set(row["expected"]) - set(row["predicted"])) for row in rows)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not fn else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0
    errors = sum(row.get("error") is not None for row in rows)
    return {
        "profiles": len(rows),
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "precision": precision,
        "recall": recall,
        "errors": errors,
        "completed_profiles": len(rows) - errors,
        "metrics_valid": errors == 0,
        "exact_matches": sum(
            row["expected"] == row["predicted"] and not row.get("error") for row in rows
        ),
        "precision_passed": precision >= PRECISION_TARGET,
        "recall_passed": recall >= RECALL_TARGET,
        "passed": len(rows) >= 30
        and not errors
        and precision >= PRECISION_TARGET
        and recall >= RECALL_TARGET,
    }


async def evaluate(profiles: list[Profile], detector: Literal["baseline", "llm"]) -> dict:
    rows = []
    blocked = None
    for profile in profiles:
        started = time.monotonic()
        error = None
        try:
            if blocked is not None:
                predicted = set()
                error = f"not_run:{blocked}"
            elif detector == "baseline":
                predicted = baseline(profile.input)
            else:
                result = await detect_missing_context(profile.input)
                predicted = {question.field for question in result.questions}
        except Exception as failure:
            # Preserve failed calls as failures, rather than silently dropping profiles.
            predicted = set()
            error = type(failure).__name__
            code = getattr(failure, "code", None)
            if code:
                error += f":{code}"
            # Account limits and credentials cannot be repaired by trying other profiles.
            if type(failure).__name__ in {
                "RateLimitError",
                "AuthenticationError",
                "PermissionDeniedError",
            }:
                blocked = error
        row = {
            "id": profile.id,
            "expected": sorted(profile.expected_missing_fields),
            "predicted": sorted(predicted),
            "error": error,
            "seconds": round(time.monotonic() - started, 3),
        }
        rows.append(row)
        print(
            f"{detector}: {profile.id}: {'ERROR ' + error if error else sorted(predicted)}",
            flush=True,
        )
    return {"metrics": score(rows), "profiles": rows}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detector", choices=("llm", "baseline", "both"), default="both")
    parser.add_argument("--output", type=Path, default=Path("local/missing-context.json"))
    args = parser.parse_args()
    profiles = load_profiles()
    if len(profiles) < 30:
        raise SystemExit("At least 30 seeded profiles are required.")
    metadata = {
        "created_at": datetime.now(UTC).isoformat(),
        "fixture_sha256": hashlib.sha256(PROFILES.read_bytes()).hexdigest(),
        "prompt_version": PROMPT_VERSION,
        "prompt_sha256": hashlib.sha256(CLARIFICATION_PROMPT.encode()).hexdigest(),
        "context_version": CONTEXT_VERSION,
        "targets": {"precision": PRECISION_TARGET, "recall": RECALL_TARGET, "minimum_profiles": 30},
    }
    detectors = ["baseline", "llm"] if args.detector == "both" else [args.detector]
    if "llm" in detectors:
        settings = Settings()
        key = (
            settings.openai_api_key
            if settings.llm_provider == "openai"
            else settings.anthropic_api_key
        )
        if not key:
            raise SystemExit(
                f"Configure the API key for {settings.llm_provider} "
                "before running the hosted evaluation."
            )
        metadata.update(
            provider=settings.llm_provider,
            model=settings.llm_model or DEFAULT_MODELS[settings.llm_provider],
        )
    report = {"metadata": metadata, "results": {}}
    for detector in detectors:
        report["results"][detector] = await evaluate(profiles, detector)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    for detector, result in report["results"].items():
        print(f"{detector}: {json.dumps(result['metrics'], sort_keys=True)}")
    print(f"Report: {args.output}")
    # The baseline is a comparison; only the selected production detector gates a combined run.
    selected = "llm" if "llm" in detectors else "baseline"
    return 0 if report["results"][selected]["metrics"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
