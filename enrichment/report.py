"""Pilot report: match rate, field coverage and cost per useful record."""

from typing import Any

from .models import EnrichmentStatus
from .pipeline import RunReport


def build_pilot_report(
    report: RunReport,
    keep_fields: list[str],
    *,
    monthly_fee: float | None = None,
    useful_field: str = "job_title",
) -> dict[str, Any]:
    matched = [r for r in report.records if r.status is EnrichmentStatus.MATCHED]
    useful = [r for r in matched if r.data.get(useful_field)]
    lookups = report.lookups
    coverage = {
        field: round(sum(1 for r in matched if r.data.get(field)) / len(matched), 2) if matched else 0.0
        for field in keep_fields
    }
    summary: dict[str, Any] = {
        **report.model_dump(),
        "lookups": lookups,
        "match_rate": round(len(matched) / lookups, 2) if lookups else 0.0,
        "useful_matches": len(useful),
        "useful_rate": round(len(useful) / lookups, 2) if lookups else 0.0,
        "field_coverage": coverage,
    }
    if monthly_fee is not None:
        summary["monthly_fee"] = monthly_fee
        summary["cost_per_useful_record"] = round(monthly_fee / len(useful), 2) if useful else None
    return summary


def format_report(summary: dict[str, Any]) -> str:
    lines = [
        "Enrichment run" + (" (dry run)" if summary.get("dry_run") else ""),
        f"  contacts read        {summary['total']}",
        f"  invalid              {summary['invalid']}",
        f"  duplicates in input  {summary['duplicates']}",
        f"  skipped (no consent) {summary['no_consent']}",
        f"  skipped (cached)     {summary['cached']}",
        f"  reused from other    {summary['reused']}",
    ]
    if summary.get("dry_run"):
        lines.append(f"  would be looked up   {summary['would_charge']}  (max credits)")
    else:
        lines += [
            f"  matched              {summary['matched']}",
            f"  not found            {summary['not_found']}",
            f"  low confidence       {summary['low_confidence']}",
            f"  incomplete           {summary['incomplete']}",
            f"  rejected by provider {summary['invalid_request']}",
            f"  errors               {summary['errors']}",
            f"  credits used         {summary['credits_used']}",
            f"  match rate           {summary['match_rate']:.0%}",
            f"  useful matches       {summary['useful_matches']}",
        ]
        if summary["field_coverage"]:
            cov = ", ".join(f"{k} {v:.0%}" for k, v in summary["field_coverage"].items())
            lines.append(f"  field coverage       {cov}")
        if "cost_per_useful_record" in summary:
            cost = summary["cost_per_useful_record"]
            lines.append(f"  cost/useful record   {cost if cost is not None else 'n/a'}")
    if summary["skipped_cap"]:
        lines.append(f"  not processed        {summary['skipped_cap']}")
    if summary.get("stopped_reason"):
        lines.append(f"  STOPPED: {summary['stopped_reason']}")
    return "\n".join(lines)
