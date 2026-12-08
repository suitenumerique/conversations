import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0025_attachment_content_hash"),
    ]

    operations = [
        migrations.AddField(
            model_name="chatconversationattachment",
            name="replaces",
            field=models.ForeignKey(
                blank=True,
                help_text="Project file this upload replaces: deleted once this one is usable",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replaced_by",
                to="chat.chatconversationattachment",
            ),
        ),
    ]
