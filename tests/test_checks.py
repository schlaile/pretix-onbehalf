from decimal import Decimal

import pytest
from django_scopes import scopes_disabled
from pretix.base.services.cart import CartError
from pretix.base.services.orders import OrderError

from pretix_onbehalf.checks import event_issues
from pretix_onbehalf.settings import SELF, SETTING_KEY
from pretix_onbehalf.signals import check_cart, check_order


def select(event, value):
    event.settings.set(SETTING_KEY, value)


@pytest.mark.django_db
@scopes_disabled()
def test_unset_is_an_issue(event, ticket, vat19):
    ticket.tax_rule = vat19
    ticket.save()
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_self_with_vat_is_fine(event, ticket, vat19):
    ticket.tax_rule = vat19
    ticket.save()
    select(event, SELF)
    assert event_issues(event) == []


@pytest.mark.django_db
@scopes_disabled()
def test_self_with_zero_rated_product_is_refused(event, ticket, vat0):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, SELF)
    issues = event_issues(event)
    assert len(issues) == 1
    assert "Ticket" in issues[0]


@pytest.mark.django_db
@scopes_disabled()
def test_self_without_tax_rule_counts_as_zero_rated(event, ticket):
    select(event, SELF)
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_self_with_zero_rated_allowed_by_setting(organizer, event, ticket, vat0):
    ticket.tax_rule = vat0
    ticket.save()
    organizer.settings.set("onbehalf_require_for_zero_tax", False)
    select(event, SELF)
    assert event_issues(event) == []


@pytest.mark.django_db
@scopes_disabled()
def test_free_products_are_ignored(event, vat0):
    event.items.create(name="Free", default_price=Decimal("0.00"), tax_rule=vat0)
    select(event, SELF)
    assert event_issues(event) == []


@pytest.mark.django_db
@scopes_disabled()
def test_inactive_products_are_ignored(event, vat0):
    event.items.create(name="Old", default_price=Decimal("10.00"), tax_rule=vat0, active=False)
    select(event, SELF)
    assert event_issues(event) == []


@pytest.mark.django_db
@scopes_disabled()
def test_small_business_with_zero_rated_is_fine(event, ticket, vat0, small_business):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(small_business.pk))
    assert event_issues(event) == []


@pytest.mark.django_db
@scopes_disabled()
def test_small_business_with_vat_is_refused(event, ticket, vat19, small_business):
    ticket.tax_rule = vat19
    ticket.save()
    select(event, str(small_business.pk))
    issues = event_issues(event)
    assert len(issues) == 1
    assert "Jane Artist" in issues[0]


@pytest.mark.django_db
@scopes_disabled()
def test_paid_variation_counts(event, vat19, small_business):
    item = event.items.create(name="Seats", default_price=Decimal("0.00"), tax_rule=vat19)
    item.variations.create(value="Front row", default_price=Decimal("30.00"))
    item.has_variations = True
    item.save()
    select(event, str(small_business.pk))
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_small_business_without_notice_is_refused(event, ticket, vat0, small_business):
    small_business.tax_notice = None
    small_business.save()
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(small_business.pk))
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_regular_with_zero_rated_is_refused(event, ticket, vat0, regular):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(regular.pk))
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_inactive_principal_is_refused(event, ticket, vat0, small_business):
    small_business.active = False
    small_business.save()
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(small_business.pk))
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_missing_principal_is_refused(event, ticket, vat19):
    ticket.tax_rule = vat19
    ticket.save()
    select(event, "999999")
    assert event_issues(event)


@pytest.mark.django_db
@scopes_disabled()
def test_event_can_not_go_live(event, ticket, vat0):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, SELF)
    assert any("Ticket" in str(i) for i in event.live_issues)


@pytest.mark.django_db
@scopes_disabled()
def test_event_live_issue_disappears(event, ticket, vat0, small_business):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(small_business.pk))
    assert not any("onbehalf" in str(i) for i in event.live_issues)


@pytest.mark.django_db
@scopes_disabled()
def test_checkout_is_refused_for_inconsistent_event(event, ticket, vat0):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, SELF)
    with pytest.raises(CartError):
        check_cart(event, positions=[])
    with pytest.raises(OrderError):
        check_order(event)


@pytest.mark.django_db
@scopes_disabled()
def test_checkout_is_allowed_for_consistent_event(event, ticket, vat0, small_business):
    ticket.tax_rule = vat0
    ticket.save()
    select(event, str(small_business.pk))
    check_cart(event, positions=[])
    check_order(event)


@pytest.mark.django_db
@scopes_disabled()
def test_plugin_disabled_on_organizer_does_not_block(organizer, event, ticket, vat0):
    organizer.plugins = ""
    organizer.save()
    ticket.tax_rule = vat0
    ticket.save()
    select(event, SELF)
    assert not any("Ticket" in str(i) for i in event.live_issues)


@pytest.mark.django_db
@scopes_disabled()
def test_signals_are_connected(event, ticket, vat0):
    from pretix.base.signals import validate_cart, validate_order

    ticket.tax_rule = vat0
    ticket.save()
    select(event, SELF)
    with pytest.raises(CartError):
        validate_cart.send(event, positions=[])
    with pytest.raises(OrderError):
        validate_order.send(
            event, payments=[], positions=[], email="", locale="en",
            invoice_address=None, meta_info={}, customer=None,
        )
