"""Give every existing project's owner an owner access."""

from django.db import migrations


def create_owner_accesses(apps, schema_editor):
    """Create one owner access per project, for the user who created it."""
    project_model = apps.get_model("chat", "ChatProject")
    access_model = apps.get_model("chat", "ChatProjectAccess")
    access_model.objects.bulk_create(
        (
            access_model(project_id=project_id, user_id=owner_id, role="owner")
            for project_id, owner_id in project_model.objects.values_list("pk", "owner_id")
        ),
        batch_size=1000,
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0021_chatprojectaccess"),
    ]

    operations = [
        migrations.RunPython(create_owner_accesses, migrations.RunPython.noop),
    ]
