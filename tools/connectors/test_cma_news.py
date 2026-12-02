#!/usr/bin/env python
"""Tests for the CMA announcements-archive connector. No network.

The pages under fixtures/cma_news/ are REAL captures from cma.gov.sa (2026-12-02), trimmed of site
chrome except CMA_N_4141_full.html, which is byte-for-byte. hole_401.txt and notfound_404.html are
the real responses for an unpublished id (3708) and an id past the newest announcement (4170).

What these exist to prevent, in order of cost:
  * a broken scan reported as "0 new" (coverage guard),
  * the licence date and the commencement/announcement date being confused,
  * a 401 hole being treated as a failure, or a failure being waved through as a hole,
  * the run_all per-source join silently tallying zero (it has shipped wrong twice).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cma_news as cn  # noqa: E402
import run_all  # noqa: E402
from base import ConnectorError, USER_AGENT  # noqa: E402

FIX = HERE / "fixtures" / "cma_news"


def _freeze_today(monkeypatch, y, m, d):
    import datetime as dt

    class Frozen(dt.date):
        @classmethod
        def today(cls):
            return cls(y, m, d)
    monkeypatch.setattr(cn, "date", Frozen)


def event(nid: int) -> dict:
    name = f"CMA_N_{nid}.html"
    return cn.build_event(cn.parse_page(nid, (FIX / name).read_text(encoding="utf-8")))


# -- two dates from one notice, never confused --------------------------------

def test_licence_and_commencement_are_both_parsed_and_distinct():
    """Digital Two: licensed 2023-07-31, announced as commenced 2026-10-01."""
    ev = event(4130)
    assert ev["type"] == "licence_commenced"
    assert ev["firm"] == "Digital Two Financial Company"
    assert ev["licence_date"] == "2023-07-31"
    assert ev["commenced_date"] == "2026-10-01"
    assert ev["licence_date"] != ev["commenced_date"]


def test_real_unabridged_page_parses_identically_to_trimmed_ones():
    page = cn.parse_page(4141, (FIX / "CMA_N_4141_full.html").read_text(encoding="utf-8"))
    ev = cn.build_event(page)
    assert ev["firm"] == "State Street Saudi Arabia Financial Solution Company"
    assert ev["activities"] == ["MIOF"]
    assert ev["licence_date"] == "2026-06-16"          # NOT 02/06/1424 (royal decree) or 01/01/1448 (hijri)
    assert ev["commenced_date"] == "2026-10-21"


def test_the_royal_decree_date_is_never_taken_for_the_licence_date():
    body = ("In accordance to the Capital Market Law issued by Royal Decree No. (M/30) dated 02/06/1424H "
            "the CMA announces that X Company has completed the commencements of business requirements to "
            "conduct Advisory Activity in the Securities Business licensed as per CMA approval dated "
            "10/10/1443H corresponding to 11/05/2022G.")
    assert cn.parse_licence_date(body) == "2022-05-11"


def test_a_notice_with_no_gregorian_licence_date_leaves_it_null_not_borrowed():
    """Hijri only. The licence date stays None; it must NOT fall back to the announcement date."""
    page = {"id": 1, "url": "u", "published": "2026-01-01", "title": "The CMA Licenses X",
            "body": "the CMA announces that X Company has completed the commencements of business "
                    "requirements to conduct Advisory Activity licensed as per CMA approval dated 10/10/1443H."}
    ev = cn.build_event(page)
    assert ev["type"] == "licence_commenced"
    assert ev["licence_date"] is None
    assert ev["commenced_date"] == "2026-01-01"
    assert any("no Gregorian licence date" in n for n in ev["notes"])


def test_gregorian_only_date_is_accepted_and_a_four_digit_hijri_year_is_not():
    assert cn.parse_licence_date("licensed as per CMA approval dated 29/02/2024.") == "2024-02-29"
    assert cn.parse_licence_date("licensed as per CMA resolution dated 29/02/1445.") is None


def test_hand_run_dates_match_for_every_fixture_it_covers():
    """Cross-check against the hand-run results (licence|commenced|firm|body|id)."""
    hand = {}
    for line in (FIX / "hand_run_licensing.txt").read_text(encoding="utf-8").splitlines():
        p = line.split("|")
        if len(p) >= 5:
            hand[int(p[4])] = (p[0], p[1])
    checked = 0
    for nid in (3742, 3771, 3832, 3897, 3904, 3918, 3979, 3989, 4130):
        ev = event(nid)
        assert (ev["licence_date"], ev["commenced_date"]) == hand[nid], nid
        checked += 1
    assert checked == 9


# -- classification -----------------------------------------------------------

@pytest.mark.parametrize("nid,expected", [
    (4130, "licence_commenced"), (3918, "licence_commenced"),
    (4168, "licence_cancelled"),      # Asela Wealth Capital, 2026-12-01
    (3850, "licence_cancelled"),      # Edraj Capital, 2025-08-19
    (3808, "licence_cancelled"),      # East Bridge, 'Cancellation of Authorization ... upon its request'
    (3788, "licence_suspended"),      # Mekyal, 2025-05-04
    (3958, "restrictions_imposed"),   # Asyaf, 2025-12-30
    (3732, "fintech_permit"), (4095, "fintech_permit"),
    (3702, "fund_approved"), (3935, "fund_approved"),
    (3736, "firm_renamed"), (4142, "firm_merged"),
    (3695, "other"),                  # parallel-market IPO
    (4115, "other"),                  # 'suspension of TRADING', not a licence suspension
    (4125, "other"),                  # consultation on 'Restrictions on Algorithmic Trading'
    (3739, "other"),                  # a fund MERGER, not a launch
    (3793, "other"),                  # capital increase
])
def test_each_event_type_is_classified(nid, expected):
    assert event(nid)["type"] == expected


def test_the_four_removal_examples_carry_firm_and_date():
    got = {n: (event(n)["firm"], event(n)["announced"]) for n in (4168, 3850, 3788, 3958)}
    assert got == {4168: ("Asela Wealth Capital Company", "2026-12-01"),
                   3850: ("Edraj Capital", "2025-08-19"),
                   3788: ("Mekyal Financial Technologies Company", "2025-05-04"),
                   3958: ("Asyaf Investment Company", "2025-12-30")}
    assert event(4168)["former_name"] == "Adeem Financial Company"


def test_fintech_permits_are_tagged_and_never_a_licence():
    for nid, action in ((3732, "granted"), (4095, "cancelled")):
        ev = event(nid)
        assert ev["type"] == "fintech_permit" and ev["action"] == action
        assert ev["type"] != "licence_commenced"
        assert any("NOT a CMI licence" in n for n in ev["notes"])
    assert event(3732)["firm"] == "Al-WAA for Financial Technologies"


def test_fund_approval_extracts_the_manager_not_the_fund():
    ev = event(3702)
    assert ev["manager"] == "Saudi Kuwaiti Finance House Company"
    assert ev["fund"] == "Baitk Global Sukuk Fund"
    etf = event(3935)                  # different wording: '<manager>'s request to offer ... units'
    assert etf["manager"] == "Albilad Investment Company"
    assert "ETF" in etf["fund"]
    assert event(3724)["manager"] == "Dinar Investment Company"


def test_a_body_that_names_only_the_fund_does_not_turn_the_fund_into_a_manager():
    """id 4126: the body says 'approving the public offer, by "SNB Capital - Princess Nourah University Waqf Fund"'."""
    ev = event(4126)
    assert ev["type"] == "fund_approved"
    assert ev["manager"] is None and "Princess Nourah" in ev["fund"]


def test_a_trailing_full_stop_after_the_closing_quote_is_not_part_of_the_fund_name():
    page = {"id": 9, "url": "u", "published": "2026-01-01", "body": "x",
            "title": 'CMA Announces the Approval of Public Offering of "ALAWWAL Promising Growth Fund' + chr(0x201D) + '.'}
    assert cn.build_event(page)["fund"] == "ALAWWAL Promising Growth Fund"


def test_a_fund_notice_whose_body_names_no_manager_is_reported_unparsed_not_guessed():
    page = {"id": 9, "url": "u", "published": "2026-01-01",
            "title": 'CMA Announces the Approval of Public Offering of "Some Fund"', "body": "Something else."}
    ev = cn.build_event(page)
    assert ev["type"] == "fund_approved" and ev["manager"] is None
    assert any("manager not parseable" in n for n in ev["notes"])


def test_mekyal_notice_notes_the_fintech_cancellation_but_stays_a_licence_suspension():
    ev = event(3788)
    assert ev["type"] == "licence_suspended"
    assert any("FinTech" in n for n in ev["notes"])


# -- activity variants --------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Managing Investments", ["MI"]),
    ("Managing investments", ["MI"]),
    ("Managing Investments Funds", ["MI"]),     # title-only wording; Hala Eastern's body says MI
    ("Managing Investments and Operating Funds", ["MIOF"]),
    ("Managing investments and Operating Funds", ["MIOF"]),
    ("Managing Investments and Operating Funds, and Advising", ["MIOF", "Advising"]),
    ("Managing Investments and Advising", ["MI", "Advising"]),   # 'and' alone must not become MIOF
    ("Advisory", ["Advising"]),
    ("Advising", ["Advising"]),
    ("Arranging", ["Arranging"]),
    ("Dealing as Principal, Dealing as Agent and Custody", ["Dealing", "Custody"]),
    ("Managing Investments and Operating Funds, Arranging and Advising", ["MIOF", "Arranging", "Advising"]),
])
def test_activity_variants_normalise(text, expected):
    assert cn.parse_activities(text) == expected


def test_miof_never_also_records_mi():
    for nid in (3742, 3897, 3918):
        acts = event(nid)["activities"]
        assert not ("MIOF" in acts and "MI" in acts)
    assert event(3771)["activities"] == ["MI", "Advising"]
    assert event(3979)["activities"] == ["Advising"]       # 'Advisory'


# -- holes versus failures ----------------------------------------------------

def test_the_real_401_response_is_a_hole():
    body = (FIX / "hole_401.txt").read_bytes()
    assert len(body) == 16
    f = cn.classify_response(3708, 401, body)
    assert f.status == cn.HOLE


def test_a_401_with_any_other_body_is_an_error_not_a_hole():
    assert cn.classify_response(1, 401, b"<html>Access denied by WAF" + b"x" * 500).status == cn.ERROR
    assert cn.classify_response(1, 401, b"").status == cn.ERROR


def test_the_real_404_is_absent_and_a_5xx_is_an_error():
    assert cn.classify_response(4170, 404, (FIX / "notfound_404.html").read_bytes()).status == cn.ABSENT
    assert cn.classify_response(5, 503, b"").status == cn.ERROR
    assert cn.classify_response(5, 200, b"<html>some other page</html>").status == cn.ERROR


def test_waf_rejection_raises_immediately():
    with pytest.raises(ConnectorError):
        cn.classify_response(1, 200, b"<html>The requested URL was rejected. Please consult</html>")


def _fake(ok=(), holes=(), absent=(), errors=()):
    """A fetch that answers per id from the real fixture pages (any ok id reuses one real page)."""
    page = (FIX / "CMA_N_4130.html").read_text(encoding="utf-8")

    def fetch(nid):
        if nid in holes:
            return cn.Fetched(nid, cn.HOLE, 401, "401 UNAUTHORIZED")
        if nid in errors:
            return cn.Fetched(nid, cn.ERROR, None, note="timeout")
        if nid in absent:
            return cn.Fetched(nid, cn.ABSENT, 404)
        if nid in ok:
            return cn.Fetched(nid, cn.OK, 200, page)
        return cn.Fetched(nid, cn.ABSENT, 404)          # anything else: past the end
    return fetch


def _scan(fetch, first, last=None):
    return cn.scan(first, last, fetch=fetch, sleep=lambda s: None, delay=0)


def test_holes_are_recorded_by_id_and_do_not_fail_the_scan():
    ids = range(100, 200)
    holes = {110, 150, 151}
    res = _scan(_fake(ok=set(ids) - holes, holes=holes), 100)
    cn.check_coverage(res)                               # must not raise
    assert sorted(res.holes) == [110, 150, 151]
    assert len(res.pages) == 97
    assert res.high_id == 199 and res.interior_missing == [] and res.errors == []


def test_an_open_walk_stops_after_the_end_of_the_archive():
    res = _scan(_fake(ok=range(100, 120)), 100)
    assert res.high_id == 119 and len(res.end_absent) == cn.END_OF_ARCHIVE_STREAK
    cn.check_coverage(res)


# -- the coverage guard -------------------------------------------------------

def test_a_404_storm_inside_the_range_raises():
    """The whole point. Half the ids vanishing must never read as 'nothing new'."""
    ok = {i for i in range(100, 200) if i % 2 == 0} | {199}
    res = _scan(_fake(ok=ok), 100, 199)
    with pytest.raises(ConnectorError) as exc:
        cn.check_coverage(res)
    assert "partial read" in str(exc.value)


def test_timeouts_inside_the_range_raise():
    errors = set(range(120, 170, 5))          # scattered, so the streak stop does not pre-empt the guard
    res = _scan(_fake(ok=set(range(100, 200)) - errors, errors=errors), 100, 199)
    with pytest.raises(ConnectorError):
        cn.check_coverage(res)


def test_a_few_failures_in_a_large_range_are_tolerated_but_one_in_a_tiny_range_is_not():
    big = _scan(_fake(ok=set(range(0, 500)) - {10, 20}, errors={10, 20}), 0, 499)     # 2 of 500 = 0.4%
    cn.check_coverage(big)
    assert [e["id"] for e in big.errors] == [10, 20]       # still recorded, never hidden
    small = _scan(_fake(ok=set(range(0, 10)) - {4}, errors={4}), 0, 9)
    with pytest.raises(ConnectorError):
        cn.check_coverage(small)


def test_reading_nothing_raises():
    res = _scan(_fake(), 100, 150)
    with pytest.raises(ConnectorError):
        cn.check_coverage(res)


def test_a_run_of_consecutive_errors_stops_the_walk():
    calls = []

    def fetch(nid):
        calls.append(nid)
        return cn.Fetched(nid, cn.ERROR, None, note="boom")
    with pytest.raises(ConnectorError):
        _scan(fetch, 100)
    assert len(calls) == cn.MAX_CONSECUTIVE_ERRORS          # did not hammer on


def test_a_flood_of_401s_is_a_block_not_holes():
    holes = set(range(100, 160))
    res = _scan(_fake(ok={160, 161, 162, 163, 199} | set(range(164, 200)) - holes, holes=holes), 100, 199)
    with pytest.raises(ConnectorError) as exc:
        cn.check_coverage(res)
    assert "block" in str(exc.value)


def test_run_returns_the_failure_by_name_instead_of_an_empty_result(tmp_path):
    rep = cn.run(dry_run=True, from_id=100, to_id=150, fetch=_fake(), sleep=lambda s: None, snap_dir=tmp_path)
    assert rep["ok"] is False
    assert rep["sources_failed"][0]["key"] == "cma-news"
    assert rep["sources_ok"] == [] and rep["events"] == []


# -- snapshots, diffing, dry-run ----------------------------------------------

def _stub_side_effects(monkeypatch, tmp_path):
    monkeypatch.setattr(cn.cand, "CANDIDATES_DIR", tmp_path / "cands")
    monkeypatch.setattr(cn.cand, "REPO_ROOT", tmp_path)
    created = {"created": [], "updated": [], "flagged": [], "rejected": []}
    monkeypatch.setattr(cn, "apply_to_crm", lambda evs, **kw: created)


def test_snapshot_then_diff_resumes_from_the_high_water_mark(tmp_path, monkeypatch):
    _stub_side_effects(monkeypatch, tmp_path)
    snaps = tmp_path / "snaps"
    fetch = _fake(ok=set(range(1000, 1060)))
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    r1 = cn.run(from_id=1000, fetch=fetch, sleep=lambda s: None, snap_dir=snaps)
    assert r1["ok"] and len(r1["new_events"]) == 60
    snap = json.loads((snaps / "2026-12-02.json").read_text(encoding="utf-8"))
    assert snap["high_water_mark"] == 1059

    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-03")
    r2 = cn.run(fetch=_fake(ok=set(range(1000, 1065))), sleep=lambda s: None, snap_dir=snaps)
    assert r2["range"]["first_id"] == 1060 - cn.RECHECK_TAIL            # resumed, not re-walked from 1000
    assert r2["range"]["plan"].startswith("resumed")
    assert len(r2["new_events"]) == 5                                    # 1060-1064 only; the overlap is not new
    assert r2["high_water_mark"] == 1064


def test_full_rewalks_the_given_range(tmp_path, monkeypatch):
    _stub_side_effects(monkeypatch, tmp_path)
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    cn.run(from_id=1000, fetch=_fake(ok=set(range(1000, 1060))), sleep=lambda s: None, snap_dir=snaps)
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-03")
    r = cn.run(from_id=1000, to_id=1029, full=True, fetch=_fake(ok=set(range(1000, 1060))),
               sleep=lambda s: None, snap_dir=snaps)
    assert r["range"]["first_id"] == 1000 and r["range"]["last_id"] == 1029 and r["read"] == 30
    assert r["high_water_mark"] == 1059                  # a partial re-walk never lowers the mark


def test_a_hole_that_later_resolves_is_reported(tmp_path, monkeypatch):
    _stub_side_effects(monkeypatch, tmp_path)
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    cn.run(from_id=1000, fetch=_fake(ok=set(range(1000, 1060)) - {1050}, holes={1050}),
           sleep=lambda s: None, snap_dir=snaps)
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-03")
    r = cn.run(fetch=_fake(ok=set(range(1000, 1060))), sleep=lambda s: None, snap_dir=snaps)
    assert r["holes_resolved"] == [1050]
    assert [e["id"] for e in r["new_events"]] == [1050]


def test_dry_run_writes_no_snapshot_no_candidates_and_no_crm_record(tmp_path, monkeypatch):
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.cand, "CANDIDATES_DIR", tmp_path / "cands")
    monkeypatch.setattr(cn.cand, "REPO_ROOT", tmp_path)

    def boom(*a, **k):
        raise AssertionError("dry run touched the CRM")
    monkeypatch.setattr(cn.crm, "save_yaml", boom)
    monkeypatch.setattr(cn.crm, "COMPANIES_DIR", tmp_path / "companies")

    # a real mixed set of notices: commenced, fund, cancelled, fintech, restricted
    pages = {n: (FIX / f"CMA_N_{n}.html").read_text(encoding="utf-8")
             for n in (3702, 3732, 3742, 3850, 3958, 4130)}

    def fetch(nid):
        if nid in pages:
            return cn.Fetched(nid, cn.OK, 200, pages[nid])
        return cn.Fetched(nid, cn.ABSENT, 404)
    rep = cn.run(dry_run=True, from_id=3702, to_id=3702, fetch=fetch, sleep=lambda s: None, snap_dir=snaps)
    rep = cn.run(dry_run=True, from_id=4130, to_id=4130, fetch=fetch, sleep=lambda s: None, snap_dir=snaps)
    assert rep["ok"] and rep["dry_run"]
    assert not snaps.exists()
    assert not (tmp_path / "cands").exists() and not (tmp_path / "companies").exists()


def test_removal_flags_a_matching_record_and_disqualifies_only_an_unworked_cancellation(tmp_path, monkeypatch):
    rec = {"slug": "edraj-capital", "name": "Edraj Capital", "status": "nurture", "tags": [], "contacts": [],
           "next_action": None, "fit": {"score": 40, "reasoning": "x", "disqualified_reason": None},
           "activities": []}
    saved = {}
    monkeypatch.setattr(cn, "_resolve", lambda name: ("edraj-capital", [], False))
    monkeypatch.setattr(cn.crm, "load_yaml", lambda p: json.loads(json.dumps(rec)))
    monkeypatch.setattr(cn.crm, "save_yaml", lambda p, d: saved.update({str(p): d}))
    out = cn.apply_to_crm([event(3850)], run_date="2026-12-02", dry_run=False)
    d = next(iter(saved.values()))
    assert d["status"] == "disqualified" and "cancelled the licence" in d["fit"]["disqualified_reason"]
    assert "cma-cancelled" in d["tags"] and out["flagged"][0]["action"] == "disqualified"

    saved.clear()
    rec["status"] = "engaged"                              # a human has moved it: flag loudly, do not touch status
    out = cn.apply_to_crm([event(3850)], run_date="2026-12-02", dry_run=False)
    d = next(iter(saved.values()))
    assert d["status"] == "engaged" and "NEEDS ANDRE" in out["flagged"][0]["action"]

    saved.clear()
    rec["status"] = "nurture"                              # a restriction is reversible: flag, never disqualify
    cn.apply_to_crm([event(3958)], run_date="2026-12-02", dry_run=False)
    assert next(iter(saved.values()))["status"] == "nurture"


def test_commenced_notice_creates_a_record_with_both_dates_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(cn.crm, "COMPANIES_DIR", tmp_path / "companies")
    monkeypatch.setattr(cn.crm, "company_path", lambda slug: tmp_path / "companies" / f"{slug}.yaml")
    monkeypatch.setattr(cn, "_resolve", lambda name: (None, [], False))
    monkeypatch.setattr(cn.crm, "load_all_companies", lambda: [])
    _freeze_today(monkeypatch, 2026, 12, 2)
    saved = {}
    monkeypatch.setattr(cn.crm, "save_yaml", lambda p, d: saved.update({p.stem: d}))
    out = cn.apply_to_crm([event(4130)], run_date="2026-12-02", dry_run=False)
    assert len(out["created"]) == 1
    rec = saved["digital-two-financial-company"]
    text = json.dumps(rec)
    assert "2023-07-31" in text and "2026-10-01" in text
    assert rec["segment"] == "asset_manager" and rec["source"]["channel"] == "register"
    assert rec["status"] == "qualified"                    # announced 62 days ago: a live trigger


def test_an_advising_only_firm_is_rejected_with_a_reason_not_created(monkeypatch):
    _freeze_today(monkeypatch, 2026, 2, 15)               # inside the window for a 2026-01-29 notice
    monkeypatch.setattr(cn, "_resolve", lambda name: (None, [], False))
    out = cn.apply_to_crm([event(3979)], run_date="2026-12-02", dry_run=True)
    assert out["created"] == [] and "no segment" in out["rejected"][0]["reason"]
    assert out["rejected"][0]["source"] == "cma-news"


def test_fund_managers_are_proposed_never_created(monkeypatch, tmp_path):
    monkeypatch.setattr(cn.cand, "CANDIDATES_DIR", tmp_path)
    monkeypatch.setattr(cn.cand, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(cn, "_resolve", lambda name: (None, [], False))
    _freeze_today(monkeypatch, 2025, 1, 30)
    evs = [event(3702), event(3724), event(3732), event(3732)]
    out = cn.propose_candidates(evs, dry_run=False)
    names = [json.loads(l)["name"] for f in tmp_path.glob("cma-news-fund-manager-*.jsonl")
             for l in f.read_text(encoding="utf-8").splitlines()]
    assert sorted(names) == ["Dinar Investment Company", "Saudi Kuwaiti Finance House Company"]
    assert out["fintech"]["new"] == 1                      # the same holder twice is one candidate
    assert not (tmp_path / "decisions.jsonl").exists()


def test_old_commencements_are_snapshot_only_and_never_touch_the_crm(monkeypatch):
    _freeze_today(monkeypatch, 2026, 12, 2)
    monkeypatch.setattr(cn, "_resolve", lambda name: (_ for _ in ()).throw(AssertionError("resolved a stale notice")))
    out = cn.apply_to_crm([event(3989)], run_date="2026-12-02", dry_run=False)     # announced 2026-02-25
    assert out["stale"] and out["created"] == [] and out["updated"] == [] and out["rejected"] == []


def test_a_removal_is_applied_however_old_it_is(monkeypatch):
    _freeze_today(monkeypatch, 2026, 12, 2)
    monkeypatch.setattr(cn, "_resolve", lambda name: (None, [], False))
    out = cn.apply_to_crm([event(3850)], run_date="2026-12-02", dry_run=True)       # announced 2025-08-19
    assert out["flagged"] and out["flagged"][0]["name"] == "Edraj Capital"


def _hit(score, slug, name):
    return (score, {"slug": slug, "name": name})


def test_a_tie_between_two_perfect_matches_is_ambiguous_not_the_first_one(monkeypatch):
    """First real run: 'Investors Capital Company' scored 1.0 against two different records and
    crm.same_firm returned the wrong one."""
    ranked = [_hit(1.0, "gulf-investors-asset-management-company", "Gulf Investors Asset Management Company"),
              _hit(1.0, "investors-capital-company-ksa", "Investors Capital Company KSA")]
    monkeypatch.setattr(cn.crm, "find_companies", lambda name, limit=5, country=None: ranked)
    slug, close, ambiguous = cn._resolve("Investors Capital Company")
    assert slug is None and ambiguous and len(close) == 2


def test_a_tie_is_resolved_only_by_exact_name_and_a_single_hit_just_matches(monkeypatch):
    two = [_hit(1.0, "a", "Alpha Capital"), _hit(1.0, "b", "Alpha Capital Partners")]
    monkeypatch.setattr(cn.crm, "find_companies", lambda name, limit=5, country=None: two)
    assert cn._resolve("Alpha Capital Company") == ("a", [], False)
    monkeypatch.setattr(cn.crm, "find_companies", lambda name, limit=5, country=None: two[:1])
    assert cn._resolve("Alpha Capital") == ("a", [], False)
    monkeypatch.setattr(cn.crm, "find_companies", lambda name, limit=5, country=None: [_hit(0.5, "z", "Zed")])
    assert cn._resolve("Nothing Like It") == (None, [], False)


def test_ambiguous_commencement_writes_nothing_and_says_why(monkeypatch):
    _freeze_today(monkeypatch, 2026, 12, 2)
    monkeypatch.setattr(cn, "_resolve", lambda name: (None, [_hit(1.0, "a", "A"), _hit(1.0, "b", "B")], True))
    monkeypatch.setattr(cn.crm, "save_yaml", lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrote")))
    out = cn.apply_to_crm([event(4130)], run_date="2026-12-02", dry_run=False)
    assert out["created"] == [] and "ambiguous" in out["rejected"][0]["reason"]


def test_the_other_word_order_for_commencement_is_still_a_commencement():
    """id 3832 says 'completed the business commencements requirements'. The first parser called it
    'other' and the hand run, not the connector, caught it."""
    ev = event(3832)
    assert ev["type"] == "licence_commenced"
    assert ev["firm"] == "Osool & Bakheet Investment Company"
    assert ev["activities"] == ["Arranging"] and ev["licence_date"] == "2023-11-02"


def test_a_narrow_rerun_the_same_day_does_not_shrink_the_days_snapshot(tmp_path, monkeypatch):
    _stub_side_effects(monkeypatch, tmp_path)
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    cn.run(from_id=1000, fetch=_fake(ok=set(range(1000, 1060)) - {1030}, holes={1030}), sleep=lambda s: None, snap_dir=snaps)
    cn.run(from_id=1030, to_id=1030, fetch=_fake(ok={1030}), sleep=lambda s: None, snap_dir=snaps)
    snap = json.loads((snaps / "2026-12-02.json").read_text(encoding="utf-8"))
    assert snap["high_water_mark"] == 1059                  # not lowered to 1030
    assert len(snap["events"]) == 60 and snap["read"] == 60  # nothing lost, the hole now resolved
    assert snap["holes"] == [] and snap["range"]["first_id"] == 1000
    assert snap["counts"]["licence_commenced"] == 60


def test_a_second_run_the_same_day_resumes_from_todays_mark_not_from_scratch(tmp_path, monkeypatch):
    _stub_side_effects(monkeypatch, tmp_path)
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    cn.run(from_id=1000, fetch=_fake(ok=set(range(1000, 1060))), sleep=lambda s: None, snap_dir=snaps)
    r = cn.run(fetch=_fake(ok=set(range(1000, 1060))), sleep=lambda s: None, snap_dir=snaps)
    assert r["range"]["first_id"] == 1060 - cn.RECHECK_TAIL and r["range"]["plan"].startswith("resumed")
    assert len(r["new_events"]) == cn.RECHECK_TAIL          # the overlap is re-read, and is new against yesterday's baseline


# -- real notices that broke the first version of the parser -------------------

@pytest.mark.parametrize("nid,licence", [
    (3835, "2025-02-05"),     # "dated 6/8/1446H corresponding to 2025/02/05"  (year first)
    (3855, "2024-12-25"),     # "dated 1446/06/24H corresponding to 2024/12/25G"
    (4101, "2026-02-01"),     # "approval dated on 01/02/2026 G"  (no Hijri date at all)
])
def test_every_licence_date_spelling_the_cma_uses(nid, licence):
    assert event(nid)["licence_date"] == licence


def test_an_alternative_trading_system_approval_has_no_cmi_activity_and_is_flagged():
    ev = event(3895)
    assert ev["type"] == "licence_commenced" and ev["activities"] == []
    assert cn.segment_for(ev["activities"]) is None
    assert ev["licence_date"] == "2024-06-26"


def test_consultations_that_mention_the_fintech_permit_are_not_permits():
    for nid in (3757, 3862):
        assert event(nid)["type"] == "other"


def test_a_body_with_nested_divs_and_an_unquoted_manager_still_parses():
    ev = event(3840)
    assert ev["type"] == "fund_approved"
    assert ev["manager"] == "Dinar Investment Company"


def test_renames_state_the_new_name_or_say_it_is_not_stated():
    assert (event(3940)["former_name"], event(3940)["firm"]) == ("Impact Capital Company", "Tatheer Company Finance")
    assert event(3949)["firm"] is None and any("not stated" in n for n in event(3949)["notes"])


# -- run_all integration: the short-key join ----------------------------------

def test_cma_news_is_registered_as_an_aux_module():
    assert "cma_news" in run_all.AUX_MODULES


def _install_fake_module(monkeypatch, name, rep):
    mod = types.ModuleType(name)
    mod.run = lambda dry_run=False: rep
    monkeypatch.setitem(sys.modules, name, mod)


def test_run_all_joins_tallies_on_the_short_source_key_not_the_display_name(monkeypatch, tmp_path):
    """The join has silently shipped wrong twice (multilateral '0 of 88', adgpg '0 rejected' while
    rejecting 129). Drive the REAL cma_news.run() output through the REAL run_all._aux_summaries and
    assert the counts survive."""
    snaps = tmp_path / "snaps"
    monkeypatch.setattr(cn.cand, "CANDIDATES_DIR", tmp_path / "cands")
    monkeypatch.setattr(cn.cand, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(cn.crm, "today", lambda: "2026-12-02")
    created = [{"slug": "a", "name": "A", "id": 1, "score": 50, "licence_date": None, "announced": "2026-12-01"},
               {"slug": "b", "name": "B", "id": 2, "score": 50, "licence_date": None, "announced": "2026-12-01"}]
    rejected = [{"id": i, "name": f"R{i}", "reason": "x"} for i in range(3)]
    monkeypatch.setattr(cn, "apply_to_crm", lambda evs, **kw: {"created": created, "updated": [], "flagged": [],
                                                                "rejected": rejected})
    rep = cn.run(dry_run=True, from_id=1000, fetch=_fake(ok=set(range(1000, 1040))),
                 sleep=lambda s: None, snap_dir=snaps)
    _install_fake_module(monkeypatch, "fake_cma_news", rep)
    rows = run_all._aux_summaries("fake_cma_news", dry_run=True)
    assert len(rows) == 1
    row = rows[0]
    assert row["ok"] is True
    assert row["register"] == "cma-news"                  # not 'rfp:cma-news': it is not an RFP radar
    assert row["total"] == 40                              # notices read
    assert row["created"] == 2, "created tally was lost in the join"
    assert row["skipped"] == 3, "rejected tally was lost in the join"
    # and the reason this test exists: the display name is NOT the join key
    assert rep["sources_ok"][0]["source"] != rep["sources_ok"][0]["key"]
    assert all(c["source"] == rep["sources_ok"][0]["key"] for c in rep["created"] + rep["rejected"])


def test_run_all_reports_a_failed_cma_news_scan_by_name(monkeypatch, tmp_path):
    rep = cn.run(dry_run=True, from_id=100, to_id=150, fetch=_fake(), sleep=lambda s: None, snap_dir=tmp_path)
    _install_fake_module(monkeypatch, "fake_cma_news_dead", rep)
    rows = run_all._aux_summaries("fake_cma_news_dead", dry_run=True)
    assert len(rows) == 1 and rows[0]["ok"] is False and rows[0]["register"] == "cma-news"
    assert "partial" in rows[0]["error"] or "read 0" in rows[0]["error"]


def test_existing_aux_sources_still_get_their_rfp_prefix(monkeypatch):
    rep = {"sources_ok": [{"source": "BOAMP (x)", "key": "boamp", "found": 5}], "sources_failed": [],
           "created": [{"source": "boamp"}], "rejected": [{"source": "boamp"}, {"source": "boamp"}]}
    _install_fake_module(monkeypatch, "fake_boamp", rep)
    row = run_all._aux_summaries("fake_boamp", dry_run=True)[0]
    assert (row["register"], row["created"], row["skipped"]) == ("rfp:boamp", 1, 2)


# -- Windows, politeness, read-only -------------------------------------------

def test_help_works_on_a_cp1252_console_and_the_docstring_is_ascii():
    assert all(ord(c) < 128 for c in cn.__doc__), "non-ASCII in the docstring breaks --help on cp1252"
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    out = subprocess.run([sys.executable, str(HERE / "cma_news.py"), "--help"], capture_output=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")
    assert b"--from-id" in out.stdout and b"--dry-run" in out.stdout and b"--type" in out.stdout


def test_user_agent_is_generic_and_carries_no_contact_detail():
    assert cn.GENERIC_USER_AGENT != USER_AGENT
    assert "@" not in cn.GENERIC_USER_AGENT and "andre" not in cn.GENERIC_USER_AGENT.lower()
    assert "@" not in cn.PAGE_URL and "@" not in cn.BASE


def test_fetch_is_a_plain_get(monkeypatch):
    seen = {}

    class R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return (FIX / "CMA_N_4130.html").read_bytes()

    def fake_urlopen(req, timeout=None):
        seen["method"], seen["data"], seen["ua"] = req.get_method(), req.data, req.get_header("User-agent")
        return R()
    monkeypatch.setattr(cn, "urlopen", fake_urlopen)
    f = cn.fetch_page(4130)
    assert f.status == cn.OK
    assert seen == {"method": "GET", "data": None, "ua": cn.GENERIC_USER_AGENT}


def test_since_finds_the_first_id_on_or_after_a_date():
    """Binary search over a synthetic archive where date rises with id and a few ids are holes."""
    import datetime as dt
    start = dt.date(2024, 12, 11)
    def page_for(nid):
        d = start + dt.timedelta(days=(nid - 3695))
        html = (FIX / "CMA_N_4130.html").read_text(encoding="utf-8")
        return html.replace("01/10/2026", d.strftime("%d/%m/%Y"))
    holes = {3900, 3901, 4100}

    def fetch(nid):
        if nid in holes:
            return cn.Fetched(nid, cn.HOLE, 401, "401 UNAUTHORIZED")
        if nid < 3000 or nid > 4170:
            return cn.Fetched(nid, cn.ABSENT, 404)
        return cn.Fetched(nid, cn.OK, 200, page_for(nid))
    got = cn.first_id_on_or_after("2025-06-01", fetch=fetch, sleep=lambda s: None)
    want = next(i for i in range(3695, 4171) if i not in holes and
                (start + dt.timedelta(days=(i - 3695))).isoformat() >= "2025-06-01")
    assert got == want


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
