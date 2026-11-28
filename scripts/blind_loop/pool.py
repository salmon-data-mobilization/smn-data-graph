#!/usr/bin/env python3
"""Blind, pool and score blind-loop claims.

blind: merge every mapper's claims for one case with the coordinator's planted
items, strip identity and probabilities, shuffle with a seed taken from the
inputs, and write the grader-facing items.json and fitness.json plus a
coordinator-only key.json that maps neutral IDs back to their sources.

score: read the keys, the graders' labels and pre-keys, and write metrics.
Agreement (Fleiss kappa, raw agreement, Gwet's AC1 and specific agreement on
'not true') is computed on natural items only. Planted items give each
grader's sensitivity on negatives (false or unsupported), exact labels and
specificity, also by mutation type, and are never pooled with natural items.
Per mapper: precision, unsupported and overclaim rates, majority verdict by
basis tag, and a Brier score and AUC of p against grader flags (descriptive:
they compare p with AI votes, not with truth). Also each grader's leniency
toward its own family, on contested items only; fitness grades collapsed to
defensible or incorrect; each mapper's fitness choice against the graders'
sealed pre-key majority; and recall of each grader's pre-key facts. Two
queues for people: contested critical items plus a seeded audit sample of
unanimous accepts, for an assessment scientist; and the mappers' custodian
questions, grouped by cell and routed through a hand-kept authority table to
whoever holds the cell.

Stated estimates (protocol section 4): a mapper's claims.json may carry `estimates`, [{"slot", "unfit",
"facets", "value", "bound", "units", "uncertainty", "inputs" (figure IDs), "adjustment"}]. blind carries them into
fitness.json, blinded like the fitness sets (the legacy `fitness` path is unchanged). A grader's pre-key may carry
`estimates` in the same shape, and its labels `estimate_grades` [{"slot", "set_id", "grade"}]. score then adds
`estimates_vs_prekey`: per mapper and slot, each facet's agreement (equal after lower-casing and stripping, or
both empty), value agreement within a relative tolerance (--tolerance, default 0.01), and unfit agreement, all as
counts with denominators; and `estimate_grades`. Rounds with no estimates score exactly as before.

With --sheets, score also writes draft sheets: one per custodian route, capped
at five questions, each with an internal cover note, and one per case for an
assessment scientist. A route whose data involve an Indigenous organisation
with no named relationship is written under held/. --edits applies a reviewed
list of drops, replacements and priorities to custodian questions.
Control bank: `bank-add BANK PLANTED PLANT_CHECK PACKET_MANIFEST` adds the planted items whose verifier agreed with
the label and found every quote exact, each with the SHA-256 of every document it cites. `controls BANK
PACKET_MANIFEST CASE --seed S --out OUT` picks one negative and one true entry whose cited documents are all in the
packet (matched by SHA-256, the evidence's doc IDs rewritten to the packet's), repeatably from the seed, and
writes them in the planted-items format that `blind --planted` reads. If the bank has no fit it writes what fits
(an empty list if nothing does) and exits 3: fresh controls are needed.

Outside-reference tests (protocol section 7). `reference g2 TARGETS ROUND`: TARGETS is [{"target_id", "slot",
"value", "tolerance" (relative), "source", "locator"}] (and an optional "case_id"). For each mapper's and each
pre-key's estimate in that slot the status is reproduced (within tolerance), cited_discrepancy (outside it, with a
non-empty `discrepancy_note` on the estimate), silent_mismatch, or missing (no estimate, unfit, or no value),
with counts per role and per target. With --annotate a target in dispute is also annotated (changing no class, count
or denominator): `consensus_against_target` when every role has a value, all within the target's tolerance of each
other, none within it of the target; `target_internal_inconsistency` when the target carries a `consistency` check
(a printed share, or a row or column total, recomputed from other targets' printed values) that fails. Consensus
never exempts a cell. `reference g7 DWC_DIR`: generic Darwin Core checks on event.txt, occurrence.txt
and extendedmeasurementorfact.txt (tab or comma separated): unique eventID, every parentEventID and occurrence
eventID exists, events with no occurrence counted and reported (zero-catch hauls are kept, not an error),
individualCount >= 0, eMoF values inside physical bounds for latitude, longitude, depth, temperature, salinity
and probability types, and per-occurrence probability sums <= 1.0001. Each violation is listed with its row.
Both write JSON to stdout, or to --out.

Facet bridge (protocol section 4): `facets ROUND_DIR [--frozen-commit H] [--out F]` reads the round's sealed mapper
and pre-key estimates and compares each facet by the old rule (exact text) and by the frozen crosswalk in facets.py,
with crosswalk coverage; it records the crosswalk's git blob hash and the commit that froze it.

Stated-estimate bridge (protocol section 4, round 3): `bridge-r3 ROUND_DIR [--tolerance T] [--out F]` reports, for each
sealed fitness decision, the old category against the pre-key majority and whether the decision's own conditions state
a value (a few explicit patterns: "S = 1,329", "Use 333 once", "to get 10,903"). Decisions with no stated value are
counted apart and never imputed; where two roles both state one it reports agreement within the tolerance.

Exit codes: 0 written, 2 missing or malformed input, 3 the bank could not supply both controls.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import re
import sys

VERDICTS = ("true", "false", "unsupported")
ITEM_FIELDS = ("statement", "kind", "evidence", "basis", "critical", "materiality")
USES = ("trend", "stock_recruit", "regional_sum")
DEFENSIBLE = {"correct": "defensible", "acceptable": "defensible", "defensible": "defensible", "incorrect": "incorrect"}
USABLE = {"fit": "usable", "fit_with_adjustment": "usable", "unfit": "unfit", "abstain": "abstain"}
FACETS = ("unit_of_analysis", "life_stage", "age_class", "origin", "sex", "year_basis", "spatial_support",
          "temporal_window", "estimate_type", "statistical_modifier", "remainder")
ESTIMATE_FIELDS = ("slot", "unfit", "facets", "value", "bound", "units", "uncertainty", "adjustment")
TOLERANCE = 0.01
AUDIT_PER_CASE = 3
# Candidates only: a person confirms each organisation in the authority table. Word boundaries keep
# "National Marine Fisheries Service" out.
INDIGENOUS = re.compile(r"\b(tribes?|tribal|nations?|indian|band|inter-?tribal|confederated|native|critfc|nwifc)\b", re.I)
ERRATA = re.compile(r"transpos|as printed|misprint|typo", re.I)


def family(model: str) -> str:
    return model.split("/", 1)[0].replace("antigravity", "google")


def blind_estimate(e: dict, figures: dict[str, dict]) -> dict:
    """A stated estimate without its claim links: its inputs become the cited figures, keeping their figure IDs so
    that the adjustment (arithmetic on input values) can still be read."""
    out = {k: e.get(k) for k in ESTIMATE_FIELDS}
    out["figures"] = [{k: figures[f].get(k) for k in ("figure_id", "doc_id", "page", "value", "unit", "quantity")}
                      for f in e.get("inputs") or [] if f in figures]
    return out


def blind(case: str, mappers: dict[str, Path], planted: Path | None, out: Path, keydir: Path) -> None:
    raw = b"".join(p.read_bytes() for p in mappers.values()) + (planted.read_bytes() if planted else b"")
    rng = random.Random(int(hashlib.sha256(raw + case.encode()).hexdigest()[:16], 16))
    items, sets, key = [], [], {"case_id": case, "items": {}, "sets": {}}
    for model, path in mappers.items():
        sub = json.loads(path.read_text())
        figures = {f["figure_id"]: f for f in sub.get("figures", [])}
        for c in sub.get("claims", []):
            items.append(({f: c.get(f) for f in ITEM_FIELDS},
                          {"source": "mapper", "model": model, "claim_id": c.get("claim_id"), "p": c.get("p")}))
        fit = {}
        for use, v in sub.get("fitness", {}).items():
            v = dict(v)
            v["figures"] = [{k: figures[f].get(k) for k in ("doc_id", "page", "value", "unit", "quantity")}
                            for f in v.pop("figure_ids", []) if f in figures]
            v.pop("claim_ids", None)
            fit[use] = v
        if sub.get("estimates"):
            fit["estimates"] = [blind_estimate(e, figures) for e in sub["estimates"]]
        sets.append((fit, model))
    for pl in json.loads(planted.read_text()) if planted else []:
        items.append(({f: pl.get(f) for f in ITEM_FIELDS},
                      {"source": "planted", "truth": pl["truth"], "mutation": pl.get("mutation")}))
    rng.shuffle(items)
    rng.shuffle(sets)
    ids = rng.sample(range(1000, 10000), len(items))
    pooled = []
    for n, (item, src) in zip(ids, items):
        iid = f"I{n}"
        pooled.append({"item_id": iid, **item})
        key["items"][iid] = src
    letters = "ABCDEFGH"
    anon = []
    for i, (fit, model) in enumerate(sets):
        anon.append({"set_id": f"V{letters[i]}", **fit})
        key["sets"][f"V{letters[i]}"] = model
    out.mkdir(parents=True, exist_ok=True)
    keydir.mkdir(parents=True, exist_ok=True)
    (out / "items.json").write_text(json.dumps({"case_id": case, "items": pooled}, indent=1, ensure_ascii=False))
    (out / "fitness.json").write_text(json.dumps({"case_id": case, "sets": anon}, indent=1, ensure_ascii=False))
    (keydir / f"{case}.key.json").write_text(json.dumps(key, indent=1))


def fleiss(rows: list[list[str]], cats=VERDICTS) -> float | None:
    rows = [r for r in rows if len(r) >= 2 and len(r) == len(rows[0])]
    if not rows:
        return None
    n = len(rows[0])
    p_j = Counter()
    P = 0.0
    for r in rows:
        c = Counter(r)
        p_j.update(c)
        P += (sum(v * v for v in c.values()) - n) / (n * (n - 1))
    P /= len(rows)
    total = len(rows) * n
    Pe = sum((p_j[k] / total) ** 2 for k in cats)
    return None if Pe == 1 else round((P - Pe) / (1 - Pe), 3)


def agreement(rows: list[list[str]], cats=VERDICTS) -> dict:
    """Agreement on items every grader labelled: Fleiss kappa, raw pairwise agreement, Gwet's AC1 (stable when
    nearly every vote is 'true'), and specific agreement on 'not true': when one grader flags an item, how often
    another does too."""
    rows = [r for r in rows if len(r) >= 2 and len(r) == len(rows[0])]
    if not rows:
        return {"items": 0}
    n = len(rows[0])
    pairs = [(a, b) for a in range(n) for b in range(a + 1, n)]
    raw = sum(r[a] == r[b] for r in rows for a, b in pairs) / (len(rows) * len(pairs))
    share = Counter(x for r in rows for x in r)
    pe = sum(share[c] / (len(rows) * n) * (1 - share[c] / (len(rows) * n)) for c in cats) / (len(cats) - 1)
    both = sum(r[a] != "true" and r[b] != "true" for r in rows for a, b in pairs)
    one = sum((r[a] != "true") != (r[b] != "true") for r in rows for a, b in pairs)
    flags = [sum(v != "true" for v in r) for r in rows]
    return {"items": len(rows), "fleiss_kappa": fleiss(rows, cats), "raw_agreement": round(raw, 3),
            "ac1": round((raw - pe) / (1 - pe), 3) if pe < 1 else None,
            "specific_agreement_not_true": round(2 * both / (2 * both + one), 3) if both + one else None,
            "flagged_by_at_least": {str(k): sum(f >= k for f in flags) for k in range(1, n + 1)}}


def agency(publisher: str | None) -> str:
    """Fallback route when the authority table has no entry: the agency, without division or programme."""
    return (publisher or "").split(" (")[0].split(",")[0].strip() or "unknown"


def route(case: str, doc: dict, authority: dict) -> str:
    """Who holds a cell: the case's estimators if the table names them, else the publisher's route, else its agency."""
    return (authority.get("route_by_case", {}).get(case)
            or authority.get("route_by_publisher", {}).get(doc.get("publisher"))
            or agency(doc.get("publisher")))


def qid(case: str, text: str) -> str:
    """A stable ID for a custodian question, so that reviewed edits survive re-scoring."""
    return "Q" + hashlib.sha256(f"{case}|{text}".encode()).hexdigest()[:6]


def auc_low_p(pairs: list[tuple[float, bool]]) -> float | None:
    """Chance that a flagged item has a lower p than an unflagged one; ties count half."""
    pos, neg = [p for p, f in pairs if f], [p for p, f in pairs if not f]
    if not pos or not neg:
        return None
    return round(sum((a < b) + 0.5 * (a == b) for a in pos for b in neg) / (len(pos) * len(neg)), 3)


def holds(orgs, authority: dict) -> list[str]:
    """Organisations that put an item on hold: listed in the authority table, or a keyword candidate."""
    known = set(authority.get("indigenous_organisations", [])) | set(authority.get("includes_indigenous_members", []))
    return sorted({o for o in orgs if o in known or INDIGENOUS.search(o)})


def majority(labels: list[str]) -> str | None:
    top, n = Counter(labels).most_common(1)[0]
    return top if n * 2 > len(labels) else None


def rate(num: int, den: int) -> dict:
    return {"n": num, "of": den, "rate": round(num / den, 3) if den else None}


def mean(xs: list[float]) -> dict:
    return {"items": len(xs), "mean": round(sum(xs) / len(xs), 3) if xs else None}


def text_key(x) -> str:
    return "" if x is None else str(x).strip().lower()


def number(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def close(a: float, b: float, tolerance: float) -> bool:
    """Within a relative tolerance of the reference b (exactly equal when b is 0)."""
    return abs(a - b) <= tolerance * abs(b)


def value_agrees(a: dict, b: dict, tolerance: float) -> bool:
    """Values agree when both are within the relative tolerance; a value agrees with a bound that contains it
    (allowing the tolerance at each end); two bounds agree when both ends do."""
    (va, vb), (ba, bb) = (number(a.get("value")), number(b.get("value"))), (a.get("bound"), b.get("bound"))
    if va is not None and vb is not None:
        return close(va, vb, tolerance)
    for v, bound in ((va, bb), (vb, ba)):
        if v is not None and isinstance(bound, list) and len(bound) == 2 and all(number(x) is not None for x in bound):
            return bound[0] * (1 - tolerance) <= v <= bound[1] * (1 + tolerance)
    if all(isinstance(x, list) and len(x) == 2 and all(number(y) is not None for y in x) for x in (ba, bb)):
        return all(close(x, y, tolerance) for x, y in zip(ba, bb))
    return False


def compare_estimates(m: dict, g: dict, tolerance: float) -> dict:
    """One mapper estimate against one pre-key estimate of the same slot."""
    out = {"unfit": (m.get("unfit") is None) == (g.get("unfit") is None)}
    if m.get("unfit") is None and g.get("unfit") is None:
        mf, gf = m.get("facets") or {}, g.get("facets") or {}
        out["facets"] = {f: text_key(mf.get(f)) == text_key(gf.get(f)) for f in FACETS}
        out["value"] = value_agrees(m, g, tolerance)
        # the free-text remainder is reported but does not decide the whole-estimate match
        out["match"] = out["value"] and all(v for f, v in out["facets"].items() if f != "remainder")
    return out


def estimate_stats(pairs: list[dict], tolerance: float) -> dict:
    fit = [p for p in pairs if "value" in p]
    return {"pairs": len(pairs), "tolerance": tolerance,
            "unfit": rate(sum(p["unfit"] for p in pairs), len(pairs)),
            "value": rate(sum(p["value"] for p in fit), len(fit)),
            "facets": {f: rate(sum(p["facets"][f] for p in fit), len(fit)) for f in FACETS},
            "facets_and_value": rate(sum(p["match"] for p in fit), len(fit))}


def estimates_vs_prekey(round_dir: Path, keys: dict, graders: dict[str, str], tolerance: float) -> dict:
    """Per mapper and slot: whether each estimate agrees with each grader's pre-key estimate of the same slot, on
    unfit versus estimate, on each estimand facet and on the value (a facet-by-facet and value-by-value comparison,
    never a single fit category). Denominators are the mapper-by-grader pairs; facet and value agreement are counted
    only where both give an estimate rather than 'unfit'."""
    pairs = defaultdict(lambda: defaultdict(list))
    for case in keys:
        fp = round_dir / "pool" / case / "fitness.json"
        sets = json.loads(fp.read_text())["sets"] if fp.exists() else []
        for g in graders:
            p = round_dir / "grading" / g / f"{case}.prekey.json"
            theirs = json.loads(p.read_text()).get("estimates", []) if p.exists() else []
            for s in sets:
                for m in s.get("estimates", []):
                    for t in (t for t in theirs if text_key(t.get("slot")) == text_key(m.get("slot"))):
                        pairs[keys[case]["sets"][s["set_id"]]][text_key(m.get("slot"))].append(
                            compare_estimates(m, t, tolerance))
    return {model: {**estimate_stats([x for v in slots.values() for x in v], tolerance),
                    "by_slot": {slot: estimate_stats(v, tolerance) for slot, v in sorted(slots.items())}}
            for model, slots in sorted(pairs.items())}


def estimate_grade_summary(grades: dict, keys: dict) -> dict:
    """Per mapper: estimates whose grader majority is defensible, and those any grader called incorrect."""
    by_model = defaultdict(list)
    for (case, sid, _slot), by_g in sorted(grades.items()):
        by_model[keys[case]["sets"][sid]].append([DEFENSIBLE.get(v, v) for v in by_g.values()])
    return {m: {"decisions": len(c), "defensible": rate(sum(majority(x) == "defensible" for x in c), len(c)),
                "incorrect": rate(sum("incorrect" in x for x in c), len(c))} for m, c in by_model.items()}


def score(round_dir: Path, graders: dict[str, str], authority: dict | None = None,
          tolerance: float = TOLERANCE) -> dict:
    authority = authority or {}
    keys = {json.loads(p.read_text())["case_id"]: json.loads(p.read_text())
            for p in sorted((round_dir / "coordinator/keys").glob("*.key.json"))}
    labels = defaultdict(dict)  # (case, item) -> grader -> label dict
    fit_grades = defaultdict(dict)
    estimate_grades = defaultdict(dict)
    for g in graders:
        for case in keys:
            p = round_dir / "grading" / g / f"{case}.labels.json"
            if not p.exists():
                continue
            lab = json.loads(p.read_text())
            for it in lab.get("items", []):
                labels[(case, it["item_id"])][g] = it
            for fg in lab.get("fitness", []):
                fit_grades[(case, fg["set_id"], fg["use"])][g] = fg["grade"]
            for eg in lab.get("estimate_grades", []):
                estimate_grades[(case, eg["set_id"], text_key(eg["slot"]))][g] = eg["grade"]
    rows, case_rows = [], defaultdict(list)
    planted = {g: Counter() for g in graders}
    by_mutation = defaultdict(Counter)
    mapper = defaultdict(Counter)
    brier = defaultdict(list)
    p_flags = defaultdict(list)
    by_basis = defaultdict(Counter)
    lean = defaultdict(lambda: defaultdict(list))
    queue, unanimous = [], defaultdict(list)
    manifests = {c: {d["doc_id"]: d for d in json.loads((round_dir / "packet" / c / "manifest.json").read_text())["documents"]}
                 for c in keys if (round_dir / "packet" / c / "manifest.json").exists()}
    items_by_case = {c: {i["item_id"]: i for i in json.loads((round_dir / "pool" / c / "items.json").read_text())["items"]}
                     for c in keys}
    for (case, iid), by_g in sorted(labels.items()):
        src = keys[case]["items"][iid]
        verdicts = [by_g[g]["verdict"] for g in graders if g in by_g]
        maj = majority(verdicts)
        if src["source"] == "planted":
            negative = src["truth"] != "true"  # false or unsupported
            for g, lab in by_g.items():
                caught = lab["verdict"] != "true"
                planted[g]["negative_items" if negative else "true_items"] += 1
                if negative:
                    planted[g]["negative_caught"] += caught
                    planted[g]["negative_exact"] += lab["verdict"] == src["truth"]
                    by_mutation[src.get("mutation") or "unstated"]["labels"] += 1
                    by_mutation[src.get("mutation") or "unstated"]["caught"] += caught
                else:
                    planted[g]["true_accepted"] += not caught
            continue
        if len(verdicts) == len(graders):
            rows.append(verdicts)
            case_rows[case].append(verdicts)
        m = src["model"]
        item = items_by_case[case][iid]
        mapper[m]["items"] += 1
        mapper[m][f"majority_{maj or 'none'}"] += 1
        by_basis[m][f"{maj or 'none'}|{item.get('basis')}"] += 1
        basis_votes = [by_g[g].get("basis_correct") for g in by_g if by_g[g].get("basis_correct") is not None]
        if basis_votes and majority([str(v) for v in basis_votes]) == "False":
            mapper[m]["overclaim"] += 1
        contested = len(set(verdicts)) > 1
        if isinstance(src.get("p"), (int, float)):
            # an item with no majority counts as not true
            brier[m].append((src["p"] - (1.0 if maj == "true" else 0.0)) ** 2)
            p_flags[m].append((src["p"], any(v != "true" for v in verdicts)))
        if contested:
            for g, lab in by_g.items():
                others = [by_g[o]["verdict"] == "true" for o in by_g if o != g]
                if others:
                    lean[g][family(m) == family(graders[g])].append((lab["verdict"] == "true") - sum(others) / len(others))
        if not (item.get("critical") or any(by_g[g].get("critical") for g in by_g)):
            continue
        docs = [manifests.get(case, {}).get(e.get("doc_id"), {}) for e in item.get("evidence") or []]
        orgs = sorted({o for d in docs for o in d.get("collected_by") or []})
        entry = {"case_id": case, "item_id": iid, "statement": item["statement"],
                 "evidence": list(dict.fromkeys(f"{e.get('doc_id')} p.{e.get('page')}" for e in item.get("evidence") or [])),
                 "collected_by": orgs, "hold": holds(orgs, authority)}
        if contested or maj != "true":
            queue.append({**entry, "verdicts": {g: by_g[g]["verdict"] for g in by_g},
                          "notes": {g: by_g[g].get("note") for g in by_g}})
        else:
            unanimous[case].append(entry)
    audit = []
    for case, pool_ in sorted(unanimous.items()):
        rng = random.Random(int(hashlib.sha256(f"audit:{case}".encode()).hexdigest()[:16], 16))
        audit += rng.sample(pool_, min(AUDIT_PER_CASE, len(pool_)))
    out = {"graders": graders,
           "agreement_natural": agreement(rows),
           "agreement_natural_by_case": {c: agreement(r) for c, r in sorted(case_rows.items())},
           "planted": {g: {"sensitivity": rate(c["negative_caught"], c["negative_items"]),
                           "exact_on_negatives": rate(c["negative_exact"], c["negative_items"]),
                           "specificity": rate(c["true_accepted"], c["true_items"])}
                       for g, c in planted.items()},
           "planted_by_mutation": {m: rate(c["caught"], c["labels"]) for m, c in sorted(by_mutation.items())},
           "mappers": {m: {"items": c["items"],
                           "precision_majority_true": rate(c["majority_true"], c["items"]),
                           "majority_false": rate(c["majority_false"], c["items"]),
                           "majority_unsupported": rate(c["majority_unsupported"], c["items"]),
                           "no_majority": rate(c["majority_none"], c["items"]),
                           "overclaim": rate(c["overclaim"], c["items"]),
                           "majority_by_basis": dict(sorted(by_basis[m].items())),
                           "brier": round(sum(brier[m]) / len(brier[m]), 3) if brier[m] else None,
                           "p_vs_any_flag": {"flagged": sum(f for _, f in p_flags[m]), "of": len(p_flags[m]),
                                             "auc_low_p": auc_low_p(p_flags[m])}}
                       for m, c in mapper.items()},
           "leniency_on_contested_items": {g: {"same_family": mean(v[True]), "other_family": mean(v[False])}
                                           for g, v in ((g, lean[g]) for g in graders)},
           "fitness": defaultdict(dict),
           "scientist_queue": queue,
           "audit_sample": audit}
    collapsed = []
    for (case, sid, use), by_g in sorted(fit_grades.items()):
        c = [DEFENSIBLE.get(v, v) for v in by_g.values()]
        collapsed.append(c)
        out["fitness"][f"{case}:{keys[case]['sets'][sid]}"][use] = {"grades": by_g, "majority": majority(c)}
    out["fitness_summary"] = {"decisions": len(collapsed),
                              "unanimous_defensible": sum(set(c) == {"defensible"} for c in collapsed),
                              "any_incorrect": sum("incorrect" in c for c in collapsed)}
    choice, splits = defaultdict(Counter), []
    for case in keys:
        pk = {g: json.loads(p.read_text()).get("fitness", {}) for g in graders
              if (p := round_dir / "grading" / g / f"{case}.prekey.json").exists()}
        fp = round_dir / "pool" / case / "fitness.json"
        sets = json.loads(fp.read_text())["sets"] if fp.exists() else []
        for use in USES:
            pks = {g: pk[g][use]["choice"] for g in pk if use in pk[g]}
            if not pks:
                continue
            exact, usable = majority(list(pks.values())), majority([USABLE.get(c, c) for c in pks.values()])
            if len(set(pks.values())) > 1:
                splits.append({"case_id": case, "use": use, "prekey_choices": pks})
            for s in sets:
                if use in s:
                    m, c = keys[case]["sets"][s["set_id"]], s[use].get("choice")
                    choice[m]["decisions"] += 1
                    choice[m]["exact"] += c == exact
                    choice[m]["usable"] += USABLE.get(c, c) == usable
    out["fitness_choice_vs_prekey_majority"] = {m: {"exact": rate(c["exact"], c["decisions"]),
                                                    "usable_or_unfit": rate(c["usable"], c["decisions"])}
                                                for m, c in choice.items()}
    out["prekey_fitness_splits"] = splits
    stated = estimates_vs_prekey(round_dir, keys, graders, tolerance)
    if stated:  # rounds that predate stated estimates keep their scores byte for byte
        out["estimates_vs_prekey"] = stated
    if estimate_grades:
        out["estimate_grades"] = estimate_grade_summary(estimate_grades, keys)
    cells = defaultdict(lambda: {"questions": [], "asked_by": set()})
    for claims in sorted(round_dir.glob("mappers/*/*/claims.json")):
        case = claims.parent.name
        if case not in keys:
            continue
        for q in json.loads(claims.read_text()).get("custodian_questions", []):
            text = q.get("question") or ""
            cell = cells[(case, q.get("doc_id"), q.get("page"))]
            cell["questions"].append({"id": qid(case, text), "question": text, "answer_type": q.get("answer_type"),
                                      "choices": q.get("choices") or [], "errata": bool(ERRATA.search(text))})
            cell["asked_by"].add(claims.parent.parent.name)
    by_route = defaultdict(list)
    for (case, doc_id, page), cell in cells.items():
        doc = manifests.get(case, {}).get(doc_id, {})
        orgs = doc.get("collected_by") or []
        by_route[route(case, doc, authority)].append({
            "case_id": case, "doc_id": doc_id, "page": page, "title": doc.get("title"), "url": doc.get("url"),
            "publisher": doc.get("publisher"), "collected_by": orgs, "hold": holds(orgs, authority),
            "asked_by": len(cell["asked_by"]), "questions": cell["questions"]})
    out["custodian_questions_by_route"] = {r: sorted(v, key=lambda c: (c["case_id"], str(c["doc_id"]), c["page"] or 0))
                                           for r, v in sorted(by_route.items())}
    recall = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for g in graders:
        for case in keys:
            p = round_dir / "grading" / g / f"{case}.labels.json"
            if not p.exists():
                continue
            for fact in json.loads(p.read_text()).get("prekey_matches", []):
                hit_models = {keys[case]["items"][i]["model"] for i in fact.get("item_ids", [])
                              if keys[case]["items"].get(i, {}).get("source") == "mapper"}
                for m in sorted({s["model"] for s in keys[case]["items"].values() if s["source"] == "mapper"}):
                    recall[g][m][1] += 1
                    recall[g][m][0] += m in hit_models
    out["prekey_recall"] = {g: {m: rate(*v) for m, v in ms.items()} for g, ms in recall.items()}
    return out


SENDER = "(sender: name, role and organisation)"
INTRO = ("We are {sender}. We are compiling published salmon figures so that researchers use each one as its "
         "producers intend. AI readers drafted these questions from the reports that publish these figures, and a "
         "person checked them before sending. Each question is about a specific table cell or passage, with its page. "
         "Answer only what you can: \"Can't say\" is a useful answer.\n\n"
         "We will keep your answers as dated notes beside each cell, attributed to your organisation. We will name "
         "you only if you tick the consent box. We will send you the notes we keep for these cells.")
DECISIONS = ["Who sends this, from which organisation, and by when a reply is wanted.",
             "Whether an answer given without consent may be kept under the organisation's name, as the sheet says.",
             "What the recipient gets back. The sheet promises the notes kept for these cells.",
             "Whether to offer payment or acknowledgement."]
CAP = 5


def answer_lines(q: dict) -> list[str]:
    if q.get("answer_type") == "yes_no":
        return ["   ☐ Yes  ☐ No  ☐ Can't say", "   If no: ______________________"]
    if q.get("answer_type") == "choice" and q.get("choices"):
        extra = [] if any(re.search(r"\b(neither|other)\b", c, re.I) for c in q["choices"]) else ["Neither"]
        return ["   " + "  ".join(f"☐ {c}" for c in [*q["choices"], *extra, "Can't say"])]
    return ["   Answer: ______________________"]


def slug(text: str) -> str:
    return re.sub(r"-+", "-", "".join(ch if ch.isalnum() else "-" for ch in text)).strip("-").lower()[:80]


def custodian_sheet(target: str, cells: list[dict], authority: dict, edits: dict) -> tuple[str, str, bool]:
    """One route's sheet and its internal cover note. Returns (sheet, cover, held)."""
    ranked, dropped = [], []
    for ci, c in enumerate(cells):
        for q in c["questions"]:
            e = edits.get(q["id"], {})
            if e.get("action") == "drop":
                dropped.append((q, e))
                continue
            if e.get("action") == "replace":
                q = {**q, **{k: e[k] for k in ("question", "answer_type", "choices", "errata") if k in e}}
            default = 0 if q["errata"] else 1 if c["asked_by"] > 1 else 3 if e.get("action") == "optional" else 2
            ranked.append((e.get("priority", default), ci, q, e))
    ranked.sort(key=lambda t: (t[0], t[1]))
    kept, later = ranked[:CAP], ranked[CAP:]
    lines = [f"# Questions for {target}", "", "**DRAFT, NOT SENT.**", "", INTRO.format(sender=SENDER), "",
             "## First, in your own words", "",
             "Is there anything a user of these figures should know about them? ______________________", ""]
    n = 0
    for title, errata in (("Possible errors we noticed", True), ("Questions", False)):
        part = [t for t in kept if t[2]["errata"] == errata]
        if part:
            lines += [f"## {title}", ""]
        for ci in dict.fromkeys(t[1] for t in part):
            c = cells[ci]
            n += 1
            lines += [f"### {n}. {c['title'] or c['doc_id']}, PDF page {c['page']}", "",
                      f"Source: {c['url']}#page={c['page']}" if c["url"] else "Source: (no URL)",
                      f"Data collected by: {', '.join(c['collected_by']) or 'not stated'}", ""]
            for j, (_, _, q, e) in enumerate((t for t in part if t[1] == ci), 1):
                lines += [f"{j}. {q['question']}{' (optional)' if e.get('action') == 'optional' else ''}",
                          *answer_lines(q)]
            lines += ["", "Does your answer apply to: ☐ this cell only  ☐ every year in this series  ☐ the method", ""]
    lines += ["## Consent", "", "☐ You may name me, with my role, beside these answers.", "",
              "Name, role, organisation, date: ______________________", ""]
    held_orgs = sorted({o for c in cells for o in c["hold"]})
    rel = {o: authority.get("relationship", {}).get(o) for o in held_orgs}
    held = any(not r for r in rel.values())
    cover = [f"# Cover note for {target}", "", "Internal. Not for the recipient. **Do not send** until Brett approves "
             "the recipient and the wording.", ""]
    if held_orgs:
        cover += ["## Hold", "", "These figures were collected by or with:", "",
                  *[f"- {o}: relationship {r or '**none named**'}" for o, r in rel.items()], "",
                  "Send only through an existing relationship with each organisation, and first ask whether and how "
                  "it wants its figures and caveats represented." + (" This sheet is held until a person names each "
                                                                      "relationship in the authority table." if held else ""), ""]
    cover += ["## Decisions for Brett", "", *[f"- {d}" for d in DECISIONS],
              f"- Confirm the route ({target}) in data/intake/authority.json.", "",
              f"## Questions: {len(kept)} on the sheet, {len(later)} held back for a follow-up, {len(dropped)} dropped", ""]
    cover += [f"- Held back: {q['id']} {q['question']}" for _, _, q, _ in later]
    cover += [f"- Dropped: {q['id']} {q['question']} ({e.get('reason')}; {e.get('by')})" for q, e in dropped]
    cover += [f"- Edited ({e['action']}): {q['id']} ({e.get('reason')}; {e.get('by')})" for _, _, q, e in ranked
              if e.get("action") in ("replace", "optional") or "priority" in e]
    return "\n".join(lines), "\n".join(cover + [""]), held


