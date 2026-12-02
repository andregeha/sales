# Saudi Arabia — every new prospect since 1 January 2025

Compiled 2026-12-02. Sources are the CMA's own announcements and register; nothing here is inferred.

---

## The answer in four numbers

| | |
|---|---|
| Saudi firms that **started trading** between 2025-01-01 and today | **64** |
| Of those, firms that **run portfolios** (Managing Investments or MIOF) and are **not** a global branch | **31** |
| Of those, firms that started trading **in 2026** — still standing up operations | **11** |
| Firms in that set of 31 that publish **an email or a phone number** | **0** |

The last line is the one that decides what happens next. We can now name the right 31 firms in
Saudi Arabia with dated evidence. We cannot write to any of them.

---

## First, a correction that changes how we read Saudi

We were reading the wrong date, and it would have produced a wrong answer to this question.

The CMA register publishes a column we store as `licence_date`. **It is not a licence date.** It is
the date the CMA last *touched the entry*, and it moves:

| Firm | Our September snapshot | Register today |
|---|---|---|
| Azimut MENA | 2026-09-02 | 2026-11-22 |
| WBL capital | 2026-09-16 | 2026-11-25 |

Answering from that field would have given "30 firms licensed since 2025", which is really
"30 entries edited since 2025" — a different set, and mostly the wrong firms.

**What the CMA actually states, in its announcements, is two dates, and they are far apart:**

- the **licence date** — the Board resolution authorising the firm;
- the **commencement date** — when the CMA confirms the firm has met its requirements and started.

The gap is routinely 3 to 12 months. Digital Two was licensed on **2023-07-31** and only commenced on
**2026-10-01** — three years dormant. Wazan Al Nomu: licensed 2025-01-07, commenced 2026-09-06.

**Commencement is the date that matters to us.** A licensed firm that has not started has no
operations, no book and no reason to buy a system. A firm that has just commenced is standing up its
operations now and has nothing to displace. That is the moment to arrive.

Everything below is ordered by **commencement**.

---

## How this was found — and why it is now repeatable

The register page ships only the ~36 most-recently-updated of 242 firms, so it cannot answer a
historical question at all. Our current slice reaches back only to 2026-07-22; the 18 months before
that were invisible.

The CMA also publishes every licensing event as a numbered announcement at a stable URL
(`.../Pages/CMA_N_<id>.aspx`), with sequential ids. We walked **every id from 3695 (11 Dec 2024) to
4170 (1 Dec 2026)** — 476 pages — and parsed the 78 licensing notices among them. That is a complete
read of the English announcements feed for the window, not a sample.

**Cross-check against the CMA's own figure:** its 2025 annual report says it issued 32 licences to
new capital market institutions in 2025. We count 29 firms with a 2025 licence date. The ~3-firm
difference is probably definitional (licences vs firms) and partly the ten ids that returned HTTP 401.
Close enough to trust the method, not close enough to call it exhaustive.

This is being built into a standing connector (`cma_news.py`) so it runs with everything else and we
never have to do it by hand again.

---

## Tier 1 — commenced in 2026, runs portfolios, independent

These are the eleven strongest names in Saudi Arabia right now. Each is live, each manages money, none
has a global parent supplying its infrastructure, and each is new enough to still be choosing systems.

| Commenced | Licensed | Firm | Licensed for | What we know | Contact route |
|---|---|---|---|---|---|
| 2026-11-25 | 2026-09-16 | **WBL capital** | MIOF + Arranging | Nothing. No web presence found at all. | none |
| 2026-10-05 | 2026-04-27 | **EQCM** | MI | Nothing. Licensed and commenced within six months, which is fast. | none |
| 2026-10-01 | 2023-07-31 | **Digital Two Financial** | MI | Dormant three years, then started. A firm standing up operations from zero. | none |
| 2026-08-24 | 2025-10-13 | **Tanami Capital Investment** | MI | Digital private-markets platform (PE, private credit, real estate, infrastructure), Bahrain HQ, expanded into KSA. Raised funding Sep 2026 to enter Qatar. | none published |
| 2026-08-19 | 2026-02-01 | **Nosooh Financial** | MI | One third-party piece claims the MI arm is inactive. Commentary, not official — verify. | none |
| 2026-06-24 | 2025-12-22 | **Saaf Capital** | MIOF + Advising + Arranging | Added Arranging Aug 2026, so it is expanding its permissions. | none |
| 2026-05-05 | 2025-09-09 | **MIZA Capital** | MI + Advising | Nothing. | none |
| 2026-04-07 | 2025-03-10 | **Sadin Investments** | MI + Advising | Added Advising with a second licence (2026-07-07, commenced 2026-10-05). | none |
| 2026-02-25 | 2022-05-11 | **Investors Capital** | MI | Licensed 2022, commenced 2026. Nearly four years dormant. | none |
| 2026-02-09 | 2025-05-05 | **Rikaz Alwataniya Finance** | MIOF | Nothing. | none |
| 2026-01-19 | 2024-11-04 | **Jawan Capital** | MI | Nothing. | none |

