from django.core.exceptions import ValidationError
from django.dispatch import receiver
from django.template.loader import get_template
from django.urls import resolve, reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext as _, gettext_lazy
from pretix.api.signals import order_api_details
from pretix.base.services.cart import CartError
from pretix.base.services.orders import OrderError
from pretix.base.services.placeholders import SimpleFunctionalTextPlaceholder
from pretix.base.signals import (
    api_event_settings_fields,
    event_live_issues,
    layout_text_variables,
    order_placed,
    register_text_placeholders,
    validate_cart,
    validate_event_settings,
    validate_order,
)
from pretix.control.signals import (
    event_dashboard_top,
    nav_event,
    nav_event_settings,
    nav_organizer,
)
from pretix.presale.signals import (
    checkout_confirm_page_content,
    front_page_top,
    order_info,
)
from rest_framework import serializers

from .checks import event_issues
from .permissions import PRINCIPALS_READ
from .settings import SELF, SETTING_KEY, get_selection, in_transition
from .snapshot import (
    META_KEY,
    build_snapshot,
    order_meta,
    snapshot_for_order,
    statement,
    store_snapshot,
)

CUSTOMER_ERROR = gettext_lazy(
    "Tickets for this event can currently not be sold due to a configuration "
    "problem. Please contact the organizer."
)


# --- Consistency ----------------------------------------------------------


@receiver(event_live_issues, dispatch_uid="onbehalf_live_issues")
def live_issues(sender, **kwargs):
    if in_transition(sender.organizer):
        return None
    issues = event_issues(sender)
    if not issues:
        return None
    url = reverse(
        "plugins:pretix_onbehalf:event.settings",
        kwargs={"organizer": sender.organizer.slug, "event": sender.slug},
    )
    return format_html(
        '<a href="{}">{}</a>', url, " ".join(str(i) for i in issues)
    )


@receiver(validate_cart, dispatch_uid="onbehalf_validate_cart")
def check_cart(sender, positions, **kwargs):
    if not in_transition(sender.organizer) and event_issues(sender):
        raise CartError(str(CUSTOMER_ERROR))


@receiver(validate_order, dispatch_uid="onbehalf_validate_order")
def check_order(sender, **kwargs):
    if not in_transition(sender.organizer) and event_issues(sender):
        raise OrderError(str(CUSTOMER_ERROR))


@receiver(event_dashboard_top, dispatch_uid="onbehalf_dashboard")
def dashboard_warning(sender, request=None, **kwargs):
    issues = event_issues(sender)
    if not issues:
        return ""
    transition = in_transition(sender.organizer)
    return format_html(
        '<div class="alert alert-{}"><strong>{}</strong>{}<ul>{}</ul></div>',
        "warning" if transition else "danger",
        _("Organizer of the event"),
        format_html(
            "<br>{}",
            _(
                "Transition mode: tickets are still sold, but this needs to be fixed "
                "before the transition can be finished."
            ),
        )
        if transition
        else "",
        format_html_join("", "<li>{}</li>", ((str(i),) for i in issues)),
    )


# --- Orders -----------------------------------------------------------------


@receiver(order_placed, dispatch_uid="onbehalf_order_placed")
def remember_principal(sender, order, **kwargs):
    store_snapshot(order)


@receiver(order_api_details, dispatch_uid="onbehalf_order_api")
def api_order_details(sender, order, **kwargs):
    meta = order_meta(order)
    if META_KEY not in meta:
        return {}
    return {"onbehalf": meta[META_KEY]}


# --- Texts for customers ------------------------------------------------------


def _seller(event):
    return str(event.organizer.name)


def _event_statement(event):
    return statement(build_snapshot(event), _seller(event))


def _order_statement(order):
    return statement(snapshot_for_order(order), _seller(order.event))


def _render_notice(text):
    if not text:
        return ""
    return get_template("pretix_onbehalf/presale_notice.html").render({"text": text})


@receiver(front_page_top, dispatch_uid="onbehalf_front_page")
def front_page_notice(sender, request=None, **kwargs):
    return _render_notice(_event_statement(sender))


@receiver(checkout_confirm_page_content, dispatch_uid="onbehalf_confirm_page")
def confirm_page_notice(sender, request=None, **kwargs):
    return _render_notice(_event_statement(sender))


@receiver(order_info, dispatch_uid="onbehalf_order_info")
def order_page_notice(sender, order, request=None, **kwargs):
    return _render_notice(_order_statement(order))


SAMPLE_NAME = "Jane Doe Music"
SAMPLE_ADDRESS = "Sample Street 1, 12345 Sample Town"


def _sample_statement(event):
    return statement(
        {
            "self": False,
            "name": SAMPLE_NAME,
            "address_lines": [SAMPLE_ADDRESS],
            "tax_notice": _("No VAT is charged as the organizer is a small business owner."),
        },
        _seller(event),
    )


def _field(snapshot, key):
    if not snapshot or snapshot.get("self", True):
        return ""
    if key == "address":
        return ", ".join(snapshot.get("address_lines") or [])
    return snapshot.get(key) or ""


