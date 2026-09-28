#!/usr/bin/env python
"""BOAMP and TED — France's public-tender radar.

Who this is for: Andre Geha and the research agents that keep `crm/rfps/` current. Run it
alongside the other RFP radars (`python tools/connectors/boamp_france.py`).

**Why this exists.** The CRM holds 2,053 companies and exactly one RFP record. France is our
largest market (987 records) and had **zero** tender coverage — `multilateral_rfp.py` structurally
excludes France from three of its four sources (World Bank/UNGM/EBRD are Gulf-and-Lebanon
development-finance channels; IsDB membership excludes France outright), and `adgpg_abudhabi.py` is
Abu Dhabi-only. For France, we were blind. This connector reads two real, open, unauthenticated
sources:

| Source | How it is read | What it is |
|---|---|---|
| **BOAMP** | `boamp-datadila.opendatasoft.com/api/explore/v2.1/.../boamp/records` — an Opendatasoft JSON API, `where=` filtered, `total_count` reported on every page. | France's national public-procurement bulletin — the below-threshold and national layer. |
| **TED** | `api.ted.europa.eu/v3/notices/search` — a JSON POST API, `totalNoticeCount` reported on every page. | The EU-wide bulletin — catches above-threshold French notices (and re-publishes many BOAMP ones). |

Both are read with a distinct, honest User-Agent naming Omega Financial Solutions and a contact,
same convention as `orias_france.py`. No login, no key, no bot protection encountered.

## What surfaces a notice — two independent reasons, exactly mirroring `adgpg_abudhabi.py`

1. **Subject matter** — the title names a category we sell into: portfolio/asset/fund management,
   fund administration, custody (*dépositaire*), treasury (*trésorerie*), core banking, capital
   markets, NAV (*valeur liquidative*), securities, middle/back office, order management. Checked in
   French AND English (`POSITIVE_PATTERNS`), and — because a category word alone proved unreliable
   (see below) — a hit is only accepted outright if the title also carries a system/software word
   (`SYSTEM_INDICATOR`), same discipline `multilateral_rfp.py` already uses and for the same reason.
2. **Watched buyer** — `WATCHED_BUYERS`: Banque de France, Caisse des Dépôts, Agence France Trésor,
   FRR, ERAFP, CNP (Assurances), Bpifrance, AMF, ACPR. These are surfaced regardless of subject
   wording, same as `adgpg_abudhabi.py`'s `WATCHED_ENTITIES` — a catering contract from Caisse des
   Dépôts is not ours, but the rule that earns this radar its keep is that a genuine software RFP
   from one of these bodies is never missed for using words we didn't anticipate. ⚠ Not every Caisse
   des Dépôts subsidiary is individually listed (only Bpifrance and CNP, the two most prominent); a
   subsidiary tendering under a brand name not listed here is caught only via the subject-matter
   route, not this one — a real, stated gap, not a silent one.

## A source-side filter that looked precise and was not — read before trusting either query below

Both APIs expose what look like text-search operators. **They behave very differently, and only one
of them was trustworthy enough to build on.**

- **BOAMP's `like` operator on a field is a token-AND full-text match, not a literal substring or an
  exact phrase.** Measured live on 2026-09-28: `nomacheteur like "Banque de France"` returns only
  genuine Banque de France notices (precise, because the phrase's content words are distinctive).
  But `objet like "gestion de patrimoine"` matched *"gestion du patrimoine arboré"* (a tree/road
  inventory contract, Conseil Départemental du Nord) and *"ACQUISITION ET MISE EN PLACE D'UNE
  SOLUTION DE GESTION DU PATRIMOINE DE LA REGION"* (a regional buildings/real-estate register,
  Région Nouvelle-Aquitaine) — because `like` only requires "gestion" and "patrimoine" to both
  appear, not adjacently. `gestion de patrimoine` was dropped from the BOAMP source query for
  exactly this reason (kept only the less ambiguous `gestion de fortune`); `NEGATIVE_PATTERNS` below
  catches what still gets through the broader terms that remain.
- **TED's `notice-title~("…")` operator is far looser still — it is a relevance/OR-style match
  across the individual words of the phrase, not a phrase match, and French administrative titles
  share so many common connecting words ("de", "des", "et") that it is nearly unfilterable.**
  Measured live: a combined query of ~26 subject phrases and 9 buyer names via `notice-title~`/
  `buyer-name~`, restricted to France with an open deadline, returned 204 notices — almost all fire
  -safety, security-guard and vehicle-maintenance contracts with no lexical relationship to our
  category. This is the same failure class the UNGM radar hit on 2026-09-23 (a source-side filter
  that returns something and looks like a working filter without being one). **`notice-title~` is
  therefore not used to narrow TED's candidate set.** Instead, TED's subject-matter query uses the
  structured `classification-cpv=` field — CPV 66000000 (financial/insurance services) and 72000000
  (IT services), which TED confirmed do not accept unknown values and do filter server-side — and
  our own `classify()` provides the real precision, the same two-stage shape `multilateral_rfp.py`
  already uses for the World Bank. `buyer-name~`, by contrast, measured precise and reliable **when
  queried alone** (not mixed with the noisy title clauses) — 11 results, all genuinely from the nine
  watched buyers — so it is kept for TED's watched-buyer query.

## Known false-positive classes rejected by `NEGATIVE_PATTERNS` — the real notices that taught each one

1. **IT-asset management, not investment-asset management.** *"Gestion des Actifs Informatiques
   (GDAI)"* (Coallia) — same trap `multilateral_rfp.py` documents for "Road Asset Management
   System".
2. **Physical/real-estate "patrimoine", not wealth management.** *"gestion du patrimoine arboré"*
   (Conseil Départemental du Nord) and *"GESTION DU PATRIMOINE DE LA REGION"* (Région
   Nouvelle-Aquitaine) — see above.
3. **A mandate to SELECT a fund/asset manager, not a software procurement.** *"SÉLECTION D'UN
   OPERATEUR FINANCIER CHARGE DE LA MISE EN UVRE DE L'INSTRUMENT FINANCIER ADEC INVESTÌ — FONDS DE
   TRESORERIE"* (Agence de développement économique de la Corse) and, on TED, *"SELECTION DU
   GESTIONNAIRE DU FONDS D'INVESTISSEMENT DEDIE AU LOGEMENT INTERMEDIAIRE"* (SLI) — the same class
   `multilateral_rfp.py` documents for the World Bank, found here live on both French sources.
4. **A portfolio-management SERVICE mandate with no system/software word** — e.g. Caisse des
   Dépôts' *"Services de gestion de portefeuilles — Gestion d'obligations indexées sur l'inflation"*
   (TED, publication 545904-2026): a real, live CDC notice, but it is CDC hiring someone to manage a
   bond portfolio, not buying a system. Caught by `SYSTEM_INDICATOR`, not a dedicated pattern — and
   because CDC is also a watched buyer, it is still surfaced, honestly labelled as a mandate without
   a software word rather than as a software lead.
5. **"Fonds"/"titres"/"dépositaire" in their other French-administrative senses** — defensive, not
   all observed live this session, but well-documented traps: *fonds documentaire* (a library
   collection), *fonds de commerce* (business goodwill), *fonds européen/social/de concours* (a
   grant programme); *titre de séjour* (a residence permit), *titre de transport* (a transit pass),
   *titre restaurant* (a meal voucher), *titre de propriété* (a property deed); *dépositaire de
   presse/pharmaceutique* (a distribution depot, not a securities custodian).
6. **Project-portfolio management (PMO) and individual-consultant hires** — reused verbatim from
   `multilateral_rfp.py`'s `NEGATIVE_PATTERNS`, same reasoning.

## The honesty contract — same rule as every RFP radar in this repo

- BOAMP reports `total_count`; TED reports `totalNoticeCount` (per sub-query — this connector runs
  two TED queries, watched-buyer and CPV/subject, and sums them). **If fewer notices are read than
  the source itself declares, `ConnectorError` is raised** — never reported as a clean scan. This is
  the exact UNGM failure from 2026-09-23: a partial read that looks identical to good news.
  Genuinely empty (0 declared, 0 returned) is a real, honest, non-raising zero.
- BOAMP and TED are fetched, and therefore fail, **independently** — one dead and one alive is
  reported as exactly that, never folded into either "fine" or "all broken" (`run_all.py`'s
  `_aux_summaries` needs this to build two rows, not one).
- Every hit and every rejection carries the SHORT source key (`"boamp"` or `"ted"`) on the record
  itself, and it matches `sources_ok[i]["key"]` — this exact bug (the short key missing, so
  `run_all.py`'s per-source tally joins on nothing and reports "0 rejected" for a source that
  rejected everything) has shipped twice already in this repo, in `multilateral_rfp.py` and in
  `adgpg_abudhabi.py`. `test_boamp.py` asserts it directly, as `test_adgpg.py` does.
- `created` stays empty. This radar reports; it does not write CRM records. A notice becomes a
  record only once a human agrees it is one.

Not a `Connector` subclass — this produces RFP notices, not company records, so `base.py`'s
snapshot/diff/create pipeline does not apply. It follows `adgpg_abudhabi.py`'s shape.

Run `python tools/connectors/boamp_france.py --help` for usage.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

# ⚠ Windows: the default console encoding is cp1252, and this module's own text carries "é", "à",
# "—" and "⚠" throughout (buyer names, this docstring, --help). Without this, --help and any normal
# run die with a UnicodeEncodeError before printing a line. Same guard as `orias_france.py`.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # already wrapped, or not a real console
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
sys.path.insert(0, str(REPO_ROOT / "tools" / "connectors"))

import crm  # noqa: E402  (path set above so this connector reuses the CRM's own code path)

try:
    from .base import ConnectorError
except ImportError:  # run directly, not as a package
    from base import ConnectorError

# A distinct, honest identity — public procurement bulletins being read, at most, daily.
USER_AGENT = "OFS-sales-research/1.0 (+andre.geha@omega-financial-solutions.com)"
DEFAULT_TIMEOUT = 30


# ---------------------------------------------------------------------------
# Subject-matter and watched-buyer vocabulary — shared by both sources' classify() step
# ---------------------------------------------------------------------------

#: BOAMP source-side query terms (French — BOAMP's `objet` field is French prose). Deliberately NOT
#: "gestion de patrimoine" — see module docstring for the live false positives that term produced.
BOAMP_SUBJECT_TERMS_FR = (
    "gestion de portefeuille", "gestion d'actifs", "gestion de fonds", "gestion de fortune",
    "valeur liquidative", "depositaire", "conservation de titres", "tresorerie",
    "systeme d'information financier", "titres financiers", "back office", "middle office",
    "systeme de gestion des ordres", "banque privee",
)
#: BOAMP source-side query terms (English — rare in French BOAMP prose, but a bilingual or
#: EU-co-funded notice occasionally uses them; harmless and cheap to include).
BOAMP_SUBJECT_TERMS_EN = (
    "asset management", "fund administration", "fund management", "portfolio management",
    "investment management", "custody", "core banking", "capital markets",
    "net asset value", "wealth management", "order management system", "securities",
)

#: The French public financial institutions that are obliged to tender publicly and are genuine
#: Gaia buyers (per the brief). Matched by accent/case-folded substring against `nomacheteur` /
#: `buyer-name`, so "CAISSE DES DEPOTS ET CONSIGNATIONS" and "Caisse des dépôts" both match
#: "Caisse des Depots". ⚠ Not exhaustive of every CDC subsidiary — see module docstring.
WATCHED_BUYERS = (
    "Banque de France",
    "Caisse des Depots",
    "CDC Habitat",       # a real Caisse des Dépôts group subsidiary, confirmed live
    "CDC Informatique",  # a real Caisse des Dépôts group subsidiary, confirmed live
    "Agence France Tresor",
    "Fonds de Reserve pour les Retraites",   # FRR
    "ERAFP",
    "CNP Assurances",                         # CNP
    "Bpifrance",
    "Autorite des Marches Financiers",        # AMF
    "Autorite de Controle Prudentiel",        # ACPR
)

#: Buyer names stated as exactly this string (and nothing else) also count. ⚠ "CDC" is NOT in
#: `WATCHED_BUYERS` above as a plain phrase, and that is a fix for a real bug caught in this
#: connector's own first live run: "CDC" is *also* the standard French abbreviation for
#: "Communauté de Communes" — an unrelated rural intermunicipal body — and "CDC <place name>"
#: (Communauté de Communes) vastly outnumbers genuine Caisse des Dépôts hits in BOAMP/TED (measured
#: live: "CDC Ardèche Rhône Coiron", "CDC Isle Vern Salembre", "CDC du Périgord Ribéracois" and a
#: dozen more, none of them Caisse des Dépôts). But a genuine Caisse des Dépôts headquarters notice
#: DOES sometimes state the buyer as the bare word "CDC" with nothing else (live: TED publication
#: 545904-2026, buyer-name exactly `["CDC"]`). The distinction that is actually safe to automate is
#: not "does it contain CDC" but "IS it, verbatim, just CDC" — so that case is matched separately,
#: exactly, never as a substring.
WATCHED_BUYERS_EXACT = ("CDC",)

#: CPV divisions used to scope TED's candidate set — see module docstring for why `notice-title~`
#: could not be used instead. 66000000 = financial and insurance services; 72000000 = IT services.
#: Both confirmed live to return notices (not silently rejected) on 2026-09-28.
TED_CPV_CODES = ("66000000", "72000000")

#: What we sell into, checked case-insensitively, in the text OUR classifier sees (not the source's
#: own fuzzy search) — precise phrase regexes, French and English. Same list as `BOAMP_SUBJECT_TERMS_*`
#: but compiled for exact-phrase matching rather than handed to a source as loose keywords.
POSITIVE_PATTERNS = [re.compile(p, re.I) for p in [
    r"gestion de portefeuilles?", r"gestion d.actifs", r"gestion de fonds", r"gestion de fortune",
    r"valeur liquidative", r"d.positaire", r"conservation de titres", r"tr.sorerie",
    r"syst.me d.information financier", r"titres financiers", r"back[- ]office", r"middle[- ]office",
    r"syst.me de gestion des ordres", r"banque priv.e",
    r"asset management", r"fund administration", r"fund management", r"portfolio management",
    r"investment management", r"\bcustody\b", r"core banking", r"capital markets?",
    r"net asset value", r"wealth management", r"order management system", r"\bsecurities\b",
]]

#: A category word alone is not enough (see `NEGATIVE_PATTERNS` class 4 in the module docstring — a
#: real Caisse des Dépôts notice matched "gestion de portefeuilles" and was a management-SERVICE
#: mandate, not a software procurement). Reused from `multilateral_rfp.py`'s same-purpose gate.
SYSTEM_INDICATOR = re.compile(
    r"\b(system|software|platform|solution|application|infrastructure|digitalisation|"
    r"digitalization|technology|ict\b|it solution)\b|"
    r"\b(syst.me|logiciel|plateforme|solution|application|infrastructure|technologie|"
    r"num.rique)\b",
    re.I,
)

#: Known false-positive classes. Each entry is (compiled pattern, human reason). First match wins,
#: and a match here rejects unconditionally — even a watched buyer's own notice is rejected if it
#: is clearly one of these (a mandate-selection notice from a watched buyer is still a mandate, not
#: a software lead). Every one of these was learned from a real notice found while building this
#: connector, or reused verbatim from `multilateral_rfp.py` where noted — see the module docstring.
NEGATIVE_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"actifs?\s+informatiques?|it\s+asset\s+management", re.I),
     "IT-asset management, not investment-asset management (live: Coallia's 'Gestion des Actifs "
     "Informatiques (GDAI)')"),
    (re.compile(r"patrimoine\s+(arbor.|routier|immobilier|b.ti|foncier|de la r.gion|"
                r"de la region|culturel)", re.I),
     "physical/real-estate 'patrimoine' (buildings, roads, trees), not wealth management (live: "
     "Conseil Départemental du Nord's tree-patrimoine contract; Région Nouvelle-Aquitaine's "
     "buildings-patrimoine software)"),
    (re.compile(
        r"s.lection\s+(d.|de l.|d.un[e]?\s+|d.une\s+)?(op.rateur|gestionnaire|soci.t.)\s+"
        r"(financier|de fonds|du fonds|d.actifs|d.investissement)", re.I),
     "a mandate to SELECT a fund/asset manager or financial operator — a public-investment "
     "mandate, not a software procurement (live: Corse's ADEC INVESTI notice; TED's SLI fund-"
     "manager selection)"),
    (re.compile(r"project portfolio management|portfolio of projects|portefeuille de projets|"
                r"portefeuille clients?", re.I),
     "project-portfolio-management (PMO) or a client portfolio, not investment portfolio "
     "management (reused from multilateral_rfp.py)"),
    (re.compile(r"individual consultant|consultant individuel", re.I),
     "hiring an individual consultant (a person), not a vendor software procurement (reused from "
     "multilateral_rfp.py)"),
    (re.compile(r"loan management system|gestion des pr.ts", re.I),
     "a loan-management/servicing system for a lending programme, not investment/portfolio/fund "
     "management (reused from multilateral_rfp.py)"),
    (re.compile(r"fonds documentaire|fonds de commerce|fonds europ.en|fonds social|"
                r"fonds de concours|fonds de solidarit.|fonds d.archives|fonds ancien", re.I),
     "'fonds' in a French-administrative sense (a library collection, business goodwill, a grant "
     "or subsidy programme, an archive), not an investment fund — defensive, not yet observed "
     "live this session"),
    (re.compile(r"titres? de s.jour|titres? de transport|titres? restaurant|titres? de propri.t.|"
                r"titres? de circulation", re.I),
     "'titres' in a French-administrative sense (a residence permit, a transit pass, a meal "
     "voucher, a property deed), not financial securities — defensive, not yet observed live "
     "this session"),
    (re.compile(r"d.positaire de presse|d.positaire pharmaceutique|d.positaire de m.dicaments", re.I),
     "'dépositaire' meaning a physical distribution depot, not a securities custodian — "
     "defensive, not yet observed live this session"),
]


def _fold(s: str) -> str:
    """Accent- and case-fold, for comparing a buyer name as printed against our watch list without
    caring whether the source wrote 'Caisse des dépôts' or 'CAISSE DES DEPOTS'."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.casefold()


