"""System checks on the MCP connectors a deployment declares.

They run with `manage.py check`, and with `migrate` before it touches the
database, so a bad declaration fails the deployment instead of only being
logged and skipped on every turn.
"""

import os

from django.core.checks import Error, Warning, register  # pylint: disable=redefined-builtin

from chat.connectors.registry import read_declarations

CONNECTORS_TAG = "connectors"

# The settings `MCP_CONNECTORS` replaced. Nothing reads them any more.
REMOVED_DATAGOUV_SETTINGS = (
    "DATAGOUV_CONNECTOR_URL",
    "DATAGOUV_CONNECTOR_INIT_TIMEOUT",
    "DATAGOUV_CONNECTOR_READ_TIMEOUT",
)


@register(CONNECTORS_TAG)
def check_connector_declarations(app_configs, **kwargs):  # pylint: disable=unused-argument
    """chat.E101: one error per declaration the registry refuses."""
    return [
        Error(
            error,
            hint="Fix or remove this declaration; see docs/tools.md#declaring-a-connector.",
            id="chat.E101",
        )
        for error in read_declarations().errors
    ]


@register(CONNECTORS_TAG)
def check_removed_datagouv_settings(app_configs, **kwargs):  # pylint: disable=unused-argument
    """chat.W101: a `DATAGOUV_CONNECTOR_*` variable is still set, and ignored."""
    still_set = [name for name in REMOVED_DATAGOUV_SETTINGS if name in os.environ]
    if not still_set:
        return []
    return [
        Warning(
            f"Set but no longer read: {', '.join(still_set)}.",
            hint=(
                "Declare data.gouv in MCP_CONNECTORS with the 'datagouv' slug, then "
                "remove these variables; see "
                "docs/tools.md#upgrading-from-datagouv_connector_."
            ),
            id="chat.W101",
        )
    ]
