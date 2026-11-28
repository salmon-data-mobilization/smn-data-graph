#!/usr/bin/env python3
"""Frozen estimand-facet crosswalk (protocol section 4, v3).

From round 5 a mapper's or grader's estimate carries facets as values from the short lists below, or as text for
unit_of_analysis, spatial_support and temporal_window. For the round 4 bridge the same lists are read from the free
text of round 4 by a deterministic keyword crosswalk: rules are tried in order, the first that matches decides, and
text that no rule matches is `unmapped` (it never becomes `unknown` or `not_applicable`: those are stated values).
Empty text is also `unmapped`; the bridge counts it apart. This file is frozen before any round 5 output exists: the
bridge report records its git blob hash, and a change after that point means a new version, never an edit.

Matching. Two categorical values match only if they are equal and neither is `other` or `unmapped`. Two
`european_age` values also need the same age strings (see age_strings) when both sides give any. Structured facets
are compared by parts. A part present on one side only is not compared; at least one part must be shared and every
shared part must agree. unit_of_analysis has unit_kind (fish, station_event, brood_year, catch_rate) and species
(a set); spatial_support has lat_bounds and lon_bounds in decimal degrees (west negative, equal within
BOUND_TOLERANCE degrees at each end), region (gulf_of_alaska, north_pacific), vessels (a set) and a restricted
flag that must always agree; temporal_window has years (a set), dates (start and end, ISO) and months (first and
last). Text with no part that can be read is `unmapped`.

Judgement calls, stated so that nobody has to guess: "first ocean winter" is juvenile_marine and ocean_age_1;
a year that opens as a capture or catch year is catch_year, and any other year named for the expedition or survey
is survey_year (the two are not merged); a ratio of totals is `other` (it is not a sum); stock or reporting-group
labels in the origin facet are `other`; "pooled" or "combined" in life_stage is `mixed`.
"""

from __future__ import annotations

import re

LISTS = {
    "life_stage": ("egg", "alevin", "fry", "parr", "smolt", "juvenile_marine", "immature_marine", "maturing_marine",
                   "adult_returning", "spawner", "mixed", "unknown", "not_applicable", "other"),
    "age_class": ("all_ages", "european_age", "ocean_age_1", "ocean_age_2", "ocean_age_3plus", "jack", "unknown",
                  "not_applicable", "other"),
    "origin": ("wild", "hatchery", "mixed", "unknown", "not_applicable", "other"),
    "sex": ("female", "male", "both", "unknown", "not_applicable"),
    "year_basis": ("brood_year", "outmigration_year", "ocean_entry_year", "return_year", "catch_year", "survey_year",
                   "calendar_year", "unknown", "not_applicable", "other"),
    "estimate_type": ("observed_count", "expanded_abundance", "cpue_or_density", "proportion", "survival_or_rate",
                      "physical_measurement", "index", "presence", "other"),
    "statistical_modifier": ("none", "mean", "median", "mode", "sum", "min", "max", "lower_bound", "upper_bound",
                             "other"),
}
STRUCTURED = ("unit_of_analysis", "spatial_support", "temporal_window")
UNMAPPED = "unmapped"
NON_MATCHING = ("other", UNMAPPED)
BOUND_TOLERANCE = 0.5  # degrees of latitude or longitude, at each end of a stated bound

SPECIES = ("sockeye", "pink", "chum", "coho", "chinook")
REPORTING_GROUPS = r"bc_wa|western_ak_bbay|ak_pen_kodiak_afognak|cook_inlet|pwsc?_copperr_seak|russia"
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
VESSELS = (("kaganovsk", r"kaganovsk"), ("legacy", r"\blegacy\b"), ("tinro", r"\btinro\b"),
           ("northwest_explorer", r"northwest explorer|\bnw\b"), ("franklin", r"\bfranklin\b"),
           ("shimada", r"\bshimada\b"))

NOT_APPLICABLE = r"^\W*(not applicable|n/a|na)\W*$"
UNKNOWN = r"^\W*(unknown|not stated|not recorded)\W*$"