#: Word-boundary matches, not bare substrings — several watched buyers are short acronyms ("CDC",
#: "ERAFP", "AMF") and a naive `in` check risks matching them inside an unrelated longer word.
_WATCHED_BUYERS_FOLDED = [(re.compile(r"\b" + re.escape(_fold(b)) + r"\b"), b) for b in WATCHED_BUYERS]


_WATCHED_BUYERS_EXACT_FOLDED = [(_fold(b), b) for b in WATCHED_BUYERS_EXACT]


def _watched_buyer_match(buyer: str) -> Optional[str]:
    folded = _fold(buyer).strip()
    for needle, original in _WATCHED_BUYERS_EXACT_FOLDED:
        if folded == needle:
            return original
    for pattern, original in _WATCHED_BUYERS_FOLDED:
        if pattern.search(folded):
            return original
    return None


#: ⚠ The watched-buyer rule does NOT transfer from `adgpg_abudhabi.py` unchanged, and shipping it
#: unchanged is what the first live run proved. In Abu Dhabi the watched entities are few and tender
#: rarely, so "watched buyer => surface it" costs a glance. In France the same rule surfaced 42
#: notices of which roughly one was real: Caisse des Dépôts is a vast public group that tenders
#: constantly for event catering, school renovation, signage, DNS servers, English lessons and HR
#: talent programmes. A daily radar that shows 41 catering contracts is not a noisy radar, it is an
#: ignored one — and an ignored radar misses the tender just as surely as a broken one, which is the
#: failure this whole module exists to prevent.
#:
#: So a watched buyer is a reason to look harder, NOT a reason to surface. This gate applies ONLY to
#: the watched-buyer path — never to a subject-matter match — so it cannot suppress a genuine hit.
#: Matches are rejected WITH the buyer named, so the notice stays traceable: we can always show we
#: read it and why we set it aside.
OFF_CATEGORY_FOR_WATCHED = re.compile(
    # ⚠ Accent-tolerant on purpose: BOAMP titles are frequently unaccented block capitals
    # ("PRESTATIONS DE TRAITEURS EVENEMENTIELS"), so every accented class also admits the bare
    # letter. A class of [éè] alone silently fails to match half the real corpus.
    r"traiteur|restauration|catering|[ée]v[ée]nementiel|"
    r"travaux|construction|r[ée]habilitation|r[ée]nov|d[ée]molition|b[âa]timent|toiture|voirie|"
    r"nettoyage|propret[ée]|d[ée]chet|espaces verts|jardin|arbor[ée]|"
    r"v[ée]hicul|automobil|flotte|carburant|"
    r"formation|linguistique|apprentissage|recrutement|hauts potentiels|vivier|"
    r"signal[ée]tique|d[ée]cor|mobilier|fourniture de bureau|imprim|reprographie|"
    r"gardiennage|incendie|s[ûu]ret[ée]|"
    r"assurance|mutuelle|voyage|h[ôo]tel|"
    r"noms? de domaine|dns|t[ée]l[ée]phonie|affichage num[ée]rique|iptv|"
    r"m[ée]decine|sant[ée]|"
    # ⚠ Second wave, every one from a real notice on the 2026-09-28 run. TED prefixes each
    # title with its CPV label in French ("France - Services des eaux usees - ..."), which
    # makes the buildings-and-grounds estate of Caisse des Depots, CDC Habitat and the
    # Banque de France highly visible: pest control, central heating, wastewater treatment,
    # water meters, shuttle buses and PR advice all reached the hit list on watched-buyer
    # alone. The Banque de France really does tender for sewage works.
    r"d[ée]sinfect|d[ée]sinfest|d[ée]ratis|chauffage|climatisation|ascenseur|plomberie|"
    r"eaux us[ée]es|[ée]puration|compteur|navette|transport routier|relations publiques|"
    r"blanchisserie|restaurant|espaces ext[ée]rieurs",
    re.IGNORECASE,
)


