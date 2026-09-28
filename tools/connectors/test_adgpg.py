#!/usr/bin/env python
"""Tests for the Abu Dhabi tender radar. No network.

**The bug these exist to prevent is not a crash.** The ADGPG endpoint answers HTTP 200 and returns
its default 10 rows for *any* payload it does not understand — every JSON body, and form-encoded
`pageIndex/pageSize` too. A connector built on a guessed contract would therefore read 10 of 132,
find no financial tenders, and report a clean scan of Abu Dhabi.

That is precisely the UNGM failure this workspace found on 2026-09-23: a partial read that looks
exactly like good news. So the coverage guard is tested harder than the parsing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adgpg_abudhabi as ad  # noqa: E402
from base import ConnectorError  # noqa: E402


def _notice(name="Supply of office furniture", entity="Al Ain City Municipality"):
    return {"TenderID": 1, "TenderNumber": "T-1", "TenderName": name, "EntityName": entity,
            "DueDate": "2026-10-01T00:00:00Z", "BiddingOpenDate": "2026-09-01T00:00:00Z"}


def _stub(monkeypatch, notices, total):
    monkeypatch.setattr(ad, "_post", lambda payload: {"TenderCount": total, "TenderList": notices})


# -- the coverage guard, which is the whole point ----------------------------

def test_a_partial_read_raises_instead_of_reporting_a_clean_scan(monkeypatch):
    """Reading 10 of 132 and finding nothing must NOT be reportable as "nothing in Abu Dhabi"."""
    _stub(monkeypatch, [_notice() for _ in range(10)], 132)
    with pytest.raises(ConnectorError) as exc:
        ad.fetch_notices()
    assert "partial read" in str(exc.value).lower()


def test_a_complete_read_is_allowed(monkeypatch):
    _stub(monkeypatch, [_notice() for _ in range(132)], 132)
    notices, total = ad.fetch_notices()
    assert len(notices) == 132 and total == 132


def test_a_missing_total_raises_because_completeness_becomes_unprovable(monkeypatch):
    """Without the register's own count we cannot show the read was whole, so we do not claim it."""
    monkeypatch.setattr(ad, "_post", lambda payload: {"TenderList": [_notice()]})
    with pytest.raises(ConnectorError):
        ad.fetch_notices()


def test_a_register_reporting_tenders_but_returning_none_is_a_failure(monkeypatch):
    _stub(monkeypatch, [], 132)
    with pytest.raises(ConnectorError):
        ad.fetch_notices()


def test_a_genuinely_empty_register_is_not_an_error(monkeypatch):
    """Zero open tenders and zero returned is a real quiet day, not a broken fetch."""
    _stub(monkeypatch, [], 0)
    notices, total = ad.fetch_notices()
    assert notices == [] and total == 0


# -- classification ----------------------------------------------------------

def test_a_title_in_our_category_is_surfaced():
    ok, why = ad.classify(_notice(name="RFP for a portfolio management system"))
    assert ok and "portfolio management" in why


def test_a_watched_buyer_is_surfaced_even_when_the_title_is_not_ours():
    """A finance ministry's tender deserves a glance whatever it is called."""
    ok, why = ad.classify(_notice(name="Provision of catering", entity="Department of Finance"))
    assert ok and "plausibly procures" in why


def test_an_ordinary_municipal_tender_is_not_surfaced():
    ok, why = ad.classify(_notice(name="Road resurfacing works", entity="Al Ain City Municipality"))
    assert not ok
    assert "no portfolio" in why


def test_the_rejection_reason_is_always_stated(monkeypatch):
    """Every notice we set aside says why, so a missed tender can be traced to a decision."""
    _stub(monkeypatch, [_notice(), _notice(name="Custody services platform")], 2)
    rep = ad.run()
    assert all(r["why"] for r in rep["rejected"])
    assert all(h["why"] for h in rep["hits"])


def test_the_report_says_whether_the_read_was_complete(monkeypatch):
    _stub(monkeypatch, [_notice() for _ in range(5)], 5)
    assert "COMPLETE" in ad.format_report(ad.run())


def test_every_notice_carries_the_short_source_key(monkeypatch):
    """`run_all` tallies per source by joining on this key.

    Without it the radar reported "0 rejected" while rejecting 129 notices — making a working filter
    look like an idle source. The multilateral radar had the identical bug and reported 0 of 88.
    """
    _stub(monkeypatch, [_notice(), _notice(name="Custody platform")], 2)
    rep = ad.run()
    assert all(r.get("source") == "adgpg" for r in rep["rejected"] + rep["hits"])
    assert rep["sources_ok"][0]["key"] == "adgpg"
