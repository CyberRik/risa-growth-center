"""Deterministic "numbers are grounded" check.

After the model answers, every number it states is extracted and matched against the pool of
numbers that appeared in this turn's tool outputs, `calculate` results, the user's own messages
and earlier (already checked) assistant turns. Matching allows for the display rounding the model
used (e.g. 1234.567 -> "1,235", 0.4523 -> "45.2%", 123456 -> "₹1.23 lakh").

Deliberately skipped: dates, times, years, IDs (C01, R0001, ...), list numbering, window lengths
("7-day"), and bare integers 0..10 (item counts like "top 3").
"""
from __future__ import annotations

import bisect
import json
import math
import re
from dataclasses import dataclass, field

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"

_BLANK_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+)?(?:[+-]\d{2}:\d{2})?"),  # ISO dates / timestamps
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?", re.I),  # clock times
    re.compile(r"\b\d{1,2}\s?[ap]\.?m\.?\b", re.I),  # 10am
    re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?(?:\s*[-–]\s*\d{1,2}(?:st|nd|rd|th)?)?\s+" + _MONTHS, re.I),  # 12-13 April
    re.compile(r"\b" + _MONTHS + r"\s+\d{1,2}(?:st|nd|rd|th)?\b", re.I),  # April 12
    re.compile(r"\b(?:19|20)\d{2}\b"),  # years
    re.compile(r"\b[A-Za-z]{1,4}[-_]?[A-Za-z]?\d+(?:-[A-Za-z0-9]+)*\b"),  # IDs: C01, R0001, AD-C06-0120, P1, Q1
    re.compile(r"\b\d+\s?-\s?(?:day|week|month|hour)s?\b", re.I),  # 7-day windows
    re.compile(r"\b(?:trailing|last|past|next|first)\s+\d+\s+(?:days?|weeks?|hours?)\b", re.I),
    re.compile(r"\b(?:top|bottom|step|day|week|rank|round|#)\s?\d+\b", re.I),
    re.compile(r"\b(?:hour|hours|hr|hrs)\s+\d{1,2}(?:\s?[-–]\s?\d{1,2})?\b", re.I),  # hour 18
    re.compile(r"\b\d{1,2}\s?[-–]\s?\d{1,2}\s?(?:h|hrs|hours|IST)\b", re.I),  # 18-19h
    re.compile(r"[×x*]\s?100\b|\b100\s?[×x*](?=\s?\d)"),  # "× 100" percent conversion in shown formulas
    re.compile(r"^\s*\d+[.)]\s", re.M),  # numbered lists
    re.compile(r"^\s*#+\s*\d+[.)]?\s", re.M),
    re.compile(r"\bhttps?://\S+"),
]

_NUM_RE = re.compile(
    r"(?<![\w.])(?P<approx>[~≈]\s?)?(?P<neg>[-−])?\s?(?P<cur>₹\s?|INR\s?|Rs\.?\s?)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<unit>\s?(?:%|percent\b|pp\b|p\.p\.|lakhs?\b|lacs?\b|L\b|crores?\b|cr\b|Cr\b|k\b|K\b|mn\b|M\b|million\b|x\b|×))?",
)

_UNIT_SCALE = {
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5,
    "crore": 1e7, "crores": 1e7, "cr": 1e7,
    "k": 1e3, "mn": 1e6, "m": 1e6, "million": 1e6,
}

SMALL_INT_SKIP = 10


@dataclass
class Mention:
    raw: str
    value: float
    tol: float
    percent: bool = False
    currency: bool = False


_NORMALIZE = {
    "‐": "-", "‑": "-", "‒": "-", "–": "–", "−": "-",
    " ": " ", " ": " ", " ": " ", " ": " ", "​": "", "‌": "", "‍": "", "﻿": "",
}
_NORM_RE = re.compile("|".join(map(re.escape, _NORMALIZE)))
# thousands separators written as narrow no-break / thin / no-break space (SI style, some models emit it).
# Plain ASCII spaces are left alone: "top 4 378" style merges of unrelated numbers would be worse.
_GROUP_SEP_RE = re.compile(r"(?<=\d)[\u202f\u2009\u00a0](?=\d{3}(?!\d))")


def normalize(text: str) -> str:
    """Map typographic hyphens/minus and exotic spaces (some models emit U+2011, U+202F, U+200B) to plain ASCII."""
    text = _GROUP_SEP_RE.sub(",", text or "")  # "4<U+202F>378" -> "4,378" (before exotic spaces become plain spaces)
    return _NORM_RE.sub(lambda m: _NORMALIZE[m.group(0)], text)


def _blank(text: str) -> str:
    for pat in _BLANK_PATTERNS:
        text = pat.sub(lambda m: " " * len(m.group(0)), text)
    return text


