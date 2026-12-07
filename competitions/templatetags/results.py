from decimal import Decimal, InvalidOperation

from django import template
from django.utils.formats import localize
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

register = template.Library()

# Lazy: translated per request, not in the language of the first request.
MARKERS = {
    "S": gettext_lazy("not entered or not checked"),
    "H": gettext_lazy("disqualified"),
    "E": gettext_lazy("not done"),
    "K": gettext_lazy("dropped out"),
}


def over_max_text(text):
    """An over-max cell ("2.4 (?)") with the number localised ("2,4 (?)")."""
    number = text.removesuffix(" (?)")
    try:
        return f"{localize(Decimal(number))} (?)"
    except InvalidOperation:
        return text


@register.filter
def web_link(url):
    """Only http(s) links (see entry.web_link); anything else becomes ""."""
    from competitions.entry import web_link as check

    return check(url)


@register.filter
def cell(value):
    """Show a result cell: localised number, marker with explanation, or error."""
    if isinstance(value, Decimal):
        return localize(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return localize(value)
    if value is None:
        return format_html(
            '<span class="cell-error" title="{}">{}</span>', _("formula error"), _("error")
        )
    text = str(value)
    if text in MARKERS:
        return format_html('<span class="marker" title="{}">{}</span>', MARKERS[text], text)
    if text.endswith(" (?)"):
        return format_html(
            '<span class="over-max" title="{}">{}</span>',
            _("More than the task's max points; not counted in the total."),
            over_max_text(text),
        )
    return text


@register.filter
def css_string(value):
    """Escape text for inside a double-quoted CSS string (e.g. ``content: "…"``).

    Characters HTML-escaping would touch are CSS-escaped instead, because
    text inside ``<style>`` is not HTML-decoded.
    """
    out = []
    for char in str(value):
        if char in "\"'\\<>&" or ord(char) < 32:
            out.append(f"\\{ord(char):x} ")
        else:
            out.append(char)
    return mark_safe("".join(out))  # noqa: S308 – every special character is escaped


@register.filter
def input_name(index):
    """Name of the n-th input or sub-task: a, b, c…"""
    from competitions.task_editor import NAMES

    return NAMES[index] if 0 <= index < len(NAMES) else "?"


@register.filter
def spaced(name):
    """A task name for reading: underscores (needed in formulas) as spaces."""
    return (name or "").replace("_", " ")


@register.filter
def rule_code(name):
    """The code (R1, R2, …) of a rule switch of ``scoring.rules``."""
    from scoring.rules import CODES

    return CODES.get(name, name)
