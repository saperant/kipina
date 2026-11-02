from django import template
from django.templatetags.static import static
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _

from guide.topics import TOPICS

register = template.Library()


@register.simple_tag
def help_button(topic="index"):
    """The "?" button that opens the help panel for ``topic``.

    Works without JavaScript (plain link to the help page); with htmx the
    topic opens in a side panel. The "?" key opens it too (static/js/kipina.js).
    """
    if topic not in TOPICS:
        raise template.TemplateSyntaxError(f"Unknown help topic {topic!r}")
    url = reverse("guide:topic", kwargs={"topic": topic})
    return format_html(
        '<a href="{url}" class="help-button" hx-get="{url}" hx-target="#help-panel-body" '
        'hx-swap="innerHTML" aria-controls="help-panel" aria-keyshortcuts="?" '
        'title="{title}"><span aria-hidden="true">?</span> {label}</a>',
        url=url,
        title=_("Help (shortcut: ?)"),
        label=_("Help"),
    )


ICONS = {"search", "admin", "user", "logout", "login", "signup", "key", "sun", "moon", "language"}
ICONS |= {"competition"}


@register.simple_tag
def icon(name):
    """A small line icon from static/img/icons.svg (decorative: aria-hidden)."""
    if name not in ICONS:
        raise template.TemplateSyntaxError(f"Unknown icon {name!r}")
    return format_html(
        '<svg class="icon" aria-hidden="true" focusable="false"><use href="{}#{}"></use></svg>',
        static("img/icons.svg"),
        name,
    )
