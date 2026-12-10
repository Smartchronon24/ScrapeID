import json

from enrichment.cli import EXIT_OK, EXIT_USAGE, main


def test_single_person_prints_record(settings, capsys):
    code = main(["--name", "Asha Verma", "--email", "asha.verma@example.com", "--city", "Chennai", "--consent"],
                settings=settings)
    out = capsys.readouterr().out
    assert code == EXIT_OK
    record = json.loads(out)
    assert record["status"] == "matched" and record["data"]["job_title"] == "Data Analyst"


def test_single_person_requires_consent_flag(settings, capsys):
    assert main(["--email", "asha.verma@example.com"], settings=settings) == EXIT_USAGE
    assert "--consent" in capsys.readouterr().err


def test_csv_run_with_report(settings, tmp_path, capsys):
    csv_path = tmp_path / "clients.csv"
    csv_path.write_text(
        "name,email,phone,city,consent\n"
        "Asha Verma,asha.verma@example.com,,Chennai,yes\n"
        "Rahul Mehta,rahul.mehta@example.com,,Bengaluru,yes\n"
        "No Consent,nc@example.com,,Pune,no\n",
        encoding="utf-8",
    )
    report_path = tmp_path / "report.json"
    code = main(["--csv", str(csv_path), "--monthly-fee", "100", "--report-json", str(report_path)], settings=settings)
    assert code == EXIT_OK
    summary = json.loads(report_path.read_text())
    assert summary["matched"] == 2 and summary["no_consent"] == 1
    assert "match rate" in capsys.readouterr().out


def test_missing_api_key_gives_clear_error(settings, capsys):
    code = main(["--email", "a@example.com", "--consent", "--provider", "pdl"], settings=settings)
    assert code == EXIT_USAGE
    assert "API key" in capsys.readouterr().err


def test_requires_exactly_one_input(settings):
    assert main([], settings=settings) == EXIT_USAGE


def test_single_person_already_cached_shows_saved_record(settings, capsys):
    args = ["--email", "rahul.mehta@example.com", "--consent"]
    main(args, settings=settings)
    capsys.readouterr()
    assert main(args, settings=settings) == EXIT_OK
    captured = capsys.readouterr()
    assert json.loads(captured.out)["data"]["job_title"] == "Embedded Systems Engineer"
    assert "no credit used" in captured.err
