#!/usr/bin/env python
"""CMA (Saudi Arabia) announcements archive, read as a DATED EVENT FEED.

For the Saudi desk, Andre. The CMA register (cma_saudi.py) has two measured defects: its page ships
only the ~36 most recently updated of 242 firms, and the date it shows is "Last update", which moves
(Azimut MENA read 2026-09-02 in September and 2026-11-22 two months later). This reads the other
thing the CMA publishes: the news archive, where every licensing event is its own page with STATED
dates. It emits licences that have commenced, licences cancelled / suspended / restricted, FinTech
sandbox permits (never counted as licences), and public fund approvals (the manager is the prospect).

How it gets in. Each announcement is a static page at
``/en/MediaCenter/NEWS/Pages/CMA_N_<id>.aspx`` with a sequential integer id, and the listing page
paginates client-side, so ids are the way in. Verified 2026-12-02: ids are dense, dates rise with id.

What the source actually does (measured, not assumed):
  * HTTP 401 with the 16-byte body "401 UNAUTHORIZED" is a HOLE in the id space (unpublished or
    withdrawn). It is recorded by id, never skipped silently, and re-probed on later runs.
  * HTTP 404 is what ids past the newest announcement return. A 404 BELOW the newest readable id is
    not a hole - it is an unexplained gap and counts against the coverage guard.
  * A notice carries two different dates. The licence date is stated in the body as
    "CMA approval/resolution dated <hijri>H corresponding to DD/MM/YYYYG". The notice's own
    publication date is when the CMA ANNOUNCED the firm has completed its commencement-of-business
    requirements. The notice does not state a commencement day, so ``commenced_date`` here is the
    announcement date: an upper bound, not a stated fact. The two are never conflated, and a missing
    licence date stays null rather than borrowing the other one.

The honesty contract (see MIN_COVERAGE below and adgpg_abudhabi.py for where it comes from): a scan
that cannot read its id range raises ConnectorError. It never degrades into "0 new". Snapshots are
written under crm/registers/cma-news/ with the id high-water mark, so the next run resumes from it;
``--full`` re-walks a range on demand. Read-only: GET only, one request at a time, no logins, no
forms. It carries its own generic User-Agent and no contact detail of any kind.

Usage:
    python tools/connectors/cma_news.py                       # resume from the high-water mark
    python tools/connectors/cma_news.py --since 2026-06-01    # events announced on or after a date
    python tools/connectors/cma_news.py --from-id 3695 --to-id 4170 --full --dry-run
    python tools/connectors/cma_news.py --type licence_commenced --json
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from .base import REPO_ROOT, ConnectorError, Connector, Entry, _display_path, normalize_name
except ImportError:  # run directly, not as a package
    from base import REPO_ROOT, ConnectorError, Connector, Entry, _display_path, normalize_name

import crm  # noqa: E402  (base.py has already put tools/ on sys.path)
import candidates as cand  # noqa: E402

REGISTER = "cma-news"
SOURCE_NAME = "Saudi CMA announcements archive"
BASE = "https://cma.gov.sa"
PAGE_URL = BASE + "/en/MediaCenter/NEWS/Pages/CMA_N_{id}.aspx"
SNAPSHOT_DIR = REPO_ROOT / "crm" / "registers" / REGISTER

# Deliberately NOT base.USER_AGENT, which carries a personal email address. Generic and honest.
GENERIC_USER_AGENT = "OFS-AnnouncementsReader/1.0 (read-only; public CMA announcements; one request at a time)"

#: First id of the proven dense range: 3695 = 11 Dec 2024. Used when there is no snapshot and no
#: --from-id / --since. The archive goes back much further (3000 = 22 Dec 2021 was verified).
DEFAULT_START_ID = 3695
#: An id we know exists and is old, for the --since search.
KNOWN_LOW_ID = 3000

REQUEST_DELAY_S = 0.25
REQUEST_TIMEOUT_S = 30
RETRIES = 2                      # extra attempts for timeouts / 5xx / connection errors only

#: ids past the newest announcement answer 404. Stop an open-ended walk after this many in a row.
END_OF_ARCHIVE_STREAK = 5
#: Each run re-probes this many ids behind the high-water mark, so a page published late (or a hole
#: that resolves) is caught instead of being stepped over forever.
RECHECK_TAIL = 25
MAX_OPEN_WALK = 3000             # runaway guard for an open-ended walk

#: WARNING: The coverage guard. Of the ids in the range we walked, at most this fraction may fail with
#: something OTHER than the known 401-hole signature (timeouts, 5xx, a 404 below the newest id, a
#: 200 that does not parse). Measured on the hand run: 0 of 476. A 404/timeout storm is a broken
#: scan, and a broken scan that reports "0 new" is how a licence is missed. Traces to the UNGM
#: failure of 2026-09-23. Spans too short for 2% to allow even one failure tolerate none.
MAX_UNEXPLAINED_FAILURE_RATE = 0.02
#: Holes were 10 of 476 (2%). If a large share of a range is "holes", the 401 is a block, not a gap.
MAX_HOLE_RATE = 0.15
HOLE_RATE_MIN_SPAN = 20
#: An open walk that meets this many errors in a row stops and raises instead of hammering the site.
MAX_CONSECUTIVE_ERRORS = 8

#: Only firms announced this recently become CRM records / candidates on a run. A first run over
#: two years of archive must not dump the back catalogue; everything is still in the snapshot.
PROPOSE_WINDOW_DAYS = 180

EVENT_TYPES = (
    "licence_commenced", "licence_cancelled", "licence_suspended", "restrictions_imposed",
    "fintech_permit", "fund_approved",
    # Not in the original brief, but they change who a firm IS in our CRM (a renamed firm becomes a
    # duplicate record; a merged one disappears), so they are kept rather than counted as "other".
    "firm_renamed", "firm_merged",
    "other",
)
REMOVAL_TYPES = ("licence_cancelled", "licence_suspended", "restrictions_imposed")

# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

HOLE_BODY_MAX_BYTES = 64
OK, HOLE, ABSENT, ERROR = "ok", "hole", "absent", "error"


@dataclass
class Fetched:
    """What one id returned, classified. ``status`` is one of OK, HOLE, ABSENT, ERROR."""
    id: int
    status: str
    http: Optional[int] = None
    body: str = ""
    note: str = ""


def classify_response(nid: int, http: int, body: bytes) -> Fetched:
    """Turn a raw response into OK / HOLE / ABSENT / ERROR. Pure, so the rules are testable.

    HOLE needs BOTH the 401 and the tiny "401 UNAUTHORIZED" body. A 401 with any other body is a
    block or a changed contract, and is an ERROR - we do not assume it is a gap.
    """
    text = body.decode("utf-8", errors="replace")
    if http == 401:
        if len(body) <= HOLE_BODY_MAX_BYTES and "401" in text and "unauthorized" in text.lower():
            return Fetched(nid, HOLE, 401, text.strip())
        return Fetched(nid, ERROR, 401, note=f"HTTP 401 with an unexpected {len(body)}-byte body")
    if http == 404 or (http == 200 and "File Not Found" in text[:3000] and "page-title" not in text):
        return Fetched(nid, ABSENT, http)
    if http == 200:
        if "requested URL was rejected" in text[:3000]:
            raise ConnectorError(
                f"{PAGE_URL.format(id=nid)} was rejected by the CMA's WAF. We do not work around bot "
                f"protection - this needs a human with a browser."
            )
        if 'class="page-title"' not in text or 'id="page-date"' not in text:
            return Fetched(nid, ERROR, 200, note="HTTP 200 but no title/date markup (page changed?)")
        return Fetched(nid, OK, 200, text)
    return Fetched(nid, ERROR, http, note=f"HTTP {http}")


def fetch_page(nid: int) -> Fetched:
    """GET one announcement. Network trouble is retried, then reported as ERROR - never swallowed."""
    url = PAGE_URL.format(id=nid)
    last = ""
    for attempt in range(RETRIES + 1):
        req = Request(url, method="GET", headers={"User-Agent": GENERIC_USER_AGENT,
                                                  "Accept": "text/html"})
        try:
            with urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
                return classify_response(nid, resp.status, resp.read())
        except HTTPError as e:
            if e.code in (401, 404):
                return classify_response(nid, e.code, e.read())
            last = f"HTTP {e.code}"
            if e.code < 500:
                return Fetched(nid, ERROR, e.code, note=last)
        except (URLError, TimeoutError, OSError) as e:
            last = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        if attempt < RETRIES:
            time.sleep(1.0 + 2.0 * attempt)
    return Fetched(nid, ERROR, None, note=last)


# ---------------------------------------------------------------------------
# Scanning an id range
# ---------------------------------------------------------------------------

@dataclass
class ScanResult:
    first_id: int
    last_id: int                              # last id actually probed
    pages: dict = field(default_factory=dict)  # id -> Fetched(OK)
    holes: list = field(default_factory=list)
    absent: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # [{"id", "http", "note"}]
    open_ended: bool = False

    @property
    def high_id(self) -> Optional[int]:
        """Newest id that answered at all (a page or a hole). Past it, a 404 is just 'not yet'."""
        known = list(self.pages) + self.holes
        return max(known) if known else None

    @property
    def interior_missing(self) -> list:
        """404s BELOW the newest readable id. Unexplained; they count against the guard."""
        hi = self.high_id
        return [i for i in self.absent if hi is not None and i < hi]

    @property
    def end_absent(self) -> list:
        hi = self.high_id
        return [i for i in self.absent if hi is None or i > hi]

    @property
    def span(self) -> int:
        hi = self.high_id
        return 0 if hi is None else hi - self.first_id + 1


def scan(first_id: int, last_id: Optional[int] = None, *,
         fetch: Callable[[int], Fetched] = fetch_page,
         sleep: Callable[[float], None] = time.sleep,
         delay: float = REQUEST_DELAY_S) -> ScanResult:
    """Walk ids sequentially. ``last_id=None`` walks until the archive runs out.

    Raises ConnectorError on a consecutive-error storm. The final verdict on coverage is
    :func:`check_coverage`, which the caller must apply before trusting the result.
    """
    res = ScanResult(first_id=first_id, last_id=first_id, open_ended=last_id is None)
    nid, absent_streak, error_streak = first_id, 0, 0
    while True:
        if last_id is not None and nid > last_id:
            break
        if last_id is None and nid - first_id >= MAX_OPEN_WALK:
            raise ConnectorError(f"open-ended walk passed {MAX_OPEN_WALK} ids without reaching the "
                                 f"end of the archive - the id space is not behaving as described.")
        f = fetch(nid)
        res.last_id = nid
        if f.status == OK:
            res.pages[nid] = f
            absent_streak = error_streak = 0
        elif f.status == HOLE:
            res.holes.append(nid)
            absent_streak = error_streak = 0
        elif f.status == ABSENT:
            res.absent.append(nid)
            absent_streak += 1
            error_streak = 0
        else:
            res.errors.append({"id": nid, "http": f.http, "note": f.note})
            error_streak += 1
            if error_streak >= MAX_CONSECUTIVE_ERRORS:
                raise ConnectorError(
                    f"{error_streak} announcements in a row failed ({f.note or 'no detail'}), last "
                    f"id {nid}. Stopping rather than hammering the source; this is a broken scan, "
                    f"not a quiet day."
                )
        if last_id is None and absent_streak >= END_OF_ARCHIVE_STREAK:
            break
        nid += 1
        if delay:
            sleep(delay)
    return res


def check_coverage(res: ScanResult) -> None:
    """Raise unless the scan read what it set out to. THE guard - see MAX_UNEXPLAINED_FAILURE_RATE."""
    if not res.pages:
        raise ConnectorError(
            f"read 0 announcements from ids {res.first_id}-{res.last_id} "
            f"({len(res.holes)} hole(s), {len(res.absent)} absent, {len(res.errors)} error(s)). "
            f"That is a broken scan or a moved archive, not a quiet day."
        )
    span = res.span
    bad = len(res.errors) + len(res.interior_missing)
    allowed = int(span * MAX_UNEXPLAINED_FAILURE_RATE)
    if bad > allowed:
        ids = sorted([e["id"] for e in res.errors] + res.interior_missing)
        raise ConnectorError(
            f"{bad} of {span} ids in {res.first_id}-{res.high_id} failed with something other than "
            f"the known 401-hole signature (limit {allowed}); first few: {ids[:8]}. Refusing to "
            f"report on a partial read - a scan that reads a fraction and finds nothing looks "
            f"exactly like one that read everything and found nothing."
        )
    if span >= HOLE_RATE_MIN_SPAN and len(res.holes) > span * MAX_HOLE_RATE:
        raise ConnectorError(
            f"{len(res.holes)} of {span} ids answered 401 ({len(res.holes) / span:.0%}); the "
            f"hand-measured rate is about 2%. That looks like a block, not holes in the id space."
        )


# ---------------------------------------------------------------------------
# Parsing a notice
# ---------------------------------------------------------------------------

_ZW = dict.fromkeys([0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0xFEFF], None)   # zero-width marks the CMA embeds


def _clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ").translate(_ZW)
    return " ".join(s.split())


_H1_RE = re.compile(r'<h1 class="page-title">(.*?)</h1>', re.S)
_DATE_RE = re.compile(r'id="page-date"[^>]*>\s*(\d{2})/(\d{2})/(\d{4})')
# The article body holds nested <div>s on some notices, so read to </article>, not the first </div>.
_BODY_RE = re.compile(r'RichHtmlField1__ControlWrapper_RichHtmlField"[^>]*>(.*?)</article>', re.S)

_Q = "\"'" + "".join(map(chr, (0x201C, 0x201D, 0x2018, 0x2019)))   # every quote mark the CMA mixes together


def _iso(d: str, m: str, y: str) -> Optional[str]:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def parse_page(nid: int, page_html: str) -> dict:
    """Title, publication date and body of one notice. Raises ValueError if it is not a notice."""
    h1, dt, body = _H1_RE.search(page_html), _DATE_RE.search(page_html), _BODY_RE.search(page_html)
    if not (h1 and dt and body):
        raise ValueError(f"id {nid}: missing title/date/body markup")
    pub = _iso(dt.group(1), dt.group(2), dt.group(3))
    if not pub:
        raise ValueError(f"id {nid}: unparseable publication date {dt.group(0)!r}")
    return {"id": nid, "url": PAGE_URL.format(id=nid), "title": _clean(h1.group(1)),
            "published": pub, "body": _clean(body.group(1))}


# -- activities -------------------------------------------------------------

#: Normalised activity codes. MIOF subsumes MI: a notice that says MIOF never also records MI.
_ACTIVITY_PATTERNS = (
    ("MIOF", re.compile(r"managing\s+investments?\s+(?:and|&)\s+operating\s+funds?", re.I)),
    ("MI", re.compile(r"managing\s+investments?(?:\s+funds?)?", re.I)),
    ("Arranging", re.compile(r"\barranging\b", re.I)),
    ("Advising", re.compile(r"\badvis(?:ing|ory)\b", re.I)),
    ("Dealing", re.compile(r"\bdealing\b", re.I)),
    ("Custody", re.compile(r"\bcustody\b", re.I)),
)


def parse_activities(text: str) -> list[str]:
    """Normalise an activities clause to codes, in a fixed order. Variants seen on the CMA site:
    'Managing Investments', 'Managing investments', 'Managing Investments and Operating Funds',
    'Managing Investments Funds' (a title-only wording; the body of that notice says MI), 'Advisory'.
    """
    found, rest = [], text
    for code, pat in _ACTIVITY_PATTERNS:
        if pat.search(rest):
            found.append(code)
            rest = pat.sub(" ", rest)      # consume it, so MIOF text cannot also register as MI
    if "MIOF" in found and "MI" in found:
        found.remove("MI")
    return found


ACTIVITY_LABELS = {"MIOF": "Managing Investments and Operating Funds", "MI": "Managing Investments",
                   "Arranging": "Arranging", "Advising": "Advising", "Dealing": "Dealing",
                   "Custody": "Custody"}

# Two word orders exist: "commencements of business requirements" and (id 3832) "business commencements
# requirements". The hand run caught 3832; the first version of this parser classified it "other".
_COMMENCEMENT = r"(?:commencements?\s+of\s+business\s+requirements|business\s+commencements?\s+requirements)"
_COMMENCED_RE = re.compile(
    r"announces that\s+(?P<name>.+?)\s+has completed the\s+" + _COMMENCEMENT +
    r"(?:\s+to\s+(?:conduct\s+)?(?P<acts>.*?))?"
    r"(?:\s+Activit(?:y|ies)\b|\s+in the Securities Business|\s+licensed as per|\.\s|\.$|$)", re.I)
_TITLE_COMMENCED_RE = re.compile(
    r"Licenses\s+(?P<name>.+?)\s+to\s+Conduct\s+(?P<acts>.+?)\s+(?:Activit(?:y|ies)\s+)?in the Securities", re.I)

# Licence date: the Gregorian date the body states for the CMA approval/resolution.
# WARNING: never the first dd/mm/yyyy in the body: that is the Royal Decree's Hijri date (02/06/1424H).
# Real spellings seen: "dated 10/10/1443H corresponding to 11/05/2022G", "dated 6/8/1446H corresponding
# to 2025/02/05" (year first), "dated 1446/06/24H corresponding to 2024/12/25G", "dated on 01/02/2026 G"
# (no Hijri date at all). A four-digit year below 1900 is Hijri and is never taken.
_LIC_MARK_RE = re.compile(r"(?:approval|resolution|decision)\s+dated\b", re.I)
_DATE_TOKEN_RE = re.compile(r"(?<!\d)(?:(\d{4})/(\d{1,2})/(\d{1,2})|(\d{1,2})/(\d{1,2})/(\d{4}))(?!\d)")


def parse_licence_date(body: str) -> Optional[str]:
    """The licence/approval date the body STATES, as ISO, or None. Never falls back to anything."""
    for mark in _LIC_MARK_RE.finditer(body):
        window = re.split(r"\.(?:\s|$)", body[mark.end(): mark.end() + 90])[0]
        for t in _DATE_TOKEN_RE.finditer(window):
            y1, m1, d1, d2, m2, y2 = t.groups()
            y, m, d = (y1, m1, d1) if y1 else (y2, m2, d2)
            if int(y) >= 1900:
                return _iso(d, m, y)
    return None


def _strip_q(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    s = s.strip().strip(_Q).strip(" ,.;")
    return s or None


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

_SUSPEND_RE = re.compile(r"suspen\w*\s+(?:of\s+)?(?:the\s+)?licen[cs]e|to suspend the licen[cs]e", re.I)
_CANCEL_RE = re.compile(
    r"cancel\w*\s+(?:of\s+)?(?:the\s+)?(?:licen[cs]e|authori[sz]ation)|to cancel the licen[cs]e", re.I)
_RESTRICT_RE = re.compile(r"imposition\s+of\s+restrictions|restrictions\s+on\s+the\s+(?:licensed\s+)?activities", re.I)
# A permit notice, not a consultation that merely mentions the permit instructions (ids 3757, 3862 and
# 4030 are consultations / framework news and were mis-tagged by a looser pattern on the first run).
_FINTECH_RE = re.compile(
    r"permission\s+of\s+the\s+fintech\s+experiment|requirements\s+to\s+experiment|"
    r"cancel\w*\s+of\s+the\s+(?:financial\s+technology\s+experiment\w*\s+permit|permission\s+of\s+the\s+fintech)", re.I)
_COMMENCED_ANY_RE = re.compile(r"completed\s+the\s+" + _COMMENCEMENT, re.I)
_FUND_OFFER_RE = re.compile(
    r"approving\s+the\s+public\s+offer\b|request\s+to\s+offer\s+.+?\s+units\s+on\s+the\s+Saudi\s+Stock\s+Exchange", re.I)
_FUND_TITLE_RE = re.compile(r"approval\s+of\s+(?:public\s+offering\s+of|exchange\s+traded\s+fund)", re.I)


def classify(title: str, body: str) -> str:
    """One event type per notice. Order matters; each rule is deliberately narrow.

    'suspension of TRADING' (a stock halt) and 'suspension of pre-emptive rights' (a capital
    increase) are not licence suspensions, and 'restrictions on algorithmic trading' is a
    consultation - which is why every rule below names the licence/permit, not the bare word.
    """
    both = f"{title} {body}"
    if _SUSPEND_RE.search(both):
        return "licence_suspended"
    if _CANCEL_RE.search(both):
        return "licence_cancelled"
    if _RESTRICT_RE.search(both):
        return "restrictions_imposed"
    if _FINTECH_RE.search(both):
        return "fintech_permit"
    if _COMMENCED_ANY_RE.search(both):
        return "licence_commenced"
    if _FUND_OFFER_RE.search(body) or (_FUND_TITLE_RE.search(title) and not re.search(r"merg", both, re.I)):
        return "fund_approved"
    if re.match(r"\s*change the name of\b", title, re.I):
        return "firm_renamed"
    if re.search(r"approve[sd]?\s+the\s+merger\s+of", both, re.I):
        return "firm_merged"
    return "other"


def build_event(page: dict) -> dict:
    """Classify a parsed page and extract the fields its type carries. Always returns a dict."""
    title, body, pub = page["title"], page["body"], page["published"]
    typ = classify(title, body)
    ev = {"id": page["id"], "url": page["url"], "type": typ, "announced": pub, "title": title,
          "firm": None, "former_name": None, "activities": [], "licence_date": None,
          "commenced_date": None, "manager": None, "fund": None, "action": None, "notes": []}

    if typ == "licence_commenced":
        m = _COMMENCED_RE.search(body)
        t = _TITLE_COMMENCED_RE.search(title)
        ev["firm"] = _strip_q(m.group("name") if m else (t.group("name") if t else None))
        acts_text = (m.group("acts") if m and m.group("acts") else None) or (t.group("acts") if t else "")
        ev["activities"] = parse_activities(acts_text)
        if not ev["activities"]:
            ev["notes"].append("no CMI activity code in the notice (e.g. an Alternative Trading System approval)")
        ev["licence_date"] = parse_licence_date(body)
        if ev["licence_date"] is None:
            ev["notes"].append("no Gregorian licence date stated in the notice")
        ev["commenced_date"] = pub          # announcement date: an upper bound, see module docstring

    elif typ in REMOVAL_TYPES:
        ev["firm"], ev["former_name"] = _removal_firm(typ, title, body)
        ev["activities"] = parse_activities(
            (re.search(r"to conduct\s+(?:the\s+activities\s+of\s+)?(.*?)\s+(?:activit|in the securities)", body, re.I)
             or [None, ""])[1])
        if typ == "licence_suspended" and re.search(r"fintech|financial technology", body, re.I) and re.search(r"cancel", body, re.I):
            ev["notes"].append("same notice also cancels the firm's FinTech experiment permit")
        if ev["firm"] is None:
            ev["notes"].append("firm name not parseable from the notice")

    elif typ == "fintech_permit":
        cancelled = bool(re.search(r"cancel", f"{title} {body}", re.I))
        ev["action"] = "cancelled" if cancelled else "granted"
        m = re.search(r"announces that\s+(.+?)\s+has completed the commencements?", body, re.I)
        if cancelled:
            m = re.search(r"permit\s+granted\s+to\s+(.+?)\s+(?:to test|in the FinTech Lab|upon)", body, re.I)
        ev["firm"] = _strip_q(m.group(1)) if m else None
        if not ev["firm"]:
            t = re.search(r"granted to\s+(.+?)\s+to test", title, re.I)
            ev["firm"] = _strip_q(t.group(1)) if t else None
        d = re.search(r"decision\s+of\s+CMA's\s+Board\s+of\s+Directors\s+dated\s+(\d{1,2})/(\d{1,2})/(\d{4})", body, re.I)
        ev["permit_decision_date"] = _iso(*d.groups()) if d else None
        ev["notes"].append("FinTech sandbox permit - NOT a CMI licence")

    elif typ == "fund_approved":
        ev["manager"], ev["fund"] = _fund_fields(title, body)
        if not ev["manager"]:
            ev["notes"].append("manager not parseable from the notice")

    elif typ == "firm_renamed":
        t = re.match(r"\s*change the name of\s+(.+?)\s*(?:\(.*\))?\s*$", title, re.I)
        ev["former_name"] = _strip_q(t.group(1)) if t else None
        m = re.search(r"announces that\s+(.+?)\s+(?:has\s+)?notified the CMA of its name change"
                      r"(?:\s*\([^)]*\))?(?:\s+to\s+(.+?))?\.?\s*$", body, re.I)
        if m:
            ev["former_name"], ev["firm"] = _strip_q(m.group(1)), _strip_q(m.group(2))
        if not ev["firm"]:
            ev["notes"].append("new name not stated in English")

    elif typ == "firm_merged":
        m = re.search(r"merger of\s+(.+?)\s+as the merged company into\s+(.+?)\s+as the merging company", body, re.I)
        if m:
            ev["former_name"], ev["firm"] = _strip_q(m.group(1)), _strip_q(m.group(2))
    return ev


def _removal_firm(typ: str, title: str, body: str) -> tuple[Optional[str], Optional[str]]:
    """(firm, former name). The body is read first; the title is the fallback."""
    former = None
    if typ == "restrictions_imposed":
        m = (re.search(r"conducted by\s+(.+?)\s*$", title, re.I)
             or re.search(r"that\s+(.+?)\s+is licensed to conduct", body, re.I))
        return _strip_q(m.group(1)) if m else None, None
    m = (re.search(r"licen[cs]e\s+granted\s+to\s+(?P<n>.+?)\s*(?:\(formerly\s+(?P<f>[^)]+)\)\s*)?\s+to\s+conduct", body, re.I)
         or re.search(r"licen[cs]e\s+granted\s+to\s+(?P<n>.+?)\s*(?:\(formerly\s+(?P<f>[^)]+)\)\s*)?[,.]", body, re.I))
    if m:
        return _strip_q(m.group("n")), _strip_q(m.group("f"))
    t = re.search(r"(?:granted to|authori[sz]ation to)\s+(.+?)(?:,\s*upon.*)?$", title, re.I)
    return (_strip_q(t.group(1)) if t else None), former


def _fund_fields(title: str, body: str) -> tuple[Optional[str], Optional[str]]:
    """(manager, fund). The manager is the prospect; the fund is context.

    Two wordings: 'approving the public offer, by "<manager>", of "<fund>"' and, for ETFs,
    'approving <manager>'s request to offer "<fund>" units on the Saudi Stock Exchange'. The title
    never names the manager, so a notice whose body does not match yields manager=None, which is
    reported as unparsed rather than guessed.
    """
    q = f"[{_Q}]"
    m = re.search(rf"public\s+offer,?\s+by\s+{q}+\s*(?P<m>[^{_Q}]+?)\s*{q}+", body, re.I)
    manager = _strip_q(m.group("m")) if m else None
    if not manager:      # 'by Dinar Investment Company", of ...' - the CMA drops an opening quote now and then
        u = re.search(rf"public\s+offer,?\s+by\s+(?P<m>[^{_Q},]+?)\s*{q}*\s*,\s*of\b", body, re.I)
        manager = _strip_q(u.group("m")) if u else None
    if not manager:
        e = re.search(r"approving\s+(?P<m>.+?)(?:'s|" + chr(0x2019) + r"s)\s+request\s+to\s+offer", body, re.I)
        manager = _strip_q(e.group("m")) if e else None
    f = re.search(rf"Public\s+Offering\s+of\s+{q}*\s*(?P<f>.+?)\s*{q}*\s*\.?\s*$", title, re.I)
    fund = _strip_q(f.group("f")) if f else None
    if not fund:
        g = re.search(rf"request\s+to\s+offer\s+{q}*(?P<f>[^{_Q}]+?){q}*\s+units", body, re.I)
        fund = _strip_q(g.group("f")) if g else None
    # Some notices (id 4126) name only the fund in the body. The quoted string after "by" is then the
    # FUND, not a manager, and reporting it as a prospect would be inventing one.
    if manager and fund and normalize_name(manager) == normalize_name(fund):
        manager = None
    return manager, fund


# ---------------------------------------------------------------------------
# --since: find the first id announced on or after a date
# ---------------------------------------------------------------------------

def _date_near(nid: int, fetch: Callable[[int], Fetched], probes: int = 5) -> Optional[tuple[int, str]]:
    """(id, publication date) of the first readable page at or after ``nid`` - steps over holes."""
    for i in range(nid, nid + probes):
        f = fetch(i)
        if f.status == OK:
            try:
                return i, parse_page(i, f.body)["published"]
            except ValueError:
                continue
    return None


def first_id_on_or_after(since: str, *, fetch: Callable[[int], Fetched] = fetch_page,
                         sleep: Callable[[float], None] = time.sleep) -> int:
    """Binary search over ids (dates rise monotonically with id). Raises if the range is unreadable."""
    lo = KNOWN_LOW_ID
    hi, step = DEFAULT_START_ID, 256
    # gallop upward until a page is on/after the date, or the archive ends
    while True:
        probe = _date_near(hi, fetch)
        sleep(REQUEST_DELAY_S)
        if probe is None:
            break                      # past the end of the archive
        if probe[1] >= since:
            break
        lo, hi = hi, hi + step
    for _ in range(40):
        if hi - lo <= 1:
            break
        mid = (lo + hi) // 2
        probe = _date_near(mid, fetch)
        sleep(REQUEST_DELAY_S)
        if probe is None:              # mid is past the end
            hi = mid
        elif probe[1] >= since:
            hi = mid
        else:
            lo = mid
    return hi


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def _earlier_snapshots(run_date: str, snap_dir=None, *, include_today: bool = False) -> list[tuple[str, dict]]:
    """Snapshots before ``run_date`` (the diff baseline), or up to and including it (resume point)."""
    d = snap_dir or SNAPSHOT_DIR
    out = []
    if d.exists():
        for p in sorted(d.glob("*.json")):
            if p.stem[:10] < run_date or (include_today and p.stem[:10] == run_date):
                out.append((p.name, json.loads(p.read_text(encoding="utf-8"))))
    return out


def resume_point(snaps: list[tuple[str, dict]]) -> Optional[int]:
    """Where the next run starts: behind the high-water mark, and never past an unresolved gap."""
    if not snaps:
        return None
    hw = max(s.get("high_water_mark") or 0 for _, s in snaps)
    if not hw:
        return None
    start = hw + 1 - RECHECK_TAIL
    last = snaps[-1][1]
    unresolved = [e["id"] for e in last.get("errors", [])] + list(last.get("interior_missing", []))
    return max(1, min([start] + unresolved))


# ---------------------------------------------------------------------------
# CRM side: licence_commenced creates/updates; removals flag; fund managers propose
# ---------------------------------------------------------------------------

def segment_for(acts: list[str]) -> Optional[str]:
    s = set(acts)
    if s & {"MI", "MIOF"}:
        return "asset_manager"
    if "Custody" in s:
        return "custodian"
    if "Dealing" in s:
        return "broker"
    return None


class _NewsConnector(Connector):
    """Borrows the base class's record building and slugging, with scoring that knows what the
    dates mean: the trigger is the commencement ANNOUNCEMENT, and the licence date is stated apart."""
    register = REGISTER
    regulator = "CMA (Saudi Arabia)"
    country = "Saudi Arabia"
    source_name = SOURCE_NAME
    source_url = BASE + "/en/MediaCenter/NEWS/Pages/default.aspx"

    def _trigger_points(self, entry: Entry) -> tuple[int, str]:
        d = entry.raw.get("commenced_date")
        if not d:
            return 0, "no commencement announcement date"
        age = (date.today() - date.fromisoformat(d)).days
        lic = entry.licence_date or "not stated"
        base = (f"CMA announced on {d} that the firm completed its commencement-of-business "
                f"requirements ({age} days ago; licence/approval date {lic}), no incumbent to displace")
        if age <= 365:
            return 20, base + " (20)"
        if age <= 730:
            return 12, base + " (12)"
        return 0, base + "; too long ago to count as a trigger"

    def tags_for(self, entry: Entry) -> list[str]:
        t = ["cma-news", "register-sourced", "licence-commenced"]
        if entry.segment:
            t.append(entry.segment.replace("_", "-"))
        return t


def _resolve(name: str) -> tuple[Optional[str], list, bool]:
    """(slug, close matches, ambiguous). Wraps crm.find_companies with one extra guard.

    crm.same_firm returns its TOP hit when that hit clears the identity threshold, even when a second
    record clears it too. Measured on the first real run: "Investors Capital Company" scored 1.0
    against BOTH investors-capital-company-ksa and gulf-investors-asset-management-company, and
    same_firm returned the wrong one. Writing a CMA notice onto the wrong firm is worse than not
    writing it, so a tie is resolved only by exact normalised-name equality, otherwise it is
    reported as ambiguous and left for a human.
    """
    ranked = crm.find_companies(name, limit=5, country="Saudi Arabia")
    hits = [r for r in ranked if r[0] >= crm.IDENTITY_THRESHOLD]
    if len(hits) == 1:
        return hits[0][1]["slug"], [], False
    if len(hits) > 1:
        exact = [r for r in hits if normalize_name(r[1].get("name") or "") == normalize_name(name)]
        if len(exact) == 1:
            return exact[0][1]["slug"], [], False
        return None, hits, True
    return None, [r for r in ranked if r[0] >= crm.SUGGEST_THRESHOLD], False


def _already_logged(rec: dict, url: str) -> bool:
    return any(a.get("link") == url for a in rec.get("activities", []))


def apply_to_crm(events: list[dict], *, run_date: str, dry_run: bool,
                 connector: Optional[Connector] = None) -> dict:
    """Write what the events imply onto the CRM (our own repo - never a client system).

    Returns {"created", "updated", "flagged", "rejected", "stale"}; ``rejected`` rows say why a
    licence_commenced was NOT turned into a record. Idempotent: a notice already logged on a record
    (matched by its URL) is not logged twice.
    """
    con = connector or _NewsConnector()
    out = {"created": [], "updated": [], "flagged": [], "rejected": [], "stale": []}
    cutoff = (date.today() - timedelta(days=PROPOSE_WINDOW_DAYS)).isoformat()

    for ev in sorted(events, key=lambda e: e["id"]):
        typ, firm = ev["type"], ev["firm"]
        if typ == "licence_commenced" and firm:
            # A first run walks two years. Old commencements are in the snapshot, not in the CRM:
            # touching 50 existing records with a dated note would bump their `updated` field and
            # read as fresh activity. Removals below ignore the window - a cancellation never goes stale.
            if ev["announced"] < cutoff:
                out["stale"].append({"id": ev["id"], "name": firm, "announced": ev["announced"]})
                continue
            slug, close, ambiguous = _resolve(firm)
            seg = segment_for(ev["activities"])
            if ambiguous:
                out["rejected"].append({"source": REGISTER, "id": ev["id"], "name": firm,
                    "reason": "ambiguous: matches " + " and ".join(r[1]["slug"] for r in close[:3])
                              + " equally - a human must look, nothing written"})
                continue
            if slug:
                rec = crm.load_yaml(crm.company_path(slug))
                if not _already_logged(rec, ev["url"]):
                    rec.setdefault("activities", []).append({
                        "date": run_date, "type": "research", "link": ev["url"],
                        "summary": (f"CMA announced {ev['announced']} that {firm} has completed its "
                                    f"commencement-of-business requirements to conduct "
                                    f"{', '.join(ACTIVITY_LABELS[a] for a in ev['activities']) or 'its authorised activities'}. "
                                    f"Licence/approval date stated in the notice: {ev['licence_date'] or 'not stated'}. "
                                    f"The announcement date is when the CMA published it, not a stated commencement day.")})
                    rec["updated"] = run_date
                    if not dry_run:
                        crm.save_yaml(crm.company_path(slug), rec)
                    out["updated"].append({"slug": slug, "name": firm, "id": ev["id"], "source": REGISTER})
                continue
            if close:
                out["rejected"].append({"source": REGISTER, "id": ev["id"], "name": firm,
                    "reason": f"close match to {close[0][1]['slug']} - a human must look, not auto-create"})
                continue
            if not seg:
                out["rejected"].append({"source": REGISTER, "id": ev["id"], "name": firm,
                    "reason": f"authorised activities ({', '.join(ev['activities']) or 'none parsed'}) "
                              f"map to no segment we sell to"})
                continue
            entry = Entry(key=str(ev["id"]), name=firm, country="Saudi Arabia", segment=seg,
                          licence_date=ev["licence_date"],
                          licence_type="; ".join(ACTIVITY_LABELS[a] for a in ev["activities"]) or None,
                          raw={"commenced_date": ev["commenced_date"]})
            rec = con.build_record(entry, f"crm/registers/{REGISTER}/{run_date}.json")
            rec["source"]["detail"] = (f"{SOURCE_NAME} notice {ev['url']}; licence/approval dated "
                                       f"{ev['licence_date'] or 'not stated'}; announced {ev['announced']}.")
            rec["activities"][0]["summary"] = (
                f"CMA announced {ev['announced']} that {firm} completed its commencement-of-business "
                f"requirements to conduct {entry.licence_type or 'its authorised activities'}. "
                f"Licence/approval date stated in the notice: {ev['licence_date'] or 'not stated'}. "
                f"Every field is as the CMA states it; nothing inferred. Not yet researched.")
            rec["activities"][0]["link"] = ev["url"]
            # base builds status from the trigger; this firm has just announced commencement
            if not dry_run:
                crm.COMPANIES_DIR.mkdir(parents=True, exist_ok=True)
                crm.save_yaml(crm.company_path(rec["slug"]), rec)
            out["created"].append({"slug": rec["slug"], "name": firm, "id": ev["id"], "source": REGISTER,
                                   "score": rec["fit"]["score"], "licence_date": ev["licence_date"],
                                   "announced": ev["announced"]})

        elif typ in REMOVAL_TYPES and firm:
            slug, ambiguous = None, []
            for nm in (firm, ev.get("former_name")):
                if nm:
                    slug, close, amb = _resolve(nm)
                    if amb:
                        ambiguous = close
                    if slug:
                        break
            row = {"id": ev["id"], "type": typ, "name": firm, "slug": slug, "url": ev["url"],
                   "announced": ev["announced"], "action": "no CRM record"}
            if ambiguous and not slug:
                row["action"] = ("AMBIGUOUS match (" + ", ".join(r[1]["slug"] for r in ambiguous[:3])
                                 + ") - NEEDS ANDRE, nothing written")
            if slug:
                rec = crm.load_yaml(crm.company_path(slug))
                label = {"licence_cancelled": "CANCELLED", "licence_suspended": "SUSPENDED",
                         "restrictions_imposed": "RESTRICTED"}[typ]
                row["status_before"] = rec.get("status")
                if not _already_logged(rec, ev["url"]):
                    rec.setdefault("activities", []).append({
                        "date": run_date, "type": "research", "link": ev["url"],
                        "summary": f"WARNING: CMA announced {ev['announced']} that this firm's licence is "
                                   f"{label} ({ev['title']}). Do not contact on the strength of an earlier "
                                   f"licence signal. Source: {ev['url']}"})
                    tag = f"cma-{label.lower()}"
                    if tag not in rec.setdefault("tags", []):
                        rec["tags"].append(tag)
                    row["action"] = "flagged"
                    # Only a cancellation on a record nobody has worked yet is removed automatically.
                    if typ == "licence_cancelled" and rec.get("status") in ("nurture", "new", "qualified") \
                            and not rec.get("contacts") and not rec.get("next_action"):
                        rec["status"] = "disqualified"
                        rec.setdefault("fit", {})["disqualified_reason"] = (
                            f"CMA cancelled the licence, announced {ev['announced']} ({ev['url']})")
                        row["action"] = "disqualified"
                    elif rec.get("status") not in ("nurture", "new", "qualified"):
                        row["action"] = "flagged - NEEDS ANDRE (record is past qualification)"
                    rec["updated"] = run_date
                    if not dry_run:
                        crm.save_yaml(crm.company_path(slug), rec)
                else:
                    row["action"] = "already logged"
            out["flagged"].append(row)
    return out


def propose_candidates(events: list[dict], *, dry_run: bool) -> dict:
    """Fund managers and FinTech permit holders: noisy, so they PROPOSE and never create."""
    cutoff = (date.today() - timedelta(days=PROPOSE_WINDOW_DAYS)).isoformat()
    by_mgr: dict[str, list[dict]] = {}
    fintech: dict[str, dict] = {}
    for ev in events:
        if ev["announced"] < cutoff:
            continue
        if ev["type"] == "fund_approved" and ev["manager"]:
            by_mgr.setdefault(normalize_name(ev["manager"]), []).append(ev)
        elif ev["type"] == "fintech_permit" and ev["action"] == "granted" and ev["firm"]:
            fintech.setdefault(normalize_name(ev["firm"]), ev)    # one candidate per holder

    mgr_cands = []
    for _, evs in sorted(by_mgr.items()):
        first = evs[0]
        slug = _resolve(first["manager"])[0]
        mgr_cands.append(cand.Candidate(
            source="cma-news-fund-manager", name=first["manager"], country="Saudi Arabia",
            why=(f"CMA approved a public offering by this manager: {', '.join(sorted({e['fund'] or 'a fund' for e in evs}))} "
                 f"(announced {', '.join(sorted({e['announced'] for e in evs}))}). A manager launching a fund "
                 f"is running a book - whether it needs a platform is for a human to judge."),
            evidence_url=first["url"], source_id=normalize_name(first["manager"]),
            segment_guess="asset_manager", matched_slug=slug,
            extra={"fund_count": len(evs), "notice_ids": [e["id"] for e in evs]}))
    ft_cands = [cand.Candidate(
        source="cma-news-fintech", name=e["firm"], country="Saudi Arabia",
        why=(f"CMA FinTech sandbox permit announced {e['announced']}"
             + (f" (Board decision {e['permit_decision_date']})" if e.get("permit_decision_date") else "")
             + ". A sandbox permit is NOT a CMI licence; this is a proposal only."),
        evidence_url=e["url"], source_id=normalize_name(e["firm"]),
        matched_slug=_resolve(e["firm"])[0]) for e in fintech.values()]
    return {"fund_managers": cand.write("cma-news-fund-manager", mgr_cands, dry_run=dry_run),
            "fintech": cand.write("cma-news-fintech", ft_cands, dry_run=dry_run)}


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def merge_same_day(old: dict, new: dict) -> dict:
    """Fold a second run on the same day into that day's snapshot instead of replacing it.

    The diff baseline is "snapshots before today", so today's file is overwritten by each run. A
    narrow re-run (``--from-id 3832 --to-id 3832``) must not shrink the full walk done an hour ago,
    or lose its high-water mark. Events merge by id (the newer parse wins); an id read successfully
    now stops being a hole / error / gap; counts are recomputed from the merged set.
    """
    events = {e["id"]: e for e in old.get("events", [])}
    events.update({e["id"]: e for e in new.get("events", [])})
    other = (set(old.get("other_ids", [])) | set(new.get("other_ids", []))) - set(events)
    readable = set(events) | other
    errors = {e["id"]: e for e in old.get("errors", []) if e["id"] not in readable}
    errors.update({e["id"]: e for e in new.get("errors", []) if e["id"] not in readable})
    merged = dict(new)
    merged["events"] = [events[i] for i in sorted(events)]
    merged["other_ids"] = sorted(other)
    merged["holes"] = sorted((set(old.get("holes", [])) | set(new.get("holes", []))) - readable)
    merged["interior_missing"] = sorted((set(old.get("interior_missing", [])) | set(new.get("interior_missing", []))) - readable)
    merged["errors"] = [errors[i] for i in sorted(errors)]
    merged["read"] = len(readable)
    merged["counts"] = {t: sum(1 for e in events.values() if e["type"] == t) for t in EVENT_TYPES if t != "other"}
    merged["counts"]["other"] = len(other)
    merged["high_water_mark"] = max(old.get("high_water_mark") or 0, new.get("high_water_mark") or 0)
    r_old, r_new = old.get("range", {}), new.get("range", {})
    merged["range"] = dict(r_new, first_id=min(r_old.get("first_id", r_new["first_id"]), r_new["first_id"]),
                           last_id=max(r_old.get("last_id", 0), r_new["last_id"]), merged_with_earlier_run_today=True)
    return merged


def _plan_range(*, from_id, to_id, since, full, run_date, snap_dir=None,
                fetch=fetch_page, sleep=time.sleep) -> tuple[int, Optional[int], str]:
    # Resume from the newest high-water mark INCLUDING today's own snapshot: a second run today must not
    # re-walk two years because the diff baseline (yesterday and earlier) is empty.
    snaps = _earlier_snapshots(run_date, snap_dir, include_today=True)
    if from_id is not None:
        return from_id, to_id, "explicit --from-id"
    if since and (full or not snaps):
        return first_id_on_or_after(since, fetch=fetch, sleep=sleep), to_id, f"first id announced on/after {since}"
    resume = None if full else resume_point(snaps)
    if resume is not None:
        return resume, to_id, "resumed behind the high-water mark"
    return DEFAULT_START_ID, to_id, "no snapshot: default start id"


def run(*, dry_run: bool = False, from_id: Optional[int] = None, to_id: Optional[int] = None,
        since: Optional[str] = None, full: bool = False,
        fetch: Callable[[int], Fetched] = fetch_page, sleep: Callable[[float], None] = time.sleep,
        snap_dir=None, apply: bool = True) -> dict:
    """Scan, verify coverage, classify, diff, apply, snapshot. The shape `run_all._aux_summaries` reads.

    A source that cannot be read comes back in ``sources_failed`` (with the reason) rather than as a
    quiet empty result; the CLI turns that into a non-zero exit.
    """
    run_date = crm.today()
    key = "cma-news"
    try:
        first, last, why = _plan_range(from_id=from_id, to_id=to_id, since=since, full=full,
                                       run_date=run_date, snap_dir=snap_dir, fetch=fetch, sleep=sleep)
        res = scan(first, last, fetch=fetch, sleep=sleep)
        check_coverage(res)
    except ConnectorError as e:
        return {"source": SOURCE_NAME, "register": REGISTER, "ok": False, "dry_run": dry_run,
                "sources_ok": [],
                "sources_failed": [{"source": SOURCE_NAME, "key": key, "register": REGISTER, "error": str(e)}],
                "created": [], "rejected": [], "events": [], "new_events": []}

    events, other, unparsed = [], 0, []
    for nid in sorted(res.pages):
        try:
            ev = build_event(parse_page(nid, res.pages[nid].body))
        except ValueError as e:
            unparsed.append({"id": nid, "note": str(e)})
            continue
        if ev["type"] == "other":
            other += 1
        else:
            events.append(ev)
    if unparsed and len(unparsed) > max(1, int(len(res.pages) * MAX_UNEXPLAINED_FAILURE_RATE)):
        return {"source": SOURCE_NAME, "register": REGISTER, "ok": False, "dry_run": dry_run, "sources_ok": [],
                "sources_failed": [{"source": SOURCE_NAME, "key": key, "register": REGISTER,
                                    "error": f"{len(unparsed)} pages fetched but would not parse (markup changed?): "
                                             f"{[u['id'] for u in unparsed[:8]]}"}],
                "created": [], "rejected": [], "events": [], "new_events": []}

    snaps = _earlier_snapshots(run_date, snap_dir)
    seen_ids = {e["id"] for _, s in snaps for e in s.get("events", [])}
    seen_ids |= {i for _, s in snaps for i in s.get("other_ids", [])}
    new_events = [e for e in events if e["id"] not in seen_ids]
    prev_holes = {i for _, s in snaps for i in s.get("holes", [])}
    holes_resolved = sorted(i for i in res.pages if i in prev_holes)

    applied = {"created": [], "updated": [], "flagged": [], "rejected": [], "stale": []}
    cands = None
    if apply:
        applied = apply_to_crm(new_events, run_date=run_date, dry_run=dry_run)
        cands = propose_candidates(new_events, dry_run=dry_run)

    hw = res.high_id
    prior_hw = max([s.get("high_water_mark") or 0 for _, s in snaps] or [0])
    counts = {t: sum(1 for e in events if e["type"] == t) for t in EVENT_TYPES if t != "other"}
    counts["other"] = other
    snap = {
        "register": REGISTER, "source": SOURCE_NAME, "source_url": BASE + "/en/MediaCenter/NEWS/Pages/default.aspx",
        "run_date": run_date, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "range": {"first_id": res.first_id, "last_id": res.last_id, "plan": why, "full": full,
                  "open_ended": res.open_ended},
        "high_water_mark": max(hw or 0, prior_hw),
        "read": len(res.pages), "holes": res.holes, "interior_missing": res.interior_missing,
        "end_of_archive_ids": res.end_absent, "errors": res.errors, "unparsed": unparsed,
        "counts": counts, "other_ids": [i for i in sorted(res.pages) if i not in {e["id"] for e in events}],
        "events": events,
    }
    this_run_range = snap["range"]
    snap_path = (snap_dir or SNAPSHOT_DIR) / f"{run_date}.json"
    if snap_path.exists():
        snap = merge_same_day(json.loads(snap_path.read_text(encoding="utf-8")), snap)
    if not dry_run:
        snap_path.parent.mkdir(parents=True, exist_ok=True)
        snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "source": SOURCE_NAME, "register": REGISTER, "ok": True, "dry_run": dry_run,
        "range": this_run_range, "read": len(res.pages), "holes": res.holes, "holes_resolved": holes_resolved,
        "interior_missing": res.interior_missing, "errors": res.errors, "unparsed": unparsed,
        "counts": counts, "events": events, "new_events": new_events, "applied": applied,
        "candidates": cands, "high_water_mark": snap["high_water_mark"],
        "snapshot": _display_path(snap_path),
        # --- the keys run_all._aux_summaries joins on. Every row carries the SHORT key. ---
        "sources_ok": [{"source": SOURCE_NAME, "key": key, "register": REGISTER, "found": len(res.pages)}],
        "sources_failed": [],
        "created": [dict(c, source=key) for c in applied["created"]],
        "rejected": [dict(r, source=key) for r in applied["rejected"]],
    }


# ---------------------------------------------------------------------------
# Reporting / CLI
# ---------------------------------------------------------------------------

def _line(ev: dict) -> str:
    t = ev["type"]
    if t == "licence_commenced":
        return (f"  [{ev['id']}] COMMENCED  {ev['firm']}  ({'+'.join(ev['activities']) or '?'})  "
                f"licence {ev['licence_date'] or 'not stated'} -> announced {ev['announced']}")
    if t in REMOVAL_TYPES:
        return f"  [{ev['id']}] {t.split('_')[1].upper():<10} {ev['firm']}  announced {ev['announced']}"
    if t == "fintech_permit":
        return f"  [{ev['id']}] FINTECH {ev['action']} (not a licence)  {ev['firm']}  {ev['announced']}"
    if t == "fund_approved":
        return f"  [{ev['id']}] FUND  manager={ev['manager'] or 'UNPARSED'}  fund={ev['fund']}  {ev['announced']}"
    return f"  [{ev['id']}] {t}  {ev['former_name']} -> {ev['firm']}  {ev['announced']}"


def format_report(rep: dict, types: Optional[set] = None) -> str:
    if not rep["ok"]:
        f = rep["sources_failed"][0]
        return (f"[{REGISTER}] FAILED - {f['source']}\n  WARNING: {f['error']}\n"
                f"  No snapshot written. This is NOT a quiet day - the source could not be read.")
    r = rep["range"]
    L = [f"[{REGISTER}] {rep['source']}",
         f"  ids {r['first_id']}-{r['last_id']} ({r['plan']}): {rep['read']} announcements read, "
         f"high-water mark {rep['high_water_mark']}"]
    L.append("  counts: " + ", ".join(f"{k}={v}" for k, v in rep["counts"].items() if v))
    if rep["holes"]:
        L.append(f"  holes (HTTP 401, unpublished/withdrawn - recorded, re-probed next run): {rep['holes']}")
    if rep["holes_resolved"]:
        L.append(f"  holes that now resolve to a page: {rep['holes_resolved']}")
    if rep["interior_missing"] or rep["errors"]:
        L.append(f"  WARNING unexplained gaps within the guard's tolerance - missing {rep['interior_missing']}, "
                 f"errors {[e['id'] for e in rep['errors']]}; they are re-probed next run")
    shown = [e for e in rep["new_events"] if not types or e["type"] in types]
    L.append(f"  {len(rep['new_events'])} new event(s)" + (f", showing {len(shown)} of type {sorted(types)}" if types else ""))
    for ev in shown:
        L.append(_line(ev))
    a = rep.get("applied") or {}
    for c in a.get("created", []):
        L.append(f"  + CREATED {c['name']} [{c['slug']}] score={c['score']} licence={c['licence_date']} announced={c['announced']}")
    for u in a.get("updated", []):
        L.append(f"  ~ updated {u['name']} [{u['slug']}]")
    for f in a.get("flagged", []):
        L.append(f"  ! {f['type']}: {f['name']} -> {f['action']}" + (f" [{f['slug']}]" if f["slug"] else ""))
    for x in a.get("rejected", []):
        L.append(f"  = not created {x['name']} - {x['reason']}")
    if a.get("stale"):
        L.append(f"  ({len(a['stale'])} commencement(s) announced more than {PROPOSE_WINDOW_DAYS} days ago: "
                 f"in the snapshot only, CRM untouched)")
    for k, c in (rep.get("candidates") or {}).items():
        L.append(f"  candidates/{k}: {c['new']} new, {c['already_seen']} seen before")
    L.append(f"  snapshot: {rep['snapshot']}" + ("  (DRY RUN - nothing written)" if rep["dry_run"] else ""))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", help="YYYY-MM-DD: start at the first announcement on/after this date, "
                                    "and only report events announced on/after it")
    ap.add_argument("--from-id", type=int, help="first announcement id to read")
    ap.add_argument("--to-id", type=int, help="last id to read (default: until the archive ends)")
    ap.add_argument("--full", action="store_true",
                    help="ignore the high-water mark and re-walk the range (everything not already in "
                         "an earlier snapshot is treated as new)")
    ap.add_argument("--type", action="append", choices=EVENT_TYPES,
                    help="show only this event type (repeatable). Display filter only: the snapshot, "
                         "CRM and candidate steps always see every type")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of text")
    ap.add_argument("--dry-run", action="store_true", help="read and report; write no snapshot, no CRM, no candidates")
    args = ap.parse_args(argv)

    if args.since:
        try:
            datetime.strptime(args.since, "%Y-%m-%d")
        except ValueError:
            ap.error("--since must be YYYY-MM-DD")

    rep = run(dry_run=args.dry_run, from_id=args.from_id, to_id=args.to_id, since=args.since, full=args.full)
    types = set(args.type) if args.type else None
    if args.since and rep["ok"]:
        rep["new_events"] = [e for e in rep["new_events"] if e["announced"] >= args.since]
    if args.json:
        out = dict(rep)
        if types:
            out["new_events"] = [e for e in rep["new_events"] if e["type"] in types]
            out["events"] = [e for e in rep["events"] if e["type"] in types]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(format_report(rep, types))
    if not rep["ok"]:
        print(f"{REGISTER}: source FAILED.", file=sys.stderr)
        return 1
    return 0


CONNECTOR = None  # not a register Connector: run_all lists this under AUX_MODULES

if __name__ == "__main__":
    raise SystemExit(main())
