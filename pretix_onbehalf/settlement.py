"""
Settlements: what we collected for a principal, less our commission.

A settlement contains the difference between the current state of all paid
orders and what earlier settlements accounted for.  Cancellations after a
settlement therefore appear as negative rows in the next one.
"""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max, Sum
from django.utils.timezone import now
from django.utils.translation import gettext as _, override
from i18nfield.strings import LazyI18nString
from pretix.base.models import Order, OrderPosition, Organizer

from .einvoice import embed, has_invoice
from .models import Settlement, SettlementPosition
from .checks import event_issues
from .settings import get_principal
from .snapshot import has_snapshot, snapshot_for_order

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


class SettlementError(Exception):
    pass


def to_decimal(value):
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def issuer_data(event):
    # Saving the invoice settings of an event stores empty values, which would
    # hide those of the organizer account: an empty value counts as not set.
    own, org = event.settings, event.organizer.settings

    def get(key):
        return own.get(key) or org.get(key) or ""

    def footer():
        for s in (own, org):
            value = s.get("invoice_footer_text", as_type=LazyI18nString)
            text = value.localize(own.locale).strip() if value else ""
            if text:
                return text
        return ""

    return {
        "name": get("invoice_address_from_name"),
        "street": get("invoice_address_from"),
        "zipcode": get("invoice_address_from_zipcode"),
        "city": get("invoice_address_from_city"),
        "country": str(get("invoice_address_from_country")),
        "tax_id": get("invoice_address_from_tax_id"),
        "vat_id": get("invoice_address_from_vat_id"),
        # e.g. managing directors and commercial register, required on business
        # letters of companies in some countries
        "footer": footer(),
    }


def preconditions(event):
    """Returns ``(principal, errors)``."""
    state, principal = get_principal(event)
    if state != "principal":
        return None, [_("This event is not organized by somebody else.")]
    errors = []
    issuer = issuer_data(event)
    if not all(issuer[k] for k in ("name", "street", "zipcode", "city", "country")) or not (
        issuer["tax_id"] or issuer["vat_id"]
    ):
        errors.append(
            _(
                "Enter your own name, address and tax ID or VAT ID first: in the "
                "organizer account under \"Organizers of events\", or in the invoice "
                "settings of the event."
            )
        )
    elif issuer["country"] != str(principal.country):
        errors.append(
            _(
                "The organizer of the event is located in a different country. "
                "Settlements across borders are not supported."
            )
        )
    if to_decimal(event.settings.get("onbehalf_commission_tax_rate") or "") is None:
        errors.append(_("Enter the VAT rate on your commission first."))
    return principal, errors


def open_positions(event, principal):
    """
    Returns the list of ``(position, difference)`` that has not been settled, and
    a list of warnings.
    """
    settled = {
        r["position"]: r["s"]
        for r in SettlementPosition.objects.filter(
            settlement__event=event, settlement__principal=principal
        )
        .values("position")
        .annotate(s=Sum("amount"))
    }
    rows = []
    snapshots = {}
    unbalanced = set()
    without_snapshot = set()
    fees = ZERO
    qs = (
        OrderPosition.all.filter(order__event=event, order__testmode=False)
        .select_related("order", "order__event", "item", "variation", "subevent")
        .order_by("order__datetime", "positionid")
    )
    for pos in qs:
        order = pos.order
        if order.pk not in snapshots:
            order.event = event
            snap = snapshot_for_order(order) or {}
            snapshots[order.pk] = not snap.get("self", True) and snap.get("id") == principal.pk
            if snapshots[order.pk] and order.status == Order.STATUS_PAID:
                if not has_snapshot(order):
                    without_snapshot.add(order.code)
                fees += order.fees.aggregate(s=Sum("value"))["s"] or ZERO
                if order.pending_sum != ZERO:
                    unbalanced.add(order.code)
        current = ZERO
        if (
            snapshots[order.pk]
            and order.status == Order.STATUS_PAID
            and not pos.canceled
            and not pos.item.issue_giftcard
        ):
            current = pos.price
        diff = current - settled.get(pos.pk, ZERO)
        if diff:
            rows.append((pos, diff))
    warnings = []
    if unbalanced:
        warnings.append(
            _("The amount paid does not match the order total: {orders}").format(
                orders=", ".join(sorted(unbalanced))
            )
        )
    if without_snapshot:
        warnings.append(
            _(
                "{count} orders were placed before the organizer of the event was "
                "selected, so their customers were not told on whose behalf tickets "
                "were sold. They are included: {orders}"
            ).format(count=len(without_snapshot), orders=", ".join(sorted(without_snapshot)))
        )
    if fees:
        warnings.append(
            _("Fees of {amount} are your own revenue and not part of the settlement.").format(
                amount="{} {}".format(fees, event.currency)
            )
        )
    if (event.date_to or event.date_from) > now():
        warnings.append(_("The event is not over yet."))
    return rows, warnings


