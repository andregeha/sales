#!/usr/bin/env python
"""Tests for the France tender radar (BOAMP + TED). No network.

**The bug these exist to prevent is not a crash.** Both sources declare their own total
(`total_count` / `totalNoticeCount`); a connector that trusts a partial page without checking that
total would read a fraction, find nothing, and report a clean scan of France — the exact UNGM
failure this workspace found on 2026-09-23, where a source-side filter returned zero from four
populated markets and looked exactly like good news. So the coverage guard is tested harder than the
parsing, for both sources independently.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import boamp_france as bf  # noqa: E402
from base import ConnectorError  # noqa: E402


def _boamp_record(objet="Location de vehicules municipaux", nomacheteur="Ville de Rien",
                  idweb="26-1", deadline="2026-12-01T00:00:00+00:00"):
    return {
        "idweb": idweb, "id": idweb.replace("-", "_"), "objet": objet, "nomacheteur": nomacheteur,
        "dateparution": "2026-09-01", "datelimitereponse": deadline,
        "url_avis": f"https://www.boamp.fr/pages/avis/?q=idweb:{idweb}",
    }


def _ted_record(title="Fourniture de vehicules", buyer="Ville de Rien", pub="100-2026",
                deadline="2026-12-01T00:00:00Z"):
    return {
        "publication-number": pub,
        "notice-title": {"fra": title},
        "buyer-name": {"fra": [buyer]},
        "deadline-receipt-request": [deadline],
        "publication-date": "2026-09-01+02:00",
        "links": {"html": {"FRA": f"https://ted.europa.eu/fr/notice/-/detail/{pub}"}},
    }


# -- BOAMP coverage guard -----------------------------------------------------

def test_boamp_partial_read_raises(monkeypatch):
    """BOAMP declares 12 but the pager runs dry after 5 — must NOT be reportable as a clean scan."""
    calls = {"n": 0}

    def fake_get(params):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"total_count": 12, "results": [_boamp_record() for _ in range(5)]}
        return {"total_count": 12, "results": []}   # the source ran dry before the declared total

    monkeypatch.setattr(bf, "_boamp_get", fake_get)
    with pytest.raises(ConnectorError) as exc:
        bf.fetch_boamp()
    assert "partial read" in str(exc.value).lower()


def test_boamp_complete_read_is_allowed(monkeypatch):
    monkeypatch.setattr(bf, "_boamp_get", lambda params: {
        "total_count": 3, "results": [_boamp_record() for _ in range(3)],
    })
    records, total = bf.fetch_boamp()
    assert len(records) == 3 and total == 3


def test_boamp_missing_total_raises(monkeypatch):
    monkeypatch.setattr(bf, "_boamp_get", lambda params: {"results": [_boamp_record()]})
    with pytest.raises(ConnectorError):
        bf.fetch_boamp()


def test_boamp_reporting_notices_but_returning_none_is_a_failure(monkeypatch):
    monkeypatch.setattr(bf, "_boamp_get", lambda params: {"total_count": 12, "results": []})
    with pytest.raises(ConnectorError):
        bf.fetch_boamp()


def test_boamp_genuinely_empty_is_not_an_error(monkeypatch):
    monkeypatch.setattr(bf, "_boamp_get", lambda params: {"total_count": 0, "results": []})
    records, total = bf.fetch_boamp()
    assert records == [] and total == 0


def test_boamp_paginates_across_multiple_pages(monkeypatch):
    """20 declared notices, BOAMP_PAGE_LIMIT-sized pages — a real multi-page read must not be
    mistaken for a partial one."""
    all_records = [_boamp_record(idweb=f"26-{i}") for i in range(20)]

    def fake_get(params):
        offset = params["offset"]
        page = all_records[offset: offset + 8]
        return {"total_count": 20, "results": page}

    monkeypatch.setattr(bf, "_boamp_get", fake_get)
    records, total = bf.fetch_boamp()
    assert len(records) == 20 and total == 20


# -- TED coverage guard --------------------------------------------------------

def _stub_ted(monkeypatch, buyer_total, buyer_records, cpv_total, cpv_records):
    """Each query is answered once with its full page, then runs dry — real pagination behaviour,
    not an infinite repeat of the same page (which would silently keep 'discovering' more records
    than the source actually has and mask a genuinely partial read)."""
    seen: set[str] = set()

    def fake_post(payload):
        q = payload["query"]
        is_buyer = "buyer-name~" in q
        key = "buyer" if is_buyer else "cpv"
        if key in seen:
            return {"totalNoticeCount": buyer_total if is_buyer else cpv_total, "notices": []}
        seen.add(key)
        if is_buyer:
            return {"totalNoticeCount": buyer_total, "notices": buyer_records}
        return {"totalNoticeCount": cpv_total, "notices": cpv_records}

    monkeypatch.setattr(bf, "_ted_post", fake_post)
    monkeypatch.setattr(bf.time, "sleep", lambda s: None)


def test_ted_partial_read_on_either_query_raises(monkeypatch):
    _stub_ted(monkeypatch, buyer_total=5, buyer_records=[_ted_record()],  # 1 of 5 — partial
             cpv_total=1, cpv_records=[_ted_record(pub="200-2026")])
    with pytest.raises(ConnectorError) as exc:
        bf.fetch_ted()
    assert "partial read" in str(exc.value).lower()


def test_ted_complete_read_on_both_queries_is_allowed(monkeypatch):
    _stub_ted(monkeypatch, buyer_total=1, buyer_records=[_ted_record(pub="100-2026")],
             cpv_total=2, cpv_records=[_ted_record(pub="200-2026"), _ted_record(pub="300-2026")])
    records, declared_total, read = bf.fetch_ted()
    assert declared_total == 3 and read == 3
    assert len(records) == 3  # all distinct publication numbers, no dedup needed


def test_ted_missing_total_raises(monkeypatch):
    def fake_post(payload):
        return {"notices": [_ted_record()]}
    monkeypatch.setattr(bf, "_ted_post", fake_post)
    monkeypatch.setattr(bf.time, "sleep", lambda s: None)
    with pytest.raises(ConnectorError):
        bf.fetch_ted()


def test_ted_reporting_notices_but_returning_none_is_a_failure(monkeypatch):
    _stub_ted(monkeypatch, buyer_total=3, buyer_records=[], cpv_total=0, cpv_records=[])
    with pytest.raises(ConnectorError):
        bf.fetch_ted()


def test_ted_genuinely_empty_on_both_queries_is_not_an_error(monkeypatch):
    _stub_ted(monkeypatch, buyer_total=0, buyer_records=[], cpv_total=0, cpv_records=[])
    records, declared_total, read = bf.fetch_ted()
    assert records == [] and declared_total == 0 and read == 0


def test_ted_dedupes_a_notice_that_matches_both_queries(monkeypatch):
    shared = _ted_record(pub="999-2026")
    _stub_ted(monkeypatch, buyer_total=1, buyer_records=[shared],
             cpv_total=1, cpv_records=[shared])
    records, declared_total, read = bf.fetch_ted()
    # Completeness is checked BEFORE dedup — both queries declared and delivered 1 each.
    assert declared_total == 2 and read == 2
    # But the caller only sees the notice once.
    assert len(records) == 1


# -- classification: subject match, watched buyer, and the real false positives found live ----

def test_a_title_in_our_category_with_a_system_word_is_surfaced():
    ok, why = bf.classify("Acquisition d'un logiciel de gestion de portefeuille", "Ville de Rien")
    assert ok and "gestion de portefeuille" in why


def test_a_watched_buyer_is_surfaced_when_the_subject_is_merely_unfamiliar():
    """A watched buyer still earns a look when nothing says the subject is outside our world."""
    ok, why = bf.classify("Prestations de services", "Caisse des Depots")
    assert ok and "plausibly procures" in why


def test_a_watched_buyer_is_NOT_surfaced_when_the_subject_is_plainly_off_category():
    """⚠ The rule that does not transfer from Abu Dhabi, proven by the first live run.

    There, watched entities are few and tender rarely, so "watched buyer => surface" costs a glance.
    Here it surfaced 42 notices of which about one was real — Caisse des Depots tenders constantly
    for catering, renovation, signage and English lessons. A radar showing 41 catering contracts is
    not noisy, it is ignored, and an ignored radar misses the tender as surely as a broken one.
    """
    for title in ("Prestations de traiteurs evenementiels",
                  "PRESTATIONS DE TRAITEURS EVENEMENTIELS",     # BOAMP's unaccented block capitals
                  "Ingenierie de projets EduRenov",
                  "Prestations de formations linguistiques en anglais",
                  "Creation et modification des supports de Signaletiques et des decors"):
        ok, why = bf.classify(title, "Caisse des Depots")
        assert not ok, f"should not surface: {title}"
        # the buyer is still named, so the notice stays traceable rather than silently dropped
        assert "Caisse des" in why and "outside our category" in why


def test_the_off_category_gate_never_suppresses_a_real_subject_match():
    """It applies ONLY to the watched-buyer path, so a genuine hit cannot be gated away."""
    ok, why = bf.classify(
        "Formation et deploiement d'un logiciel de gestion de portefeuille", "Caisse des Depots")
    assert ok, why


def test_an_ordinary_municipal_tender_is_rejected_with_a_reason():
    ok, why = bf.classify("Location de vehicules municipaux", "Ville de Rien")
    assert not ok
    assert "no portfolio" in why


def test_it_asset_management_is_rejected_not_investment_asset_management():
    """Real notice: Coallia's 'Gestion des Actifs Informatiques (GDAI)'."""
    ok, why = bf.classify("Gestion des Actifs Informatiques (GDAI)", "Coallia")
    assert not ok
    assert "IT-asset" in why