def classify(title: str, buyer: str, detail: str = "") -> tuple[bool, str]:
    """(is_genuine, reason) — the reason is human-readable either way, so a rejection is always
    traceable to a decision and an acceptance is always traceable to which of the two rules fired."""
    # ⚠ Negative patterns are matched on the HEADLINE only. The eForms description is long prose
    # and routinely mentions incidental things ("les locaux", "la formation des utilisateurs"), so
    # letting it veto would reject real software tenders on a passing phrase. Detail may only ADD
    # subject signal, never remove it.
    text = title or ""
    haystack = f"{title or ''} · {detail or ''}"
    for pattern, reason in NEGATIVE_PATTERNS:
        if pattern.search(text):
            return False, f"rejected — {reason} (matched {pattern.pattern!r})"

    hit = next((p for p in POSITIVE_PATTERNS if p.search(haystack)), None)
    hit_label = repr(hit.pattern) if hit else None
    if hit is None:
        # The register's OWN CPV classification, which needs no language handling and is the
        # regulator's judgement rather than ours. Named in the reason by its actual code, because
        # "matched 'CPV\d+'" tells a human nothing.
        cpv = re.search(r"CPV(" + "|".join(CPV_RELEVANT) + r")\d*", haystack)
        if cpv:
            hit = cpv
            hit_label = f"the notice's own CPV classification {cpv.group(0)[3:]}"
    watched = _watched_buyer_match(buyer or "")

    if hit:
        if SYSTEM_INDICATOR.search(haystack):
            return True, f"subject matches {hit_label} with a system/software indicator"
        if watched:
            return True, (
                f"issued by {watched} (a watched buyer) and matches {hit_label}, but the title "
                f"carries no system/software word — looks like a management/advisory SERVICE "
                f"mandate rather than a software procurement; confirm manually before treating as "
                f"biddable"
            )
        return False, (
            f"matched category term {hit_label} but no system/software/platform indicator — "
            f"looks like a service or advisory mandate, not a software procurement"
        )

    if watched:
        off = OFF_CATEGORY_FOR_WATCHED.search(text)
        if off:
            return False, (
                f"issued by {watched} (a watched buyer) but the subject is plainly outside our "
                f"category — matched {off.group(0)!r}. ⚠ Recorded rather than dropped, so we can "
                f"show we saw this buyer's notice and why we set it aside."
            )
        return True, (
            f"issued by {watched} — a buyer that plausibly procures in our category, so it is "
            f"surfaced even though the title does not use our words"
        )
    return False, "no portfolio/fund/treasury/custody/capital-markets term matched, and not a watched buyer"