@receiver(register_text_placeholders, dispatch_uid="onbehalf_placeholders")
def placeholders(sender, **kwargs):
    rv = []
    # The event based variants come first, the order based variants override them
    # whenever an order is part of the context.
    for ident, key, sample in (
        ("onbehalf_name", "name", SAMPLE_NAME),
        ("onbehalf_address", "address", SAMPLE_ADDRESS),
    ):
        rv.append(
            SimpleFunctionalTextPlaceholder(
                ident,
                ["event"],
                lambda event, key=key: _field(build_snapshot(event), key),
                sample,
            )
        )
    rv.append(
        SimpleFunctionalTextPlaceholder(
            "onbehalf_statement", ["event"], _event_statement, _sample_statement
        )
    )
    for ident, key, sample in (
        ("onbehalf_name", "name", SAMPLE_NAME),
        ("onbehalf_address", "address", SAMPLE_ADDRESS),
    ):
        rv.append(
            SimpleFunctionalTextPlaceholder(
                ident,
                ["order"],
                lambda order, key=key: _field(snapshot_for_order(order), key),
                sample,
            )
        )
    rv.append(
        SimpleFunctionalTextPlaceholder(
            "onbehalf_statement", ["order"], _order_statement, _sample_statement
        )
    )
    return rv


@receiver(layout_text_variables, dispatch_uid="onbehalf_pdf_variables")
def pdf_variables(sender, **kwargs):
    return {
        "onbehalf_name": {
            "label": _("Organizer of the event (on whose behalf tickets are sold)"),
            "editor_sample": SAMPLE_NAME,
            "evaluate": lambda op, order, event: _field(snapshot_for_order(order), "name"),
        },
        "onbehalf_address": {
            "label": _("Address of the organizer of the event"),
            "editor_sample": SAMPLE_ADDRESS,
            "evaluate": lambda op, order, event: _field(snapshot_for_order(order), "address"),
        },
        "onbehalf_statement": {
            "label": _("Statement: sold in the name and on behalf of the organizer"),
            "editor_sample": SAMPLE_NAME + ", " + SAMPLE_ADDRESS,
            "evaluate": lambda op, order, event: _order_statement(order),
        },
    }


# --- API --------------------------------------------------------------------


@receiver(api_event_settings_fields, dispatch_uid="onbehalf_api_settings")
def api_settings_fields(sender, **kwargs):
    return {
        SETTING_KEY: serializers.CharField(required=False, allow_blank=True),
    }


def validate_selection(event, value, may_change_after_sales=False):
    from .models import Principal

    value = (value or "").strip()
    if value not in ("", SELF):
        if not value.isdigit() or not Principal.objects.filter(
            organizer=event.organizer, pk=int(value), active=True
        ).exists():
            raise ValidationError(
                {SETTING_KEY: [_("Select an active organizer of this organizer account.")]}
            )
    if value != get_selection(event) and not may_change_after_sales and event.orders.exists():
        raise ValidationError(
            {
                SETTING_KEY: [
                    _(
                        "The organizer of the event can not be changed any more since "
                        "orders exist for this event."
                    )
                ]
            }
        )
    return value


@receiver(validate_event_settings, dispatch_uid="onbehalf_validate_settings")
def api_validate_settings(sender, settings_dict, **kwargs):
    if SETTING_KEY in settings_dict:
        validate_selection(sender, settings_dict[SETTING_KEY])


# --- Navigation -------------------------------------------------------------


@receiver(nav_organizer, dispatch_uid="onbehalf_nav_organizer")
def nav_orga(sender, request=None, organizer=None, **kwargs):
    if not request.user.has_organizer_permission(organizer, PRINCIPALS_READ, request=request):
        return []
    url = resolve(request.path_info)
    return [
        {
            "label": _("Organizers of events"),
            "url": reverse(
                "plugins:pretix_onbehalf:principals", kwargs={"organizer": organizer.slug}
            ),
            "parent": reverse("control:organizer.edit", kwargs={"organizer": organizer.slug}),
            "active": url.namespace == "plugins:pretix_onbehalf"
            and url.url_name.startswith("principal"),
        }
    ]


@receiver(nav_event_settings, dispatch_uid="onbehalf_nav_event")
def nav_event_principal(sender, request=None, **kwargs):
    if not request.user.has_event_permission(
        request.organizer, request.event, "event.settings.general:write", request=request
    ):
        return []
    url = resolve(request.path_info)
    return [
        {
            "label": _("Organizer of the event"),
            "url": reverse(
                "plugins:pretix_onbehalf:event.settings",
                kwargs={"organizer": request.organizer.slug, "event": request.event.slug},
            ),
            "active": url.namespace == "plugins:pretix_onbehalf"
            and url.url_name == "event.settings",
        }
    ]


@receiver(nav_event, dispatch_uid="onbehalf_nav_settlements")
def nav_settlements(sender, request=None, **kwargs):
    if get_selection(sender) in ("", SELF) or not request.user.has_event_permission(
        request.organizer, request.event, "event.orders:read", request=request
    ):
        return []
    url = resolve(request.path_info)
    return [
        {
            "label": _("Settlement"),
            "url": reverse(
                "plugins:pretix_onbehalf:settlements",
                kwargs={"organizer": request.organizer.slug, "event": request.event.slug},
            ),
            "parent": reverse(
                "control:event.orders",
                kwargs={"organizer": request.organizer.slug, "event": request.event.slug},
            ),
            "active": url.namespace == "plugins:pretix_onbehalf"
            and url.url_name.startswith("settlement"),
        }
    ]
