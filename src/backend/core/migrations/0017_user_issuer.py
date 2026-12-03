from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0016_normalize_stored_user_emails"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="issuer",
            field=models.CharField(
                blank=True,
                help_text="The OIDC provider which issued the sub.",
                max_length=255,
                null=True,
                verbose_name="issuer",
            ),
        ),
    ]
