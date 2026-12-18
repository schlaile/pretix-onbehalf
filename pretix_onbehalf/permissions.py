"""
Own permission for the organizers of events, so that it can be granted
without the organizer settings.  Teams with the organizer settings keep full
access, as before this permission existed.
"""
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from pretix.base.permissions import PermissionGroup, PermissionOption
from pretix.base.signals import register_organizer_permission_groups

SETTINGS = "organizer.settings.general:write"
PRINCIPALS_READ = ("organizer.onbehalf_principals:read", SETTINGS)
PRINCIPALS_WRITE = ("organizer.onbehalf_principals:write", SETTINGS)


@receiver(register_organizer_permission_groups, dispatch_uid="onbehalf_permissions")
def register_permissions(sender, **kwargs):
    # a list: pretix iterates over tuples, and a PermissionGroup is one
    return [PermissionGroup(
        name="organizer.onbehalf_principals",
        label=_("Organizers of events"),
        actions=["read", "write"],
        options=[
            PermissionOption(actions=tuple(), label=pgettext_lazy("permission_level", "No access")),
            PermissionOption(actions=("read",), label=pgettext_lazy("permission_level", "View")),
            PermissionOption(
                actions=("read", "write"),
                label=pgettext_lazy("permission_level", "View and change"),
                help_text=_(
                    "Includes changing the organizer of an event that already has orders. "
                    "The settings of the plugin require the organizer settings."
                ),
            ),
        ],
        help_text=_(
            "Settlements are part of the orders of an event and follow its permissions."
        ),
    )]