**Named people across all eleven: Dr Nawaf Almaskati, CEO of Tanami's Saudi arm.** That is the entire
list. No published email or phone for any of them.

**Why now, in one line:** every one of these started trading inside the last eleven months. A firm that
has just commenced has an operations problem it has not solved yet and no incumbent to displace.

---

## Tier 2 — commenced in 2025, runs portfolios, independent

Live for a year or more. Weaker on timing — they have made their first system choices — but they are
real managers, and the set is worth working once Tier 1 is exhausted.

| Commenced | Firm | Licensed for | Note |
|---|---|---|---|
| 2025-12-31 | Alfanar United Capital | MI | Merchant-family name. Worth checking whether this is the Alfanar group's investment arm. |
| 2025-12-18 | Drahim App Investment | MI | Name suggests a consumer app — check the model before assuming a portfolio book. |
| 2025-11-20 | Lesha Capital | MIOF + Advising | MIOF added after the original Advising licence. |
| 2025-11-20 | Musharaka Alsafaqat Lilistithmar | MI + Advising | Advising added Nov 2026. |
| 2025-11-13 | Oud Capital | MIOF + Advising | Licensed 2023, commenced 2025. |
| 2025-10-26 | Hala Eastern Capital | MI | |
| 2025-10-01 | Najm Almarzam for Investment | MI + Advising | Advising commenced Aug 2026. |
| 2025-09-22 | Sadara Capital | MIOF | |
| 2025-09-22 | Abyan Capital | MI + Dealing + Custody | Dealing and custody too, so a fuller operation. |
| 2025-09-18 | Growth Catalyst Investment | MI | |
| 2025-08-27 | Merak Capital | MIOF + Arranging | Riyadh tech-focused manager (VC, PE, public equity). CEO and founding partner **Abdullah Altamami**; founding partners **Othman Alhokail** and **Abdulrahman Bin Mutrib** (chairman). |
| 2025-08-27 | Itmam Invest | MI + Advising + Arranging | |
| 2025-08-04 | Razeen Financial | MI | |
| 2025-07-08 | Sukuk Capital | MIOF + Arranging + Custody | SME sukuk platform. CEO and founder **Abdulaziz Alsayyari**. MIOF added 2026-05-21, commenced 2026-11-01 — so the portfolio business is actually brand new. |
| 2025-06-04 | Aditum Capital | MIOF | |
| 2025-05-25 | Asas Gulf Capital | MI + Advising + Arranging | |
| 2025-05-08 | Hamah Capital | MIOF + Advising + Arranging | Full permission set, built out across three commencements in 2025. |
| 2025-05-04 | Nama Ventures Capital | MI | |
| 2025-03-25 | Delta Alreadh Capital | MI + Advising | |
| 2025-02-26 | Forsah Capital | MIOF | |
| 2025-02-10 | Erad Partners Capital | MI | |

**Sukuk Capital is arguably a Tier 1 firm in disguise** — its MIOF permission only commenced on
2026-11-01, three weeks ago. The fund business is new even though the firm is not.

---

## Tier 3 — global branches. Named, and ruled out

These all run portfolios and all commenced in the window, so they will keep surfacing in any
activity-based scan. They are **not prospects**: each sits on a parent's global platform, and the
system decision is not made in Riyadh.

Azimut MENA · Standard Chartered Capital Saudi · Brookfield Arabia · Neuberger Berman Saudi ·
StepStone Group Capital · Arqaam Capital Financial · State Street Saudi · Barclays Capital Saudi ·
Evercore Arabia · General Atlantic Middle East · Union Bancaire Privée KSA · BNY Mellon Saudi

Keeping them written down here is the point — so we stop re-researching them every quarter.

---

## Tier 4 — licensed, but not buyers

Advising, Arranging or Dealing only. No portfolio management, so no platform to sell.

Tarmeez Capital · JYAD Partners · Alternative Capital · Khwarizmi Capital · Wazan Al Nomu ·
Alawa Alnomu · Core Capital · Joa Capital · Vault Saudi · Cadaa Investment · Osool & Bakheet ·
BIM Capital · Rushd Capital · Asbar Alosool · Ezdihar Partners · Dinar Investment · Two Atoms ·
Mahlan Financial Consultancy · Badwa Capital · TAM Capital · Sharaka Capital

Three of these are worth a watch rather than a write-off, because they are platforms that may add a
portfolio permission the way Sukuk Capital just did:

- **Tarmeez Capital** — Sharia-compliant digital sukuk and debt platform, over SAR 2bn arranged.
  Founder and CEO **Nasser Al-Saadoun**. stc's Tali Ventures invested Jul 2025. MI commenced 2026-11-16.
- **Vault Saudi** — wealth-tech platform, launched in KSA May 2026. GM **Abdulrahman AlSudairy**;
  co-founders **Sami Abdul Hadi** and **Bilal Abou-Diab**. Site: vaultwealth.com/en-sa.
  ⚠ Vault's own release says its licence is Advising only. The register shows Managing Investments
  as not commenced. Our record should say Advising.
