#!/usr/bin/env python
"""ORIAS (France) — the official register of insurance/banking/finance intermediaries.

**This is a lookup and corroboration instrument. It is NOT an enumeration source, and it must never
be turned into one.** Measured on 2026-09-28:

- There is **no bulk export**. `data.gouv.fr`'s API search for "orias" returns **0 datasets**.
- The site publishes **no download/export link** anywhere in its navigation.
- Searching by **category alone** (`categorieIfinance=CIF`, no name) returns a nonsense **21
  results** — France's CIF population is in the thousands. The category filter does not enumerate.
- **Pagination is not reachable from code.** The page defines `goToPage(formId, page)`, which sets a
  hidden `paginateTargetPage_<formId>` field and re-submits the whole form client-side; posting
  `paginateTargetPage_<formId>=0|1|2` directly returns byte-identical page 1 every time (measured
  three times). The site *does* paginate in a browser — we simply cannot drive it without one.

**The value, and the whole reason to build this anyway.** A French multi-family office or
independent wealth manager must be CIF-registered (`Conseiller en Investissements Financiers`). Our
France x family_office cell is fed by `sirene_france.py`, which reads SIRENE by NAF code — and NAF
64.20Z is *every holding company in France*, of which a handful are family offices. A SIRENE
candidate that ALSO carries an active ORIAS CIF registration is a real financial-advice firm, not a
random holding. Every ORIAS row carries a **SIREN**, which is exactly the join key SIRENE candidates
already have (`extra["siren"]`) — so this module looks firms up one at a time, by SIREN, rather than
trying to read the register wholesale.

⚠ **Next obvious step, deliberately NOT built here:** 697 of 987 French CRM records carry a GLEIF LEI
in free-text notes, and an LEI can be resolved to a SIREN — but that is another round trip through
`gleif_enrich.py` and a second corroboration pass. Out of scope for this pass; noted so the next
person does not have to rediscover it.

**The protocol, measured, not guessed.**

⚠ One clean session per query — this is the single rule that matters most. `SYNCHRONIZER_TOKEN` is
single-use: reuse it across two queries and the server starts returning HTTP 500 for *every*
subsequent request, including ones that worked moments earlier. That looks exactly like "their
server is broken" and is not — a fresh `http.cookiejar.CookieJar()` per query returns HTTP 200
immediately. So every call to :func:`lookup` opens its own cookie jar, scrapes its own token, and
throws both away afterwards.

Each query is exactly two requests:
1. `GET /home/showAdvancedSearch` → scrape `SYNCHRONIZER_TOKEN` and `SYNCHRONIZER_URI` off the form.
2. `POST /home/resultAdvancedSearch` with those two values, `etatInscrit=INSCRIT` (⚠ the value is
   literally `INSCRIT`, not `true` — with `true` the query silently under-returns), and exactly one
   search field (`sireen`, `denominationSociale`, `numeroImmatriculation`, ...).

**Parsing has two traps, both measured directly against live responses.**

Trap 1 — two result panes. The response holds `id="inters"` (French registrations — ours) and
`id="notifs"` (EU passporting notifications: foreign firms notifying INTO France, status `ACCEPTE`,
no SIREN column at all — never ours). A query for "ALLIANZ" returns nothing in `inters` and a live
`ACCEPTE`/no-SIREN row in `notifs` — parsing the whole document would silently import a foreign
insurer as a French one. Only `inters` is ever parsed.

Trap 2 — the category cell. Flattened to text it is an unusable jumble
(`COA MOBSP SUPPRIMÉ CIF SUPPRIMÉ COA CIF MIA SUPPRIMÉ`). The real structure is one `<div>` per
registration: the `<a>` text is the code, its `title` is the French long name, and a red `SUPPRIMÉ`
span means that registration was withdrawn. **A firm can hold the same code twice in one row — once
withdrawn, once active (re-registration).** FILIGRANE PATRIMOINE (SIREN 508506839) is exactly this:
one row, CIF appears twice, once `SUPPRIMÉ` and once not. Confirmed live and fixed in
`fixtures/orias/filigrane_508506839.html`. The rule: a code is active if AT LEAST ONE of its own
`<div>`s carries no `SUPPRIMÉ`.

**The safety property this module exists to protect: a read we could not complete is never reported
as a clean zero.** Three ways a query can fail short of a genuine "not registered":
- the source is unreachable, or answers something other than HTTP 200;
- the token cannot be scraped off the form — the page shape changed, and returning `[]` here would
  read as "this firm is not registered", which is a lie, and the single most dangerous failure mode
  this module has;
- the response says `trop volumineux` — a REFUSED query, not an empty one.
A genuinely empty `inters` pane (the site says `Aucun résultat` and nothing else) is the one case
that legitimately returns `[]` — that is a real "not registered" answer, and reporting it as an error
would be exactly as dishonest as the reverse.
"""

