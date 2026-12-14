"""Parsing and showing entered values.

Values are stored as text in the legacy format the scoring engine expects:

* numbers as decimal strings with a dot (``"4.5"``), times as seconds
  (``"3723"``),
* ``h`` (disqualified), ``e`` (not done), ``kesk`` (dropped out),
* nothing (no row) when the cell is empty.

Users may type numbers with a comma, times as ``h:mm:ss``, ``h:mm`` or
``h.mm.ss``, short times (kind ``mmss``, e.g. an overtime) as ``mm:ss``, and
markers in either case. Kind ``kokonais`` accepts only whole numbers.
"""

import re
from decimal import Decimal, DecimalException, InvalidOperation

from django.utils.formats import localize
from django.utils.translation import gettext as _

MARKERS = {"h", "e", "kesk"}
# A comma separates like a dot, as people type decimals with a comma here:
# "1,5" is 1:05:00 like "1.5", not 1.5 seconds.
_TIME = re.compile(r"^(\d{1,2})[:.,](\d{1,2})(?:[:.,](\d{1,2}))?$")
# A short time (input kind "mmss", e.g. an overtime): minutes:seconds, or
# whole minutes. Only ":" separates: "7,5" could mean 7:05 or 7:30.
_SHORT_TIME = re.compile(r"^(?:(\d{1,2}):)?(\d{1,4})(?::(\d{1,2}))?$")
#: Largest accepted magnitude (10^15) and most decimals (10) of a number.
#: Real results are far inside; the limits keep a typo like 1e999999 from
#: becoming a million-digit value (or an overflow).
MAX_DIGITS_BEFORE_POINT = 15
MAX_DECIMALS = 10
#: Longest text accepted as a number ("1.1000…0" is stored as typed).
MAX_LENGTH = 40


class InvalidValue(ValueError):  # noqa: N818 - user input error, shown in the cell
    pass


def parse(kind, text):
    """Turn what the user typed into the stored form. Empty → None."""
    text = (text or "").strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered in MARKERS:
        return lowered
    if kind == "mmss":
        return _short_time(text)
    if kind == "aika":
        match = _TIME.match(text)
        if match:
            hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
            if minutes > 59 or seconds > 59:
                raise InvalidValue(_("Minutes and seconds must be 0–59."))
            return str(hours * 3600 + minutes * 60 + seconds)
    if len(text) > MAX_LENGTH:
        raise InvalidValue(_("The number is too large or has too many decimals."))
    value = _number(text)
    if value is None or not value.is_finite():
        if kind == "aika":
            raise InvalidValue(_("Enter a time as h:mm:ss, or h, e or kesk."))
        raise InvalidValue(_("Enter a number, or h (disqualified), e (not done) or kesk."))
    if value and (
        value.adjusted() >= MAX_DIGITS_BEFORE_POINT
        or value.normalize().as_tuple().exponent < -MAX_DECIMALS
    ):
        raise InvalidValue(_("The number is too large or has too many decimals."))
    if kind == "kokonais" and value != value.to_integral():
        raise InvalidValue(_("Enter a whole number, or h, e or kesk."))
    return format(value.normalize() if value == value.to_integral() else value, "f")


def _short_time(text):
    """``mm:ss`` (also ``h:mm:ss`` or whole minutes) → seconds as text."""
    match = _SHORT_TIME.match(text)
    if not match:
        raise InvalidValue(_("Enter a time as mm:ss (e.g. 7:20), or h, e or kesk."))
    hours, minutes, seconds = match.groups()
    if seconds is None and hours is not None:  # "7:20" is minutes:seconds
        hours, minutes, seconds = None, hours, minutes
    hours, minutes, seconds = (int(g) if g else 0 for g in (hours, minutes, seconds))
    if seconds > 59 or (hours and minutes > 59):
        raise InvalidValue(_("Minutes and seconds must be 0–59."))
    return str(hours * 3600 + minutes * 60 + seconds)


def _number(text):
    """What the user typed as a Decimal (comma, spaces and minus sign allowed), or None."""
    number = (
        text.replace(",", ".").replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
    ).replace("−", "-")
    try:
        return Decimal(number)
    except DecimalException:
        return None


def looks_like_a_number(text):
    """Would Decimal read ``text`` (also NaN, Infinity and huge exponents)?"""
    return _number((text or "").strip()) is not None


_WEB_LINK = re.compile(r"^(https?://|/(?![/\\]))", re.IGNORECASE)  # or a path on this site


def web_link(url):
    """``url`` if it is an http(s) link (or a path on this site), else "".

    Links shown to visitors must never be ``javascript:`` or ``data:`` URLs:
    the task editor allows only http(s), and imported backups are checked
    with this, as is every link when it is shown."""
    url = (url or "").strip()
    return url if _WEB_LINK.match(url) else ""


def decoded(stored):
    """A stored value for comparison: Decimal for numbers, else the text."""
    if stored is None or stored == "":
        return None
    try:
        return Decimal(stored)
    except InvalidOperation:
        return stored.lower()


def differs(primary, verification):
    """Double entry: does a non-empty second entry disagree with the first?"""
    if verification is None or verification == "":
        return False
    return decoded(primary) != decoded(verification)


def display(kind, stored):
    """Show a stored value the way users type it."""
    if stored is None or stored == "":
        return ""
    value = decoded(stored)
    if not isinstance(value, Decimal):
        return stored
    if not value.is_finite():
        return stored
    try:
        if kind == "aika" and value == value.to_integral() and value >= 0:
            seconds = int(value)
            return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
        if kind == "mmss" and value == value.to_integral() and value >= 0:
            seconds = int(value)
            return f"{seconds // 60}:{seconds % 60:02d}"
        if value == value.to_integral():
            value = value.quantize(Decimal(1))
    except DecimalException:  # an imported value too large to show as typed
        return stored
    return localize(value)