def test_physical_patrimoine_is_rejected_not_wealth_management():
    """Real notice: Conseil Departemental du Nord's tree-inventory contract."""
    ok, why = bf.classify(
        "Accord-cadre de gestion du patrimoine arbore sur les dependances du domaine routier",
        "Conseil Departemental du Nord",
    )
    assert not ok
    assert "patrimoine" in why


def test_selecting_a_fund_manager_is_rejected_not_a_software_procurement():
    """Real notice: Corse's ADEC INVESTI fund-operator selection."""
    ok, why = bf.classify(
        "SELECTION D'UN OPERATEUR FINANCIER CHARGE DE LA MISE EN OEUVRE DE L'INSTRUMENT "
        "FINANCIER ADEC INVESTI - FONDS DE TRESORERIE",
        "Agence de developpement economique de la Corse",
    )
    assert not ok
    assert "mandate to SELECT" in why


def test_a_portfolio_service_mandate_from_a_watched_buyer_is_surfaced_but_flagged():
    """Real notice: Caisse des Depots' bond-portfolio management SERVICE mandate — surfaced only
    because CDC is a watched buyer, and honestly labelled as a mandate, not a software lead."""
    ok, why = bf.classify(
        "Services de gestion de portefeuilles - Gestion d'obligations indexees sur l'inflation",
        "CDC",
    )
    assert ok
    assert "SERVICE mandate" in why