from __future__ import annotations

import argparse
import html as html_lib
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ⚠ Windows: the default console encoding is cp1252, and this module's own --help text carries
# "é", "—" and "⚠". Without this, `--help` dies with a UnicodeEncodeError inside argparse before it
# prints a single line, and every SUPPRIMÉ in normal output degrades to mojibake. The repo rule is
# that anything we write works on Windows, and a tool whose --help crashes does not.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # already wrapped, or not a real console
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
sys.path.insert(0, str(REPO_ROOT / "tools" / "connectors"))

import candidates as cq  # noqa: E402
import crm  # noqa: E402

try:
    from .base import ConnectorError, USER_AGENT as _BASE_USER_AGENT  # noqa: F401
except ImportError:  # run directly, not as a package
    from base import ConnectorError, USER_AGENT as _BASE_USER_AGENT  # noqa: F401

BASE = "https://www.orias.fr"
SEARCH_PAGE = f"{BASE}/home/showAdvancedSearch"
RESULT_URL = f"{BASE}/home/resultAdvancedSearch"

# ORIAS is a small public register run by a small professional body, not a data platform — a
# distinct, honest user agent identifies us and names a contact, same convention as base.py's.
USER_AGENT = "OFS-sales-research/1.0 (+andre.geha@omega-financial-solutions.com)"

REQUEST_DELAY = 2.0   # be a good guest — this register is not built to be hammered
TIMEOUT = 30

CACHE_PATH = REPO_ROOT / "crm" / "candidates" / "orias-cache.json"

# The exact refusal string, transcribed byte-for-byte from the live site on 2026-09-28. It is
# present verbatim inside a <script> tag on EVERY response (`var toolarge = "...";`) whether or not
# the query was actually refused — so checking for the substring anywhere in the document would
# false-positive on every single query. It is only checked outside of <script> blocks; see
# `_strip_scripts`.
TOO_LARGE = "trop volumineux"

_TOKEN_RE = re.compile(r'name="SYNCHRONIZER_TOKEN"\s+value="([^"]*)"')
_URI_RE = re.compile(r'name="SYNCHRONIZER_URI"\s+value="([^"]*)"')
_SCRIPT_RE = re.compile(r"<script\b.*?</script>", re.IGNORECASE | re.DOTALL)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@dataclass
class Category:
    code: str            # e.g. "CIF"
    label: str            # the register's own French long name, from the <a title="...">
    active: bool          # True unless every occurrence of this code carries a red SUPPRIMÉ


@dataclass
class Registration:
    """One row of the `inters` (French registrations) table. Never built from `notifs`."""

    orias_number: str
    statut: str                       # INSCRIT / RADIE, as the register prints it
    siren: str                        # normalised to digits only
    name: str
    categories: list = field(default_factory=list)   # list[Category]
    postcode: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None


def active_codes(reg: Registration) -> set:
    """The set of category codes this registration currently holds (withdrawn ones excluded)."""
    return {c.code for c in reg.categories if c.active}


def is_active_cif(reg: Registration) -> bool:
    """Does this registration currently hold an active CIF (Conseiller en Investissements
    Financiers)? This is the one fact `--corroborate` cares about most — CIF is the licence a
    French family office or independent wealth manager needs, and a firm holding it is a real
    financial-advice business, not a name that merely matched a broad NAF code."""
    return "CIF" in active_codes(reg)


def normalize_siren(raw: str) -> str:
    """`"508 506 839"` -> `"508506839"`. The register always prints SIREN with spaces; nothing
    else about it needs normalising."""
    return re.sub(r"\D", "", raw or "")


# ---------------------------------------------------------------------------
# The two-request protocol
# ---------------------------------------------------------------------------

def _open(opener: urllib.request.OpenerDirector, req: urllib.request.Request) -> str:
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            if resp.status != 200:
                raise ConnectorError(f"ORIAS returned HTTP {resp.status} for {req.full_url}")
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise ConnectorError(f"ORIAS returned HTTP {e.code} ({e.reason}) for {req.full_url}") from e
    except urllib.error.URLError as e:
        raise ConnectorError(f"ORIAS unreachable: {e.reason}") from e
    except TimeoutError as e:
        raise ConnectorError(f"ORIAS timed out after {TIMEOUT}s") from e


