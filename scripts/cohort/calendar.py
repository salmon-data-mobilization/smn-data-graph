#!/usr/bin/env python3
"""Brood years and approximate stage windows for Pacific salmon cohorts, in either age notation.

Age notation. European age f.w counts f winters in fresh water after the winter in the gravel, then w ocean winters.
Total age is f + w + 1 years from the spawning year. Gilbert-Rich T_s (written "4_2") gives the total age T and, as
the subscript s, the number of freshwater years counting the year of emergence, so s = f + 1: 4_2 is 1.2, 3_1 is 0.2
(a sea-type fish that went to sea in its first summer) and 5_3 is 2.2. european_to_gilbert_rich and
gilbert_rich_to_european convert, and parse_age reads either.

Conventions.
- A winter year Y names the calendar year in which an ocean winter ends: the winter of November Y-1 to April Y. A
  capture date from November on belongs to the winter that ends in the next calendar year.
- A fish of European age f.w caught in its w-th ocean winter of winter year Y entered the sea in Y - w and has brood
  year Y - w - f - 1. The brood year is the calendar year of spawning, so a sockeye 1.2 caught in winter 2019 in its
  second ocean winter has brood year 2015 and returns to spawn in 2019.
- Fish caught outside winter (May to October) count ocean_winters as the winters already completed; the same formula
  applies with Y the capture year.
- Pink salmon go to sea as fry in the spring after spawning and live one ocean winter, so a pink salmon caught in
  winter Y has brood year Y - 2 and returns in Y.
- Return year is the calendar year of the spawning migration: entry year plus ocean winters.

Annulus convention for fish caught at sea. A scale age w counts the ocean winters whose annulus is on the scale. For
a fish caught from May to October all w winters are complete and nothing is ambiguous. For a fish caught from
November to April the winter in progress (the one that ends in the winter year) is in the scale's edge growth, and
the rule here, as in ADF&G and IYS scale ages, is that the winter in progress is counted: w includes it. So a
sockeye aged 1.1 caught in March 2022 is in its first ocean winter (November 2021 to April 2022), entered the sea in
2021, has brood year 2019 and returns in 2022. Zero tolerance on years: everything is integer arithmetic. If the
reader did not count the winter in progress, the same record means a cohort one year earlier (entered 2020, brood
2018). A record caught from November to April whose convention is not stated is therefore ambiguous: crosswalk
computes it under the rule above, sets ambiguous, names the flag winter_in_progress and gives the other reading as
`alternative`; pass annulus="counted" or "not_counted" to settle it. Months May to October are never flagged.

Windows are approximate (typical timing for Fraser and Gulf of Alaska stocks, not stock-specific) and are meant for
asking which cohorts could have been at sea during a survey, not for dating an individual fish. Only sockeye and
pink are tabled. This file is named calendar.py by the project's choice and shadows the standard library module when
its folder is first on sys.path; it imports only modules that do not need the standard one, and is best run with -I.

crosswalk(freshwater, ocean, brood=..., month=...) gives the ocean-entry year, the return year and the Gilbert-Rich
form of an age from its brood year; with a capture year and month instead of the brood year (capture_year=...,
month=...) it gives the brood year. CLI: `calendar.py crosswalk --age 1.1 --capture 2022-03` and
`calendar.py crosswalk --freshwater 1 --ocean 2 --brood 2015 --month 7`.

CLI: `calendar.py overlap --species sockeye --winters 2019,2020,2022 --ages 1.1,1.2,1.3,2.2,2.3` prints, for each
winter, the brood years and return years of every age class that was at sea.
Exit codes: 0 written, 2 invalid input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys

CONVENTIONS = ("european", "gilbert_rich")
ANNULUS = ("counted", "not_counted")  # whether a winter in progress at capture is in the scale age
SUBSCRIPTS = str.maketrans("0123456789", "\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089")
WINTER_START_MONTH = 11  # a capture from November on belongs to the winter that ends next calendar year

# (month, day) windows per species. Spawning and incubation fall in the brood year and the following spring;
# outmigration is in the ocean-entry year; the return window is in the return year.
SPECIES = {
    "sockeye": {"spawning": ((8, 15), (10, 31)), "incubation": ((9, 1), (5, 15)), "outmigration": ((5, 1), (7, 15)),
                "return": ((6, 1), (10, 31)), "freshwater_winters": range(0, 4), "ocean_winters": range(1, 5)},
    "pink": {"spawning": ((8, 15), (10, 31)), "incubation": ((9, 1), (5, 31)), "outmigration": ((3, 15), (6, 15)),
             "return": ((7, 15), (10, 15)), "freshwater_winters": range(0, 1), "ocean_winters": range(1, 2)},
}
OCEAN_WINTER = ((11, 1), (4, 30))  # the winter ending in the ocean winter's winter year
AGE = re.compile(r"^\s*(\d+)\s*(?:\.|_)\s*(\d+)\s*$")


def european_to_gilbert_rich(freshwater: int, ocean: int) -> tuple[int, int]:
    """European f.w to Gilbert-Rich (total age, freshwater years): 1.2 -> (4, 2)."""
    return freshwater + ocean + 1, freshwater + 1


def gilbert_rich_to_european(total: int, freshwater_years: int) -> tuple[int, int]:
    """Gilbert-Rich (total age, freshwater years) to European (f, w): (4, 2) -> (1, 2)."""
    freshwater, ocean = freshwater_years - 1, total - freshwater_years
    if freshwater < 0 or ocean < 0:
        raise ValueError(f"not a valid Gilbert-Rich age: {total}_{freshwater_years}")
    return freshwater, ocean


def parse_age(text: str) -> tuple[int, int]:
    """European (f, w) from "1.2" (European) or "4_2" (Gilbert-Rich)."""
    m = AGE.match(text)
    if not m:
        raise ValueError(f"cannot read age {text!r}: use European f.w (1.2) or Gilbert-Rich T_s (4_2)")
    a, b = int(m.group(1)), int(m.group(2))
    return gilbert_rich_to_european(a, b) if "_" in text else (a, b)


def format_age(freshwater: int, ocean: int) -> str:
    total, years = european_to_gilbert_rich(freshwater, ocean)
    return f"{freshwater}.{ocean} ({total}_{years})"


def as_date(value) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))


def winter_year(capture_date) -> int:
    """The calendar year in which the winter containing or following the capture date ends."""
    d = as_date(capture_date)
    return d.year + (d.month >= WINTER_START_MONTH)


def european_freshwater(freshwater_age: int, convention: str) -> int:
    if convention not in CONVENTIONS:
        raise ValueError(f"convention must be one of {CONVENTIONS}")
    return freshwater_age - 1 if convention == "gilbert_rich" else freshwater_age


def brood_year(capture_date, ocean_winters: int, freshwater_age: int, convention: str = "european") -> int:
    """Brood year of a fish caught on capture_date in its ocean_winters-th ocean winter (winters completed, if caught
    from May to October). freshwater_age is f in the European convention, or the Gilbert-Rich subscript (f + 1)."""
    if ocean_winters < 1:
        raise ValueError("ocean_winters must be at least 1: a fish at sea has lived through its first ocean winter")
    f = european_freshwater(freshwater_age, convention)
    if f < 0:
        raise ValueError("freshwater age is below zero")
    return winter_year(capture_date) - ocean_winters - f - 1


def window(start: tuple[int, int], end: tuple[int, int], start_year: int, end_year: int) -> dict:
    return {"start": dt.date(start_year, *start).isoformat(), "end": dt.date(end_year, *end).isoformat()}


def stage_windows(species: str, brood: int, freshwater_age: int, ocean_age: int) -> list[dict]:
    """Approximate calendar windows, in order, for spawning, incubation, freshwater rearing (none when the fish goes
    to sea in its first year), smolt outmigration, each ocean winter and the return. Ages are European (f and w).
    Raises ValueError for a species that is not tabled or an age it does not show."""
    if species not in SPECIES:
        raise ValueError(f"no windows for {species!r}; tabled species: {', '.join(SPECIES)}")
    t = SPECIES[species]
    if freshwater_age not in t["freshwater_winters"] or ocean_age not in t["ocean_winters"]:
        raise ValueError(f"{species} is not tabled at age {freshwater_age}.{ocean_age}")
    entry = brood + freshwater_age + 1
    stages = [{"stage": "spawning", **window(*t["spawning"], brood, brood)},
              {"stage": "incubation", **window(*t["incubation"], brood, brood + 1)}]
    if freshwater_age:
        stages.append({"stage": "freshwater rearing", **window((5, 1), (4, 30), brood + 1, entry)})
    stages.append({"stage": "smolt outmigration", **window(*t["outmigration"], entry, entry)})
    for k in range(1, ocean_age + 1):
        stages.append({"stage": f"ocean winter {k}", "winter_year": entry + k, **window(*OCEAN_WINTER, entry + k - 1, entry + k)})
    stages.append({"stage": "return", **window(*t["return"], entry + ocean_age, entry + ocean_age)})
    return stages


def overlap(species: str, winters: list[int], ages: list[str]) -> list[dict]:
    """For each winter year and age class, the cohorts at sea: for each ocean winter k up to the age's w, the brood
    year, the entry year and the return year. A fish in its k-th winter of winter year Y entered in Y - k."""
    rows = []
    for y in winters:
        for text in ages:
            f, w = parse_age(text)
            stage_windows(species, 2000, f, w)  # reject ages the species does not show
            for k in range(1, w + 1):
                rows.append({"winter": y, "age": format_age(f, w), "ocean_winter": k, "brood_year": y - k - f - 1,
                             "entry_year": y - k, "return_year": y - k + w})
    return rows


def in_winter(month: int) -> bool:
    """Whether the month falls in the ocean winter (November to April), when a winter is in progress."""
    return month >= WINTER_START_MONTH or month <= OCEAN_WINTER[1][0]


def crosswalk(freshwater: int, ocean: int, brood: int | None = None, capture_year: int | None = None,
              month: int | None = None, annulus: str | None = None) -> dict:
    """The calendar of one age class, from the brood year or from a capture year and month (not both). European
    freshwater age f and ocean age w (the ocean winters on the scale; see the module note on the winter in progress).
    Returns the brood year, ocean-entry year (the spring of smolt outmigration, brood + f + 1), return year (entry + w)
    and the age in both notations; given a month, also the capture year or month used. Fish caught November to April
    with annulus unset are ambiguous: the result is computed with the winter in progress counted, `ambiguous` is true,
    `flags` holds winter_in_progress and `alternative` the years if it was not counted. For a fish caught at sea,
    the return year assumes it matures at the ocean age on its scale; each later winter at sea adds one year."""
    if (brood is None) == (capture_year is None):
        raise ValueError("give the brood year or the capture year, one of them")
    if brood is not None and capture_year is not None:
        raise ValueError("give the brood year or the capture year, not both")
    if freshwater < 0 or ocean < 1:
        raise ValueError("freshwater age must be at least 0 and ocean age at least 1")
    if annulus is not None and annulus not in ANNULUS:
        raise ValueError(f"annulus must be one of {ANNULUS}")
    if month is not None and not 1 <= month <= 12:
        raise ValueError("month must be 1 to 12")
    if capture_year is not None and month is None:
        raise ValueError("a capture year needs the capture month")

    def years(counted: bool) -> dict:
        shift = 0 if counted or month is None or not in_winter(month) else 1  # a winter not in the scale age
        if capture_year is not None:
            winter = capture_year + (month >= WINTER_START_MONTH)
            entry = winter - ocean - shift
        else:
            entry = brood + freshwater + 1
        out = {"brood_year": entry - freshwater - 1, "entry_year": entry, "return_year": entry + ocean}
        if month is not None:
            out["capture_year"] = capture_year if capture_year is not None else entry + ocean + shift - (month >= WINTER_START_MONTH)
        return out

    ambiguous = month is not None and in_winter(month) and annulus is None
    total, years_fw = european_to_gilbert_rich(freshwater, ocean)
    result = {"age": {"european": f"{freshwater}.{ocean}", "gilbert_rich": f"{total}_{years_fw}",
                      "gilbert_rich_subscript": f"{total}{str(years_fw).translate(SUBSCRIPTS)}", "total_age": total},
              **years(annulus != "not_counted"), "month": month,
              "annulus": annulus or ("counted" if month is not None and in_winter(month) else None),
              "ambiguous": ambiguous, "flags": ["winter_in_progress"] if ambiguous else []}
    if ambiguous:
        result["alternative"] = {"annulus": "not_counted", **years(False)}
    return result


def parse_capture(text: str) -> tuple[int, int]:
    """(year, month) from "2022-03" or a full ISO date."""
    m = re.match(r"^\s*(\d{4})-(\d{2})(?:-\d{2})?\s*$", text)
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise ValueError(f"cannot read capture {text!r}: use YYYY-MM or YYYY-MM-DD")
    return int(m.group(1)), int(m.group(2))


def render_overlap(rows: list[dict]) -> str:
    lines = []
    for y in dict.fromkeys(r["winter"] for r in rows):
        lines.append(f"winter {y}")
        for r in (r for r in rows if r["winter"] == y):
            lines.append(f"  age {r['age']}, ocean winter {r['ocean_winter']}: brood {r['brood_year']}, "
                         f"entered sea {r['entry_year']}, returns {r['return_year']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("overlap", help="which brood years were at sea in each expedition winter")
    o.add_argument("--species", required=True)
    o.add_argument("--winters", required=True, help="comma-separated winter years, e.g. 2019,2020,2022")
    o.add_argument("--ages", required=True, help="comma-separated ages, European (1.2) or Gilbert-Rich (4_2)")
    x = sub.add_parser("crosswalk", help="brood year, ocean-entry year, return year and Gilbert-Rich form of an age")
    x.add_argument("--age", help="European f.w (1.2) or Gilbert-Rich T_s (4_2)")
    x.add_argument("--freshwater", type=int, help="European freshwater age f, instead of --age")
    x.add_argument("--ocean", type=int, help="ocean age w, instead of --age")
    x.add_argument("--brood", type=int, help="brood year; the capture month is then optional")
    x.add_argument("--capture", help="capture year and month (2022-03) or date, instead of --brood")
    x.add_argument("--month", type=int, help="capture month, with --brood")
    x.add_argument("--annulus", choices=ANNULUS, help="whether the winter in progress is in the scale age")
    a = p.parse_args(argv)
    if a.cmd == "crosswalk":
        try:
            f, w = parse_age(a.age) if a.age else (a.freshwater, a.ocean)
            if f is None or w is None:
                raise ValueError("give --age, or --freshwater and --ocean")
            year, month = parse_capture(a.capture) if a.capture else (None, a.month)
            print(json.dumps(crosswalk(f, w, brood=a.brood, capture_year=year, month=month, annulus=a.annulus),
                             indent=1, ensure_ascii=False))
        except ValueError as e:
            print(f"input error: {e}", file=sys.stderr)
            return 2
        return 0
    try:
        rows = overlap(a.species, [int(y) for y in a.winters.split(",")], [x for x in a.ages.split(",") if x.strip()])
    except ValueError as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2
    print(render_overlap(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
