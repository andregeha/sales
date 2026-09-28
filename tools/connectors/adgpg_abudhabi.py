#!/usr/bin/env python
"""Abu Dhabi Government Procurement Gateway — the emirate's public tender notices.

Our RFP coverage in the Gulf was nothing. France has TED and BOAMP, the multilateral radar reads the
World Bank, UNGM and IsDB, and Saudi's Etimad is bot-protected — but no UAE tender source existed at
all. This is one, and it is genuinely open: no account, no login, no bot protection, and a plain
honest User-Agent is enough.

**Why it is worth reading even though it will usually return nothing for us.** Measured on
2026-09-28: 132 open tenders, of which **zero** were in our category. The buyers are mostly
municipalities, schools and transport authorities. But the roster also includes Abu Dhabi's
**Department of Finance**, its **Investment Office** and its **retirement pension fund** — bodies
that do buy portfolio, treasury and custody systems. This is a radar, not a volume source: its job
is that we are not the last to know, on the day one appears.

**The API, captured from the page's own request rather than guessed.**

    POST https://www.adgpg.gov.ae/SCAPI/ADGEs/AlMaqtaa/Tender/List
    Content-Type: application/x-www-form-urlencoded
    status=OPEN&offset=0&limit=500&Category=&Entity=&Sorting=LAST_CREATED&DueDate=&Name=

⚠ **Getting this right took a browser, and the wrong version of it would have lied.** Every JSON
payload is silently ignored — the endpoint answers 200 and returns the default 10 rows whatever you
send it, including `{"pageSize": 100}`. So does form-encoded `pageIndex/pageSize`. The real field
names are `offset` and `limit`, and they were only found by reading the site's own minified bundle:
``st({status:…,offset:t,limit:y,Category:…,Entity:…,Sorting:l,DueDate:e,Name:h})``.

A connector that had shipped with the guessed parameters would have read **10 of 132** and reported
"no financial tenders in Abu Dhabi" from a 7% sample — the same failure this workspace found in the
UNGM radar, where a source-side filter returned zero from four populated markets and looked exactly
like good news. `MIN_EXPECTED_COVERAGE` below is the guard that makes that impossible to repeat
quietly.

Not a `Connector` subclass: this produces RFP records, not company records, so `base.py`'s
snapshot/diff/create pipeline does not apply. It follows `multilateral_rfp.py`'s shape instead.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
sys.path.insert(0, str(REPO_ROOT / "tools" / "connectors"))

import crm  # noqa: E402

try:
    from .base import ConnectorError, USER_AGENT
except ImportError:  # run directly, not as a package
    from base import ConnectorError, USER_AGENT

BASE = "https://www.adgpg.gov.ae"
LIST_URL = f"{BASE}/SCAPI/ADGEs/AlMaqtaa/Tender/List"
PORTAL = f"{BASE}/"

#: One call returns everything — 132 notices measured. Asking for far more than the register holds
#: is deliberate: if Abu Dhabi ever publishes 400, we still read all of them in one request.
SOURCE_NAME = "Abu Dhabi Government Procurement Gateway"

PAGE_LIMIT = 500

#: ⚠ The whole point of the guard. If we fetch fewer rows than the API itself says exist, the read
#: is partial and MUST fail rather than be reported as a clean scan.
MIN_EXPECTED_COVERAGE = 1.0

#: Words that make a notice worth a human's attention. Deliberately broad — this is a filter for
#: "show Andre", not a classifier, and a false positive costs a glance while a false negative costs
#: the tender.
RELEVANT = (
    "portfolio management", "asset management", "fund management", "fund administration",
    "investment management", "custody", "custodian", "treasury", "core banking",
    "capital market", "wealth management", "securities", "net asset value",
    "investment system", "financial system", "trading system", "risk management system",
)

#: Buyers who could plausibly run a tender in our category, so that a notice from one is surfaced
#: even when its title does not use our words. Read off the register's own entity roster.
WATCHED_ENTITIES = (
    "department of finance", "investment office", "pension", "retirement",
    "accountability authority", "central bank",
)


def _post(payload: dict) -> dict:
    body = urllib.parse.urlencode(payload).encode()
    req = urllib.request.Request(LIST_URL, data=body, method="POST", headers={
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Accept": "application/json",
        # The endpoint is served from the portal's own origin; supplying it is completing a normal
        # request context, not disguising who we are.
        "Referer": PORTAL,
        "Origin": BASE,
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001 - an unreachable source must be loud
        raise ConnectorError(f"ADGPG tender list unreachable: {e}") from e
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ConnectorError(f"ADGPG returned unparseable JSON: {e}") from e


def fetch_notices() -> tuple[list[dict], int]:
    """Every open notice, with the count the register itself reports.

    Returns `(notices, reported_total)` so the caller can prove the read was complete.
    """
    data = _post({
        "status": "OPEN", "offset": 0, "limit": PAGE_LIMIT,
        "Category": "", "Entity": "", "Sorting": "LAST_CREATED", "DueDate": "", "Name": "",
    })
    total = data.get("TenderCount")
    notices = data.get("TenderList") or []

    if total is None:
        raise ConnectorError(
            "ADGPG response carried no TenderCount. Without the register's own total we cannot "
            "prove the read was complete, and an unprovable read is not one we will report on."
        )
    if total and len(notices) < total * MIN_EXPECTED_COVERAGE:
        raise ConnectorError(
            f"ADGPG reports {total} open tenders but only {len(notices)} were returned. Refusing to "
            f"report on a partial read: a connector that scans a fraction and finds nothing looks "
            f"exactly like a connector that scanned everything and found nothing."
        )
    if total and not notices:
        raise ConnectorError(
            f"ADGPG reports {total} open tenders and returned none. That is a fetch or contract "
            f"failure, not a quiet day."
        )
    return notices, total


def classify(notice: dict) -> tuple[bool, str]:
    """Is this worth Andre's attention, and why (or why not)?"""
    name = str(notice.get("TenderName") or "")
    entity = str(notice.get("EntityName") or "")
    low, elow = name.lower(), entity.lower()

    for term in RELEVANT:
        if term in low:
            return True, f"title mentions {term!r}"
    for ent in WATCHED_ENTITIES:
        if ent in elow:
            return True, (f"issued by {entity} — a buyer that plausibly procures in our category, so "
                          f"it is surfaced even though the title does not use our words")
    return False, "no portfolio/fund/treasury/custody/capital-markets term, and not a watched buyer"