def calculate(event, principal, percent, other=None, advance=None):
    """
    ``other`` and ``advance`` are optional tuples ``(description, amount)``.
    Returns ``(data, rows, warnings)``.
    """
    rows, warnings = open_positions(event, principal)
    groups = defaultdict(lambda: [0, ZERO])
    for pos, diff in rows:
        name = str(pos.item.name)
        if pos.variation:
            name += " – " + str(pos.variation.value)
        if pos.subevent:
            name += " ({})".format(
                pos.subevent.date_from.astimezone(event.timezone).strftime("%Y-%m-%d")
            )
        # Full sales and returns are tickets, anything else is a price change
        unit = abs(diff) == pos.price
        g = groups[(name, str(pos.tax_rate), str(abs(diff)), diff > 0, unit)]
        g[0] += (1 if diff > 0 else -1) if unit else 0
        g[1] += diff
    lines = [
        {"name": k[0], "tax_rate": k[1], "count": g[0], "amount": str(g[1])}
        for k, g in sorted(groups.items(), key=lambda i: (i[0][0], not i[0][3], i[0][2]))
    ]
    if other:
        lines.append({"name": other[0], "tax_rate": None, "count": 0, "amount": str(other[1])})
    revenue = sum((Decimal(line["amount"]) for line in lines), ZERO)
    rate = to_decimal(event.settings.get("onbehalf_commission_tax_rate") or "") or ZERO
    gross = (revenue * percent / 100).quantize(CENT, ROUND_HALF_UP)
    net = (gross / (1 + rate / 100)).quantize(CENT, ROUND_HALF_UP)
    advance_amount = advance[1] if advance else ZERO
    data = {
        "event": str(event.name),
        "date_from": event.date_from.astimezone(event.timezone).date().isoformat(),
        "date_to": (event.date_to or event.date_from)
        .astimezone(event.timezone)
        .date()
        .isoformat(),
        "currency": event.currency,
        "issuer": issuer_data(event),
        "principal": {
            "name": principal.name,
            "street": principal.street,
            "zipcode": principal.zipcode,
            "city": principal.city,
            "country": str(principal.country),
            "address_lines": principal.address_lines(),
            "tax_id": principal.tax_id,
            "vat_id": principal.vat_id,
            "tax_status": principal.tax_status,
            "external_id": principal.external_id,
            "bank_account_holder": principal.bank_account_holder,
            "bank_iban": principal.bank_iban,
            "bank_bic": principal.bank_bic,
        },
        "lines": lines,
        "revenue": str(revenue),
        "commission_percent": str(percent),
        "commission_tax_rate": str(rate),
        "commission_account": event.settings.get("onbehalf_commission_account", as_type=str) or "",
        "commission_net": str(net),
        "commission_tax": str(gross - net),
        "commission_gross": str(gross),
        "advance": {"name": advance[0], "amount": str(advance_amount)} if advance else None,
        "payout": str(revenue - gross - advance_amount),
    }
    return data, rows, warnings


