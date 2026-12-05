"""
Consistency checks between the selected principal and the tax rules of the
products of an event.

The checks are used to keep events from going live, to refuse checkout for
misconfigured events and to warn on the event dashboard.
"""
from decimal import Decimal

from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils.timezone import now

from django.utils.translation import gettext as _

from .models import Principal
from .settings import get_principal


def _price_is_positive(item):
    if item.default_price and item.default_price > Decimal("0.00"):
        return True
    if item.has_variations:
        for var in item.variations.all():
            if var.active and var.default_price and var.default_price > Decimal("0.00"):
                return True
    return False


def paid_items_by_tax(event):
    """
    Returns two lists of active, paid items: ``(zero_rated, taxed)``.
    Items without a tax rule count as zero-rated.
    """
    zero_rated = []
    taxed = []
    items = event.items.filter(active=True).select_related("tax_rule").prefetch_related(
        "variations"
    )
    for item in items:
        if not _price_is_positive(item):
            continue
        rule = item.tax_rule
        if rule is None or not rule.rate or Decimal(rule.rate) == Decimal("0"):
            zero_rated.append(item)
        else:
            taxed.append(item)
    return zero_rated, taxed


def _item_list(items):
    return ", ".join(str(i.internal_name or i.name) for i in items[:5]) + (
        ", …" if len(items) > 5 else ""
    )


def event_issues(event):
    """
    Returns a list of human readable problems.  An empty list means the
    configuration is consistent.
    """
    issues = []
    state, principal = get_principal(event)
    zero_rated, taxed = paid_items_by_tax(event)
    require_for_zero = event.organizer.settings.get(
        "onbehalf_require_for_zero_tax", as_type=bool
    )

    if state == "unset":
        issues.append(
            _(
                "You need to select on whose behalf tickets for this event are sold "
                "(event settings, \"Organizer of the event\")."
            )
        )
        return issues
    if state == "invalid":
        issues.append(_("The selected organizer of the event does not exist any more."))
        return issues

    if state == "self":
        if zero_rated and require_for_zero:
            issues.append(
                _(
                    "The following products are sold without VAT: {items}. This is only "
                    "allowed if the event is organized by a third party that does not "
                    "charge VAT. Select that party as organizer of the event or correct "
                    "the tax rules."
                ).format(items=_item_list(zero_rated))
            )
        return issues

    if not principal.active:
        issues.append(
            _("The selected organizer of the event ({name}) is inactive.").format(
                name=principal.name
            )
        )

    if principal.tax_status != Principal.TAX_REGULAR:
        if taxed:
            issues.append(
                _(
                    "{name} does not charge VAT, but the following products have a tax "
                    "rule with VAT: {items}."
                ).format(name=principal.name, items=_item_list(taxed))
            )
        if not str(principal.tax_notice or "").strip():
            issues.append(
                _(
                    "{name} does not charge VAT, but no tax notice is configured for "
                    "this organizer."
                ).format(name=principal.name)
            )
    elif zero_rated:
        issues.append(
            _(
                "{name} charges VAT, but the following products are sold without VAT: "
                "{items}."
            ).format(name=principal.name, items=_item_list(zero_rated))
        )
    return issues


def upcoming_events(organizer):
    """Events of the organizer account that are not over yet."""
    n = now()
    return (
        organizer.events.annotate(end=Coalesce("date_to", "date_from"))
        .filter(
            Q(has_subevents=False, end__gte=n)
            | Q(has_subevents=True, subevents__active=True, subevents__date_from__gte=n)
        )
        .distinct()
        .order_by("date_from", "pk")
    )


def blocking_events(organizer):
    """
    Returns ``[(event, issues)]`` for all upcoming events that could not be
    sold without transition mode.
    """
    rv = []
    for event in upcoming_events(organizer):
        issues = event_issues(event)
        if issues:
            rv.append((event, issues))
    return rv