def _fetch_result_html(field_name: str, field_value: str, *, include_radie: bool = False) -> str:
    """Exactly one query: fresh cookie jar, fresh token, one search field, thrown away after.

    ⚠ Do not reuse the jar/token across calls. Doing so is what makes ORIAS start answering HTTP 500
    to everything, including requests that worked a moment ago — measured directly, and it cost a
    long diagnosis before a fresh jar-per-query turned out to be the entire fix.
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    get_req = urllib.request.Request(SEARCH_PAGE, headers={"User-Agent": USER_AGENT})
    form_html = _open(opener, get_req)

    m_token = _TOKEN_RE.search(form_html)
    m_uri = _URI_RE.search(form_html)
    if not m_token or not m_uri:
        raise ConnectorError(
            "ORIAS's search form no longer carries a SYNCHRONIZER_TOKEN/SYNCHRONIZER_URI pair — the "
            "page shape has changed. Refusing to guess: returning an empty result here would read as "
            "'this firm is not registered', which would be a lie, not a quiet day."
        )

    body = {
        "SYNCHRONIZER_TOKEN": m_token.group(1),
        "SYNCHRONIZER_URI": m_uri.group(1),
        "etatInscrit": "INSCRIT",
        field_name: field_value,
    }
    if include_radie:
        body["etatRadie"] = "RADIE"
    data = urllib.parse.urlencode(body).encode()
    post_req = urllib.request.Request(
        RESULT_URL, data=data, method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": SEARCH_PAGE,
        },
    )
    return _open(opener, post_req)


def _extract_pane(html_doc: str, pane_id: str) -> str:
    """The HTML of one `<div id="...">` tab-pane, and only that one.

    ⚠ `notifs` (EU passporting notifications) sits right after `inters` in the document and is
    never our data — no SIREN column, foreign firms, status `ACCEPTE`. Slicing the document between
    the two `id=` markers is what keeps it out of `inters` parsing entirely.
    """
    start = html_doc.find(f'id="{pane_id}"')
    if start == -1:
        return ""
    other_ids = ["inters", "notifs"]
    other_ids.remove(pane_id)
    ends = [html_doc.find(f'id="{oid}"', start) for oid in other_ids]
    ends = [e for e in ends if e != -1]
    end = min(ends) if ends else len(html_doc)
    return html_doc[start:end]


def _is_refused(pane_html: str) -> bool:
    """True only if the refusal banner is actually RENDERED, not merely declared.

    The literal string `trop volumineux` is present on every single response inside
    `var toolarge = "...";` whether or not the query was refused (confirmed across ~20 live queries,
    including ones spanning 700+ result pages that were never refused). Checking for the substring
    anywhere in the pane would false-positive on every query. It is only checked with every
    `<script>...</script>` block removed first — if it still appears, it is rendered as visible page
    content, in the same `mainResult_wrapper--lineResult` slot the site uses for `Aucun résultat`.
    """
    stripped = _SCRIPT_RE.sub("", pane_html)
    return TOO_LARGE in stripped


_ROW_RE = re.compile(r'<tr class="col-2 shadow "[^>]*>(.*?)</tr>', re.DOTALL)
_TD_RE = re.compile(r'<td[^>]*>(.*?)</td>', re.DOTALL)
_CAT_DIV_RE = re.compile(r'<div>\s*<a[^>]*title="([^"]*)"[^>]*>([^<]*)</a>(.*?)</div>', re.DOTALL)
_SUPPRIME_RE = re.compile(r'SUPPRIM[ÉE]', re.IGNORECASE)


def _clean(cell: str) -> str:
    return html_lib.unescape(re.sub(r"\s+", " ", cell).strip())


def _parse_categories(cell_html: str) -> list:
    cats = []
    for m in _CAT_DIV_RE.finditer(cell_html):
        label, code, rest = html_lib.unescape(m.group(1)), m.group(2).strip(), m.group(3)
        withdrawn = bool(_SUPPRIME_RE.search(rest))
        cats.append(Category(code=code, label=label, active=not withdrawn))
    return cats


def _parse_inters_rows(pane_html: str) -> list:
    """Parse the `inters` table only. Column order, measured off the live table:
    Immatriculation Orias | Statut | SIREN | Dénomination | Catégorie(s) | CP | Ville | Pays | Détails
    """
    rows = []
    for row_match in _ROW_RE.finditer(pane_html):
        row_html = row_match.group(1)
        tds = _TD_RE.findall(row_html)
        if len(tds) < 8:
            # A row with fewer cells than the schema promises is not one we understand well enough
            # to report on silently — skip it rather than guess at column alignment.
            continue
        orias_number = _clean(tds[0])
        statut = _clean(tds[1])
        siren = normalize_siren(_clean(tds[2]))
        name = _clean(re.sub(r"<[^>]+>", " ", tds[3]))
        categories = _parse_categories(tds[4])
        postcode = _clean(tds[5]) or None
        city = _clean(tds[6]) or None
        country = _clean(tds[7]) or None
        rows.append(Registration(
            orias_number=orias_number, statut=statut, siren=siren, name=name,
            categories=categories, postcode=postcode, city=city, country=country,
        ))
    return rows


def lookup(*, siren: Optional[str] = None, name: Optional[str] = None,
           orias_number: Optional[str] = None, include_radie: bool = False) -> list:
    """Look a firm up on ORIAS by exactly one of `siren`, `name` or `orias_number`.

    Returns a (possibly empty) list of :class:`Registration`. An empty list is a genuine "no French
    ORIAS registration found" — it is never returned for a refused or unreadable query; those raise
    :class:`ConnectorError` instead. See the module docstring for why that distinction is the whole
    point of this module.
    """
    if sum(x is not None for x in (siren, name, orias_number)) != 1:
        raise ValueError("lookup() takes exactly one of siren, name, orias_number")

    if siren is not None:
        field_name, field_value = "sireen", normalize_siren(siren)
    elif orias_number is not None:
        field_name, field_value = "numeroImmatriculation", orias_number
    else:
        field_name, field_value = "denominationSociale", name

    html_doc = _fetch_result_html(field_name, field_value, include_radie=include_radie)
    inters_pane = _extract_pane(html_doc, "inters")
    if not inters_pane:
        raise ConnectorError(
            "ORIAS's response carried no 'inters' pane at all — the page shape has changed. "
            "Refusing to report an empty result for an unrecognised response shape."
        )
    if _is_refused(inters_pane):
        raise ConnectorError(
            f"ORIAS refused the query for {field_name}={field_value!r} as 'trop volumineux' "
            f"(too broad). This is a REFUSED query, not an empty result — do not report it as "
            f"'not registered'. Narrow the search (prefer SIREN over a name substring)."
        )
    return _parse_inters_rows(inters_pane)


# ---------------------------------------------------------------------------
# --corroborate: sweep sirene-france candidates against ORIAS, cached and resumable
# ---------------------------------------------------------------------------

def _load_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _save_cache(cache: dict, *, dry_run: bool) -> None:
    if dry_run:
        return
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )


def _sirene_france_sirens(limit: Optional[int] = None) -> list:
    """Every `sirene-france` candidate that carries a SIREN, deduplicated.

    ⚠ CRM company records (`crm/companies/*.yaml`, country: France) do NOT carry a SIREN anywhere —
    measured directly (987 France records, 0 mention a SIREN). The 300 `sirene-france` candidates
    all carry `extra["siren"]` and are the entire corroboration population for this pass.
    """
    seen = set()
    out = []
    for c in cq.load_all():
        if c.get("source") != "sirene-france":
            continue
        siren = normalize_siren(str((c.get("extra") or {}).get("siren") or ""))
        if not siren or siren in seen:
            continue
        seen.add(siren)
        out.append({"siren": siren, "name": c.get("name"), "naf": (c.get("extra") or {}).get("naf")})
        if limit and len(out) >= limit:
            break
    return out


def corroborate(*, limit: Optional[int] = None, dry_run: bool = False) -> dict:
    """Look every sirene-france candidate's SIREN up on ORIAS, cached and resumable.

    Produces evidence only: nothing here writes a candidate, mutates a CRM record, or changes a
    score. That is a separate, human decision.
    """
    targets = _sirene_france_sirens(limit=limit)
    cache = _load_cache()

    looked_up = 0
    found = 0
    active_cif = 0
    active_coa_only = 0
    absent = 0
    errors = []

    for t in targets:
        siren = t["siren"]
        entry = cache.get(siren)
        if entry is None:
            looked_up += 1
            try:
                regs = lookup(siren=siren)
            except ConnectorError as e:
                errors.append({"siren": siren, "name": t["name"], "error": str(e)})
                continue
            entry = {
                "siren": siren,
                "candidate_name": t["name"],
                "naf": t["naf"],
                "date": crm.today(),
                "registrations": [
                    {
                        "orias_number": r.orias_number, "statut": r.statut, "name": r.name,
                        "categories": [
                            {"code": c.code, "label": c.label, "active": c.active}
                            for c in r.categories
                        ],
                        "postcode": r.postcode, "city": r.city, "country": r.country,
                    }
                    for r in regs
                ],
            }
            cache[siren] = entry
            _save_cache(cache, dry_run=dry_run)
            time.sleep(REQUEST_DELAY)

        regs = entry.get("registrations") or []
        if not regs:
            absent += 1
            continue
        found += 1
        codes_active = {c["code"] for r in regs for c in r["categories"] if c["active"]}
        if "CIF" in codes_active:
            active_cif += 1
        elif "COA" in codes_active:
            active_coa_only += 1

    return {
        "population": len(targets),
        "looked_up_this_run": looked_up,
        "from_cache": len(targets) - looked_up - len(errors),
        "found": found,
        "active_cif": active_cif,
        "active_coa_only": active_coa_only,
        "absent": absent,
        "errors": errors,
        "cache_file": str(CACHE_PATH.relative_to(REPO_ROOT)).replace("\\", "/"),
        "dry_run": dry_run,
    }


def format_corroborate_report(rep: dict) -> str:
    lines = [
        "ORIAS corroboration of sirene-france candidates",
        f"  population: {rep['population']} candidate SIRENs "
        f"({rep['looked_up_this_run']} looked up this run, {rep['from_cache']} from cache)",
        f"  found on ORIAS: {rep['found']} of {rep['population']}",
        f"    active CIF: {rep['active_cif']}",
        f"    active COA only (no CIF): {rep['active_coa_only']}",
        f"  absent from ORIAS: {rep['absent']}",
    ]
    if rep["errors"]:
        lines.append(f"  ⚠ {len(rep['errors'])} lookup(s) failed and were NOT counted as absent:")
        for e in rep["errors"]:
            lines.append(f"    - {e['name']} (SIREN {e['siren']}): {e['error']}")
    lines.append(f"  cache: {rep['cache_file']}" + ("  (DRY RUN)" if rep["dry_run"] else ""))
    lines.append(
        "  This is evidence, not a decision — no candidate was written, no CRM record was touched, "
        "no score changed."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_registrations(regs: list, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps([
            {
                "orias_number": r.orias_number, "statut": r.statut, "siren": r.siren, "name": r.name,
                "categories": [{"code": c.code, "label": c.label, "active": c.active}
                               for c in r.categories],
                "postcode": r.postcode, "city": r.city, "country": r.country,
                "active_codes": sorted(active_codes(r)), "is_active_cif": is_active_cif(r),
            }
            for r in regs
        ], ensure_ascii=False, indent=2))
        return
    if not regs:
        print("  no ORIAS registration found")
        return
    for r in regs:
        cats = ", ".join(
            f"{c.code}{'' if c.active else ' (SUPPRIMÉ)'}" for c in r.categories
        ) or "no category listed"
        print(f"  [{r.orias_number}] {r.name}  ({r.statut})  SIREN {r.siren or '—'}")
        print(f"    categories: {cats}")
        print(f"    {r.city or '—'} {r.postcode or ''} {r.country or ''}".strip())
        print(f"    active CIF: {is_active_cif(r)}")


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--siren", help="look up by SIREN (digits, spaces ignored)")
    g.add_argument("--name", help="look up by company name (substring match)")
    g.add_argument("--orias-number", help="look up by ORIAS registration number")
    g.add_argument("--corroborate", action="store_true",
                   help="sweep all sirene-france candidates' SIRENs against ORIAS, cached")
    ap.add_argument("--limit", type=int, default=None, help="with --corroborate, cap the sweep")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--dry-run", action="store_true",
                    help="with --corroborate, do not write the cache file")
    ap.add_argument("--include-radie", action="store_true",
                    help="also request withdrawn (RADIE) registrations")
    args = ap.parse_args(argv)

    if args.corroborate:
        rep = corroborate(limit=args.limit, dry_run=args.dry_run)
        print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json
              else format_corroborate_report(rep))
        return 0

    if not (args.siren or args.name or args.orias_number):
        ap.print_help()
        return 2

    try:
        regs = lookup(siren=args.siren, name=args.name, orias_number=args.orias_number,
                      include_radie=args.include_radie)
    except ConnectorError as e:
        print(f"ORIAS lookup failed: {e}", file=sys.stderr)
        return 1

    if not args.json:
        query = args.siren or args.name or args.orias_number
        print(f"ORIAS lookup for {query!r}:")
    _print_registrations(regs, as_json=args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
