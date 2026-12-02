"""Sockeye calendar, not an age or maturity estimator.

European F.O counts freshwater winters *after* the gravel winter and ocean
winters. PSC Gilbert–Rich Nb counts total winters and winters before ocean
entry (including the gravel winter): b = F + 1, N = b + O. Smolts enter in
brood + b; summer returns occur in brood + N. A winter is named for its
January, so the first ocean winter is the year *after* ocean entry.
"""

import re
from dataclasses import dataclass


def integer(n, low, high):
    if type(n) is not int or not low <= n <= high:
        raise ValueError(f'expected an integer in [{low}, {high}]')
    return n


@dataclass(frozen=True)
class Age:
    freshwater: int
    ocean: int

    def __post_init__(self):
        # Domain shared by the European and two-digit Gilbert–Rich forms.
        integer(self.freshwater, 0, 8)
        integer(self.ocean, 0, 8 - self.freshwater)

    @classmethod
    def parse(cls, label):
        if isinstance(label, str) and re.fullmatch(r'[0-9]\.[0-9]', label):
            return cls(int(label[0]), int(label[2]))
        if isinstance(label, str) and re.fullmatch(r'[1-9][1-9]', label):
            total, entry = map(int, label)
            return cls(entry - 1, total - entry)
        raise ValueError('expected European F.O or two-digit Gilbert–Rich Nb')

    @property
    def european(self):
        return f'{self.freshwater}.{self.ocean}'

    @property
    def gilbert_rich(self):
        return f'{self.freshwater + 1 + self.ocean}{self.freshwater + 1}'

    def smolt_year(self, brood_year):
        return integer(brood_year, 1, 9999) + self.freshwater + 1

    def return_year(self, brood_year):
        return self.smolt_year(brood_year) + self.ocean

    def brood_year(self, return_year):
        return integer(return_year, 1, 9999) - self.freshwater - 1 - self.ocean

    def ocean_winters(self, brood_year):
        return tuple(range(self.smolt_year(brood_year) + 1, self.return_year(brood_year) + 1))

    def at_capture(self, year, month, *, winter_ordinal):
        """Return (brood year, ordinal ocean winter) for an at-sea capture.

        The final adult age bounds but does not determine winter_ordinal;
        supply the known ordinal, not a count of completed scale annuli.
        Jan–Jun (including Feb–Apr) refers to this year's January. Use 0 for
        a known new post-smolt in that half-year: it entered this year and
        has not yet had an ocean winter. Jul–Dec refers to the approaching
        January, so the entry year's ordinal is 1. This July cut labels the
        winter; it does not predict annulus formation or ocean entry.
        """
        integer(year, 1, 9999)
        integer(month, 1, 12)
        integer(winter_ordinal, int(month >= 7), self.ocean)
        entry = year + (month >= 7) - winter_ordinal
        return entry - self.freshwater - 1, winter_ordinal