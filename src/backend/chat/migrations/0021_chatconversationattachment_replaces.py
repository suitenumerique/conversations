"""Track the original while a project attachment replacement is being scanned."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("chat", "0020_remove_chatconversation_ui_messages")]

    operations = [
        migrations.AddField(
            model_name="chatconversationattachment",
            name="replaces",
            field=models.OneToOneField(
                blank=True,
                help_text="Original project attachment kept until this upload passes its scan",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replacement",
                to="chat.chatconversationattachment",
            ),
        ),
    ]
