"""Parsing and showing entered values.

Values are stored as text in the legacy format the scoring engine expects:

* numbers as decimal strings with a dot (``"4.5"``), times as seconds
  (``"3723"``),
* ``h`` (disqualified), ``e`` (not done), ``kesk`` (dropped out),
* nothing (no row) when the cell is empty.

Users may type numbers with a comma, times as ``h:mm:ss``, ``h:mm`` or
``h.mm.ss``, and markers in either case.
"""

import re
from decimal import Decimal, InvalidOperation

from django.utils.formats import localize
from django.utils.translation import gettext as _

MARKERS = {"h", "e", "kesk"}
_TIME = re.compile(r"^(\d{1,2})[:.](\d{1,2})(?:[:.](\d{1,2}))?$")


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
    if kind == "aika":
        match = _TIME.match(text)
        if match:
            hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
            if minutes > 59 or seconds > 59:
                raise InvalidValue(_("Minutes and seconds must be 0–59."))
            return str(hours * 3600 + minutes * 60 + seconds)
    number = text.replace(",", ".").replace(" ", "").replace("−", "-")
    try:
        value = Decimal(number)
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite():
        if kind == "aika":
            raise InvalidValue(_("Enter a time as h:mm:ss, or h, e or kesk."))
        raise InvalidValue(_("Enter a number, or h (disqualified), e (not done) or kesk."))
    return format(value.normalize() if value == value.to_integral() else value, "f")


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
    if kind == "aika" and value == value.to_integral() and value >= 0:
        seconds = int(value)
        return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    if value == value.to_integral():
        value = value.quantize(Decimal(1))
    return localize(value)