def run(*, dry_run: bool = False) -> dict:
    """Read the register and classify.

    ⚠ Also emits `sources_ok` / `sources_failed` so `run_all.py` can fold this into the same run
    record as the registers. A dead RFP radar and a dead register are the same kind of bad news, and
    a source that fails only in someone's terminal is a source nobody knows is dead.
    """
    try:
        notices, total = fetch_notices()
    except ConnectorError as e:
        return {"read": 0, "reported_total": None, "hits": [], "rejected": [], "dry_run": dry_run,
                "sources_ok": [],
                "sources_failed": [{"source": SOURCE_NAME, "key": "adgpg", "error": str(e)}]}
    hits, rejected = [], []
    for n in notices:
        ok, why = classify(n)
        (hits if ok else rejected).append({
            # ⚠ `source` must carry the SHORT key, because run_all joins its per-source tallies on
            # it. Omitting it made the radar report "0 rejected" while rejecting 129 — the exact
            # bug already fixed once in the multilateral radar, which reported 0 of 88.
            "source": "adgpg",
            "id": n.get("TenderID"), "number": n.get("TenderNumber"),
            "name": n.get("TenderName"), "entity": n.get("EntityName"),
            "due": n.get("DueDate"), "opened": n.get("BiddingOpenDate"), "why": why,
        })
    return {
        "read": len(notices), "reported_total": total, "hits": hits, "rejected": rejected,
        "dry_run": dry_run,
        "sources_ok": [{"source": SOURCE_NAME, "key": "adgpg", "found": len(notices)}],
        "sources_failed": [],
        # `created` stays empty: this radar reports, it does not create RFP records. A notice only
        # becomes a record once a human agrees it is one — same rule as the candidate queue.
        "created": [],
    }


def format_report(rep: dict) -> str:
    lines = [
        "Abu Dhabi Government Procurement Gateway",
        f"  read {rep['read']} of {rep['reported_total']} open tenders "
        f"({'COMPLETE' if rep['read'] >= (rep['reported_total'] or 0) else 'PARTIAL'})",
        f"  {len(rep['hits'])} worth a look · {len(rep['rejected'])} not our category",
    ]
    for h in rep["hits"]:
        lines.append(f"    + [{h['entity']}] {h['name']}")
        lines.append(f"        due {h['due']} — {h['why']}")
    if not rep["hits"]:
        lines.append("    A complete read finding nothing is a real, honest zero — Abu Dhabi's "
                     "public tenders are mostly municipal. This is a radar, not a volume source.")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    rep = run()
    print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_report(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
