"""Index user emails and full names for the user search, accents removed.

`unaccent` is not IMMUTABLE, so it cannot back an index: `f_unaccent` wraps it as
one. The extensions come from migration 0001.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0016_normalize_stored_user_emails"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
                CREATE OR REPLACE FUNCTION public.f_unaccent(text)
                RETURNS text
                LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
                RETURN unaccent($1);

                CREATE INDEX IF NOT EXISTS user_email_unaccent_trgm_idx
                ON conversations_user
                USING gin (f_unaccent(email) gin_trgm_ops);

                CREATE INDEX IF NOT EXISTS user_full_name_unaccent_trgm_idx
                ON conversations_user
                USING gin (f_unaccent(full_name) gin_trgm_ops);
            """,
            reverse_sql="""
                DROP INDEX IF EXISTS user_email_unaccent_trgm_idx;
                DROP INDEX IF EXISTS user_full_name_unaccent_trgm_idx;
                DROP FUNCTION IF EXISTS public.f_unaccent(text);
            """,
        ),
    ]