def extract_mentions(text: str, skip_small: bool = True) -> list[Mention]:
    """Numbers stated in a piece of model text, with the tolerance implied by their display precision."""
    if not text:
        return []
    t = _blank(normalize(text))
    out: list[Mention] = []
    for m in _NUM_RE.finditer(t):
        num = m.group("num")
        unit = (m.group("unit") or "").strip()
        unit_l = unit.lower().rstrip(".")
        cur = bool(m.group("cur"))
        approx = bool(m.group("approx"))
        try:
            base = float(num.replace(",", ""))
        except ValueError:
            continue
        decimals = len(num.split(".")[1]) if "." in num else 0
        step = 10 ** (-decimals)
        scale = _UNIT_SCALE.get(unit_l, 1.0)
        # "M" right after a non-currency number is ambiguous (could be "3 M" = million); accept it
        val = base * scale
        if m.group("neg"):
            val = -val
        tol = 0.5 * step * scale
        is_pct = unit_l in ("%", "percent", "pp", "p.p")
        # hedged numbers ("~", "about 2,000", "roughly ₹1.2 lakh") may be rounded: allow 3% / trailing-zero rounding.
        # Unhedged numbers must match to their displayed precision (so a made-up "2,000" cannot pass as 2,050).
        if not approx:
            before = t[max(0, m.start() - 14):m.start()].lower()
            approx = bool(re.search(r"(about|around|roughly|approx\.?|approximately|nearly|almost|close to)\s*$", before))
        if approx:
            tol = max(tol, abs(val) * 0.03)
            if decimals == 0 and scale == 1.0 and not is_pct:
                digits = num.replace(",", "")
                zeros = len(digits) - len(digits.rstrip("0"))
                if zeros >= 2:
                    tol = max(tol, 0.5 * 10 ** zeros)
        if (
            skip_small and decimals == 0 and scale == 1.0 and not is_pct and not cur and unit_l not in ("x", "×")
            and abs(base) <= SMALL_INT_SKIP
        ):
            continue
        out.append(Mention(raw=m.group(0).strip(), value=val, tol=tol, percent=is_pct, currency=cur))
    return out


def _walk_numbers(obj, acc: list[float]):
    if obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        if not (isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj))):
            acc.append(float(obj))
        return
    if isinstance(obj, str):
        for mm in extract_mentions_loose(obj):
            acc.append(mm)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _walk_numbers(v, acc)
        return
    if isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_numbers(v, acc)


_LOOSE_RE = re.compile(r"[-−]?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|[-−]?\d+(?:\.\d+)?")


def extract_mentions_loose(text: str) -> list[float]:
    """Every number in a source string (tool output text, user message), with unit-scaled variants."""
    vals: list[float] = []
    if not text:
        return vals
    for m in _NUM_RE.finditer(normalize(text)):
        try:
            base = float(m.group("num").replace(",", ""))
        except ValueError:
            continue
        if m.group("neg"):
            base = -base
        vals.append(base)
        unit_l = (m.group("unit") or "").strip().lower().rstrip(".")
        if unit_l in _UNIT_SCALE:
            vals.append(base * _UNIT_SCALE[unit_l])
    # also plain digits inside IDs/dates are harmless; keep only the structured ones above
    return vals


@dataclass
class NumberPool:
    values: list[float] = field(default_factory=list)
    _sorted: list[float] | None = None

    def add_obj(self, obj):
        if isinstance(obj, str):
            # tool outputs are often JSON text
            try:
                obj = json.loads(obj)
            except (ValueError, TypeError):
                pass
        _walk_numbers(obj, self.values)
        self._sorted = None

    def add_text(self, text: str):
        self.values.extend(extract_mentions_loose(text or ""))
        self._sorted = None

    def _ready(self):
        if self._sorted is None:
            vs = set()
            for v in self.values:
                vs.add(v)
                vs.add(abs(v))
            self._sorted = sorted(vs)
        return self._sorted

    def _has_near(self, target: float, tol: float) -> bool:
        s = self._ready()
        tol = tol + 1e-9 * max(1.0, abs(target))
        i = bisect.bisect_left(s, target - tol)
        return i < len(s) and s[i] <= target + tol

    def matches(self, m: Mention) -> bool:
        v, tol = m.value, m.tol
        cands = [(v, tol), (abs(v), tol)]
        if m.percent:
            # "45.2%" may be a ratio 0.452 in the data, or already a percent 45.2
            cands += [(v / 100.0, tol / 100.0), (abs(v) / 100.0, tol / 100.0)]
        for c, t in cands:
            if self._has_near(c, t):
                return True
        return False


def check_grounding(answer: str, pool: NumberPool) -> dict:
    mentions = extract_mentions(answer)
    unverified = []
    seen = set()
    for m in mentions:
        if not pool.matches(m):
            if m.raw not in seen:
                unverified.append(m.raw)
                seen.add(m.raw)
    return {"checked": len(mentions), "verified": len(mentions) - sum(1 for m in mentions if not pool.matches(m)),
            "unverified": unverified}


# ------------------------------------------------------------------ citation check
_CITE_ALIASES = {
    "overview": "get_overview", "kpis": "get_overview", "progress": "get_overview", "projection": "get_overview",
    "targets": "get_targets", "funnel": "get_funnel", "campaign_table": "get_campaign_table",
    "timeseries": "get_timeseries", "diagnostics": "get_diagnostics", "recommendations": "get_recommendations",
    "budget_reallocation": "get_budget_reallocation", "data_quality": "get_data_quality",
    "campaigns_info": "get_campaigns_info", "list_tasks": "list_tasks", "tasks": "list_tasks", "schema": "get_schema",
    "run_sql": "run_sql", "sql": "run_sql", "calculate": "calculate",
}
_CITE_RE = re.compile(r"\[\s*`?(?:get_)?([a-z_]+)", re.I)


def cited_tools(answer: str) -> set[str]:
    """Tool names the answer cites in [brackets] (e.g. "[campaign_table C02.cpr_inr]" -> get_campaign_table)."""
    out = set()
    for m in _CITE_RE.finditer(normalize(answer)):
        key = m.group(1).lower()
        if key.startswith("get_"):
            key = key[4:]
        if key in _CITE_ALIASES:
            out.add(_CITE_ALIASES[key])
    return out


def uncalled_citations(answer: str, called: set[str]) -> list[str]:
    """Cited tools that were not called this turn. A cited metric tool is also satisfied by get_overview /
    get_campaign_table when those carry the same field (the model often names the field's family)."""
    missing = []
    for t in sorted(cited_tools(answer)):
        if t in called:
            continue
        if t == "get_targets" and "get_overview" in called:
            continue
        if t in ("get_funnel", "get_targets") and "get_overview" in called:
            continue
        missing.append(t)
    return missing
