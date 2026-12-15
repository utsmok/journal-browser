"""Scale-map measurements: length and time ranges per approach.

The Luuk scale map used hand-set ranges (taxonomy.py NOTES). The mapper
keeps hand ranges as spec input and adds a measured suggestion: the
interquartile range of the length and time quantities quantulum3 finds
in the approach's stored abstracts. Quantities convert to SI (metres,
seconds) through a fixed factor table for the units abstracts use;
unknown units are skipped rather than guessed.
"""

import math
from typing import Any

import numpy as np
from quantulum3 import parser

#: unit name (quantulum3) -> SI factor for the length and time entities.
SI_FACTORS: dict[str, float] = {
    # length
    "nanometre": 1e-9,
    "micrometre": 1e-6,
    "millimetre": 1e-3,
    "centimetre": 1e-2,
    "metre": 1.0,
    "kilometre": 1e3,
    # time
    "millisecond": 1e-3,
    "second": 1.0,
    "minute": 60.0,
    "hour": 3600.0,
    "day": 86400.0,
    "week": 604800.0,
    "month": 2.6298e6,
    "year": 3.1557e7,
}

_LENGTH_UNITS = frozenset(SI_FACTORS) & {
    "nanometre",
    "micrometre",
    "millimetre",
    "centimetre",
    "metre",
    "kilometre",
}
_TIME_UNITS = frozenset(SI_FACTORS) - _LENGTH_UNITS


def _convert(value: float, unit_name: str) -> tuple[str, float] | None:
    """(dimension, SI value) when the unit is a known length or time
    unit, else None. quantulum3 carries no SI conversion, so the factor
    table is the conversion."""
    factor = SI_FACTORS.get(unit_name)
    if factor is None or not math.isfinite(value):
        return None
    if unit_name in _LENGTH_UNITS:
        return ("length", value * factor)
    if unit_name in _TIME_UNITS:
        return ("time", value * factor)
    return None


def parse_si(text: str) -> list[tuple[str, float]]:
    """All convertible length/time quantities in one text."""
    out: list[tuple[str, float]] = []
    for quantity in parser.parse(text):
        converted = _convert(quantity.value, quantity.unit.name)
        if converted is not None:
            out.append(converted)
    return out


def iqr_range(values: list[float]) -> list[float] | None:
    """Geometric IQR [q25, q75] over log10 values; None under 2 samples
    or for non-positive values (log scale)."""
    usable = [math.log10(v) for v in values if v > 0]
    if len(usable) < 2:
        return None
    q25, q75 = np.quantile(usable, [0.25, 0.75])
    return [round(float(10**q25), 8), round(float(10**q75), 8)]


def measure_texts(texts: list[str]) -> dict[str, Any]:
    """{dimension: {lo, hi, n}} over a set of texts (one approach's
    abstracts)."""
    values: dict[str, list[float]] = {"length": [], "time": []}
    for text in texts:
        if not text:
            continue
        for dimension, value in parse_si(text):
            values.setdefault(dimension, []).append(value)
    out: dict[str, Any] = {}
    for dimension, vals in values.items():
        rng = iqr_range(vals)
        if rng is not None:
            out[dimension] = {"lo": rng[0], "hi": rng[1], "n": len(vals)}
    return out
