"""Defining rankings and selections, and the matrix of their patrols."""

import pytest
from django.urls import reverse

from competitions.models import Competition, Membership, Patrol, Ranking, Role, Selection, Series

pytestmark = pytest.mark.django_db


@pytest.fixture
def competition(user):
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    Membership.objects.create(user=user, competition=competition, role=Role.OWNER)
    for position, name in enumerate(("Sudet", "Seikkailijat")):
        series = Series.objects.create(competition=competition, name=name, position=position)
        for number, district in ((1, "LSP"), (2, "LSP"), (3, "HP")):
            Patrol.objects.create(
                series=series,
                number=number + 100 * position,
                name=f"{name} {number}",
                district=district,
                group="Kolohonka" if number == 1 else "",
            )
    return competition


def url(competition, name, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def numbers(obj):
    return sorted(obj.patrols.values_list("number", flat=True))


def test_add_rename_and_delete(client, user, competition):
    client.force_login(user)
    page = url(competition, "rankings")
    assert client.post(page, {"add_ranking": "1", "r-name": "LSP PM"}).status_code == 302
    ranking = competition.rankings.get()
    # names are unique in the competition
    again = client.post(page, {"add_ranking": "1", "r-name": "LSP PM "})
    assert again.status_code == 200 and again.context["ranking_form"].errors
    client.post(page, {"add_selection": "1", "s-ranking": ranking.pk, "s-name": "Vaeltajat"})
    client.post(page, {"add_selection": "1", "s-ranking": "", "s-name": "Vaeltajat"})
    # ...and a selection's name in its ranking
    again = client.post(
        page, {"add_selection": "1", "s-ranking": ranking.pk, "s-name": "Vaeltajat"}
    )
    assert again.context["selection_form"].errors
    assert sorted(s.label for s in competition.selections.all()) == [
        "LSP PM, Vaeltajat",
        "Vaeltajat",
    ]
    content = client.get(page).content.decode()
    assert "LSP PM" in content and "Vaeltajat" in content

    client.post(url(competition, "ranking_edit", pk=ranking.pk), {"name": "LSP"})
    ranking.refresh_from_db()
    assert ranking.name == "LSP"
    selection = competition.selections.get(ranking=ranking)
    # a selection stays in its ranking when renamed
    client.post(url(competition, "selection_edit", pk=selection.pk), {"ranking": "", "name": "R"})
    selection.refresh_from_db()
    assert (selection.ranking, selection.name) == (ranking, "R")
    client.post(url(competition, "ranking_delete", pk=ranking.pk))
    assert not Ranking.objects.exists()
    assert [s.label for s in Selection.objects.all()] == ["Vaeltajat"]


def test_only_organisers_edit_them(client, make_user, competition):
    judge = make_user("judge")
    Membership.objects.create(user=judge, competition=competition, role=Role.JUDGE)
    client.force_login(judge)
    assert client.get(url(competition, "rankings")).status_code == 403
    assert client.get(url(competition, "ranking_patrols")).status_code == 403


def matrix_post(competition, checked):
    data = {"patrol": [str(p.pk) for p in Patrol.objects.filter(series__competition=competition)]}
    for key, patrol_numbers in checked.items():
        data[key] = [
            str(p.pk)
            for p in Patrol.objects.filter(
                series__competition=competition, number__in=patrol_numbers
            )
        ]
    return data


def test_matrix_saves_and_keeps_selections_inside_their_ranking(client, user, competition):
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    rovers = Selection.objects.create(competition=competition, ranking=ranking, name="Rovers")
    own = Selection.objects.create(competition=competition, name="All rovers")
    client.force_login(user)
    page = url(competition, "ranking_patrols")
    response = client.get(page)
    assert [c["label"] for c in response.context["columns"]] == ["All rovers", "LSP", "LSP, Rovers"]
    assert [s["series"].name for s in response.context["sections"]] == ["Sudet", "Seikkailijat"]
    assert response.context["bulk"] is not None

    data = matrix_post(
        competition,
        {f"r{ranking.pk}": [1, 2, 101], f"s{rovers.pk}": [1, 3], f"s{own.pk}": [3]},
    )
    client.post(page, data)
    assert numbers(ranking) == [1, 2, 101]
    assert numbers(rovers) == [1]  # 3 is not in the ranking
    assert numbers(own) == [3]
    # the selection's box of a patrol outside the ranking is disabled
    rows = client.get(page).context["sections"][0]["rows"]
    cells = {row["patrol"].number: row["cells"] for row in rows}
    assert cells[3][2]["disabled"] and not cells[1][2]["disabled"]
    # out of the ranking, out of its selections
    client.post(page, matrix_post(competition, {f"r{ranking.pk}": [2], f"s{rovers.pk}": [1]}))
    assert numbers(ranking) == [2] and numbers(rovers) == []


def test_matrix_changes_only_the_patrols_on_the_page(client, user, competition):
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    ranking.patrols.set(Patrol.objects.filter(number=1))
    client.force_login(user)
    # a patrol added after the page was opened keeps its memberships
    late = Patrol.objects.create(series=competition.series.first(), number=9, name="Late")
    ranking.patrols.add(late)
    data = matrix_post(competition, {})
    data["patrol"].remove(str(late.pk))
    client.post(url(competition, "ranking_patrols"), data)
    assert numbers(ranking) == [9]


def test_bulk_by_district_and_scout_group(client, user, competition):
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    rovers = Selection.objects.create(competition=competition, ranking=ranking, name="Rovers")
    client.force_login(user)
    page = url(competition, "ranking_patrols")
    bulk = {"bulk": "1", "match": "district:LSP", "column": f"r{ranking.pk}", "add": "1"}
    response = client.post(page, bulk, follow=True)
    assert numbers(ranking) == [1, 2, 101, 102]
    assert "4" in str(list(response.context["messages"])[0])
    # adding to a selection adds only the patrols in its ranking
    response = client.post(
        page, bulk | {"match": "district:HP", "column": f"s{rovers.pk}"}, follow=True
    )
    assert numbers(rovers) == []
    assert any(m.level_tag == "warning" for m in response.context["messages"])
    client.post(page, bulk | {"match": "group:Kolohonka", "column": f"s{rovers.pk}"})
    assert numbers(rovers) == [1, 101]
    # removing from a ranking removes from its selections
    client.post(page, {"bulk": "1", "match": "group:Kolohonka", "column": f"r{ranking.pk}"})
    assert numbers(ranking) == [2, 102] and numbers(rovers) == []


def test_membership_changes_update_the_results(client, user, competition):
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    version = Competition.objects.get(pk=competition.pk).data_version
    ranking.patrols.add(Patrol.objects.get(number=1))
    assert Competition.objects.get(pk=competition.pk).data_version > version


def test_patrol_list_shows_the_patrols_rankings(client, user, competition):
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    ranking.patrols.add(Patrol.objects.get(number=1))
    series = competition.series.get(name="Sudet")
    client.force_login(user)
    content = client.get(url(competition, "series_patrols", series_pk=series.pk)).content.decode()
    assert '<span class="badge">LSP</span>' in content


def test_matrix_ignores_patrols_of_other_competitions(client, user, competition, make_user):
    other = Competition.objects.create(name="Muu", slug="muu")
    series = Series.objects.create(competition=other, name="X", position=0)
    stranger = Patrol.objects.create(series=series, number=1, name="Vieras")
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    client.force_login(user)
    data = matrix_post(competition, {f"r{ranking.pk}": [1]})
    data["patrol"].append(str(stranger.pk))
    data[f"r{ranking.pk}"].append(str(stranger.pk))
    client.post(url(competition, "ranking_patrols"), data)
    assert not ranking.patrols.filter(pk=stranger.pk).exists()
    assert ranking.patrols.count() == 1
