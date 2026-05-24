"""
text_processor.py — TTS text preprocessing pipeline
=====================================================
Transforms raw user text into clean, speakable text before it reaches Kokoro.

Pipeline order (matters — don't rearrange casually):
  1. Unicode normalise (NFC)
  2. Strip zero-width & invisible control characters
  3. Remove emojis / pictographs
  4. Expand URLs              → "example dot com"
  5. Expand email addresses   → "user at example dot com"
  6. Expand currency          → "$42.50"  → "forty-two dollars and fifty cents"
  7. Expand percentages       → "98.6%"   → "ninety-eight point six percent"
  8. Expand times             → "3:45pm"  → "three forty-five p m"
  9. Expand dates             → "2024-01-15" → "January fifteenth twenty twenty-four"
 10. Expand ordinals          → "21st" → "twenty-first"
 11. Expand plain numbers     → "1000" → "one thousand"
 12. Expand common symbols    → "+" → "plus", "°C" → "degrees Celsius" …
 13. Expand abbreviations     → "Dr." → "Doctor", "e.g." → "for example" …
 14. Collapse repeated punct  → "!!!" → "!"
 15. Strip any remaining non-ASCII (replace with space)
 16. Collapse whitespace
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

# ── optional: num2words (fallback to manual if missing) ────────────────────
try:
    from num2words import num2words as _num2words
    _HAS_NUM2WORDS = True
except ImportError:                          # pragma: no cover
    _HAS_NUM2WORDS = False


# ===========================================================================
# Tiny number-to-words fallback (handles integers up to trillions)
# Used only when num2words is not installed.
# ===========================================================================
_ONES = [
    "", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_ORDINAL_SUFFIXES = {
    "one": "first", "two": "second", "three": "third", "five": "fifth",
    "eight": "eighth", "nine": "ninth", "twelve": "twelfth",
}


def _int_to_words(n: int) -> str:
    """Convert a non-negative integer to English words."""
    if n < 0:
        return "negative " + _int_to_words(-n)
    if n == 0:
        return "zero"
    if n < 20:
        return _ONES[n]
    if n < 100:
        rest = _ONES[n % 10]
        return _TENS[n // 10] + ("-" + rest if rest else "")
    if n < 1_000:
        rem = n % 100
        rest = _int_to_words(rem) if rem else ""
        return _ONES[n // 100] + " hundred" + (" " + rest if rest else "")
    if n < 1_000_000:
        rem = n % 1_000
        rest = _int_to_words(rem) if rem else ""
        return _int_to_words(n // 1_000) + " thousand" + (" " + rest if rest else "")
    if n < 1_000_000_000:
        rem = n % 1_000_000
        rest = _int_to_words(rem) if rem else ""
        return _int_to_words(n // 1_000_000) + " million" + (" " + rest if rest else "")
    rem = n % 1_000_000_000
    rest = _int_to_words(rem) if rem else ""
    return _int_to_words(n // 1_000_000_000) + " billion" + (" " + rest if rest else "")


def _to_ordinal(n: int) -> str:
    words = _int_to_words(n)
    for suffix, replacement in _ORDINAL_SUFFIXES.items():
        if words.endswith(suffix):
            return words[: -len(suffix)] + replacement
    if words.endswith("t"):        # "eight" → "eighth" handled above
        return words + "h"
    return words + "th"


def number_to_words(value: float | int, is_ordinal: bool = False) -> str:
    if _HAS_NUM2WORDS:
        try:
            to_type = "ordinal" if is_ordinal else "cardinal"
            return _num2words(value, to=to_type, lang="en")
        except Exception:
            pass
    # fallback
    if isinstance(value, float):
        int_part, frac_part = str(value).split(".")
        words = _int_to_words(int(int_part))
        if frac_part.lstrip("0"):
            words += " point " + " ".join(_ONES[int(d)] if int(d) < 20 else _TENS[int(d)//10] for d in frac_part)
        return words
    if is_ordinal:
        return _to_ordinal(int(value))
    return _int_to_words(int(value))


# ===========================================================================
# Currency table
# ===========================================================================
CURRENCY_MAP: dict[str, tuple[str, str]] = {
    "$":  ("dollar",  "cent"),
    "£":  ("pound",   "penny|pence"),
    "€":  ("euro",    "cent"),
    "¥":  ("yen",     "sen"),
    "₹":  ("rupee",   "paisa"),
    "₩":  ("won",     "jeon"),
    "₿":  ("bitcoin", "satoshi"),
    "¢":  ("cent",    ""),
}
# Also handle ASCII "USD", "EUR" etc.
CURRENCY_CODE_MAP: dict[str, tuple[str, str]] = {
    "USD": ("dollar", "cent"),
    "EUR": ("euro",   "cent"),
    "GBP": ("pound",  "penny|pence"),
    "JPY": ("yen",    "sen"),
    "INR": ("rupee",  "paisa"),
}


def _pluralise(unit: str, n: float) -> str:
    """Return singular or plural, handling 'penny|pence' style entries."""
    if "|" in unit:
        sing, plur = unit.split("|")
        return sing if n == 1 else plur
    return unit if n == 1 else unit + "s"


def _expand_currency(symbol: str, amount_str: str) -> str:
    major_unit, minor_unit = CURRENCY_MAP.get(symbol, ("unit", "subunit"))
    amount_str = amount_str.replace(",", "")
    try:
        amount = float(amount_str)
    except ValueError:
        return symbol + amount_str

    major_n = int(amount)
    minor_n = round((amount - major_n) * 100)

    parts = []
    if major_n or not minor_n:
        parts.append(f"{number_to_words(major_n)} {_pluralise(major_unit, major_n)}")
    if minor_n and minor_unit:
        parts.append(f"{number_to_words(minor_n)} {_pluralise(minor_unit, minor_n)}")
    return " and ".join(parts) if parts else "zero " + _pluralise(major_unit, 0)


# ===========================================================================
# Abbreviation table
# ===========================================================================
ABBREVIATIONS: dict[str, str] = {
    # Titles
    r"\bDr\.": "Doctor",
    r"\bMr\.": "Mister",
    r"\bMrs\.": "Missus",
    r"\bMs\.": "Miss",
    r"\bProf\.": "Professor",
    r"\bSt\.": "Saint",
    r"\bAve\.": "Avenue",
    r"\bBlvd\.": "Boulevard",
    r"\bRd\.": "Road",
    # Latin
    r"\be\.g\.": "for example",
    r"\bi\.e\.": "that is",
    r"\betc\.": "etcetera",
    r"\bvs\.": "versus",
    r"\bviz\.": "namely",
    r"\bcf\.": "compare",
    # Common
    r"\bapprox\.": "approximately",
    r"\bmax\.": "maximum",
    r"\bmin\.": "minimum",
    r"\bno\.": "number",
    r"\bpp\.": "pages",
    r"\bp\.": "page",
    r"\bvol\.": "volume",
    r"\bfig\.": "figure",
    r"\bsec\.": "section",
    r"\bch\.": "chapter",
    r"\bpg\.": "page",
    r"\btel\.": "telephone",
    r"\bfax\.": "facsimile",
    r"\bco\.": "company",
    r"\bcorp\.": "corporation",
    r"\binc\.": "incorporated",
    r"\bltd\.": "limited",
    r"\bdept\.": "department",
    r"\bgovt\.": "government",
    r"\buniv\.": "university",
    # Units (expand to spoken form)
    r"\bkm/h\b": "kilometres per hour",
    r"\bmph\b": "miles per hour",
    r"\bkph\b": "kilometres per hour",
    r"\bkWh\b": "kilowatt hours",
    r"\bkW\b": "kilowatts",
    r"\bMW\b": "megawatts",
    r"\bGW\b": "gigawatts",
    r"\bGB\b": "gigabytes",
    r"\bMB\b": "megabytes",
    r"\bKB\b": "kilobytes",
    r"\bTB\b": "terabytes",
    r"\bHz\b": "hertz",
    r"\bkHz\b": "kilohertz",
    r"\bMHz\b": "megahertz",
    r"\bGHz\b": "gigahertz",
    r"\bcm\b": "centimetres",
    r"\bmm\b": "millimetres",
    r"\bkg\b": "kilograms",
    r"\bmg\b": "milligrams",
    r"\bml\b": "millilitres",
    r"\blbs?\b": "pounds",
    r"\boz\b": "ounces",
    r"(?<=\d)\s*ft\b": " feet",
    r"(?<=\d)\s*in\b": " inches",
    r"\byd\b": "yards",
    r"\bmi\b": "miles",
}

# ===========================================================================
# Symbol → spoken word
# ===========================================================================
SYMBOL_MAP: list[tuple[str, str]] = [
    # Must keep order — longer patterns first to avoid partial matches
    (r"°[Cc]\b",        "degrees Celsius"),
    (r"°[Ff]\b",        "degrees Fahrenheit"),
    (r"°[Kk]\b",        "degrees Kelvin"),
    (r"°",              "degrees"),
    (r"™",              "trademark"),
    (r"®",              "registered"),
    (r"©",              ""),            # strip © — the word "Copyright" usually precedes it
    (r"→",              "to"),
    (r"←",              "from"),
    (r"↑",              "up"),
    (r"↓",              "down"),
    (r"≈",              "approximately"),
    (r"≠",              "not equal to"),
    (r"≤",              "less than or equal to"),
    (r"≥",              "greater than or equal to"),
    (r"<",              "less than"),
    (r">",              "greater than"),
    (r"×",              "times"),
    (r"÷",              "divided by"),
    (r"√",              "square root of"),
    (r"∞",              "infinity"),
    (r"∑",              "sum of"),
    (r"∏",              "product of"),
    (r"∫",              "integral of"),
    (r"∂",              "partial derivative of"),
    (r"π",              "pi"),
    (r"α",              "alpha"),
    (r"β",              "beta"),
    (r"γ",              "gamma"),
    (r"δ",              "delta"),
    (r"μ",              "mu"),
    (r"σ",              "sigma"),
    (r"τ",              "tau"),
    (r"φ",              "phi"),
    (r"ω",              "omega"),
    (r"&amp;",          "and"),
    (r"&",              "and"),
    (r"\|",             "or"),
    (r"#(?=\d)",        "number"),
    (r"#",              "hashtag"),
    (r"@",              "at"),
    (r"\+",             "plus"),
    (r"=",              "equals"),
    (r"~",              "approximately"),
    (r"…",              ""),            # ellipsis → natural pause via punctuation
    (r"\.\.\.",         ""),
]

# ===========================================================================
# Month names for date expansion
# ===========================================================================
_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_MONTH_ABBR = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _expand_date_ymd(m: re.Match) -> str:
    """2024-01-15 → January fifteenth, twenty twenty-four"""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return m.group(0)
    return f"{_MONTHS[mo-1]} {number_to_words(d, is_ordinal=True)}, {number_to_words(y)}"


def _expand_date_dmy(m: re.Match) -> str:
    """15/01/2024 or 15-01-2024 → fifteenth of January, twenty twenty-four"""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return m.group(0)
    return f"{number_to_words(d, is_ordinal=True)} of {_MONTHS[mo-1]}, {number_to_words(y)}"


def _expand_time(m: re.Match) -> str:
    """3:45pm → three forty-five p m  |  14:30 → fourteen thirty"""
    h, mins = int(m.group(1)), int(m.group(2))
    ampm = (m.group(3) or "").strip().lower().replace(".", "")
    h_words = number_to_words(h)
    if mins == 0:
        m_words = "o'clock" if not ampm else ""
    elif mins < 10:
        m_words = "oh " + number_to_words(mins)
    else:
        m_words = number_to_words(mins)
    result = h_words + (" " + m_words if m_words else "")
    if ampm == "am":
        result += " a m"
    elif ampm == "pm":
        result += " p m"
    return result.strip()


# ===========================================================================
# Invisible / control character ranges to strip
# ===========================================================================
# Covers: zero-width space, zero-width non-joiner, zero-width joiner,
#         left-to-right/right-to-left marks, soft hyphen, BOM, etc.
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u206a-\u206f\ufeff\ufff9-\ufffb]"
)

# Emoji & pictograph unicode ranges
_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"   # emoticons
    "\U0001F300-\U0001F5FF"   # misc symbols & pictographs
    "\U0001F680-\U0001F6FF"   # transport & map
    "\U0001F700-\U0001F77F"   # alchemical symbols
    "\U0001F780-\U0001F7FF"   # geometric shapes extended
    "\U0001F800-\U0001F8FF"   # supplemental arrows
    "\U0001F900-\U0001F9FF"   # supplemental symbols & pictographs
    "\U0001FA00-\U0001FA6F"   # chess symbols
    "\U0001FA70-\U0001FAFF"   # symbols & pictographs extended-A
    "\U00002702-\U000027B0"   # dingbats
    "\U000024C2-\U0001F251"   # enclosed characters
    "\u2600-\u26FF"           # misc symbols (☀ ☁ ☂ …)
    "\u2700-\u27BF"           # dingbats
    "\uFE00-\uFE0F"           # variation selectors
    "\U0001F1E0-\U0001F1FF"   # flags
    "]+",
    flags=re.UNICODE,
)

# Keycap emoji sequences like 1️⃣
_KEYCAP_RE = re.compile(r"(\d)\uFE0F\u20E3")


def _strip_emoji(text: str) -> str:
    # First convert keycap sequences to their digit
    text = _KEYCAP_RE.sub(r"\1", text)
    return _EMOJI_RE.sub(" ", text)


# ===========================================================================
# URL / email patterns
# ===========================================================================
_URL_RE = re.compile(
    r"https?://[^\s<>\"']+|www\.[^\s<>\"']+",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def _expand_url(m: re.Match) -> str:
    url = m.group(0)
    # strip protocol
    url = re.sub(r"^https?://", "", url)
    # domain parts
    url = url.replace("www.", "")
    url = url.replace(".", " dot ").replace("/", " slash ").replace("-", " dash ")
    return url


def _expand_email(m: re.Match) -> str:
    local, domain = m.group(0).split("@", 1)
    domain = domain.replace(".", " dot ")
    return f"{local} at {domain}"


# ===========================================================================
# Ordinal pattern  (must run BEFORE plain number expansion)
# ===========================================================================
_ORDINAL_RE = re.compile(r"\b(\d+)(st|nd|rd|th)\b", re.IGNORECASE)


def _expand_ordinal(m: re.Match) -> str:
    return number_to_words(int(m.group(1)), is_ordinal=True)


# ===========================================================================
# Number patterns (run AFTER ordinals)
# ===========================================================================
# Match integers/decimals with optional thousands commas
_NUMBER_RE = re.compile(r"-?\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|-?\b\d+(?:\.\d+)?\b")


def _expand_number(m: re.Match) -> str:
    raw = m.group(0).replace(",", "")
    try:
        # Don't expand bare single digit after "step N" – already words after ordinal pass
        if "." in raw:
            val: float | int = float(raw)
        else:
            val = int(raw)
        return number_to_words(val)
    except ValueError:
        return m.group(0)


# ===========================================================================
# Main preprocessing function
# ===========================================================================

def preprocess(text: str, *, debug: bool = False) -> str:
    """
    Full TTS preprocessing pipeline.
    Returns clean, speakable text.
    """
    steps: list[tuple[str, str]] = []

    def _step(label: str, fn, *args, **kwargs) -> None:
        nonlocal text
        text = fn(text, *args, **kwargs)
        if debug:
            steps.append((label, text))

    # ── 1. Unicode normalise ────────────────────────────────────────────────
    _step("unicode_norm", lambda t: unicodedata.normalize("NFC", t))

    # ── 2. Strip invisible / zero-width characters ──────────────────────────
    _step("strip_invisible", lambda t: _INVISIBLE_RE.sub("", t))

    # ── 3. Remove emojis ────────────────────────────────────────────────────
    _step("strip_emoji", lambda t: _strip_emoji(t))

    # ── 4. Expand emails (before URLs so @ is handled) ──────────────────────
    _step("expand_email", lambda t: _EMAIL_RE.sub(_expand_email, t))

    # ── 5. Expand URLs ───────────────────────────────────────────────────────
    _step("expand_url", lambda t: _URL_RE.sub(_expand_url, t))

    # ── 6. Expand currency ───────────────────────────────────────────────────
    def _expand_currencies(t: str) -> str:
        # Symbol prefix: $1,234.56  £99  €3.50  etc.
        for sym in CURRENCY_MAP:
            if sym == "¢":
                continue
            pattern = re.compile(
                re.escape(sym) + r"\s*([\d,]+(?:\.\d{1,2})?)",
            )
            t = pattern.sub(lambda m: _expand_currency(sym, m.group(1)), t)
        # ¢ (suffix): 99¢
        t = re.sub(
            r"([\d,]+(?:\.\d{1,2})?)\s*¢",
            lambda m: number_to_words(float(m.group(1).replace(",", ""))) + " cents",
            t,
        )
        # Currency code prefix: USD 1,000  EUR 50.00
        for code, (major_unit, minor_unit) in CURRENCY_CODE_MAP.items():
            pattern = re.compile(
                r"\b" + code + r"\s*([\d,]+(?:\.\d{1,2})?)\b",
                re.IGNORECASE,
            )
            def _sub_code(m, mu=major_unit, minu=minor_unit):
                raw = m.group(1).replace(",", "")
                try:
                    amount = float(raw)
                except ValueError:
                    return m.group(0)
                major_n = int(amount)
                minor_n = round((amount - major_n) * 100)
                parts = []
                if major_n or not minor_n:
                    parts.append(f"{number_to_words(major_n)} {_pluralise(mu, major_n)}")
                if minor_n and minu:
                    parts.append(f"{number_to_words(minor_n)} {_pluralise(minu, minor_n)}")
                return " and ".join(parts) if parts else f"zero {_pluralise(mu, 0)}"
            t = pattern.sub(_sub_code, t)
        return t

    _step("expand_currency", _expand_currencies)

    # ── 7. Expand percentages ────────────────────────────────────────────────
    def _expand_pct(t: str) -> str:
        return re.sub(
            r"([\d,]+(?:\.\d+)?)\s*%",
            lambda m: number_to_words(float(m.group(1).replace(",", ""))) + " percent",
            t,
        )
    _step("expand_pct", _expand_pct)

    # ── 8. Expand times ──────────────────────────────────────────────────────
    _step(
        "expand_time",
        lambda t: re.sub(
            r"\b(\d{1,2}):(\d{2})\s*(am|pm|a\.m\.|p\.m\.)?",
            _expand_time,
            t,
            flags=re.IGNORECASE,
        ),
    )

    # ── 9. Expand dates  YYYY-MM-DD ─────────────────────────────────────────
    _step(
        "expand_date_ymd",
        lambda t: re.sub(r"\b(20\d{2}|19\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", _expand_date_ymd, t),
    )
    # DD/MM/YYYY or DD-MM-YYYY (only when year is 4 digits and > 1900)
    _step(
        "expand_date_dmy",
        lambda t: re.sub(r"\b(\d{1,2})[/\-](\d{1,2})[/\-](20\d{2}|19\d{2})\b", _expand_date_dmy, t),
    )

    # ── 10. Expand ordinals  (21st, 3rd …) ──────────────────────────────────
    _step("expand_ordinals", lambda t: _ORDINAL_RE.sub(_expand_ordinal, t))

    # ── 11. Expand plain numbers ─────────────────────────────────────────────
    _step("expand_numbers", lambda t: _NUMBER_RE.sub(_expand_number, t))

    # ── 12. Expand symbols ───────────────────────────────────────────────────
    def _expand_symbols(t: str) -> str:
        for pattern, replacement in SYMBOL_MAP:
            t = re.sub(pattern, " " + replacement + " " if replacement else " ", t)
        return t
    _step("expand_symbols", _expand_symbols)

    # ── 13. Expand abbreviations ─────────────────────────────────────────────
    def _expand_abbrevs(t: str) -> str:
        for pattern, replacement in ABBREVIATIONS.items():
            t = re.sub(pattern, replacement, t, flags=re.IGNORECASE)
        return t
    _step("expand_abbrevs", _expand_abbrevs)

    # ── 14. Collapse repeated punctuation  !!! → !  ??? → ? ─────────────────
    _step("collapse_punct", lambda t: re.sub(r"([!?.]){3,}", r"\1", t))

    # ── 15. Strip remaining non-ASCII (replace with space) ──────────────────
    _step("strip_non_ascii", lambda t: t.encode("ascii", errors="replace").decode("ascii").replace("?", " "))

    # ── 16. Collapse whitespace ──────────────────────────────────────────────
    _step("collapse_ws", lambda t: re.sub(r"\s+", " ", t).strip())

    if debug:
        return text, steps   # type: ignore[return-value]
    return text


# ===========================================================================
# Debug / inspect endpoint helper
# ===========================================================================

def preprocess_debug(text: str) -> dict:
    """Return step-by-step transformation for the /v1/tts/debug endpoint."""
    final, steps = preprocess(text, debug=True)  # type: ignore[misc]
    return {
        "original": text,
        "cleaned": final,
        "steps": [{"step": s, "text": t} for s, t in steps],
    }