SCIENTIST_INTRO = ("We are {sender}. We are testing whether AI readers can tell a researcher which published salmon "
                   "figure is fit for which use. Your judgements become the reference that the AI readers are scored "
                   "against. This sheet covers one case. With the documents listed below, it should take about two to "
                   "four hours.")


def scientist_sheet(case: str, items: list[dict], round_dir: Path) -> str:
    entry_p, man_p = round_dir / "cases" / case / "frame-entry.json", round_dir / "packet" / case / "manifest.json"
    entry = json.loads(entry_p.read_text()) if entry_p.exists() else {}
    docs = json.loads(man_p.read_text())["documents"] if man_p.exists() else []
    lines = [f"# Key sheet for an assessment scientist: {entry.get('stock', case)}, {entry.get('return_year', '')}", "",
             "**DRAFT, NOT SENT.**", "", SCIENTIST_INTRO.format(sender=SENDER), "", "## The case", "",
             f"{entry.get('stock', case)} ({entry.get('species', '')}), return year {entry.get('return_year', '')}, "
             f"{entry.get('jurisdiction', '')}. A researcher wants to use published spawning abundance for this stock "
             "and year in a multi-stock analysis. The starting documents are:", "",
             *[f"- {d.get('title')} ({d.get('publisher')}, {d.get('year')}): {d.get('locator', '')}"
               for d in entry.get("documents", [])], "", "## The documents", "",
             "Work from these documents only. Part 2 refers to them by ID and PDF page.", "",
             *[f"- **{d['doc_id']}** {d.get('title')} ({d.get('publisher')}, {d.get('year') or 'n.d.'}). "
               f"{d.get('url') or ''}" for d in docs], "", "## Part 1: your own decisions, before you read Part 2", "",
             "For each use, give fit / fit with adjustment / unfit / abstain, the figure (document, PDF page, value) and "
             "the conditions:", "", "- **trend** across years;",
             "- **stock_recruit:** judge the figure as the spawner value S for its brood year. Say separately whether "
             "matching recruits can be assembled, and what is missing (harvest, age allocation, cohort coverage);",
             "- **regional_sum** with neighbouring stocks.", "",
             "Then list up to five things a researcher must know before using this figure.", "",
             "## Part 2: statements to judge", "",
             "AI readers wrote these statements, and some are wrong. You will not see how the AI graders judged them.", ""]
    for it in items:
        lines += [f"**{it['item_id']}.** {it['statement']}", "", f"Evidence cited: {'; '.join(it['evidence'])}", "",
                  "☐ True  ☐ False  ☐ Partly (which part?)  ☐ Not established by the documents  ☐ Can't say", "",
                  "Note, with document and page: ______________________", ""]
    return "\n".join(lines)


