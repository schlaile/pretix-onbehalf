"""
Event-level setting that stores the selected principal.

The value is either empty (nothing selected yet), ``"self"`` (the organizer
account itself is the organizer of the event) or the primary key of a
:class:`~pretix_onbehalf.models.Principal`.
"""
from django.core.files import File
from pretix.base.models import Event
from pretix.base.settings import settings_hierarkey

SETTING_KEY = "onbehalf_principal"
SELF = "self"

settings_hierarkey.add_default(SETTING_KEY, "", str)
settings_hierarkey.add_default("onbehalf_require_for_zero_tax", "True", bool)
settings_hierarkey.add_default("onbehalf_commission_tax_rate", "", str)
settings_hierarkey.add_default("onbehalf_commission_account", "", str)
settings_hierarkey.add_default("onbehalf_settlement_prefix", "S-", str)
# New installations start in transition mode, so that enabling the plugin does
# not stop sales of events that have not been configured yet.
settings_hierarkey.add_default("onbehalf_transition", "True", bool)
# Letterhead (a PDF) under the settlements, with the space it needs at the top
# and the bottom of each page in mm
settings_hierarkey.add_default("onbehalf_letterhead", None, File)
settings_hierarkey.add_default("onbehalf_letterhead_top", "45", int)
settings_hierarkey.add_default("onbehalf_letterhead_bottom", "30", int)


def in_transition(organizer):
    return organizer.settings.get("onbehalf_transition", as_type=bool)


def get_selection(event):
    return (event.settings.get(SETTING_KEY, as_type=str) or "").strip()


def get_principal(event):
    """
    Returns a tuple ``(state, principal)`` with state being one of
    ``"unset"``, ``"self"``, ``"principal"`` or ``"invalid"``.
    """
    from .models import Principal

    value = get_selection(event)
    if not value:
        return "unset", None
    if value == SELF:
        return "self", None
    if not value.isdigit():
        return "invalid", None
    try:
        return "principal", Principal.objects.get(organizer=event.organizer, pk=int(value))
    except Principal.DoesNotExist:
        return "invalid", None


def events_using_principal(principal):
    return Event.objects.filter(
        organizer=principal.organizer,
        _settings_objects__key=SETTING_KEY,
        _settings_objects__value=str(principal.pk),
    )
