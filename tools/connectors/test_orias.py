#!/usr/bin/env python
"""Tests for `orias_france.py`. No network — every test stubs `_fetch_result_html`, the single seam
every query passes through, with a real HTML fixture under `fixtures/orias/`.

The tests that matter most are the safety ones, not the parsing ones: a refused query and a missing
CSRF token must both raise, never return `[]`. A silent `[]` in either case reads as "this firm is
not registered with ORIAS", which is the one lie this module must never tell.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures" / "orias"
sys.path.insert(0, str(HERE))

import orias_france as oz  # noqa: E402
from base import ConnectorError  # noqa: E402


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _stub(monkeypatch, fixture_name: str):
    html = _read(fixture_name)
    monkeypatch.setattr(oz, "_fetch_result_html", lambda *a, **k: html)


# -- SIREN normalisation ------------------------------------------------------

def test_siren_normalisation_strips_the_registers_own_spacing():
    assert oz.normalize_siren("508 506 839") == "508506839"
    assert oz.normalize_siren("851432245") == "851432245"
    assert oz.normalize_siren(None) == ""


# -- the FILIGRANE PATRIMOINE case: a code both withdrawn AND active ----------

def test_filigrane_patrimoine_cif_withdrawn_and_active_is_active_overall(monkeypatch):
    """One row, CIF appears twice — once SUPPRIMÉ, once not. Real data, real edge case."""
    _stub(monkeypatch, "filigrane_508506839.html")
    regs = oz.lookup(siren="508506839")
    assert len(regs) == 1
    reg = regs[0]
    assert reg.siren == "508506839"
    assert reg.name == "FILIGRANE PATRIMOINE"
    cif_entries = [c for c in reg.categories if c.code == "CIF"]
    assert len(cif_entries) == 2
    assert any(c.active for c in cif_entries) and any(not c.active for c in cif_entries)
    assert oz.is_active_cif(reg) is True


def test_fortunis_patrimoine_is_also_an_active_cif(monkeypatch):
    """Second live spot-check the brief asked for: mostly-withdrawn categories, but one live CIF."""
    _stub(monkeypatch, "fortunis_851432245.html")
    regs = oz.lookup(siren="851432245")
    assert len(regs) == 1
    assert regs[0].siren == "851432245"
    assert oz.is_active_cif(regs[0]) is True


def test_a_firm_whose_only_cif_is_withdrawn_is_not_active(monkeypatch):
    """Synthetic single-registration case: one CIF div, SUPPRIMÉ, nothing else."""
    fixture = """
    <html><body><div class="tab-content">
    <div class="tab-pane fade show active" id="inters" role="tabpanel">
    <table><tbody>
    <tr class="col-2 shadow " style="background-color: white !important;">
        <td class="col-2">99999999</td>
        <td class="col-1 text-danger">RADIE</td>
        <td class="col-3">123 456 789</td>
        <td class="col-3">WITHDRAWN CIF ONLY</td>
        <td class="col-4">
            <div><a href="" title="Conseiller en investissements financiers">CIF</a>
                <span style="color: red">SUPPRIMÉ</span><hr></div>
        </td>
        <td class="col-1">75001</td>
        <td class="col-1">PARIS</td>
        <td class="col-1">France</td>
        <td class="col-1"><a href="/home/showIntermediaire/123456789">Détails</a></td>
    </tr>
    </tbody></table>
    </div>
    <div class="tab-pane fade " id="notifs" role="tabpanel"></div>
    </div></body></html>
    """
    monkeypatch.setattr(oz, "_fetch_result_html", lambda *a, **k: fixture)
    regs = oz.lookup(siren="123456789")
    assert len(regs) == 1
    assert oz.is_active_cif(regs[0]) is False
    assert oz.active_codes(regs[0]) == set()


# -- the notifs pane is never parsed into results -----------------------------

def test_the_notifs_pane_foreign_row_never_becomes_a_result(monkeypatch):
    """ALLIANZ: inters is empty, notifs holds a live ACCEPTE/foreign row. Real capture."""
    _stub(monkeypatch, "allianz_notifs_only.html")
    regs = oz.lookup(name="ALLIANZ")
    assert regs == []

    # And prove the ACCEPTE row really is there, in the pane we deliberately never parse — this is
    # what makes the assertion above meaningful rather than accidental.
    raw = _read("allianz_notifs_only.html")
    notifs_pane = oz._extract_pane(raw, "notifs")
    assert "ACCEPTE" in notifs_pane
    assert "Allianz" in notifs_pane


# -- trop volumineux: a refused query, never an empty result -----------------

def test_trop_volumineux_raises_instead_of_returning_empty(monkeypatch):
    """The key safety test. A refused query must never look like 'not registered'."""
    _stub(monkeypatch, "trop_volumineux.html")
    with pytest.raises(ConnectorError) as exc:
        oz.lookup(name="A")
    assert "refused" in str(exc.value).lower() or "volumineux" in str(exc.value).lower()


def test_the_toolarge_boilerplate_alone_does_not_false_positive(monkeypatch):
    """`trop volumineux` sits inside a <script> tag on every real response, triggered or not — a
    naive substring check anywhere in the document would refuse every single query."""
    _stub(monkeypatch, "not_registered_herest.html")
    regs = oz.lookup(name="HEREST")  # must NOT raise
    assert regs == []


# -- a missing synchronizer token raises, never returns [] -------------------

def test_a_missing_synchronizer_token_raises(monkeypatch):
    """`_fetch_result_html` itself is where the token is scraped; simulate the page losing it by
    calling the real function against a monkeypatched opener."""

    class _FakeResponse:
        def __init__(self, body: str):
            self._body = body.encode("utf-8")
            self.status = 200

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeOpener:
        def open(self, req, timeout=None):
            return _FakeResponse(_read("missing_token.html"))

    monkeypatch.setattr(oz.urllib.request, "build_opener", lambda *a, **k: _FakeOpener())
    with pytest.raises(ConnectorError) as exc:
        oz.lookup(siren="508506839")
    assert "token" in str(exc.value).lower()


# -- a genuinely empty inters pane is a real, honest zero ---------------------

def test_a_genuinely_empty_result_is_not_an_error(monkeypatch):
    """HEREST: no ORIAS registration found under that name. A real 'not registered' answer, and it
    must be reported as one — not raised, not disguised."""
    _stub(monkeypatch, "not_registered_herest.html")
    regs = oz.lookup(name="HEREST")
    assert regs == []


# -- active_codes / is_active_cif on multi-category real data -----------------

def test_active_codes_excludes_withdrawn_registrations(monkeypatch):
    _stub(monkeypatch, "filigrane_508506839.html")
    reg = oz.lookup(siren="508506839")[0]
    codes = oz.active_codes(reg)
    assert "CIF" in codes and "COA" in codes
    assert "MIA" not in codes   # its only registration is SUPPRIMÉ
    assert "MOBSP" not in codes  # ditto


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