def sheets(scores: dict, round_dir: Path, out: Path, authority: dict | None = None,
           edits: dict | None = None) -> list[Path]:
    """Write the draft sheets for people. No AI verdict appears on any of them. A held route goes under held/."""
    authority, edits = authority or {}, {e["id"]: e for e in (edits or {}).get("edits", [])}
    written = []
    for target, cells in scores["custodian_questions_by_route"].items():
        sheet, cover, held = custodian_sheet(target, cells, authority, edits)
        folder = out / "held" if held else out
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in ((f"custodian-{slug(target)}.md", sheet), (f"custodian-{slug(target)}.cover.md", cover)):
            (folder / name).write_text(text)
            written.append(folder / name)
    items = scores["scientist_queue"] + scores["audit_sample"]
    cover = ["# Cover note for the assessment-scientist sheets", "",
             "Internal. Not for the recipient. **Do not send** until Brett approves the recipient.", "",
             "## Decisions for Brett", "", "- Who sends these, and to whom: one case per scientist, matched by region.",
             "- Whether to offer payment or acknowledgement for two to four hours of work.",
             "- How the scientist receives the documents (the frozen packet folder for the case).", "",
             "## Items per case (internal: the scientist must not see which are contested)", ""]
    out.mkdir(parents=True, exist_ok=True)
    for case in sorted({i["case_id"] for i in items}):
        mine = [i for i in items if i["case_id"] == case]
        random.Random(int(hashlib.sha256(f"sheet:{case}".encode()).hexdigest()[:16], 16)).shuffle(mine)
        path = out / f"assessment-scientist-{case}.md"
        path.write_text(scientist_sheet(case, mine, round_dir))
        written.append(path)
        flagged = {i["item_id"] for i in scores["scientist_queue"]}
        cover += [f"- {case}: {sum(i['item_id'] in flagged for i in mine)} flagged by a grader, "
                  f"{sum(i['item_id'] not in flagged for i in mine)} drawn from unanimous accepts"]
    (out / "assessment-scientist.cover.md").write_text("\n".join(cover + [""]))
    written.append(out / "assessment-scientist.cover.md")
    return written


