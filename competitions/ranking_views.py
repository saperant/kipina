"""Rankings (laskennat) and selections (poiminnat), and which patrols are in them.

The competition's own results (all patrols) always exist. A ranking scores
only its patrols; a selection picks rows from a ranking's results (or from
the competition's). A patrol is in a selection only if it is in the
selection's ranking: every save removes it from the selections otherwise.
"""

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import capfirst
from django.utils.translation import gettext as _

from .access import Perm
from .decorators import competition_view
from .models import Patrol, Ranking, Selection


class RankingForm(forms.ModelForm):
    class Meta:
        model = Ranking
        fields = ["name"]

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        self.competition = competition

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        taken = self.competition.rankings.filter(name=name).exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError(_("The competition already has a ranking with this name."))
        return name


class SelectionForm(forms.ModelForm):
    class Meta:
        model = Selection
        fields = ["ranking", "name"]

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        self.competition = competition
        self.fields["ranking"].queryset = competition.rankings.all()
        self.fields["ranking"].empty_label = _("Competition results (all patrols)")
        self.fields["ranking"].label = capfirst(_("picked from"))
        if self.instance.pk:  # the patrols are picked from it: it stays
            self.fields["ranking"].disabled = True

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("name") or "").strip()
        cleaned["name"] = name
        ranking = cleaned.get("ranking")
        taken = Selection.objects.filter(
            competition=self.competition, ranking=ranking, name=name
        ).exclude(pk=self.instance.pk)
        if name and taken.exists():
            self.add_error("name", _("This ranking already has a selection with this name."))
        return cleaned


def _overview(request, competition, access, ranking_form=None, selection_form=None):
    selections = list(competition.selections.select_related("ranking"))
    rankings = list(competition.rankings.all())
    for ranking in rankings:
        ranking.picked = [s for s in selections if s.ranking_id == ranking.pk]
    return render(
        request,
        "competitions/rankings.html",
        {
            "competition": competition,
            "access": access,
            "rankings": rankings,
            "own_selections": [s for s in selections if s.ranking_id is None],
            "ranking_form": ranking_form or RankingForm(competition=competition, prefix="r"),
            "selection_form": selection_form or SelectionForm(competition=competition, prefix="s"),
        },
    )


@competition_view(Perm.EDIT_SETUP)
def rankings(request, competition, access):
    """The rankings and selections; adding new ones."""
    if request.method != "POST":
        return _overview(request, competition, access)
    if "add_ranking" in request.POST:
        form = RankingForm(request.POST, competition=competition, prefix="r")
        if form.is_valid():
            form.instance.competition = competition
            form.save()
            messages.success(request, _("Ranking %(name)s added.") % {"name": form.instance})
            return redirect("competitions:rankings", slug=competition.slug)
        return _overview(request, competition, access, ranking_form=form)
    form = SelectionForm(request.POST, competition=competition, prefix="s")
    if form.is_valid():
        form.instance.competition = competition
        form.save()
        messages.success(request, _("Selection %(name)s added.") % {"name": form.instance})
        return redirect("competitions:rankings", slug=competition.slug)
    return _overview(request, competition, access, selection_form=form)


def _edit(request, competition, access, instance, form_class, delete_url):
    form = form_class(request.POST or None, instance=instance, competition=competition)
    if form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("competitions:rankings", slug=competition.slug)
    return render(
        request,
        "competitions/setup_form.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "title": str(instance),
            "help_topic": "rankings",
            "delete_link": delete_url,
        },
    )


def _delete(request, competition, access, instance, warning):
    if request.method == "POST":
        name = str(instance)
        instance.delete()
        messages.success(request, _("%(name)s deleted.") % {"name": name})
        return redirect("competitions:rankings", slug=competition.slug)
    return render(
        request,
        "competitions/setup_delete.html",
        {
            "competition": competition,
            "access": access,
            "object": instance,
            "warning": warning,
            "help_topic": "rankings",
        },
    )


@competition_view(Perm.EDIT_SETUP)
def ranking_edit(request, competition, access, pk):
    ranking = get_object_or_404(Ranking, pk=pk, competition=competition)
    url = reverse("competitions:ranking_delete", kwargs={"slug": competition.slug, "pk": pk})
    return _edit(request, competition, access, ranking, RankingForm, url)


@competition_view(Perm.EDIT_SETUP)
def ranking_delete(request, competition, access, pk):
    ranking = get_object_or_404(Ranking, pk=pk, competition=competition)
    warning = _(
        "This deletes the ranking %(name)s and its %(selections)s selections. "
        "The patrols and their results stay."
    ) % {"name": ranking.name, "selections": ranking.selections.count()}
    return _delete(request, competition, access, ranking, warning)


@competition_view(Perm.EDIT_SETUP)
def selection_edit(request, competition, access, pk):
    selection = get_object_or_404(Selection, pk=pk, competition=competition)
    url = reverse("competitions:selection_delete", kwargs={"slug": competition.slug, "pk": pk})
    return _edit(request, competition, access, selection, SelectionForm, url)


@competition_view(Perm.EDIT_SETUP)
def selection_delete(request, competition, access, pk):
    selection = get_object_or_404(Selection, pk=pk, competition=competition)
    warning = _("This deletes the selection %(name)s. The patrols and their results stay.") % {
        "name": selection.label
    }
    return _delete(request, competition, access, selection, warning)


# --- Which patrols are in which ranking and selection -------------------------


