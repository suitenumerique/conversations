"""System checks for the chat application, run by `manage.py check` and `migrate`.

A deployment that declares a connector the registry would refuse must not
ship: at runtime the declaration is only logged and left out, so nobody would
notice the connector is missing. The migrate job runs these checks and fails
on an error.

Opt-ins left by a removed or retired connector are only warned about.
"""

from collections import Counter

from django.core import checks
from django.db import connections

from core.models import User

from chat.connectors.registry import read_declarations


@checks.register()
def check_connector_declarations(app_configs=None, **kwargs):  # pylint: disable=unused-argument
    """chat.E101: one error per declaration the registry refuses, or for the whole file."""
    return [
        checks.Error(
            error,
            hint=(
                "Fix or remove this declaration: until then it is left out and "
                "the connector is not offered. See docs/tools.md#declaring-a-connector."
            ),
            id="chat.E101",
        )
        for error in read_declarations().errors
    ]


def _held_slugs(alias: str) -> dict[str, int]:
    """Each slug users hold, and how many hold it; empty before the column exists."""
    connection = connections[alias]
    table = User._meta.db_table  # noqa: SLF001  # pylint: disable=protected-access
    introspection = connection.introspection
    with connection.cursor() as cursor:
        if table not in introspection.table_names(cursor):
            return {}
        columns = {c.name for c in introspection.get_table_description(cursor, table)}
    if "allowed_connectors" not in columns:
        return {}
    held = (
        User.objects.using(alias)
        .exclude(allowed_connectors=[])
        .values_list("allowed_connectors", flat=True)
    )
    return Counter(slug for slugs in held.iterator() for slug in slugs)


def _listed(held: dict[str, int], slugs: list[str]) -> str:
    """`slug (n user(s))`, comma separated."""
    return ", ".join(f"{slug} ({held[slug]} user(s))" for slug in slugs)


@checks.register(checks.Tags.database)
def check_held_connector_slugs(app_configs=None, databases=None, **kwargs):  # pylint: disable=unused-argument
    """chat.W102 and chat.W103: opt-ins no connector in use matches."""
    if not databases or "default" not in databases:
        return []
    held = _held_slugs("default")
    declarations = read_declarations().definitions
    declared = {d.slug for d in declarations}
    retired = {d.slug for d in declarations if d.retired}
    undeclared = sorted(set(held) - declared)
    still_held = sorted(set(held) & retired)
    warnings = []
    if undeclared:
        warnings.append(
            checks.Warning(
                f"Users hold opt-ins for undeclared connectors: {_listed(held, undeclared)}.",
                hint=(
                    "Kept on purpose if the connector is only offline. Otherwise "
                    'declare it with "retired": true and run manage.py retire_connectors.'
                ),
                id="chat.W102",
            )
        )
    if still_held:
        warnings.append(
            checks.Warning(
                f"Users still hold opt-ins for retired connectors: {_listed(held, still_held)}.",
                hint="Run manage.py retire_connectors.",
                id="chat.W103",
            )
        )
    return warnings
