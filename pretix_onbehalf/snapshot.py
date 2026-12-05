"""
Each order keeps a copy of the organizer data that was valid when it was
placed.  Tickets and emails generated later, as well as API consumers, see
the party the customer actually contracted with, even if the master data
changes afterwards.
"""
import json

from django.utils.translation import override

from .settings import get_principal

META_KEY = "onbehalf"


def build_snapshot(event, locale=None):
    state, principal = get_principal(event)
    if state == "self":
        return {"self": True, "name": str(event.organizer.name)}
    if state != "principal":
        # Nothing selected yet (transition mode): no statement, and orders do
        # not keep a snapshot, so that they follow the later selection.
        return None
    with override(locale or event.settings.locale):
        notice = str(principal.tax_notice or "")
    return {
        "self": False,
        "id": principal.pk,
        "external_id": principal.external_id,
        "name": principal.name,
        "street": principal.street,
        "zipcode": principal.zipcode,
        "city": principal.city,
        "country": str(principal.country) if principal.country else "",
        "address_lines": principal.address_lines(),
        "tax_id": principal.tax_id,
        "vat_id": principal.vat_id,
        "tax_status": principal.tax_status,
        "tax_notice": notice,
    }


def order_meta(order):
    # Not Order.meta_info_data: that is a cached_property and goes stale once
    # the snapshot has been written.
    try:
        return json.loads(order.meta_info) if order.meta_info else {}
    except (TypeError, ValueError):
        return {}


def store_snapshot(order):
    meta = order_meta(order)
    if META_KEY in meta:
        return
    snapshot = build_snapshot(order.event, order.locale)
    if snapshot is None:
        return
    meta[META_KEY] = snapshot
    order.meta_info = json.dumps(meta)
    order.save(update_fields=["meta_info"])
    order.__dict__.pop("meta_info_data", None)


def has_snapshot(order):
    return META_KEY in order_meta(order)


def snapshot_for_order(order):
    """
    The organizer of the event for this order. Orders placed before anything
    was selected follow the current selection. ``None`` if there is none.
    """
    meta = order_meta(order)
    if META_KEY in meta:
        return meta[META_KEY]
    return build_snapshot(order.event, order.locale)


def statement(snapshot, seller):
    """
    The sentence that tells the customer who their contract partner is.
    Empty for events organized by the organizer account itself.
    """
    from django.utils.translation import gettext as _

    if not snapshot or snapshot.get("self", True):
        return ""
    parts = [
        _(
            "{seller} sells tickets for this event in the name and on behalf of the "
            "organizer of the event: {name}, {address}."
        ).format(
            seller=seller,
            name=snapshot.get("name", ""),
            address=", ".join(snapshot.get("address_lines") or []),
        )
    ]
    if snapshot.get("vat_id"):
        parts.append(_("VAT ID: {vat_id}").format(vat_id=snapshot["vat_id"]) + ".")
    elif snapshot.get("tax_id"):
        parts.append(_("Tax ID: {tax_id}").format(tax_id=snapshot["tax_id"]) + ".")
    if snapshot.get("tax_notice"):
        parts.append(snapshot["tax_notice"])
    return " ".join(parts)
