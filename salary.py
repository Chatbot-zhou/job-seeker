"""Salary parsing and the configurable monthly-floor gate."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class SalaryInfo:
    raw: str
    low_k: float | None = None
    high_k: float | None = None
    months: int = 12
    monthly_low_k: float | None = None
    monthly_high_k: float | None = None
    monthly_mid_k: float | None = None
    negotiable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "low_k": self.low_k,
            "high_k": self.high_k,
            "months": self.months,
            "monthly_low_k": self.monthly_low_k,
            "monthly_high_k": self.monthly_high_k,
            "monthly_mid_k": self.monthly_mid_k,
            "negotiable": self.negotiable,
        }


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def parse_salary(text: str) -> SalaryInfo:
    raw = str(text or "").strip()
    compact = re.sub(r"\s+", "", raw)
    if not compact:
        return SalaryInfo(raw=raw)
    if "面议" in compact or "negotiable" in compact.lower():
        return SalaryInfo(raw=raw, negotiable=True)

    months = 12
    month_match = re.search(r"[·xX*×]?(\d{2})薪", compact)
    if month_match:
        months = int(month_match.group(1))

    # BOSS commonly renders 8-12K, 8-12K·13薪, 8K-12K.
    match = re.search(r"(\d+(?:\.\d+)?)[Kk]?[-–—~至](\d+(?:\.\d+)?)[Kk]", compact)
    if match:
        low = float(match.group(1))
        high = float(match.group(2))
    else:
        match = re.search(r"(\d+(?:\.\d+)?)[Kk][-–—~至](\d+(?:\.\d+)?)", compact)
        if match:
            low = float(match.group(1))
            high = float(match.group(2))
        else:
            single = re.search(r"(\d+(?:\.\d+)?)[Kk]", compact)
            if single:
                low = high = float(single.group(1))
            else:
                annual = re.search(r"(\d+(?:\.\d+)?)[-–—~至](\d+(?:\.\d+)?)万", compact)
                if annual:
                    low = float(annual.group(1)) * 10 / 12
                    high = float(annual.group(2)) * 10 / 12
                else:
                    daily = re.search(r"(\d+)[-–—~至](\d+)元/天", compact)
                    if daily:
                        low = float(daily.group(1)) * 21.75 / 1000
                        high = float(daily.group(2)) * 21.75 / 1000
                    else:
                        return SalaryInfo(raw=raw)

    return SalaryInfo(
        raw=raw,
        low_k=_round(low),
        high_k=_round(high),
        months=months,
        monthly_low_k=_round(low * months / 12),
        monthly_high_k=_round(high * months / 12),
        monthly_mid_k=_round((low + high) / 2 * months / 12),
    )


def evaluate_salary(text: str, minimum_k: int | float, allow_negotiable: bool = True) -> dict[str, Any]:
    info = parse_salary(text)
    minimum = float(minimum_k or 0)
    if minimum <= 0:
        return {
            "passed": True,
            "score": 100,
            "note": "薪资门槛未启用",
            "info": info.as_dict(),
        }
    if info.negotiable:
        return {
            "passed": bool(allow_negotiable),
            "score": 70 if allow_negotiable else 0,
            "note": "薪资面议，按配置放行" if allow_negotiable else "薪资面议，已按配置排除",
            "info": info.as_dict(),
        }
    if info.monthly_low_k is None:
        return {
            "passed": bool(allow_negotiable),
            "score": 60 if allow_negotiable else 0,
            "note": "薪资格式无法解析，保留人工判断" if allow_negotiable else "薪资无法解析，已排除",
            "info": info.as_dict(),
        }

    ratio = info.monthly_low_k / minimum
    if ratio >= 1.2:
        score = 100
    elif ratio >= 1.0:
        score = 85
    elif ratio >= 0.9:
        score = 60
    elif ratio >= 0.8:
        score = 40
    else:
        score = 20
    passed = ratio >= 1.0
    month_note = "" if info.months == 12 else f"（{info.months}薪折合）"
    note = (
        f"薪资下限 {info.monthly_low_k:g}K{month_note} 低于底线 {minimum:g}K"
        if not passed
        else f"薪资下限 {info.monthly_low_k:g}K{month_note} 达到底线 {minimum:g}K"
    )
    return {
        "passed": passed,
        "score": score,
        "note": note,
        "info": info.as_dict(),
    }