# (pattern, value), tried in order on the lower-cased text.
RULES = {
    "life_stage": (
        (NOT_APPLICABLE, "not_applicable"), (UNKNOWN, "unknown"),
        (r"\ball\b[^;,]*\bstages?\b|\bpooled\b|\bcombined\b|juvenile[^;]*(\band\b|,)[^;]*(immature|maturing)"
         r"|immature[^;]*(\band\b|,)[^;]*maturing", "mixed"),
        (r"\begg", "egg"), (r"\balevin", "alevin"), (r"\bfry\b", "fry"), (r"\bparr\b", "parr"),
        (r"post-?smolt|juvenile|first ocean winter|first (summer|year) at sea", "juvenile_marine"),
        (r"\bsmolt", "smolt"), (r"\bimmature", "immature_marine"), (r"\bmaturing", "maturing_marine"),
        (r"\badult|\breturning", "adult_returning"), (r"\bspawn", "spawner")),
    "age_class": (
        (NOT_APPLICABLE, "not_applicable"),
        (r"\ball\b[^;]*\bages?\b|\ball\b,? including unknown", "all_ages"),
        (r"\bjacks?\b", "jack"), (UNKNOWN, "unknown"),
        (r"ocean age (3|4)|\b[fx]\.[34]\b|three or more|3\+", "ocean_age_3plus"),
        (r"ocean age 2|second ocean winter|\b[fx]\.2\b", "ocean_age_2"),
        (r"ocean age 1|first ocean winter|\b[fx]\.1\b", "ocean_age_1"),
        (r"\b\d\.\d\b|\b\d_\d\b|european age", "european_age")),
    "origin": (
        (NOT_APPLICABLE, "not_applicable"), (UNKNOWN, "unknown"),
        (r"hatchery[^;]*\b(and|or)\b[^;]*wild|wild[^;]*\b(and|or)\b[^;]*hatchery|\bmixed\b", "mixed"),
        (r"\bhatchery", "hatchery"), (r"\bwild\b|natural-origin", "wild"),
        (rf"reporting group|\bstocks?\b|{REPORTING_GROUPS}", "other")),
    "year_basis": (
        (NOT_APPLICABLE, "not_applicable"), (UNKNOWN, "unknown"),
        (r"^\W*(derived\s+)?brood", "brood_year"), (r"outmigration|smolt year", "outmigration_year"),
        (r"ocean[- ]entry|sea[- ]entry|entered the sea", "ocean_entry_year"),
        (r"return year|run year|spawning year|year of return", "return_year"),
        (r"^\W*(calendar year of )?(capture|catch)", "catch_year"), (r"expedition|survey", "survey_year"),
        (r"capture|\bcatch\b|caught", "catch_year"), (r"calendar", "calendar_year")),
    "estimate_type": (  # tried on the text with negated clauses ("not an abundance estimate") removed
        (r"per unit effort|\bcpue\b|per hour|per tow|density", "cpue_or_density"),
        (r"temperature|salinity|\bctd\b", "physical_measurement"),
        (r"survival|return rate|exploitation rate|\brate\b", "survival_or_rate"),
        (r"proportion|percent|\bshare\b|fraction|composition", "proportion"),
        (r"\bindex\b", "index"), (r"presence|occurrence|detected", "presence"),
        (r"abundance|expanded|expansion|run size|escapement|biomass", "expanded_abundance"),
        (r"\bcount|census|tally|number of", "observed_count"),
        (r"brood[- ]year", "other")),
    "statistical_modifier": (
        (r"\bratio\b", "other"), (r"lower bound|at least|minimum possible", "lower_bound"),
        (r"upper bound|at most|maximum possible", "upper_bound"), (r"\bmedian\b", "median"),
        (r"\bmode\b|most frequent", "mode"), (r"\bmean\b|\baverage\b", "mean"),
        (r"\btotal\b|\bsum\b|\bcensus\b|\bcount\b", "sum"), (r"\bmin(imum)?\b", "min"), (r"\bmax(imum)?\b", "max"),
        (r"^\W*(none|raw)\W*$|no statistic", "none")),
}


def clean(text) -> str:
    return re.sub(r"\s+", " ", "" if text is None else str(text)).strip().lower()


def positive(text: str) -> str:
    """The text without its negated clauses: "not an abundance estimate" says nothing about abundance."""
    return re.sub(r"\bnot\b[^;,()]*", " ", text)


def crosswalk(facet: str, text) -> str:
    """The list value for one categorical facet's text, or `unmapped`. A text that is already a list value (spaces
    or hyphens for underscores) passes through."""
    t = clean(text)
    if not t:
        return UNMAPPED
    direct = re.sub(r"[\s-]+", "_", t)
    if direct in LISTS[facet]:
        return direct
    if facet == "sex":
        female, male = re.search(r"\bfemales?\b", t), re.search(r"\bmales?\b", t)
        if re.search(NOT_APPLICABLE, t):
            return "not_applicable"
        if re.search(UNKNOWN, t):
            return "unknown"
        if re.search(r"\bboth\b|\bpooled\b|\bcombined\b|\beither\b|\ball sexes\b|\bsexes\b", t) or (female and male):
            return "both"
        return "female" if female else "male" if male else UNMAPPED
    t = positive(t) if facet == "estimate_type" else t
    for pattern, value in RULES[facet]:
        if re.search(pattern, t):
            return value
    return UNMAPPED


