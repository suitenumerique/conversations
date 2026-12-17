"""System checks for the chat application, run by `manage.py check` and `migrate`.

A deployment that declares a connector the registry would refuse must not
ship: at runtime the declaration is only logged and left out, so nobody would
notice the connector is missing. The migrate job runs these checks and fails
on an error.
"""

from django.core import checks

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
