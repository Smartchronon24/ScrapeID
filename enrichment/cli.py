"""Command line: python -m enrichment --help"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from utils.logger import configure_logging

from .config import EnrichmentSettings
from .ingest import CsvFormatError, read_csv
from .models import Contact
from .pipeline import Pipeline
from .providers import AuthError, available, get_provider
from .report import build_pilot_report, format_report
from .safeguards import StateFileError

EXIT_OK, EXIT_USAGE, EXIT_STOPPED = 0, 2, 3


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m enrichment",
        description="Enrich consented contacts with professional details using a pluggable data provider.",
    )
    src = p.add_argument_group("input (one person, or a CSV)")
    src.add_argument("--name")
    src.add_argument("--email")
    src.add_argument("--phone")
    src.add_argument("--city")
    src.add_argument("--consent", action="store_true", help="confirm this person agreed to marketing use")
    src.add_argument("--minor", action="store_true", help="person is under 18 (will be skipped)")
    src.add_argument("--csv", type=Path, help="CSV with columns name,email,phone,city,consent[,age|minor]")

    opt = p.add_argument_group("options")
    opt.add_argument("--provider", help="override ENRICHMENT_PROVIDER (see --list-providers)")
    opt.add_argument("--list-providers", action="store_true", help="show available providers and exit")
    opt.add_argument("--dry-run", action="store_true", help="show how many lookups would be charged; call nothing")
    opt.add_argument("--keep-raw", action="store_true", help="also store the full provider response (pilot only)")
    opt.add_argument("--monthly-fee", type=float, help="plan price, to estimate cost per useful record")
    opt.add_argument("--report-json", type=Path, help="write the run summary to this file")
    opt.add_argument("--log-level", default="WARNING")
    return p


def _utf8_console() -> None:
    """Names in Indian scripts must not crash output on a Windows console or redirected file."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv: Sequence[str] | None = None, settings: EnrichmentSettings | None = None) -> int:
    _utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    if args.list_providers:
        for name, spec in available().items():
            print(f"{name:<10} {spec.summary}")
        return EXIT_OK

    single = any((args.name, args.email, args.phone))
    if bool(args.csv) == single:
        parser.print_usage(sys.stderr)
        print("error: give either --csv or a person (--email and/or --phone)", file=sys.stderr)
        return EXIT_USAGE
    if single and not args.consent and not args.minor:
        print("error: confirm the person agreed to marketing use with --consent", file=sys.stderr)
        return EXIT_USAGE

    try:
        settings = settings or EnrichmentSettings()
    except ValidationError as exc:
        print(f"error: invalid setting in .env or environment:\n{exc}", file=sys.stderr)
        return EXIT_USAGE
    overrides = {}
    if args.provider:
        overrides["ENRICHMENT_PROVIDER"] = args.provider.strip().lower()
    if args.keep_raw:
        overrides["KEEP_RAW"] = True
    if overrides:
        settings = settings.model_copy(update=overrides)

    if args.csv:
        if not args.csv.exists():
            print(f"error: file not found: {args.csv}", file=sys.stderr)
            return EXIT_USAGE
        try:
            contacts = read_csv(args.csv)
        except CsvFormatError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE
    else:
        contacts = [
            Contact(name=args.name, email=args.email, phone=args.phone, city=args.city,
                    consent=args.consent, is_minor=args.minor)
        ]

    try:
        provider = get_provider(settings)
    except AuthError as exc:
        print(f"error: {exc}. Add the key to .env or use --provider mock.", file=sys.stderr)
        return EXIT_USAGE
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        report = Pipeline(provider, settings).run(contacts, dry_run=args.dry_run)
    except StateFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        provider.close()

    if single and report.records:
        print(report.records[0].model_dump_json(indent=2, exclude_none=True))
    elif single and report.cached_records:
        print("(already looked up earlier; showing the saved record, no credit used)", file=sys.stderr)
        print(report.cached_records[0].model_dump_json(indent=2, exclude_none=True))
    summary = build_pilot_report(report, settings.KEEP_FIELDS, monthly_fee=args.monthly_fee)
    print(format_report(summary), file=sys.stderr if single else sys.stdout)
    if args.report_json:
        args.report_json.parent.mkdir(parents=True, exist_ok=True)
        args.report_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return EXIT_STOPPED if report.stop_kind == "account" else EXIT_OK