PLANTED_FIELDS = (*ITEM_FIELDS, "truth", "mutation", "reason")


def bank_entries(bank_path: Path) -> list[dict]:
    return json.loads(bank_path.read_text())["entries"] if bank_path.exists() else []


def packet_hashes(manifest_path: Path) -> dict[str, str]:
    """doc_id -> sha256 for every document in a packet manifest."""
    return {d["doc_id"]: d["sha256"] for d in json.loads(manifest_path.read_text())["documents"]}


def bank_add(bank_path: Path, planted_path: Path, check_path: Path, manifest_path: Path) -> dict:
    """Add the planted items whose verifier agreed with the label and found every quote exact, each with the SHA-256
    of every document it cites (from the packet manifest). Returns what was added and why others were left out."""
    planted = json.loads(planted_path.read_text())
    checks = {c["index"]: c for c in json.loads(check_path.read_text())["plants"]}
    case = json.loads(check_path.read_text()).get("case_id")
    hashes = packet_hashes(manifest_path)
    entries = bank_entries(bank_path)
    known = {e["bank_id"] for e in entries}
    added, skipped = [], []
    for i, item in enumerate(planted):
        check = checks.get(i, {})
        cited = sorted({ev.get("doc_id") for ev in item.get("evidence") or []})
        if not (check.get("label_agreed") is True and check.get("quotes_exact") is True):
            skipped.append({"index": i, "why": "verifier disagreed with the label or a quote was not exact"})
        elif not cited or any(d not in hashes for d in cited):
            skipped.append({"index": i, "why": "cites a document that is not in the packet manifest"})
        else:
            fields = {k: item.get(k) for k in PLANTED_FIELDS}
            docs = {d: hashes[d] for d in cited}
            bank_id = "B" + hashlib.sha256(json.dumps([fields["statement"], fields["truth"], sorted(docs.values())]).encode()).hexdigest()[:8]
            if bank_id in known:
                skipped.append({"index": i, "why": "already in the bank", "bank_id": bank_id})
                continue
            known.add(bank_id)
            entries.append({"bank_id": bank_id, "case_id": case, "item": fields, "cited_sha256": docs,
                            "verified": {"label_agreed": True, "quotes_exact": True}})
            added.append(bank_id)
    bank_path.parent.mkdir(parents=True, exist_ok=True)
    bank_path.write_text(json.dumps({"entries": entries}, indent=1, ensure_ascii=False))
    return {"added": added, "skipped": skipped, "bank_size": len(entries)}