# ---------------------------------------------------------------------------
# Notices — one shape shared by both sources
# ---------------------------------------------------------------------------

@dataclass
class Notice:
    source: str            # short source key: "boamp" or "ted"
    source_id: str
    title: str
    buyer: str
    deadline: Optional[str]     # YYYY-MM-DD or None — never invented
    published: Optional[str]    # YYYY-MM-DD or None
    url: str
    #: ⚠ The subject as the notice ACTUALLY states it, when the headline does not.
    #: BOAMP's `objet` is frequently a useless generic — the FRR's transition-management mandate
    #: (2026-11-04, CPV 66140000) is published with `objet` = "Prestations de services". Classifying
    #: on `objet` alone therefore risks the expensive kind of miss: a real tender whose description
    #: says "logiciel de gestion de portefeuille" under a headline that says nothing. This carries
    #: the eForms project name, description and CPV labels so `classify` can see them.
    detail: str = ""


# ---------------------------------------------------------------------------
# BOAMP
# ---------------------------------------------------------------------------

BOAMP_RECORDS_URL = (
    "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
)
BOAMP_PAGE_LIMIT = 100
#: A truncation guard, not the expected page count — measured live on 2026-09-28 the combined
#: subject+buyer query returned 12 open notices (one page). If BOAMP's open volume in our category
#: ever exceeds 2,000 notices, this raises rather than silently reading only part of it.
BOAMP_MAX_PAGES = 20
MIN_EXPECTED_COVERAGE = 1.0


