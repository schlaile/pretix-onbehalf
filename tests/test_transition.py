from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Organizer

from pretix_onbehalf.checks import blocking_events
from pretix_onbehalf.settings import SELF, SETTING_KEY
from pretix_onbehalf.settlement import SettlementError, create_settlement
from pretix_onbehalf.signals import check_cart, check_order, live_issues, remember_principal
from pretix_onbehalf.snapshot import META_KEY, order_meta, snapshot_for_order

from .test_settlement import make_order, ready  # NOQA

LIST_URL = "/control/organizer/shop/onbehalf/"


def transition(organizer, value=True):
    organizer.settings.set("onbehalf_transition", value)


def login(user):
    c = Client()
    c.login(email=user.email, password="staff")
    return c


@pytest.mark.django_db
@scopes_disabled()
def test_new_installations_start_in_transition(db):
    o = Organizer.objects.create(name="Other", slug="other", plugins="pretix_onbehalf")
    assert o.settings.get("onbehalf_transition", as_type=bool)


@pytest.mark.django_db
@scopes_disabled()
def test_unset_event_is_sold_in_transition(organizer, event, ticket, order):
    transition(organizer)
    assert live_issues(event) is None
    check_cart(event, positions=[])
    check_order(event)
    assert [e for e, i in blocking_events(organizer)] == [event]


@pytest.mark.django_db
@scopes_disabled()
def test_no_statement_and_no_snapshot_while_unset(organizer, event, ticket, order, small_business):
    transition(organizer)
    remember_principal(event, order=order)
    order.refresh_from_db()
    assert META_KEY not in order_meta(order)
    assert snapshot_for_order(order) is None
    # The later selection applies to the order
    event.settings.set(SETTING_KEY, str(small_business.pk))
    assert snapshot_for_order(order)["name"] == "Jane Artist"


@pytest.mark.django_db
@scopes_disabled()
def test_self_is_still_remembered(organizer, event, ticket, order):
    transition(organizer)
    event.settings.set(SETTING_KEY, SELF)
    remember_principal(event, order=order)
    order.refresh_from_db()
    assert order_meta(order)[META_KEY]["self"] is True


@pytest.mark.django_db
@scopes_disabled()
def test_past_events_do_not_count(organizer, event, ticket):
    event.date_from = now() - timedelta(days=3)
    event.save()
    assert blocking_events(organizer) == []


@pytest.mark.django_db
@scopes_disabled()
def test_settlements_in_transition(ready, ticket, vat19):  # NOQA
    # An event without problems can be settled, also in transition mode
    transition(ready.organizer)
    make_order(ready, ticket, "AAA01", [Decimal("25.00")])
    assert create_settlement(ready, Decimal("33")).revenue == Decimal("25.00")
    # not while the event has a problem (small business, but taxed product)
    make_order(ready, ticket, "AAA02", [Decimal("25.00")])
    ticket.tax_rule = vat19
    ticket.save()
    with pytest.raises(SettlementError, match="problems of this event"):
        create_settlement(ready, Decimal("33"))


@pytest.mark.django_db
@scopes_disabled()
def test_orders_placed_before_selection_are_flagged(ready, ticket, small_business):  # NOQA
    from pretix_onbehalf.settlement import calculate

    transition(ready.organizer)
    ready.settings.delete(SETTING_KEY)
    make_order(ready, ticket, "EARLY", [Decimal("25.00")])
    ready.settings.set(SETTING_KEY, str(small_business.pk))
    make_order(ready, ticket, "LATER", [Decimal("25.00")])
    data, rows, warnings = calculate(ready, small_business, Decimal("33"))
    assert data["revenue"] == "50.00"
    assert any("EARLY" in str(w) and "LATER" not in str(w) for w in warnings)


