"""Salary filter: read a job's pay as the board states it, compare with profile.yaml min_salary.

Agreed design (2026-11-28): no currency conversion, no margins. A job is compared only when its pay is in a
currency the user set a minimum for, using the TOP of its range in the same period (month x12, hour x2080 to
a year). Pay in another currency, pay that cannot be read, or no pay stated -> the job passes.

parse_pay("₹12L - ₹21L / yr") -> Pay("INR", 2100000, "year", ...). A stated pay with no period is read as
yearly: boards (Ashby "$150K – $200K") give yearly ranges without saying so; monthly and hourly pay is labelled.
"""

import re
from dataclasses import dataclass

YEAR_FACTOR = {"year": 1, "month": 12, "hour": 2080}

# Prefix symbols first (longest first, so "CA$" is not read as "$"). "$" alone is US dollars.
SYMBOLS = [("CA$", "CAD"), ("C$", "CAD"), ("A$", "AUD"), ("AU$", "AUD"), ("S$", "SGD"), ("NZ$", "NZD"),
           ("HK$", "HKD"), ("US$", "USD"), ("R$", "BRL"), ("₹", "INR"), ("€", "EUR"), ("£", "GBP"), ("¥", "JPY"),
           ("$", "USD")]
CODES = {"USD", "EUR", "GBP", "INR", "CAD", "AUD", "SGD", "CHF", "JPY", "NZD", "HKD", "SEK", "NOK", "DKK", "PLN",
         "AED", "BRL", "MXN", "ZAR", "ILS", "CNY"}
WORDS = {"rs": "INR", "rs.": "INR", "inr": "INR", "lpa": "INR", "lakh": "INR", "lakhs": "INR", "lac": "INR",
         "crore": "INR", "cr": "INR"}

NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|m|mn|l|lpa|lakhs?|lacs?|cr|crores?)?(?![a-z])", re.IGNORECASE)
MULTIPLIER = {"k": 1e3, "m": 1e6, "mn": 1e6, "l": 1e5, "lpa": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5,
              "lacs": 1e5, "cr": 1e7, "crore": 1e7, "crores": 1e7}
PERIODS = [
    ("hour", re.compile(r"/\s*h(ou)?r\b|\bper hour\b|\bhourly\b|\ban hour\b|\bp/?h\b", re.I)),
    ("month", re.compile(r"/\s*mo(nth)?\b|\bper month\b|\bmonthly\b|\ba month\b|\bp\.?m\.?(?![a-z])", re.I)),
    ("year", re.compile(r"/\s*y(ea)?r\b|\bper (year|annum)\b|\bannual(ly)?\b|\ba year\b|\byearly\b|\bp\.?a\.?(?![a-z])|\blpa\b|\bctc\b", re.I)),
]


@dataclass(frozen=True)
class Pay:
    currency: str
    top: float  # highest amount stated, whole units
    period: str  # year | month | hour
    period_stated: bool  # False: no period in the text, read as yearly

    def per_year(self) -> float:
        return self.top * YEAR_FACTOR[self.period]


def _currency(text: str) -> str | None:
    for symbol, code in SYMBOLS:
        if symbol in text:
            if symbol == "$" and re.search(r"[A-Z]{1,2}\$", text):
                continue  # some other dollar already matched above or unknown (e.g. "MX$"): not USD
            return code
    for code in re.findall(r"\b[A-Z]{3}\b", text):
        if code in CODES:
            return code
    for word in re.findall(r"[a-z.]+", text.lower()):
        if word in WORDS:
            return WORDS[word]
    return None


def parse_pay(text: str) -> Pay | None:
    """Pay stated in `text`, or None when there is no readable amount with a currency."""
    if not text:
        return None
    currency = _currency(text)
    if currency is None:
        return None
    amounts = []
    for number, unit in NUMBER.findall(text.replace(" ", "").replace(" ", "")):
        value = float(number.replace(",", ""))
        value *= MULTIPLIER.get(unit.lower(), 1) if unit else 1
        amounts.append(value)
    amounts = [a for a in amounts if a >= 1]
    if not amounts:
        return None
    for period, pattern in PERIODS:
        if pattern.search(text):
            return Pay(currency, max(amounts), period, True)
    return Pay(currency, max(amounts), "year", False)


def below_minimum(text: str, minimums) -> str | None:
    """A plain reason if the stated pay is below the user's minimum in the same currency, else None.
    `minimums` is profile.min_salary (currency, amount, period)."""
    pay = parse_pay(text)
    if pay is None:
        return None
    for minimum in minimums:
        if minimum.currency != pay.currency:
            continue
        wanted = minimum.amount * YEAR_FACTOR[minimum.period]
        if pay.per_year() < wanted:
            return (f"pays up to {text.strip()}, below your {minimum.currency} {minimum.amount:,.0f} "
                    f"per {minimum.period}")
        return None
    return None
