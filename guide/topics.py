"""Registry of built-in help topics.

The help text itself lives in templates, one file per language:
``templates/guide/<language>/<topic>.html``. Long prose is easier to write
and review as whole documents than as gettext strings. If a topic is missing
for the active language, the English and then the Finnish version is used.
"""

from django.utils.translation import gettext_lazy as _

TOPICS = {
    "index": _("Using Kipinä"),
    "account": _("Your account"),
    "competitions": _("Competitions"),
    "competition": _("Competition home"),
    "members": _("Members and roles"),
    "access-codes": _("Access codes for judges"),
    "settings": _("Competition definition"),
    "entry": _("Entering results"),
    "results": _("Results"),
    "progress": _("Progress of result entry"),
    "setup": _("Series and patrols"),
    "patrol-import": _("Importing patrols"),
    "rankings": _("Rankings and selections"),
    "checkpoints": _("Task templates and task order"),
    "tasks": _("Tasks and formulas"),
    "jury": _("Jury decisions"),
    "import": _("Importing from old Kipa"),
    "keyboard": _("Keyboard shortcuts"),
}

FALLBACK_LANGUAGES = ["en", "fi"]