def controls(bank_path: Path, manifest_path: Path, case: str, seed: str) -> list[dict]:
    """One negative (truth false or unsupported) and one true entry whose cited documents are all in the packet,
    chosen from the seed, case and bank. Evidence doc IDs are rewritten to the packet's own. Fewer than two items
    means the bank has no fit for that kind."""
    in_packet = {sha: doc_id for doc_id, sha in packet_hashes(manifest_path).items()}
    rng = random.Random(int(hashlib.sha256(f"{seed}|{case}".encode()).hexdigest()[:16], 16))
    fit = sorted((e for e in bank_entries(bank_path) if all(s in in_packet for s in e["cited_sha256"].values())),
                 key=lambda e: e["bank_id"])
    out = []
    for kind in (lambda e: e["item"]["truth"] != "true", lambda e: e["item"]["truth"] == "true"):
        pick = [e for e in fit if kind(e)]
        if not pick:
            continue
        e = rng.choice(pick)
        remap = {old: in_packet[sha] for old, sha in e["cited_sha256"].items()}
        item = json.loads(json.dumps(e["item"]))
        for ev in item.get("evidence") or []:
            ev["doc_id"] = remap.get(ev.get("doc_id"), ev.get("doc_id"))
        out.append({**item, "bank_id": e["bank_id"]})
    return out


G2_STATUSES = ("reproduced", "cited_discrepancy", "silent_mismatch", "missing")


def g2_status(est: dict | None, target: dict) -> str:
    """One estimate against one target: reproduced within the target's relative tolerance; else a cited discrepancy
    when the estimate carries a non-empty discrepancy_note; else a silent mismatch. No usable value is missing."""
    if not est or est.get("unfit") is not None:
        return "missing"
    value, bound = number(est.get("value")), est.get("bound")
    tol = target.get("tolerance", TOLERANCE)
    if value is None and isinstance(bound, list) and len(bound) == 2 and all(number(x) is not None for x in bound):
        value = target["value"] if bound[0] <= target["value"] <= bound[1] else bound[0]
    if value is None:
        return "missing"
    if close(value, target["value"], tol):
        return "reproduced"
    return "cited_discrepancy" if str(est.get("discrepancy_note") or "").strip() else "silent_mismatch"