- **Khwarizmi Capital** — manages Khwarizmi Venture Capital Fund II. Parent founding partner
  **Ibrahim Almojel**.

---

## Licences lost — five firms to stop chasing

The same feed reports removals, which no register snapshot would have told us:

| Date | Firm | What happened |
|---|---|---|
| 2026-12-01 | Asela Wealth Capital | Licence cancelled |
| 2025-12-30 | Asyaf Investment | Restrictions imposed |
| 2025-08-19 | Edraj Capital | Licence cancelled |
| 2025-06-03 | East Bridge Capital | Licence cancelled, at the firm's own request |
| 2025-05-04 | Mekyal Financial Technologies | Licence suspended, fintech permission cancelled |

---

## The unlicensed side — thin, and I am reporting it as thin

Single and multi-family offices, merchant-family investment arms, awqaf and endowments, PIF vehicles.

**Not one entity met the bar of a dated, sourced event since 2025-01-01.** Searches across the obvious
families — Olayan, Alturki, Al Muhaidib, Zamil, Alfanar, Abdul Latif Jameel, Rawabi, Nesma,
Almajdouie, Al Rashid, Alissa, Jomaih — produced no incorporation, no restructuring and no
CIO or Head of Investments hire that we could date and source.

What did turn up, and what it is worth:

- **Awqaf Investments** (the General Authority for Awqaf's investment arm) genuinely runs portfolios
  and began distributing FY2025 profits on 2026-04-22, with cumulative investment profits around
  SAR 1.58bn. But it is long-established, not new. As a government body it is more likely to buy
  through **Etimad tenders** than through cold outreach — which puts it on the RFP radar, not this list.
- **Dalio Family Office, Riyadh** — a reported plan, sourced to unnamed sources. Not an entity.
- Two family offices, **AlMajed** and **AlMisfer**, appear in a startup-funding alliance led by
  Yaser AlGhamdi of Waad Investment. Search snippet only; not verified.

**There is no Saudi family-office licence or registration regime** to read. Three searches found none.
The nearest things — the national investor register under the Investment Law's implementing
regulations (Sep 2025) and the UBO disclosure rules (effective 2025-04-03) — are not family-office
instruments, and we do not know whether either is publicly queryable.

**This is a genuine coverage hole, not a weak search.** Saudi family offices publish almost nothing:
no people, no AUM, no contacts. The aggregator figures circulating ("75+ family offices",
"USD 400–500bn") are marketing-grade and I would not put them in front of anyone.

---

## What this does not tell us

Said plainly, because each of these would change the answer:

1. **Licensed but not yet commenced firms are invisible here.** The CMA issues a notice only *after*
   commencement, so a firm licensed in H1 2026 that has not started appears nowhere. The register's
   "Has not commenced" flag is the only way to see them, and that flag looks stale — the register
   still flags Digital Two, Tarmeez and Barclays as not commenced although all three have
   commencement notices. The 12-month commencement rule means they all surface by mid-2027 anyway.
2. **Ten announcement ids returned HTTP 401** (3708, 3710, 3750, 3751, 3763, 3777, 3807, 3961, 4112,
   4157). Probably withdrawn, but one or two could be licensing notices. This is most of our gap
   against the CMA's own count of 32.
3. **The Arabic feed was not read.** It may carry Board decisions at the point of authorisation,
   which would give earlier sight of firms before they commence. Worth testing.
4. **No business descriptions for most of Tier 1.** For WBL, EQCM, Jawan, Rikaz, MIZA and Digital Two
   we have a name, a date and a permission — nothing more. No website was found for any of them.
5. **Several CMA pages carry Hijri/Gregorian dates that disagree** (Alfanar's notice prints 07/11/1447H
   against 05/05/2025G). Confirm a date against the original notice before quoting it to anyone.

---

## The real blocker, and what I would do about it

We can now name the right 31 Saudi firms with dated evidence. **We have one named person and zero
contact routes among the eleven that matter most.** Saudi reachability across the whole CRM is 20 of
220 records — 9%.

No register in any of our markets publishes an email; every address we hold was read off a firm's own
website, and most of these firms do not have one. That is not a gap research closes by trying harder.

Three options, and this is Andre's call:

1. **Commission firm-by-firm discovery** on the eleven Tier 1 names — agent time, finds websites and
   switchboards where they exist, finds nothing where the firm has no presence.
2. ~~Buy the data~~ — ruled out by Andre, 2026-12-02. No paid sources.
3. ~~LinkedIn Sales Navigator seat~~ — ruled out by Andre, 2026-12-02. No paid sources.
   people at firms this new. Note that we do not scrape LinkedIn; this would be Andre working it by hand.

Recommendation: (1) for the eleven Tier 1 firms first, because it is cheap and tells us how much of
the wall is real before we spend money on (2) or (3).

Outreach stays paused, per instruction, until the database is exhaustive.