def _boamp_escape(value: str) -> str:
    return value.replace('"', '\\"')


def _boamp_where(today_iso: str) -> str:
    clauses = [f'objet like "{_boamp_escape(t)}"' for t in BOAMP_SUBJECT_TERMS_FR + BOAMP_SUBJECT_TERMS_EN]
    clauses += [f'nomacheteur like "{_boamp_escape(b)}"' for b in WATCHED_BUYERS]
    return f"({' OR '.join(clauses)}) AND datelimitereponse >= date'{today_iso}'"


def _boamp_get(params: dict) -> dict:
    url = f"{BOAMP_RECORDS_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
            if resp.status != 200:
                raise ConnectorError(f"BOAMP returned HTTP {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raise ConnectorError(f"BOAMP returned HTTP {e.code} ({e.reason})") from e
    except urllib.error.URLError as e:
        raise ConnectorError(f"BOAMP unreachable: {e.reason}") from e
    except TimeoutError as e:
        raise ConnectorError(f"BOAMP timed out after {DEFAULT_TIMEOUT}s") from e
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        raise ConnectorError(f"BOAMP returned unparseable JSON: {e}") from e


def fetch_boamp(*, today_iso: Optional[str] = None) -> tuple[list[dict], int]:
    """Every BOAMP notice matching our subject terms or watched buyers, still open for response.

    Returns `(raw_records, reported_total)` so the caller can prove the read was complete — see
    `MIN_EXPECTED_COVERAGE` and the module docstring's honesty contract.
    """
    today_iso = today_iso or date.today().isoformat()
    where = _boamp_where(today_iso)
    records: list[dict] = []
    total: Optional[int] = None
    offset = 0
    for _ in range(BOAMP_MAX_PAGES):
        data = _boamp_get({
            "limit": BOAMP_PAGE_LIMIT, "offset": offset, "where": where,
            "order_by": "dateparution desc",
        })
        if total is None:
            total = data.get("total_count")
        page = data.get("results") or []
        records.extend(page)
        offset += len(page)
        if not page or (total is not None and offset >= total):
            break
    else:
        raise ConnectorError(
            f"BOAMP did not finish within {BOAMP_MAX_PAGES} pages "
            f"({BOAMP_MAX_PAGES * BOAMP_PAGE_LIMIT} records). The candidate set has grown far past "
            f"what was measured when this connector was built (12 open notices). Refusing to "
            f"assume completeness — raise the page ceiling only after checking why."
        )

    if total is None:
        raise ConnectorError(
            "BOAMP response carried no total_count. Without the register's own total we cannot "
            "prove the read was complete, and an unprovable read is not one we will report on."
        )
    if total and len(records) < total * MIN_EXPECTED_COVERAGE:
        raise ConnectorError(
            f"BOAMP reports {total} matching notices but only {len(records)} were read. Refusing "
            f"to report on a partial read: a connector that scans a fraction and finds nothing "
            f"looks exactly like a connector that scanned everything and found nothing."
        )
    if total and not records:
        raise ConnectorError(
            f"BOAMP reports {total} matching notices and returned none. That is a fetch or "
            f"contract failure, not a quiet day."
        )
    return records, (total or 0)


#: CPV divisions that are a positive subject signal in their own right. 6614 is *portfolio
#: management*, which is exactly the label BOAMP put on a notice whose `objet` said nothing.
CPV_RELEVANT = ("6614", "6615", "6612", "6613", "7221", "7222", "7226", "7231", "7260")


def _boamp_detail(rec: dict) -> str:
    """The notice's real subject, dug out of the eForms payload BOAMP ships in `donnees`.

    Best-effort and deliberately forgiving: `donnees` is a deeply nested UBL/eForms document whose
    shape varies by notice subtype, so this pulls the fields by name from the flattened JSON rather
    than walking a schema we would have to guess at. A notice without it simply classifies on its
    headline, exactly as before — this can add signal, never remove it.
    """
    raw = rec.get("donnees")
    if not raw:
        return ""
    try:
        blob = json.dumps(json.loads(raw) if isinstance(raw, str) else raw, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""
    parts: list[str] = []
    # ProcurementProject Name / Description, wherever they sit in the tree
    for m in re.finditer(r'"cbc:(?:Name|Description)":\s*\{[^{}]*?"#text":\s*"([^"]{4,600})"', blob):
        parts.append(m.group(1))
    # CPV codes, as a structured subject signal that needs no language handling at all
    for code in set(re.findall(r'"cbc:ItemClassificationCode":\s*\{[^{}]*?"#text":\s*"(\d{4,8})"', blob)):
        if code.startswith(CPV_RELEVANT):
            parts.append(f"CPV{code}")
    text = " · ".join(dict.fromkeys(parts))
    return text[:4000]


def _boamp_to_notice(rec: dict) -> Notice:
    idweb = str(rec.get("idweb") or rec.get("id") or "")
    deadline = rec.get("datelimitereponse")
    return Notice(
        source="boamp",
        source_id=idweb,
        title=str(rec.get("objet") or ""),
        buyer=str(rec.get("nomacheteur") or ""),
        deadline=deadline[:10] if deadline else None,
        published=rec.get("dateparution"),
        url=rec.get("url_avis") or f"https://www.boamp.fr/pages/avis/?q=idweb:{idweb}",
        detail=_boamp_detail(rec),
    )


# ---------------------------------------------------------------------------
# TED
# ---------------------------------------------------------------------------

TED_SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"
TED_PAGE_LIMIT = 100
#: A truncation guard. Measured live on 2026-09-28: the CPV/subject query alone (the larger of the
#: two) returned 756 open French notices across 8 pages. 30 pages (3,000 notices) is headroom, not
#: the expected count — a genuine excess raises rather than silently truncating.
TED_MAX_PAGES = 30
#: TED rate-limits aggressively — verified live (HTTP 429 on the 9th rapid request while measuring
#: this connector). Be a good guest; this is a deliberately conservative pace, not a guess.
TED_REQUEST_DELAY = 1.0

TED_FIELDS = [
    "publication-number", "notice-title", "buyer-name", "deadline-receipt-request",
    "publication-date", "links",
]


def _ted_escape(value: str) -> str:
    return value.replace('"', '\\"')


def _ted_post(payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        TED_SEARCH_URL, data=body, method="POST",
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
            if resp.status != 200:
                raise ConnectorError(f"TED search returned HTTP {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300] if hasattr(e, "read") else ""
        raise ConnectorError(f"TED search returned HTTP {e.code} ({e.reason}): {detail}") from e
    except urllib.error.URLError as e:
        raise ConnectorError(f"TED search unreachable: {e.reason}") from e
    except TimeoutError as e:
        raise ConnectorError(f"TED search timed out after {DEFAULT_TIMEOUT}s") from e
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        raise ConnectorError(f"TED search returned unparseable JSON: {e}") from e


def _ted_query_all(query: str, *, label: str) -> tuple[list[dict], int]:
    """Page one TED expert-search query to completion, proving the read was complete.

    ``label`` is only for error messages — TED runs two independent queries (watched-buyer and
    CPV/subject) and either can fail or be incomplete on its own.
    """
    notices: list[dict] = []
    total: Optional[int] = None
    for page in range(1, TED_MAX_PAGES + 1):
        data = _ted_post({
            "query": query, "page": page, "limit": TED_PAGE_LIMIT, "fields": TED_FIELDS,
        })
        if total is None:
            total = data.get("totalNoticeCount")
        batch = data.get("notices") or []
        notices.extend(batch)
        if not batch or (total is not None and len(notices) >= total):
            break
        time.sleep(TED_REQUEST_DELAY)
    else:
        raise ConnectorError(
            f"TED {label} query did not finish within {TED_MAX_PAGES} pages "
            f"({TED_MAX_PAGES * TED_PAGE_LIMIT} notices). Refusing to assume completeness — raise "
            f"the page ceiling only after checking why."
        )

    if total is None:
        raise ConnectorError(
            f"TED {label} query response carried no totalNoticeCount. Without TED's own total we "
            f"cannot prove the read was complete."
        )
    if total and len(notices) < total * MIN_EXPECTED_COVERAGE:
        raise ConnectorError(
            f"TED {label} query reports {total} notices but only {len(notices)} were read. "
            f"Refusing to report on a partial read."
        )
    if total and not notices:
        raise ConnectorError(
            f"TED {label} query reports {total} notices and returned none. That is a fetch or "
            f"contract failure, not a quiet day."
        )
    return notices, (total or 0)


def fetch_ted(*, today_compact: Optional[str] = None) -> tuple[list[dict], int, int]:
    """TED's watched-buyer and CPV/subject queries, combined and deduplicated.

    Returns `(unique_raw_records, declared_total, records_read)`. ``declared_total`` and
    ``records_read`` are summed BEFORE deduplication, because the honesty check is "did we read
    everything either query declared", not "how many unique notices resulted" — a notice appearing
    in both queries and being counted once in each is not a partial read.
    """
    today_compact = today_compact or date.today().strftime("%Y%m%d")

    buyer_clause = " OR ".join(f'buyer-name~("{_ted_escape(b)}")' for b in WATCHED_BUYERS)
    buyer_query = f"({buyer_clause}) AND deadline-receipt-request>={today_compact}"
    buyer_records, buyer_total = _ted_query_all(buyer_query, label="watched-buyer")

    time.sleep(TED_REQUEST_DELAY)

    cpv_clause = " OR ".join(f"classification-cpv=({c})" for c in TED_CPV_CODES)
    cpv_query = f"({cpv_clause}) AND place-of-performance=(FRA) AND deadline-receipt-request>={today_compact}"
    cpv_records, cpv_total = _ted_query_all(cpv_query, label="CPV/subject")

    declared_total = buyer_total + cpv_total
    records_read = len(buyer_records) + len(cpv_records)

    by_pub: dict[str, dict] = {}
    for rec in buyer_records + cpv_records:
        pub = rec.get("publication-number")
        if pub:
            by_pub.setdefault(pub, rec)
    return list(by_pub.values()), declared_total, records_read


def _ted_pick(field: Optional[dict]) -> Optional[str]:
    """`{"fra": [...], "eng": [...], ...}` -> the French value, then English, then whatever is
    there. Our own classifier is French/English, so this is the text it should see."""
    if not field:
        return None
    for lang in ("fra", "eng"):
        vals = field.get(lang)
        if vals:
            return vals[0] if isinstance(vals, list) else vals
    for vals in field.values():
        if vals:
            return vals[0] if isinstance(vals, list) else vals
    return None


def _ted_to_notice(rec: dict) -> Notice:
    pub = str(rec.get("publication-number") or "")
    deadlines = rec.get("deadline-receipt-request") or []
    deadline = min(deadlines)[:10] if deadlines else None
    published = rec.get("publication-date")
    links = (rec.get("links") or {}).get("html") or {}
    url = links.get("FRA") or links.get("ENG") or next(iter(links.values()), None) or (
        f"https://ted.europa.eu/en/notice/-/detail/{pub}"
    )
    return Notice(
        source="ted",
        source_id=pub,
        title=_ted_pick(rec.get("notice-title")) or "",
        buyer=_ted_pick(rec.get("buyer-name")) or "",
        deadline=deadline,
        published=published[:10] if published else None,
        url=url,
    )


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _classify_all(notices: list[Notice]) -> tuple[list[dict], list[dict]]:
    hits, rejected = [], []
    for n in sorted(notices, key=lambda x: (x.source, x.source_id)):
        ok, why = classify(n.title, n.buyer, n.detail)
        entry = {
            "source": n.source, "id": n.source_id, "title": n.title, "buyer": n.buyer,
            "deadline": n.deadline, "published": n.published, "url": n.url, "why": why,
        }
        (hits if ok else rejected).append(entry)
    return hits, rejected


def _dedupe_across_sources(notices: list["Notice"]) -> list["Notice"]:
    """One tender, one row — keyed on normalised title plus deadline.

    Not keyed on source id: BOAMP's `idweb` and TED's `publication-number` are different
    identifiers for the same tender, so they cannot collide by construction. The title is
    normalised because TED prefixes its own titles ("France - Services traiteur - ...").
    BOAMP wins ties, being the French-language original.
    """
    def norm(n: "Notice") -> tuple:
        t = (n.title or "").lower()
        t = t.split(" - ")[-1] if " - " in t else t          # strip TED's country/CPV prefix
        t = t.split(" – ")[-1]
        return (re.sub(r"[^a-z0-9]+", "", t)[:90], n.deadline)

    best: dict[tuple, "Notice"] = {}
    for n in notices:
        k = norm(n)
        if k not in best or (best[k].source == "ted" and n.source == "boamp"):
            best[k] = n
    return list(best.values())


def run(*, dry_run: bool = False) -> dict:
    """Read both sources and classify. Emits `sources_ok` / `sources_failed` so `run_all.py` can
    fold this into the same run record as the registers and the other RFP radars — see the module
    docstring's honesty contract for why BOAMP and TED must fail (or succeed) independently."""
    sources_ok, sources_failed = [], []
    notices: list[Notice] = []

    try:
        boamp_records, boamp_total = fetch_boamp()
        sources_ok.append({"source": "BOAMP (Bulletin officiel des annonces de marchés publics)",
                           "key": "boamp", "found": len(boamp_records)})
        notices.extend(_boamp_to_notice(r) for r in boamp_records)
    except ConnectorError as e:
        sources_failed.append({"source": "BOAMP (Bulletin officiel des annonces de marchés publics)",
                               "key": "boamp", "error": str(e)})

    try:
        ted_records, ted_declared_total, ted_read = fetch_ted()
        sources_ok.append({"source": "TED (Tenders Electronic Daily)", "key": "ted",
                           "found": len(ted_records)})
        notices.extend(_ted_to_notice(r) for r in ted_records)
    except ConnectorError as e:
        sources_failed.append({"source": "TED (Tenders Electronic Daily)", "key": "ted",
                               "error": str(e)})

    # ⚠ BOAMP and TED publish the SAME French notice — an above-threshold tender appears on both,
    # verbatim. The first live run surfaced "Prestations de traiteurs évènementiels" and the PADS4
    # acquisition twice each. Two sources are kept because either can fail independently and because
    # TED catches notices BOAMP does not, but a human must see each tender once.
    # `read`/`found` are counted BEFORE this, because the honesty question is "did we read everything
    # the source declared", not "how many unique tenders were left afterwards".
    notices = _dedupe_across_sources(notices)
    hits, rejected = _classify_all(notices)

    return {
        "read": len(notices), "hits": hits, "rejected": rejected, "dry_run": dry_run,
        "sources_ok": sources_ok, "sources_failed": sources_failed,
        # This radar reports; it does not create RFP records. A notice becomes a record only once
        # a human agrees it is one — same rule as the candidate queue and every other RFP radar.
        "created": [],
    }


def format_report(rep: dict) -> str:
    lines = ["France tender radar — BOAMP / TED"]
    for r in rep["sources_ok"]:
        lines.append(f"  [ok]     {r['source']}: {r['found']} candidate notice(s) in our category")
    for f in rep["sources_failed"]:
        lines.append(f"  [FAILED] {f['source']}")
        lines.append(f"           {f['error']}")
        lines.append("           This is NOT a quiet day for this source — it could not be read.")
    lines.append(f"  {len(rep['hits'])} worth a look · {len(rep['rejected'])} not our category")
    for h in rep["hits"]:
        lines.append(f"    + [{h['source']}] [{h['buyer']}] {h['title']}")
        lines.append(f"        deadline {h['deadline']} — {h['why']}")
        lines.append(f"        {h['url']}")
    if not rep["hits"] and (rep["sources_ok"] or rep["sources_failed"]):
        lines.append(
            "    A complete read finding nothing is a real, honest zero — this category moves "
            "overwhelmingly by direct invitation, not open tender, even in France. This is a "
            "radar, not a volume source."
        )
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    rep = run()
    print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_report(rep))
    if rep["sources_failed"]:
        print(f"\n{len(rep['sources_failed'])} of "
             f"{len(rep['sources_ok']) + len(rep['sources_failed'])} sources FAILED.",
             file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
