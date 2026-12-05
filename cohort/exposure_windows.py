"""Calendar conventions for the D2 exposure product (not fish locations)."""

import calendar
import csv
import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from cohort.calendar import Age
from cohort import recipe_evidence

DAY = timedelta(days=1)
BOXES = {'bc_seak_shelf': (51, 58, -137, -128), 'ebs_shelf': (55, 60, -170, -157),
         'goa_winter': (46, 58, -160, -130)}
SYSTEM = {'PSC:7 Chilko': 'Fraser', 'ADF&G:Egegik District': 'Bristol Bay',
          'ADF&G:Egegik River': 'Bristol Bay', 'ADF&G:Kvichak River': 'Bristol Bay'}


def paths(files):
    result = set()
    for path in files:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() not in recipe_evidence.LEGACY_D1:
            raise ValueError('exposure windows require pinned legacy D1 observations')
        with io.StringIO(raw.decode('utf-8-sig'), newline='') as fp:
            for row in csv.DictReader(fp):
                if row['age_basis'] in ('European F.O', 'Gilbert-Rich') and '2015' <= row['brood_year'] <= '2019':
                    result.add((row['stock'], int(row['brood_year']), Age.parse(row['age']).european))
    if not result:
        raise ValueError('no full D1 age paths in scope')
    return sorted(result)


@dataclass(frozen=True)
class Window:
    stage: str
    ordinal: int | None
    region: str
    start: date | None
    end: date | None

    def days(self):
        if self.start is not None:
            for i in range((self.end - self.start).days + 1):
                yield self.start + i * DAY


def windows(stock, brood, age):
    age = Age.parse(age)
    fraser = SYSTEM[stock] == 'Fraser'
    fresh = ('chilko_outlet' if fraser else 'kvichak_freshwater' if stock == 'ADF&G:Kvichak River'
             else 'bristol_bay_freshwater')
    shelf = 'bc_seak_shelf' if fraser else 'ebs_shelf'
    smolt, adult = age.smolt_year(brood), age.return_year(brood)

    def window(stage, region, sy, sm, ey, em, ordinal=None):
        return Window(stage, ordinal, region, date(sy, sm, 1), date(ey, em, calendar.monthrange(ey, em)[1]))

    yield window('incubation', fresh, brood, 9 if fraser else 8, brood + 1, 4)
    if age.freshwater:
        yield window('lake_rearing', fresh, brood + 1, 5, smolt, 3 if fraser else 4)
    else:
        yield Window('lake_rearing', None, fresh, None, None)
    yield window('outmigration', fresh, smolt, 4 if fraser else 5, smolt, 5 if fraser else 6)
    yield window('first_marine_summer', shelf, smolt, 6 if fraser else 7, smolt, 10)
    for k, year in enumerate(age.ocean_winters(brood), 1):
        yield window('ocean_winter', 'goa_winter', year - 1, 12, year, 4, k)
    yield window('return_migration', shelf, adult, 6, adult, 8 if fraser else 7)


def needed(cohorts):
    days = defaultdict(set)
    for key in cohorts:
        for w in windows(*key):
            days[w.region].update(w.days())
    return days