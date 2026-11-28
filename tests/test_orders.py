import json

import pytest
from django_scopes import scopes_disabled
from pretix.base.services.placeholders import get_available_placeholders

from pretix_onbehalf.settings import SELF, SETTING_KEY
from pretix_onbehalf.signals import api_order_details, remember_principal
from pretix_onbehalf.snapshot import snapshot_for_order, statement


@pytest.mark.django_db
@scopes_disabled()
def test_snapshot_is_stored_and_frozen(event, order, small_business):
    event.settings.set(SETTING_KEY, str(small_business.pk))
    remember_principal(event, order=order)
    order.refresh_from_db()
    snap = json.loads(order.meta_info)["onbehalf"]
    assert snap["name"] == "Jane Artist"
    assert snap["external_id"] == "L-4711"
    assert snap["tax_status"] == "small_business"
    assert "§ 19" in snap["tax_notice"]

    small_business.name = "Renamed"
    small_business.save()
    assert snapshot_for_order(order)["name"] == "Jane Artist"
    assert api_order_details(event, order=order)["onbehalf"]["name"] == "Jane Artist"


@pytest.mark.django_db
@scopes_disabled()
def test_snapshot_keeps_other_meta_info(event, order, small_business):
    order.meta_info = json.dumps({"contact_form_data": {"phone": "+49"}})
    order.save()
    event.settings.set(SETTING_KEY, str(small_business.pk))
    remember_principal(event, order=order)
    order.refresh_from_db()
    meta = json.loads(order.meta_info)
    assert meta["contact_form_data"] == {"phone": "+49"}
    assert "onbehalf" in meta


@pytest.mark.django_db
@scopes_disabled()
def test_self_snapshot_has_no_statement(event, order):
    event.settings.set(SETTING_KEY, SELF)
    remember_principal(event, order=order)
    snap = snapshot_for_order(order)
    assert snap["self"] is True
    assert statement(snap, "Music Shop") == ""


@pytest.mark.django_db
@scopes_disabled()
def test_statement(event, order, small_business):
    event.settings.set(SETTING_KEY, str(small_business.pk))
    text = statement(snapshot_for_order(order), "Music Shop")
    assert "Music Shop" in text
    assert "Jane Artist, Main Street 1, 75000 Sample Town, Germany" in text
    assert "Tax ID: 12/345/67890" in text
    assert "§ 19 UStG" in text


@pytest.mark.django_db
@scopes_disabled()
def test_api_details_without_snapshot_are_empty(event, order):
    assert api_order_details(event, order=order) == {}


@pytest.mark.django_db
@scopes_disabled()
def test_text_placeholders(event, order, small_business):
    event.settings.set(SETTING_KEY, str(small_business.pk))
    remember_principal(event, order=order)
    small_business.name = "Renamed"
    small_business.save()

    ph = get_available_placeholders(event, ["event", "order"])
    assert ph["onbehalf_name"].render({"event": event, "order": order}) == "Jane Artist"
    assert "Jane Artist" in ph["onbehalf_statement"].render({"event": event, "order": order})

    ph = get_available_placeholders(event, ["event"])
    assert ph["onbehalf_name"].render({"event": event}) == "Renamed"


@pytest.mark.django_db
@scopes_disabled()
def test_pdf_variables(event, order, small_business):
    from pretix.base.pdf import get_variables

    event.settings.set(SETTING_KEY, str(small_business.pk))
    variables = get_variables(event)
    pos = order.positions.first()
    assert variables["onbehalf_name"]["evaluate"](pos, order, event) == "Jane Artist"
    assert "Jane Artist" in variables["onbehalf_statement"]["evaluate"](pos, order, event)


@pytest.mark.django_db
@scopes_disabled()
def test_order_placed_signal_stores_snapshot(event, order, small_business):
    from pretix.base.signals import order_placed

    event.settings.set(SETTING_KEY, str(small_business.pk))
    order_placed.send(event, order=order, bulk=False)
    order.refresh_from_db()
    assert json.loads(order.meta_info)["onbehalf"]["id"] == small_business.pk