def columns(competition):
    """The matrix columns: ``(key, label, object, ranking key or None)``.

    Keys are "r<pk>" and "s<pk>" as in the result views' ``?view=``."""
    selections = list(competition.selections.select_related("ranking"))
    result = [(f"s{s.pk}", s.label, s, None) for s in selections if s.ranking_id is None]
    for ranking in competition.rankings.all():
        result.append((f"r{ranking.pk}", ranking.name, ranking, None))
        result.extend(
            (f"s{s.pk}", s.label, s, f"r{ranking.pk}")
            for s in selections
            if s.ranking_id == ranking.pk
        )
    return result


def save_memberships(competition, shown, checked):
    """Set the memberships of the ``shown`` patrols (pks) to ``checked``
    ({column key: set of patrol pks}); other patrols are left as they are.
    A patrol stays out of a selection when it is not in its ranking.
    Only the competition's own patrols count (pks come from a form)."""
    own = set(Patrol.objects.filter(series__competition=competition).values_list("pk", flat=True))
    shown = set(shown) & own
    with transaction.atomic():
        members = {}
        for key, _label, obj, ranking_key in columns(competition):
            wanted = checked.get(key, set()) & shown
            if ranking_key is not None:
                wanted &= members[ranking_key]
            current = set(obj.patrols.values_list("pk", flat=True))
            keep = current - shown
            obj.patrols.set(keep | wanted)
            if key.startswith("r"):
                members[key] = keep | wanted


class _Bulk(forms.Form):
    match = forms.ChoiceField()  # "district:<value>" or "group:<value>"
    column = forms.ChoiceField()
    add = forms.BooleanField(required=False)

    def __init__(self, *args, cols, patrols, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["column"].choices = [(key, label) for key, label, _o, _r in cols]
        self.fields["match"].choices = [
            (capfirst(_("district")), [(f"district:{v}", v) for v in _values(patrols, "district")]),
            (capfirst(_("scout group")), [(f"group:{v}", v) for v in _values(patrols, "group")]),
        ]


def _values(patrols, field):
    return sorted({getattr(p, field) for p in patrols if getattr(p, field)})


@competition_view(Perm.EDIT_SETUP)
def ranking_patrols(request, competition, access):
    """A matrix of patrols (rows, by series) and rankings and selections (columns)."""
    cols = columns(competition)
    patrols = list(
        Patrol.objects.filter(series__competition=competition)
        .select_related("series")
        .prefetch_related("rankings", "selections")
        .order_by("series__position", "series__pk", "number", "pk")
    )
    if request.method == "POST" and request.POST.get("bulk"):
        form = _Bulk(request.POST, cols=cols, patrols=patrols)
        if form.is_valid():
            _bulk(request, competition, cols, patrols, form.cleaned_data)
        return redirect("competitions:ranking_patrols", slug=competition.slug)
    if request.method == "POST":
        shown = [int(pk) for pk in request.POST.getlist("patrol") if pk.isdigit()]
        checked = {
            key: {int(pk) for pk in request.POST.getlist(key) if pk.isdigit()}
            for key, _label, _obj, _ranking in cols
        }
        save_memberships(competition, shown, checked)
        messages.success(request, _("Saved."))
        return redirect("competitions:ranking_patrols", slug=competition.slug)

    sections = []
    for patrol in patrols:
        if not sections or sections[-1]["series"] != patrol.series:
            sections.append({"series": patrol.series, "rows": []})
        in_rankings = {f"r{r.pk}" for r in patrol.rankings.all()}
        in_selections = {f"s{s.pk}" for s in patrol.selections.all()}
        sections[-1]["rows"].append(
            {
                "patrol": patrol,
                "cells": [
                    {
                        "key": key,
                        "label": label,
                        "ranking": ranking_key,
                        "checked": key in in_rankings or key in in_selections,
                        "disabled": ranking_key is not None and ranking_key not in in_rankings,
                    }
                    for key, label, _obj, ranking_key in cols
                ],
            }
        )
    return render(
        request,
        "competitions/ranking_patrols.html",
        {
            "competition": competition,
            "access": access,
            "columns": [
                {"key": key, "label": label, "ranking": ranking_key}
                for key, label, _obj, ranking_key in cols
            ],
            "sections": sections,
            "bulk": _Bulk(cols=cols, patrols=patrols)
            if cols and any(p.district or p.group for p in patrols)
            else None,
        },
    )


def _bulk(request, competition, cols, patrols, data):
    """Add the patrols of one district (or scout group) to a column, or remove them."""
    key = data["column"]
    field, value = data["match"].split(":", 1)
    matching = {p.pk for p in patrols if getattr(p, field) == value}
    checked = {}
    for column_key, _label, obj, _ranking in cols:
        checked[column_key] = set(obj.patrols.values_list("pk", flat=True))
    before = set(checked[key])
    checked[key] = checked[key] | matching if data["add"] else checked[key] - matching
    if key.startswith("r") and not data["add"]:  # out of a ranking: out of its selections
        for column_key, _label, _obj, ranking_key in cols:
            if ranking_key == key:
                checked[column_key] -= matching
    save_memberships(competition, [p.pk for p in patrols], checked)
    label = next(label for column_key, label, _o, _r in cols if column_key == key)
    after = next(obj for column_key, _l, obj, _r in cols if column_key == key)
    count = len(set(after.patrols.values_list("pk", flat=True)) ^ before)
    if data["add"]:
        message = _("%(count)s patrols added to %(column)s.")
    else:
        message = _("%(count)s patrols removed from %(column)s.")
    messages.success(request, message % {"count": count, "column": label})
    skipped = matching - set(after.patrols.values_list("pk", flat=True))
    if data["add"] and skipped:
        messages.warning(
            request,
            _(
                "%(count)s patrols were not added because they are not in the ranking "
                "the selection is picked from."
            )
            % {"count": len(skipped)},
        )