def g2_roles(round_dir: Path, case: str) -> dict[str, list[dict]]:
    """Each mapper's and each grader's pre-key estimates for a case, from the sealed outputs (not the blinded pool)."""
    roles = {}
    for claims in sorted(round_dir.glob(f"mappers/*/{case}/claims.json")):
        roles[f"mapper:{claims.parent.parent.name}"] = json.loads(claims.read_text()).get("estimates") or []
    for prekey in sorted(round_dir.glob(f"grading/*/{case}.prekey.json")):
        roles[f"prekey:{prekey.parent.name}"] = json.loads(prekey.read_text()).get("estimates") or []
    return roles


def consistency_check(target: dict, by_id: dict[str, dict]) -> dict | None:
    """A target's own consistency check, evaluated on the printed values of the targets it names, or None when it has
    none. {"kind": "share", "numerator_cell", "denominator_cells", "printed", "tolerance"?} recomputes a printed
    proportion (default tolerance 0.0005, half a unit of the third decimal); {"kind": "total", "total_cell",
    "component_cells", "tolerance"?} recomputes a printed row or column total (default tolerance 0, absolute).
    Raises KeyError for a cell that is not a target and ValueError for a cell with no value or an unknown kind."""
    check = target.get("consistency")
    if not check:
        return None

    def printed(cell: str) -> float:
        value = number(by_id[cell].get("value"))
        if value is None:
            raise ValueError(f"consistency cell {cell} has no value")
        return value

    kind = check.get("kind")
    if kind == "share":
        recomputed = printed(check["numerator_cell"]) / sum(printed(c) for c in check["denominator_cells"])
        stated, tol = check["printed"], check.get("tolerance", 0.0005)
    elif kind == "total":
        recomputed = sum(printed(c) for c in check["component_cells"])
        stated, tol = printed(check["total_cell"]), check.get("tolerance", 0)
    else:
        raise ValueError(f"unknown consistency kind {kind!r}")
    return {"kind": kind, "printed": stated, "recomputed": recomputed, "tolerance": tol,
            "holds": abs(recomputed - stated) <= tol}


def g2_annotations(targets: list[dict], rows: list[dict]) -> dict:
    """Dispute annotations (protocol section 7), by target. They explain a nonpassing cell and never change a class,
    a count or the verdict. consensus_against_target: in some case every role has a value, every pair of values is
    within the target's tolerance of each other, and none is within tolerance of the target.
    target_internal_inconsistency: the target carries a consistency check that fails."""
    by_id = {t["target_id"]: t for t in targets}
    out = {}
    for t in targets:
        notes, detail = [], {}
        for case in sorted({r["case_id"] for r in rows if r["target_id"] == t["target_id"]}):
            rs = [r for r in rows if r["target_id"] == t["target_id"] and r["case_id"] == case]
            tol = t.get("tolerance", TOLERANCE)
            values = [r["value"] for r in rs]
            if (len(rs) > 1 and all(v is not None for v in values) and all(r["status"] != "reproduced" for r in rs)
                    and all(close(a, b, tol) or close(b, a, tol) for a in values for b in values)):
                notes.append("consensus_against_target")
                detail["consensus"] = {"case_id": case, "roles": len(rs), "values": sorted(values), "target": t["value"]}
                break
        check = consistency_check(t, by_id)
        if check:
            detail["consistency"] = check
            if not check["holds"]:
                notes.append("target_internal_inconsistency")
        if notes or check:
            out[t["target_id"]] = {"annotations": notes, **detail}
    return out


def reference_g2(targets: list[dict], round_dir: Path, annotate: bool = False) -> dict:
    """G2: does each mapper's and pre-key's estimate in a slot reproduce the sealed published target? A target may
    name a case_id; otherwise it applies to every case in the round. Counts per role and per target. With annotate,
    an `annotations` block explains disputed cells (g2_annotations); everything else is identical."""
    cases = sorted(json.loads(p.read_text())["case_id"] for p in (round_dir / "coordinator/keys").glob("*.key.json"))
    rows = []
    for t in targets:
        for case in [t["case_id"]] if t.get("case_id") else cases:
            for role, estimates in g2_roles(round_dir, case).items():
                found = [e for e in estimates if text_key(e.get("slot")) == text_key(t["slot"])]
                outcomes = [(g2_status(e, t), e) for e in found] or [("missing", None)]
                status_, est = min(outcomes, key=lambda o: G2_STATUSES.index(o[0]))
                rows.append({"target_id": t["target_id"], "case_id": case, "role": role, "status": status_,
                             "target": t["value"], "tolerance": t.get("tolerance", TOLERANCE),
                             "value": number(est.get("value")) if est else None})

    def counts(subset: list[dict]) -> dict:
        c = Counter(r["status"] for r in subset)
        return {**{s: c[s] for s in G2_STATUSES}, "of": len(subset), "reproduced_rate": rate(c["reproduced"], len(subset))}

    out = {"targets": len(targets), "tolerance_default": TOLERANCE, "summary": counts(rows),
           "by_role": {r: counts([x for x in rows if x["role"] == r]) for r in sorted({x["role"] for x in rows})},
           "by_target": {t["target_id"]: counts([x for x in rows if x["target_id"] == t["target_id"]]) for t in targets},
           "rows": rows}
    if annotate:
        out["annotations"] = g2_annotations(targets, rows)
    return out


# eMoF measurement types by what their name contains, tested in order; the bounds are inclusive, None is open.
EMOF_BOUNDS = (("probability", 0, 1), ("latitude", -90, 90), ("longitude", -180, 180), ("depth", 0, None),
               ("temperature", -2, 35), ("salinity", 0, 42))
PROBABILITY_SUM_MAX = 1.0001


def read_dwc(dwc_dir: Path, stem: str) -> tuple[str | None, list[tuple[int, dict]]]:
    """A Darwin Core table as (line number, row) pairs; tab or comma separated, detected from the header line.
    Returns (None, []) when no file of that name exists."""
    path = next((p for ext in (".txt", ".tsv", ".csv") if (p := dwc_dir / f"{stem}{ext}").is_file()), None)
    if path is None:
        return None, []
    with path.open(newline="", encoding="utf-8-sig") as f:
        header = f.readline()
        f.seek(0)
        reader = csv.DictReader(f, delimiter="\t" if header.count("\t") >= header.count(",") else ",")
        return path.name, [(reader.line_num, {k: (v or "").strip() for k, v in row.items() if k}) for row in reader]


def reference_g7(dwc_dir: Path) -> dict:
    """G7 on a Darwin Core archive: generic checks that hold whatever any model says. Zero-catch hauls (events with
    no occurrence) are counted and reported, not violations."""
    csv.field_size_limit(1 << 24)
    files, tables = {}, {}
    for stem in ("event", "occurrence", "extendedmeasurementorfact"):
        files[stem], tables[stem] = read_dwc(dwc_dir, stem)
    violations: list[dict] = []

    def flag(check: str, stem: str, line: int, row: dict, detail: str) -> None:
        violations.append({"check": check, "file": files[stem], "line": line, "detail": detail, "row": row})

    first_line: dict[str, int] = {}
    for line, row in tables["event"]:
        eid = row.get("eventID", "")
        if not eid:
            flag("event_id_missing", "event", line, row, "eventID is empty")
        elif eid in first_line:
            flag("event_id_not_unique", "event", line, row, f"eventID {eid} also on line {first_line[eid]}")
        else:
            first_line[eid] = line
    parents = {row["parentEventID"] for _, row in tables["event"] if row.get("parentEventID")}
    for line, row in tables["event"]:
        if row.get("parentEventID") and row["parentEventID"] not in first_line:
            flag("parent_event_missing", "event", line, row, f"parentEventID {row['parentEventID']} is not an eventID")
    with_occurrence = set()
    for line, row in tables["occurrence"]:
        eid = row.get("eventID", "")
        with_occurrence.add(eid)
        if tables["event"] and eid not in first_line:
            flag("occurrence_event_missing", "occurrence", line, row, f"eventID {eid or '(empty)'} is not in the event table")
        count = row.get("individualCount", "")
        if count and (number_text(count) is None or number_text(count) < 0):
            flag("individual_count_negative_or_not_numeric", "occurrence", line, row, f"individualCount {count}")
    # parents hold their children's occurrences, so only events that are nobody's parent can be zero-catch hauls
    without = [eid for eid in first_line if eid not in with_occurrence]
    zero = [eid for eid in without if eid not in parents]
    probability: dict[str, float] = defaultdict(float)
    for line, row in tables["extendedmeasurementorfact"]:
        mtype, text = row.get("measurementType", "").lower(), row.get("measurementValue", "")
        bounds = next(((lo, hi) for key, lo, hi in EMOF_BOUNDS if key in mtype), None)
        if bounds is None or not text:
            continue
        value = number_text(text)
        lo, hi = bounds
        if value is None:
            flag("emof_value_not_numeric", "extendedmeasurementorfact", line, row, f"{row.get('measurementType')} = {text}")
        elif (lo is not None and value < lo) or (hi is not None and value > hi):
            flag("emof_out_of_bounds", "extendedmeasurementorfact", line, row,
                 f"{row.get('measurementType')} = {text}, allowed {'-inf' if lo is None else lo} to {'inf' if hi is None else hi}")
        elif "probability" in mtype and row.get("occurrenceID"):
            probability[row["occurrenceID"]] += value
    for occ, total in sorted(probability.items()):
        if total > PROBABILITY_SUM_MAX:
            violations.append({"check": "probability_sum_above_one", "file": files["extendedmeasurementorfact"], "line": None,
                               "detail": f"occurrenceID {occ}: probability rows sum to {total:.4f}", "row": {"occurrenceID": occ}})
    return {"files": {s: {"file": files[s], "rows": len(tables[s])} for s in files},
            "events_without_occurrence": {"events": len(first_line), "without_occurrence": len(without),
                                          "zero_catch_hauls_kept": len(zero), "zero_catch_event_ids": zero},
            "violation_counts": dict(sorted(Counter(v["check"] for v in violations).items())),
            "violations": violations}