@pytest.mark.django_db
def test_overview_and_finishing(organizer, event, ticket, admin_team, user, small_business):
    with scopes_disabled():
        transition(organizer)
    c = login(user)
    html = c.get(LIST_URL).content.decode()
    assert "Transition mode" in html and "Workshop" in html
    data = {
        "onbehalf_require_for_zero_tax": "on",
        "onbehalf_settlement_prefix": "S-",
    }
    html = c.post(LIST_URL, data).content.decode()
    assert "can not be finished" in html
    with scopes_disabled():
        assert organizer.settings.get("onbehalf_transition", as_type=bool)
        event.settings.set(SETTING_KEY, SELF)
        ticket.tax_rule = event.tax_rules.create(name="VAT", rate=Decimal("19.00"))
        ticket.save()
    assert c.post(LIST_URL, data).status_code == 302
    with scopes_disabled():
        organizer.settings.flush()
        assert not organizer.settings.get("onbehalf_transition", as_type=bool)


@pytest.mark.django_db
def test_save_commission_settings(organizer, admin_team, user):
    c = login(user)
    data = {
        "onbehalf_transition": "on",
        "onbehalf_require_for_zero_tax": "on",
        "onbehalf_commission_tax_rate": "19",
        "onbehalf_commission_account": "8140",
        "onbehalf_settlement_prefix": "PTIX-",
    }
    assert c.post(LIST_URL, data).status_code == 302
    with scopes_disabled():
        organizer.settings.flush()
        assert organizer.settings.get("onbehalf_commission_tax_rate") == "19"
        assert organizer.settings.get("onbehalf_settlement_prefix") == "PTIX-"
    # change and empty again
    assert c.post(LIST_URL, dict(data, onbehalf_commission_tax_rate="10")).status_code == 302
    with scopes_disabled():
        organizer.settings.flush()
        assert organizer.settings.get("onbehalf_commission_tax_rate") == "10"
    assert c.post(LIST_URL, dict(data, onbehalf_commission_tax_rate="")).status_code == 302
    with scopes_disabled():
        organizer.settings.flush()
        assert organizer.settings.get("onbehalf_commission_tax_rate") in ("", None)
    assert c.get(LIST_URL).status_code == 200


@pytest.mark.django_db
def test_issuer_on_organizer_level(organizer, event, admin_team, user, small_business):
    from pretix_onbehalf.settlement import issuer_data, preconditions

    c = login(user)
    data = {
        "onbehalf_transition": "on",
        "onbehalf_require_for_zero_tax": "on",
        "onbehalf_commission_tax_rate": "19",
        "onbehalf_settlement_prefix": "PTIX-",
        "invoice_address_from_name": "Music Shop GmbH",
        "invoice_address_from": "Shop Street 2",
        "invoice_address_from_zipcode": "76133",
        "invoice_address_from_city": "Karlsruhe",
        "invoice_address_from_country": "DE",
        "invoice_address_from_tax_id": "35000/12345",
    }
    assert c.post(LIST_URL, data).status_code == 302
    assert "Music Shop GmbH" in c.get(LIST_URL).content.decode()
    with scopes_disabled():
        event.settings.flush()
        # all events inherit it, also those the account organizes itself
        event.settings.set(SETTING_KEY, SELF)
        assert event.settings.invoice_address_from_tax_id == "35000/12345"
        event.settings.set(SETTING_KEY, str(small_business.pk))
        assert issuer_data(event)["name"] == "Music Shop GmbH"
        assert preconditions(event)[1] == []
        # the event can override it
        event.settings.invoice_address_from_name = "Other GmbH"
        assert issuer_data(event)["name"] == "Other GmbH"


@pytest.mark.django_db
def test_letterhead_upload(organizer, admin_team, user):
    from django.core.files import File
    from django.core.files.uploadedfile import SimpleUploadedFile

    from tests.test_settlement import _letterhead_pdf

    c = login(user)
    data = {
        "onbehalf_transition": "on",
        "onbehalf_settlement_prefix": "PTIX-",
        "onbehalf_letterhead_top": "45",
        "onbehalf_letterhead_bottom": "30",
    }
    bad = dict(data, onbehalf_letterhead=SimpleUploadedFile("x.pdf", b"no pdf", "application/pdf"))
    assert c.post(LIST_URL, bad).status_code == 200
    good = dict(data, onbehalf_letterhead=SimpleUploadedFile(
        "letterhead.pdf", _letterhead_pdf(), "application/pdf"
    ))
    assert c.post(LIST_URL, good).status_code == 302
    with scopes_disabled():
        organizer.settings.flush()
        assert organizer.settings.get("onbehalf_letterhead", as_type=File)
