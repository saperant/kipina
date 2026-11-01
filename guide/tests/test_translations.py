"""Every UI string must be translated, and the compiled catalogue up to date."""

import gettext
import re
from pathlib import Path

from django.conf import settings

LOCALE_DIR = Path(settings.BASE_DIR) / "locale"
ENTRY = re.compile(r'^msgid "(.*)"\n((?:".*"\n)*)msgstr "(.*)"\n((?:".*"\n)*)', re.MULTILINE)


def unquote(first, rest):
    parts = [first, *re.findall(r'^"(.*)"$', rest, re.MULTILINE)]
    return "".join(parts).replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def entries(po_text):
    for m in ENTRY.finditer(po_text):
        msgid = unquote(m.group(1), m.group(2))
        if msgid:
            yield msgid, unquote(m.group(3), m.group(4))


def test_finnish_catalogue_is_complete_and_compiled():
    po = LOCALE_DIR / "fi" / "LC_MESSAGES" / "django.po"
    text = po.read_text()
    assert "#, fuzzy" not in text, "Review fuzzy translations"
    pairs = dict(entries(text))
    assert [msgid for msgid, msgstr in pairs.items() if not msgstr] == []

    with po.with_suffix(".mo").open("rb") as f:
        compiled = gettext.GNUTranslations(f)._catalog
    stale = [msgid for msgid, msgstr in pairs.items() if compiled.get(msgid) != msgstr]
    assert stale == [], "Run manage.py compilemessages"