def test_a_portfolio_service_mandate_from_an_unwatched_buyer_is_rejected():
    ok, why = bf.classify(
        "Services de gestion de portefeuilles - Gestion d'obligations indexees sur l'inflation",
        "Ville de Rien",
    )
    assert not ok
    assert "service or advisory mandate" in why


# -- run() and reporting -------------------------------------------------------

def test_every_notice_carries_the_short_source_key(monkeypatch):
    """`run_all` tallies per source by joining on this key.

    Without it, this radar would report "0 rejected" while rejecting real notices — the exact bug
    already shipped twice in this repo, in `multilateral_rfp.py` (0 of 88) and `adgpg_abudhabi.py`
    (0 of 129).
    """
    monkeypatch.setattr(bf, "fetch_boamp", lambda: (
        [_boamp_record(objet="Location de vehicules municipaux"),
         _boamp_record(objet="Acquisition d'un logiciel de gestion de portefeuille", idweb="26-2")],
        2,
    ))
    monkeypatch.setattr(bf, "fetch_ted", lambda: ([], 0, 0))
    rep = bf.run()
    assert all(e["source"] == "boamp" for e in rep["hits"] + rep["rejected"])
    assert rep["sources_ok"][0]["key"] == "boamp"


def test_run_reports_a_failed_source_independently(monkeypatch):
    """One dead source and one alive source must not read as either 'fine' or 'all broken'."""
    monkeypatch.setattr(bf, "fetch_boamp", lambda: (_ for _ in ()).throw(
        ConnectorError("BOAMP unreachable: test")))
    monkeypatch.setattr(bf, "fetch_ted", lambda: ([], 0, 0))
    rep = bf.run()
    assert rep["sources_failed"] == [{
        "source": "BOAMP (Bulletin officiel des annonces de marchés publics)",
        "key": "boamp", "error": "BOAMP unreachable: test",
    }]
    assert rep["sources_ok"] == [{"source": "TED (Tenders Electronic Daily)", "key": "ted", "found": 0}]