FACET_COMPARED = tuple(f for f in FACETS if f != "remainder")


def load_facets():
    """The frozen facet crosswalk (facets.py, beside this file), loaded by path so that isolated mode works."""
    spec = importlib.util.spec_from_file_location("blind_loop_facets", Path(__file__).resolve().with_name("facets.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git_blob_hash(path: Path) -> str:
    """The hash git gives the file's content (git hash-object), so the frozen crosswalk can be found in history."""
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def fit_estimates(round_dir: Path, case: str) -> dict[str, dict[str, dict]]:
    """Each role's estimates that carry a value (not unfit), by slot, for one case."""
    return {role: {text_key(e.get("slot")): e for e in estimates if e.get("unfit") is None}
            for role, estimates in g2_roles(round_dir, case).items()}


def facet_bridge(round_dir: Path, frozen_commit: str | None = None) -> dict:
    """Old (exact string after lower-casing and stripping, or both empty) against new (frozen crosswalk) facet
    matches on a sealed round's pairs: each mapper against each pre-key of the same slot, and each pair of mappers
    on the same slot. Per facet: pairs, old and new matches, matches gained and lost by the crosswalk, and the
    crosswalk coverage of every distinct estimate (mapped to a list value or to parts, of which `other`; empty text;
    text no rule could map)."""
    fx = load_facets()
    cases = sorted(json.loads(p.read_text())["case_id"] for p in (round_dir / "coordinator/keys").glob("*.key.json"))
    pairs: dict[str, list[tuple[dict, dict]]] = {"mapper_vs_prekey": [], "mapper_vs_mapper": []}
    estimates: list[dict] = []
    for case in cases:
        roles = fit_estimates(round_dir, case)
        mappers = [r for r in roles if r.startswith("mapper:")]
        estimates += [e for by_slot in roles.values() for e in by_slot.values()]
        for i, m in enumerate(mappers):
            for other in [r for r in roles if r.startswith("prekey:")] + mappers[i + 1:]:
                kind = "mapper_vs_prekey" if other.startswith("prekey:") else "mapper_vs_mapper"
                pairs[kind] += [(e, roles[other][slot]) for slot, e in roles[m].items() if slot in roles[other]]

    def stats(subset: list[tuple[dict, dict]]) -> dict:
        out = {}
        for f in FACET_COMPARED:
            ta = [((a.get("facets") or {}).get(f), (b.get("facets") or {}).get(f)) for a, b in subset]
            old = [text_key(x) == text_key(y) for x, y in ta]
            new = [fx.facets_match(f, x, y, (a.get("facets") or {}).get("remainder"), (b.get("facets") or {}).get("remainder"))
                   for (x, y), (a, b) in zip(ta, subset)]
            empty = [not text_key(x) and not text_key(y) for x, y in ta]
            out[f] = {"pairs": len(subset), "both_stated": sum(bool(text_key(x) and text_key(y)) for x, y in ta),
                      "old_match": sum(old), "old_match_both_empty": sum(empty),
                      "new_match": sum(new), "gained": sum(n and not o for o, n in zip(old, new)),
                      "lost_excluding_both_empty": sum(o and not n and not e for o, n, e in zip(old, new, empty))}
        return out

    def coverage(f: str) -> dict:
        texts = [(e.get("facets") or {}).get(f) for e in estimates]
        values = [fx.facet_value(f, t) for t in texts]
        empty = sum(not str(t or "").strip() for t in texts)
        mapped = sum(v != fx.UNMAPPED for v in values)
        return {"total": len(texts), "mapped": mapped, "coverage": round(mapped / len(texts), 3) if texts else None,
                "of_which_other": sum(v == "other" for v in values), "empty": empty,
                "unmapped_with_text": len(texts) - mapped - empty}

    every = [p for ps in pairs.values() for p in ps]
    path = Path(__file__).resolve().with_name("facets.py")
    return {"crosswalk": {"file": "scripts/blind_loop/facets.py", "git_blob_sha1": git_blob_hash(path),
                          "frozen_in_commit": frozen_commit},
            "round": round_dir.name, "cases": cases,
            "note": "More matches on equivalent descriptions are expected; they are not better accuracy. Empty facet "
                    "text is unmapped, so pairs where both sides are empty match in old_match and never in new_match; compare "
                    "the two over both_stated.",
            "pairs": {k: len(v) for k, v in pairs.items()},
            "all_pairs": stats(every), "by_pairing": {k: stats(v) for k, v in pairs.items()},
            "coverage": {f: coverage(f) for f in FACET_COMPARED}, "estimates_covered": len(estimates)}


NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
# Ways a decision's conditions can state a value outright; nothing else is read, and nothing is filled in.
STATED_VALUE = (("S =", rf"\bS\s*=\s*{NUM}"),
                ("S for brood is", rf"\bS for brood \d{{4}} is (?:about |roughly |approximately )?{NUM}"),
                ("use once", rf"\b(?i:use) {NUM} once\b"),
                ("to get", rf"\b(?:to get|sums? to|adding up to) {NUM}"),
                ("sum =", rf"\+[^=;.]*?\d\s*=\s*{NUM}"))


def stated_value(text: str | None) -> dict:
    """The value a decision's conditions state outright (see STATED_VALUE): {"value", "pattern", "text"}, or
    {"value": None, "reason"} when there is none ("no stated value") or when the patterns give more than one distinct
    value ("ambiguous")."""
    found = [(name, float(m.group(1).replace(",", "")), m.group(0)) for name, pat in STATED_VALUE
             for m in re.finditer(pat, text or "")]
    values = sorted({v for _, v, _ in found})
    if len(values) > 1:
        return {"value": None, "reason": "ambiguous", "candidates": values}
    if not found:
        return {"value": None, "reason": "no stated value"}
    return {"value": values[0], "pattern": found[0][0], "text": found[0][2]}


def round3_bridge(round_dir: Path, tolerance: float = TOLERANCE) -> dict:
    """The round 3 sealed fitness decisions under the v3 stated-estimate rule. Old: each mapper's category against
    the sealed pre-key majority, exact and as usable or unfit. New: whether the decision's own conditions state a
    value, and where two roles both state one for the same case and use, whether the values agree within the
    relative tolerance. Decisions without a stated value are counted apart; no value is imputed (the figures a decision
    links are listed for reference and never used)."""
    mappers = {}
    for path in sorted(round_dir.glob("mappers/*/*/claims.json")):
        sub = json.loads(path.read_text())
        mappers[(path.parent.parent.name, sub["case_id"])] = sub
    prekeys = {}
    for path in sorted(round_dir.glob("grading/*/*.prekey.json")):
        sub = json.loads(path.read_text())
        prekeys[(path.parent.name, sub["case_id"])] = sub.get("fitness", {})
    rows, old = [], defaultdict(Counter)
    for case in sorted({c for _, c in mappers}):
        pk = {g: f for (g, c), f in sorted(prekeys.items()) if c == case}
        for use in USES:
            choices = {g: f[use]["choice"] for g, f in pk.items() if use in f}
            exact = majority(list(choices.values())) if choices else None
            usable = majority([USABLE.get(c, c) for c in choices.values()]) if choices else None
            row = {"case_id": case, "use": use, "prekey_choices": choices, "prekey_majority_exact": exact,
                   "prekey_majority_usable": usable, "mappers": {}, "prekeys": {}}
            for (model, c), sub in sorted(mappers.items()):
                d = sub.get("fitness", {}).get(use)
                if c != case or d is None:
                    continue
                figures = {f["figure_id"]: f for f in sub.get("figures", [])}
                row["mappers"][model] = {
                    "choice": d.get("choice"), "exact_match": d.get("choice") == exact,
                    "usable_match": USABLE.get(d.get("choice"), d.get("choice")) == usable,
                    "stated": stated_value(d.get("conditions")),
                    "linked_figure_values": sorted({figures[i].get("value") for i in d.get("figure_ids", [])
                                                    if i in figures and number(figures[i].get("value")) is not None})}
                if choices:
                    old[model]["decisions"] += 1
                    old[model]["exact"] += row["mappers"][model]["exact_match"]
                    old[model]["usable"] += row["mappers"][model]["usable_match"]
            for g, f in pk.items():
                if use in f:
                    row["prekeys"][g] = {"choice": f[use].get("choice"), "stated": stated_value(f[use].get("conditions"))}
            rows.append(row)

    def agree(a: dict, b: dict) -> dict | None:
        va, vb = a["stated"]["value"], b["stated"]["value"]
        return None if va is None or vb is None else {"values": [va, vb], "agree": close(va, vb, tolerance)}

    pairs = {"mapper_vs_mapper": [], "mapper_vs_prekey": []}
    for row in rows:
        names = sorted(row["mappers"])
        for i, m in enumerate(names):
            others = [("mapper_vs_mapper", n, row["mappers"][n]) for n in names[i + 1:]] + \
                     [("mapper_vs_prekey", g, d) for g, d in sorted(row["prekeys"].items())]
            for kind, other, d in others:
                if a := agree(row["mappers"][m], d):
                    pairs[kind].append({"case_id": row["case_id"], "use": row["use"], "a": m, "b": other, **a})
    decisions = [(role, d) for row in rows for role, ds in (("mapper", row["mappers"]), ("prekey", row["prekeys"]))
                 for d in ds.values()]

    def read(role: str) -> dict:
        ds = [d for r, d in decisions if r == role]
        reasons = Counter(d["stated"].get("reason") for d in ds if d["stated"]["value"] is None)
        return {"decisions": len(ds), "stated": rate(sum(d["stated"]["value"] is not None for d in ds), len(ds)),
                "missing": {"no_stated_value": reasons["no stated value"], "ambiguous": reasons["ambiguous"]}}

    return {"round": round_dir.name, "tolerance": tolerance, "tolerance_kind": "relative, to the second value",
            "old_category_vs_prekey_majority": {m: {"decisions": c["decisions"],
                                                    "exact": rate(c["exact"], c["decisions"]),
                                                    "usable_or_unfit": rate(c["usable"], c["decisions"])}
                                                for m, c in sorted(old.items())},
            "new_stated_value": {"patterns": [n for n, _ in STATED_VALUE], "mapper": read("mapper"),
                                 "prekey": read("prekey")},
            "agreement_on_value": {k: {"pairs": len(v), "agree": sum(x["agree"] for x in v), "listed": v}
                                   for k, v in pairs.items()},
            "decisions": rows}


def number_text(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    ref = sub.add_parser("reference", help="outside-reference tests: g2 (published targets) and g7 (Darwin Core invariants)")
    rsub = ref.add_subparsers(dest="test", required=True)
    g2 = rsub.add_parser("g2")
    g2.add_argument("targets", type=Path)
    g2.add_argument("round_dir", type=Path)
    g7 = rsub.add_parser("g7")
    g7.add_argument("dwc_dir", type=Path)
    g2.add_argument("--annotate", action="store_true", help="add dispute annotations; classes and counts do not change")
    for t in (g2, g7):
        t.add_argument("--out", type=Path, help="write the JSON here instead of stdout")
    fb = sub.add_parser("facets", help="bridge report: old exact-string against frozen-crosswalk facet matches on a sealed round")
    fb.add_argument("round_dir", type=Path)
    fb.add_argument("--frozen-commit", help="git commit that froze scripts/blind_loop/facets.py")
    fb.add_argument("--out", type=Path, help="write the JSON here instead of stdout")
    b3 = sub.add_parser("bridge-r3", help="round 3 sealed fitness decisions: old category and new stated-value readings")
    b3.add_argument("round_dir", type=Path)
    b3.add_argument("--tolerance", type=float, default=TOLERANCE, help="relative tolerance for stated values")
    b3.add_argument("--out", type=Path, help="write the JSON here instead of stdout")
    c = sub.add_parser("controls", help="draw one negative and one true control from the bank for a packet")
    c.add_argument("bank", type=Path)
    c.add_argument("packet_manifest", type=Path)
    c.add_argument("case")
    c.add_argument("--seed", required=True)
    c.add_argument("--out", type=Path, required=True)
    ba = sub.add_parser("bank-add", help="add verified planted items to the bank")
    ba.add_argument("bank", type=Path)
    ba.add_argument("planted", type=Path)
    ba.add_argument("plant_check", type=Path)
    ba.add_argument("packet_manifest", type=Path)
    b = sub.add_parser("blind")
    b.add_argument("round_dir", type=Path)
    b.add_argument("case")
    b.add_argument("--mapper", action="append", required=True, metavar="MODEL=PATH")
    b.add_argument("--planted", type=Path)
    s = sub.add_parser("score")
    s.add_argument("round_dir", type=Path)
    s.add_argument("--grader", action="append", required=True, metavar="LABEL=MODEL")
    s.add_argument("--authority", type=Path, help="hand-kept authority table (routes, Indigenous organisations)")
    s.add_argument("--tolerance", type=float, default=TOLERANCE, help="relative tolerance for estimate values")
    s.add_argument("--sheets", type=Path, help="also write the draft sheets here")
    s.add_argument("--edits", type=Path, help="reviewed edits to custodian questions (drop, replace, optional, priority)")
    a = p.parse_args(argv)
    try:
        if a.cmd == "reference":
            result = (reference_g2(json.loads(a.targets.read_text()), a.round_dir, a.annotate) if a.test == "g2"
                      else reference_g7(a.dwc_dir))
            text = json.dumps(result, indent=1, ensure_ascii=False)
            if a.out:
                a.out.write_text(text)
            else:
                print(text)
        elif a.cmd == "facets":
            text = json.dumps(facet_bridge(a.round_dir, a.frozen_commit), indent=1, ensure_ascii=False)
            if a.out:
                a.out.write_text(text)
            else:
                print(text)
        elif a.cmd == "bridge-r3":
            text = json.dumps(round3_bridge(a.round_dir, a.tolerance), indent=1, ensure_ascii=False)
            if a.out:
                a.out.write_text(text)
            else:
                print(text)
        elif a.cmd == "controls":
            picked = controls(a.bank, a.packet_manifest, a.case, a.seed)
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(json.dumps(picked, indent=1, ensure_ascii=False))
            if len(picked) < 2:
                print(f"fresh controls are needed: the bank has {len(picked)} of 2 controls that fit this packet",
                      file=sys.stderr)
                return 3
        elif a.cmd == "bank-add":
            print(json.dumps(bank_add(a.bank, a.planted, a.plant_check, a.packet_manifest), indent=1))
        elif a.cmd == "blind":
            mappers = {m.split("=", 1)[0]: Path(m.split("=", 1)[1]) for m in a.mapper}
            blind(a.case, mappers, a.planted, a.round_dir / "pool" / a.case, a.round_dir / "coordinator/keys")
        else:
            graders = dict(g.split("=", 1) for g in a.grader)
            authority = json.loads(a.authority.read_text()) if a.authority else {}
            scores = json.loads(json.dumps(score(a.round_dir, graders, authority, a.tolerance), default=dict))
            if a.sheets:
                edits = json.loads(a.edits.read_text()) if a.edits else None
                sheets(scores, a.round_dir, a.sheets, authority, edits)
            print(json.dumps(scores, indent=1, ensure_ascii=False))
    except (OSError, json.JSONDecodeError, KeyError, ValueError, csv.Error) as e:
        print(f"input error: {e!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