def age_strings(*texts) -> set[str]:
    """European f.w age strings in the texts; Gilbert-Rich T_s is read as European (f = s - 1, w = T - s)."""
    found = set()
    for text in texts:
        t = clean(text)
        found.update(re.findall(r"(?<![\d.])\d\.\d(?![\d.])", t))
        found.update(f"{int(s) - 1}.{int(T) - int(s)}" for T, s in re.findall(r"(?<![\d_])(\d)_(\d)(?![\d_])", t)
                     if int(s) >= 1 and int(T) >= int(s))
    return found


def span(numbers: list[str], negative: bool = False) -> list[float] | None:
    values = sorted(float(n) * (-1 if negative else 1) for n in numbers)
    return [values[0], values[-1]] if len(values) == 2 else None


def unit_parts(text) -> dict | None:
    t = clean(text)
    kinds = {"catch_rate": r"\bper (actual )?(fishing )?hour|\bper unit",
             "fish": r"\bfish\b|\bspecimens?\b|\bindividual",
             "station_event": r"\bstations?\b|\bevents?\b|\btows?\b", "brood_year": r"brood[- ]year"}
    rate = re.search(kinds["catch_rate"], t)
    hits = {k: m.start() for k, p in kinds.items() if (m := re.search(p, t))}
    kind = "catch_rate" if rate else min(hits, key=hits.get) if hits else None
    if kind is None:
        return None
    species = sorted(s for s in SPECIES if re.search(rf"\b{s}\b", t))
    return {"unit_kind": kind, **({"species": species} if species else {})}


def spatial_parts(text) -> dict | None:
    t = clean(text)
    parts: dict = {}
    number = r"(\d+(?:\.\d+)?)"
    lat = re.search(number + r"\s*[-\u2013]\s*" + number + r"\s*\u00b0?\s*n\b", t)
    lon = re.search(number + r"\s*[-\u2013]\s*" + number + r"\s*\u00b0?\s*w\b", t)
    if lat:
        parts["lat_bounds"] = span(list(lat.groups()))
    if lon:
        parts["lon_bounds"] = span(list(lon.groups()), negative=True)
    regions = {"gulf_of_alaska": r"gulf of alaska", "north_pacific": r"pan-pacific|north pacific|npafc zones?"}
    first = {name: m.start() for name, p in regions.items() if (m := re.search(p, t))}
    if first:
        parts["region"] = min(first, key=first.get)  # the region the text opens with
    vessels = sorted(name for name, pattern in VESSELS if re.search(pattern, t))
    if vessels:
        parts["vessels"] = vessels
    if not parts:
        return None
    parts["restricted"] = bool(re.search(r"restricted to|not covered|without|aged fish only|in practice", t))
    return parts


def temporal_parts(text) -> dict | None:
    t = clean(text)
    dates = sorted(re.findall(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b", t))
    years = sorted({int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", t)})
    if not years:
        return None
    parts: dict = {"years": years}
    if dates:
        parts["dates"] = [dates[0], dates[-1]]
        parts["months"] = [int(dates[0][5:7]), int(dates[-1][5:7])]
    else:
        named = sorted(((t.index(m), i + 1) for i, m in enumerate(MONTHS) if m in t))
        if named:
            parts["months"] = [named[0][1], named[-1][1]]
    return parts


PARTS = {"unit_of_analysis": unit_parts, "spatial_support": spatial_parts, "temporal_window": temporal_parts}


def facet_value(facet: str, text):
    """The crosswalked value of one facet: a list value (categorical) or a dict of parts (structured), or
    `unmapped`."""
    if facet in STRUCTURED:
        return PARTS[facet](text) or UNMAPPED
    return crosswalk(facet, text)


def bounds_agree(a: list[float], b: list[float]) -> bool:
    return all(abs(x - y) <= BOUND_TOLERANCE for x, y in zip(a, b))


def parts_match(a: dict, b: dict) -> bool:
    shared = [k for k in a if k in b and k != "restricted"]
    if not shared or a.get("restricted") != b.get("restricted"):
        return False
    return all(bounds_agree(a[k], b[k]) if k.endswith("_bounds") else a[k] == b[k] for k in shared)


def values_match(facet: str, a, b) -> bool:
    """Whether two crosswalked values of one facet match (see the module note)."""
    if a == UNMAPPED or b == UNMAPPED:
        return False
    if facet in STRUCTURED:
        return parts_match(a, b)
    return a == b and a not in NON_MATCHING


def facets_match(facet: str, a, b, extra_a="", extra_b="") -> bool:
    """Whether two texts of one facet match. extra_a and extra_b are each side's remainder, read only to compare
    european_age strings."""
    va, vb = facet_value(facet, a), facet_value(facet, b)
    if not values_match(facet, va, vb):
        return False
    if facet == "age_class" and va == "european_age":
        sa, sb = age_strings(a, extra_a), age_strings(b, extra_b)
        return not (sa and sb) or sa == sb
    return True
