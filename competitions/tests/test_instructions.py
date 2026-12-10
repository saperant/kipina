"""Task instructions (tehtäväkäsky): a link or a PDF, per checkpoint with series overrides."""

import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from competitions import instructions
from competitions.backup import export_xml
from competitions.importer import import_backup
from competitions.models import InstructionFile, Task
from competitions.results import scoring_model

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
def kisa_a(user):
    """Oranssi and Vihreä visit the same checkpoints."""
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def tasks_at(competition, number):
    """(template, Oranssi's task, Vihreä's task) of the ``number``th task template.

    Old Kipa imports give the templates no checkpoint numbers; they are made
    in the order of the tasks."""
    checkpoint = competition.checkpoints.order_by("pk")[number - 1]
    series = {t.series.name: t for t in Task.objects.filter(checkpoint=checkpoint)}
    return checkpoint.template, series["Oranssi"], series["Vihreä"]


def post(client, competition, task, **data):
    url = reverse(
        "competitions:task_instructions", kwargs={"slug": competition.slug, "task_pk": task.pk}
    )
    return client.post(url, data)


def pdf(name="kasky.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def test_series_follow_the_checkpoint_unless_overridden(client, user, kisa_a):
    template, oranssi, vihrea = tasks_at(kisa_a, 1)
    client.force_login(user)
    post(client, kisa_a, template, url="https://example.org/rasti1")
    assert instructions.link(kisa_a, oranssi) == "https://example.org/rasti1"
    post(client, kisa_a, vihrea, url="https://example.org/vihrea")
    vihrea.refresh_from_db()
    assert instructions.link(kisa_a, vihrea) == "https://example.org/vihrea"
    assert instructions.link(kisa_a, oranssi) == "https://example.org/rasti1"
    # a PDF wins over a link, for the checkpoint and for a series
    post(client, kisa_a, template, url="https://example.org/rasti1", file=pdf())
    assert instructions.link(kisa_a, oranssi) == instructions.pdf_url(kisa_a, template.pk)
    assert instructions.link(kisa_a, vihrea) == "https://example.org/vihrea"
    # results headings use the effective instructions
    model_tasks = {t.id: t for s in scoring_model(kisa_a).series for t in s.tasks}
    assert model_tasks[oranssi.pk].instructions_url == instructions.pdf_url(kisa_a, template.pk)
    assert model_tasks[vihrea.pk].instructions_url == "https://example.org/vihrea"


def test_only_pdf_files_are_accepted(client, user, kisa_a):
    template, *_ = tasks_at(kisa_a, 1)
    client.force_login(user)
    post(client, kisa_a, template, file=pdf("x.pdf", b"<html>not a pdf</html>"))
    assert not InstructionFile.objects.exists()
    post(client, kisa_a, template, file=pdf())
    assert InstructionFile.objects.get(task=template).name == "kasky.pdf"
    post(client, kisa_a, template, remove_file="on")
    assert not InstructionFile.objects.exists()


def test_pdf_is_shown_like_the_results(client, user, kisa_a, make_user):
    template, oranssi, _ = tasks_at(kisa_a, 1)
    instructions.save_pdf(template, "kasky.pdf", PDF)
    url = instructions.pdf_url(kisa_a, template.pk)
    assert client.get(url).status_code in (302, 403)  # results are not public
    kisa_a.results_public = True
    kisa_a.save()
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response.content == PDF
    # another competition's task is not found through this one
    other = import_backup(DATA / "summa.xml.gz", name="S", slug="s", owner=user).competition
    other.results_public = True
    other.save()
    wrong = instructions.pdf_url(other, template.pk)
    assert client.get(wrong).status_code == 404


def test_task_pages_show_the_instructions_section(client, user, kisa_a):
    template, oranssi, _ = tasks_at(kisa_a, 1)
    client.force_login(user)
    for url in (
        reverse("competitions:task_edit", kwargs={"slug": kisa_a.slug, "task_pk": oranssi.pk}),
        reverse(
            "competitions:checkpoint_edit",
            kwargs={"slug": kisa_a.slug, "checkpoint_pk": template.checkpoint_id},
        ),
    ):
        page = client.get(url)
        assert page.status_code == 200
        assert "data-dropzone" in page.content.decode()


def test_backup_keeps_pdfs_and_overrides(user, kisa_a):
    template, oranssi, vihrea = tasks_at(kisa_a, 1)
    Task.all_objects.filter(pk=template.pk).update(instructions_url="https://example.org/r1")
    Task.all_objects.filter(pk=vihrea.pk).update(instructions_url="https://example.org/v")
    instructions.save_pdf(template, "rasti.pdf", PDF)
    _, oranssi2, vihrea2 = tasks_at(kisa_a, 2)
    instructions.save_pdf(vihrea2, "oma.pdf", PDF + b"x")
    stream = io.BytesIO()
    export_xml(kisa_a, stream)
    data = stream.getvalue()
    # old Kipa sees the link a series follows
    assert data.count(b"https://example.org/r1") >= 2
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    c_template, c_oranssi, c_vihrea = tasks_at(copy, 1)
    assert c_template.instructions_url == "https://example.org/r1"
    assert c_oranssi.instructions_url == ""  # follows the checkpoint again
    assert c_vihrea.instructions_url == "https://example.org/v"
    assert bytes(c_template.instruction_file.data) == PDF
    _, c_oranssi2, c_vihrea2 = tasks_at(copy, 2)
    assert bytes(c_vihrea2.instruction_file.data) == PDF + b"x"
    assert not InstructionFile.objects.filter(task=c_oranssi2).exists()


def test_pdf_name_with_a_newline_is_served(client, user, kisa_a):
    """A name from an imported backup went into the header as is (500)."""
    task = Task.objects.filter(series__competition=kisa_a).first()
    InstructionFile.objects.create(task=task, name="käsky\nrivi.pdf", data=PDF, size=len(PDF))
    client.force_login(user)
    response = client.get(instructions.pdf_url(kisa_a, task.pk))
    assert response.status_code == 200
    assert "\n" not in response["Content-Disposition"]
