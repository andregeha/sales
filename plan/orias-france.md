# ORIAS (France) — a lookup instrument, not an enumeration source

> Probed live 2026-09-25, **re-probed and substantially corrected 2026-09-28**.
> Read this before anyone tries again — including the section on what the 2026-09-25 probe got wrong.

## Why we want it

French **MFOs and wealth advisers register as *conseillers en investissements financiers* (CIF)**,
not as sociétés de gestion, so they are invisible to the AMF list that gives us 666 French firms.
France is our largest market and `France × family_office` is fed only by SIRENE candidates, where
NAF 64.20Z is *every holding company in France*. ORIAS is the register that speaks to that gap.

Crucially, **every ORIAS row carries a SIREN** — the exact join key our French records and our
SIRENE candidates already hold. That is what makes it useful even though it cannot be enumerated.

## ⚠ Correcting the 2026-09-25 conclusion

The previous version of this file concluded ORIAS was "reachable, not readable" — that every search
merely filtered a single cached page of 20. **That was wrong, and it was our bug, not theirs.**

Two mistakes produced it:

1. **`etatInscrit` takes `INSCRIT`, not `true`.** With `true` the register silently under-returns.
   The same `denominationSociale=PATRIMOINE` query returns **2 rows** with `true` and **22 rows**
   with `INSCRIT`. Every number in the old evidence table was measured through this bug.
2. **`SYNCHRONIZER_TOKEN` is single-use.** Reusing a session makes the server return **HTTP 500 for
   every subsequent request** — including queries that succeeded moments before. On 2026-09-28 this
   sent me down a long false trail: I concluded in turn that the register 500s on category+name,
   then that it 500s on multi-word terms, then that ORIAS was down. A clean `CookieJar` per query
   returned HTTP 200 and 22 rows immediately. The site was healthy the entire time.

The lesson worth keeping: **an error we caused looks exactly like a source that is broken**, and the
cheap way to tell them apart is a clean session from outside the tool you have been hammering.

## The protocol, as measured

One clean session per query. Two requests:

1. `GET /home/showAdvancedSearch` → scrape `SYNCHRONIZER_TOKEN` and `SYNCHRONIZER_URI`.
2. `POST /home/resultAdvancedSearch`, form-encoded, `Referer` set:

```
SYNCHRONIZER_TOKEN=<fresh>&SYNCHRONIZER_URI=/home/showAdvancedSearch&etatInscrit=INSCRIT&sireen=508506839
```

Search fields (exact names, off the live form): `sireen` (SIREN — **the reliable one**),
`denominationSociale`, `numeroImmatriculation`, `nom`, `prenom`, `nomContact`, `prenomContact`,
`denominationMandant`, `sirenMandant`, `ville`, `pays`. State: `etatInscrit=INSCRIT`,
`etatRadie=RADIE`. Category: `categorieIfinance=CIF|ALPSI`.

### Two parsing traps

- **Two result panes.** `id="inters"` is the French register — ours. `id="notifs"` is EU passporting
  (foreign firms notifying into France: status `ACCEPTE`, no SIREN) — **not ours**. Parsing the
  whole document mixes Luxembourg `IAS` rows into French results.
- **The category cell is structured.** One `<div>` per registration: an `<a>` whose text is the code
  and whose `title` is the French long name, plus an optional red `SUPPRIMÉ` span. Flattened to text
  it becomes an unusable jumble. A firm may hold the same code **twice — once withdrawn, once
  active** (re-registration); a code is active if *any* of its divs lacks `SUPPRIMÉ`.
  SIREN 508 506 839 (FILIGRANE PATRIMOINE) is exactly this case.

## Why it still cannot be enumerated

All measured 2026-09-28:

- **No bulk export.** `data.gouv.fr` API search for "orias" → **0 datasets**. No download link
  anywhere in the site navigation.
- **Category alone does not enumerate.** `categorieIfinance=CIF` with no name returns **21**
  results. France's CIF population is in the thousands.
- **Pagination is not reachable.** The page defines `goToPage(formId, page)`, which sets a hidden
  `paginateTargetPage_<formId>` field. Posting `paginateTargetPage_theForm=0|1|2` returns a
  byte-identical page one, three times over.
- **Broad queries are refused**, with `"Le résultat de votre recherche est trop volumineux."`
  ⚠ That string is a *refused query*, never an empty result, and must never be reported as
  "this firm is not registered".
- **Name-sweeping for the segment does not work.** `denominationSociale=FAMILY OFFICE` returns
  **0** French registrations. French family offices are not named "family office".

## So what we built

`tools/connectors/orias_france.py` — a **lookup and corroboration** instrument, deliberately not a
`Connector` subclass, because it creates nothing:

- `lookup(siren=…|name=…)` → the firm's registrations, each code with its active/withdrawn state.
- `--corroborate` — walk French firms we already hold that carry a SIREN, look each up, cache to
  `crm/candidates/orias-cache.json`, and report how many carry an **active CIF**.

The point is not to add French firms. It is to tell a real financial-advice firm apart from a
holding company inside the SIRENE noise we already have — using the register that, in France, only
the real ones are on.

**It writes no candidates, mutates no records and changes no score.** It produces evidence; what to
do with the evidence is a human call, and a separate one.
