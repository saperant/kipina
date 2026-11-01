# Kipinä – notes for AI assistants

Read `README.md` and `docs/` first; `docs/architecture.md` explains the decisions.

* Trunk-based: commit small logical changes directly to `main`.
* Before every commit run `uv run ruff check . && uv run ruff format --check . && uv run pytest` and only commit when green.
* Never add `legacy/` or `PLAN.md` to git (they are gitignored on purpose). Legacy Kipa code is at `../kipa`; its reverse-engineered spec is in `legacy/kipa-spec/`.
* Write tests with every change. Update the built-in help (`templates/guide/<lang>/`) and `docs/` with the feature.
* Translate new UI strings into Finnish (`locale/fi/LC_MESSAGES/django.po`, then `compilemessages`); a test fails otherwise.
* All competition permission checks go through `competitions.access` (`@competition_view(Perm.X)`).
* No JS build chain; vendored libraries only. New dependencies need a stated reason.