def test_run_created_is_always_empty(monkeypatch):
    """This radar reports; it never creates a CRM record."""
    monkeypatch.setattr(bf, "fetch_boamp", lambda: ([], 0))
    monkeypatch.setattr(bf, "fetch_ted", lambda: ([], 0, 0))
    rep = bf.run()
    assert rep["created"] == []


def test_format_report_mentions_a_failed_source(monkeypatch):
    monkeypatch.setattr(bf, "fetch_boamp", lambda: (_ for _ in ()).throw(
        ConnectorError("BOAMP unreachable: test")))
    monkeypatch.setattr(bf, "fetch_ted", lambda: ([], 0, 0))
    rep = bf.run()
    out = bf.format_report(rep)
    assert "FAILED" in out and "BOAMP" in out


# -- the eForms detail, and why classifying on `objet` alone is not enough ----

def _donnees(name: str, description: str = "", cpv: str = "") -> dict:
    """A BOAMP record shaped like the real thing: the subject lives in `donnees`, not `objet`."""
    inner = {"cac:ProcurementProject": {
        "cbc:Name": {"@languageID": "FRA", "#text": name},
        "cbc:Description": {"@languageID": "FRA", "#text": description or name},
    }}
    if cpv:
        inner["cac:MainCommodityClassification"] = {
            "cbc:ItemClassificationCode": {"@listName": "cpv", "#text": cpv}}
    return {"idweb": "26-90470", "objet": "Prestations de services",
            "nomacheteur": "FONDS DE RESERVE POUR LES RETRAITES",
            "datelimitereponse": "2026-11-04T11:00:00+00:00",
            "donnees": {"EFORMS": {"ContractNotice": inner}}}


def test_the_real_subject_is_read_out_of_the_eforms_payload():
    """⚠ The miss this exists to prevent, from a real notice on 2026-09-28.

    The FRR published its transition-management mandate (CPV 66140000) with
    `objet` = "Prestations de services" — a headline that says nothing at all. A radar that reads
    only `objet` cannot tell that notice from a catering contract, so a genuine software tender
    hiding under a generic headline would be silently dropped. That is the expensive direction of
    error: a false positive costs a glance, a false negative costs the tender.
    """
    rec = _donnees("MARCHE 2026FRR03-GESTION DES OPERATIONS DE TRANSITION", cpv="66140000")
    n = bf._boamp_to_notice(rec)
    assert "TRANSITION" in n.detail
    assert "CPV66140000" in n.detail


def test_a_generic_objet_hiding_a_software_tender_is_surfaced():
    rec = _donnees("Acquisition d'un logiciel de gestion de portefeuille",
                   "Fourniture et maintenance d'une solution de gestion de portefeuille")
    n = bf._boamp_to_notice(rec)
    assert bf.classify(n.title, "Ville de Rien", n.detail)[0], "detail must rescue a blank headline"
    # and on the headline alone it would have been missed entirely
    assert not bf.classify(n.title, "Ville de Rien")[0]


def test_detail_may_add_subject_signal_but_never_veto():
    """Negative patterns read the HEADLINE only.

    eForms descriptions are long prose that routinely mention incidental things — premises, user
    training, insurance clauses. Letting that veto would reject real software tenders on a passing
    phrase, so `detail` is allowed to add signal and never to remove it.
    """
    rec = _donnees("Logiciel de gestion de portefeuille",
                   "Le marche comprend la formation des utilisateurs et l'assurance des locaux")
    n = bf._boamp_to_notice(rec)
    assert bf.classify(n.title, "Ville de Rien", n.detail)[0]


def test_a_notice_without_eforms_still_classifies_on_its_headline():
    """This can only add signal — a notice with no `donnees` behaves exactly as before."""
    n = bf._boamp_to_notice({"idweb": "x", "objet": "Location de vehicules", "nomacheteur": "Ville"})
    assert n.detail == ""
    assert not bf.classify(n.title, n.buyer, n.detail)[0]


def test_unparseable_eforms_is_survived_rather_than_raising():
    n = bf._boamp_to_notice({"idweb": "x", "objet": "Prestations", "nomacheteur": "Ville",
                             "donnees": "{not json"})
    assert n.detail == ""
