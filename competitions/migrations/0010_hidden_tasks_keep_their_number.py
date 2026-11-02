from django.db import migrations
from django.db.models import Max


def number_hidden_tasks(apps, schema_editor):
    """Hidden tasks keep a number again (0009 had cleared it): after the others."""
    Task = apps.get_model("competitions", "Task")
    tasks = Task._base_manager.filter(hidden=True, number__isnull=True, series__isnull=False)
    for task in tasks.order_by("series", "pk"):
        last = Task._base_manager.filter(series=task.series_id).aggregate(m=Max("number"))["m"]
        task.number = (last or 0) + 1
        task.save(update_fields=["number"])


class Migration(migrations.Migration):
    dependencies = [
        ("competitions", "0009_hidden_tasks_have_no_number"),
    ]

    operations = [
        migrations.RunPython(number_hidden_tasks, migrations.RunPython.noop),
    ]