def _issue(event, principal, data, positions, reverses=None):
    from .pdf import SettlementRenderer

    last = Settlement.objects.filter(organizer=event.organizer).aggregate(m=Max("sequence"))["m"]
    sequence = (last or 0) + 1
    prefix = event.organizer.settings.get("onbehalf_settlement_prefix", as_type=str) or ""
    settlement = Settlement(
        organizer=event.organizer,
        event=event,
        principal=principal,
        reverses=reverses,
        sequence=sequence,
        number="{}{:05d}".format(prefix, sequence),
        revenue=Decimal(data["revenue"]),
        commission_gross=Decimal(data["commission_gross"]),
        commission_tax=Decimal(data["commission_tax"]),
        payout=Decimal(data["payout"]),
        data=data,
    )
    settlement.created = now()
    data["date"] = settlement.created.astimezone(event.timezone).date().isoformat()
    settlement.save()
    SettlementPosition.objects.bulk_create(
        SettlementPosition(settlement=settlement, position=pos, amount=amount)
        for pos, amount in positions
    )
    with override(event.settings.locale):
        pdf = SettlementRenderer(event).render(settlement)
        if has_invoice(data):
            pdf = embed(pdf, settlement.number, data, event.settings.locale)
        settlement.file.save("settlement.pdf", ContentFile(pdf))
    return settlement


def _lock(event):
    # Serializes numbers and double submissions within the organizer account
    Organizer.objects.select_for_update().get(pk=event.organizer_id)


def fingerprint(data):
    """Changes whenever the figures do, so that only what was previewed is issued."""
    return "|".join(
        data[k] for k in ("revenue", "commission_gross", "commission_tax", "payout")
    )


@transaction.atomic
def create_settlement(event, percent, other=None, advance=None, expected=None, user=None):
    _lock(event)
    issues = event_issues(event)
    if issues:
        # Also in transition mode: what is settled must be configured correctly
        raise SettlementError(
            _("Fix the problems of this event first: {issues}").format(
                issues=" ".join(str(i) for i in issues)
            )
        )
    principal, errors = preconditions(event)
    if errors:
        raise SettlementError(" ".join(errors))
    with override(event.settings.locale):
        data, rows, __ = calculate(event, principal, percent, other, advance)
    if not data["lines"] and not advance:
        raise SettlementError(_("There is nothing to settle."))
    if expected is not None and expected != fingerprint(data):
        raise SettlementError(_("The figures have changed. Please check the preview again."))
    settlement = _issue(event, principal, data, rows)
    event.log_action(
        "pretix_onbehalf.settlement.created", user=user, data={"number": settlement.number}
    )
    return settlement


def _negate(value):
    return str(-Decimal(value) + ZERO)


@transaction.atomic
def reverse_settlement(settlement, user=None):
    event = settlement.event
    _lock(event)
    settlement = Settlement.objects.get(pk=settlement.pk)
    if settlement.reverses_id or Settlement.objects.filter(reverses=settlement).exists():
        raise SettlementError(_("This settlement can not be reversed."))
    data = dict(settlement.data)
    for key in ("revenue", "commission_net", "commission_tax", "commission_gross", "payout"):
        data[key] = _negate(data[key])
    data["lines"] = [
        {**line, "count": -line["count"], "amount": _negate(line["amount"])}
        for line in data["lines"]
    ]
    if data["advance"]:
        data["advance"] = {
            **data["advance"], "amount": _negate(data["advance"]["amount"])
        }
    data["reverses"] = {"number": settlement.number, "date": settlement.data["date"]}
    reversal = _issue(
        event,
        settlement.principal,
        data,
        [(p.position, -p.amount) for p in settlement.positions.select_related("position")],
        reverses=settlement,
    )
    event.log_action(
        "pretix_onbehalf.settlement.reversed",
        user=user,
        data={"number": settlement.number, "reversal": reversal.number},
    )
    return reversal
