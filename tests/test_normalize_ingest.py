from pathlib import Path

import pytest

from enrichment.ingest import read_csv
from enrichment.models import Contact
from enrichment.normalize import (
    InvalidContact,
    contact_key,
    normalise_contact,
    normalise_email,
    normalise_phone,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("9876543210", "+919876543210"),
        ("98765 43210", "+919876543210"),
        ("098765-43210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("+91 98765 43210", "+919876543210"),
        ("0044 20 7946 0958", "+442079460958"),
        ("+1 (415) 555-0100", "+14155550100"),
        ("", None),
        (None, None),
    ],
)
def test_normalise_phone(raw, expected):
    assert normalise_phone(raw) == expected


@pytest.mark.parametrize("raw", ["12345", "abc", "+12"])
def test_invalid_phone(raw):
    with pytest.raises(InvalidContact):
        normalise_phone(raw)


def test_normalise_email():
    assert normalise_email("  Asha.Verma@Example.COM ") == "asha.verma@example.com"
    with pytest.raises(InvalidContact):
        normalise_email("not-an-email")


def test_normalise_contact_requires_email_or_phone():
    with pytest.raises(InvalidContact):
        normalise_contact(Contact(name="Only A Name", city="Chennai"))


def test_normalise_contact_cleans_fields():
    c = normalise_contact(Contact(name="  Asha   Verma ", email="ASHA.VERMA@example.com", phone="9800000001", city=" Chennai "))
    assert (c.name, c.email, c.phone, c.city) == ("Asha Verma", "asha.verma@example.com", "+919800000001", "Chennai")
    assert c.first_name == "Asha" and c.last_name == "Verma"


def test_contact_key_is_stable_and_not_the_email():
    a = normalise_contact(Contact(email="asha.verma@example.com"))
    b = normalise_contact(Contact(email="ASHA.VERMA@example.com "))
    assert contact_key(a) == contact_key(b)
    assert "asha" not in contact_key(a) and len(contact_key(a)) == 16


def test_read_csv(tmp_path: Path):
    path = tmp_path / "clients.csv"
    path.write_text(
        "Name,Email,Phone,City,Consent,Age\n"
        "Asha Verma,asha.verma@example.com,9800000001,Chennai,yes,25\n"
        "Kid Learner,kid@example.com,,Delhi,yes,15\n"
        "No Consent,nc@example.com,,Pune,no,\n",
        encoding="utf-8",
    )
    rows = list(read_csv(path))
    assert [r.consent for r in rows] == [True, True, False]
    assert [r.is_minor for r in rows] == [False, True, False]
    assert rows[0].phone == "9800000001"  # normalised later, by the pipeline
