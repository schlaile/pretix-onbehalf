import pytest
from django.test import Client
from django_scopes import scopes_disabled

from pretix_onbehalf.models import Principal
from pretix_onbehalf.settings import SELF, SETTING_KEY

EVENT_URL = "/control/event/shop/workshop/onbehalf/"
LIST_URL = "/control/organizer/shop/onbehalf/"


def login(user):
    c = Client()
    c.login(email=user.email, password="staff")
    return c


@pytest.mark.django_db
def test_principal_crud(admin_team, user, organizer):
    c = login(user)
    assert c.get(LIST_URL).status_code == 200
    resp = c.post(
        LIST_URL + "add",
        {
            "name": "Jane Artist",
            "street": "Main Street 1",
            "zipcode": "75000",
            "city": "Sample Town",
            "country": "DE",
            "tax_status": "small_business",
            "tax_notice_0": "No VAT (§ 19 UStG).",
            "tax_notice_1": "Kein Ausweis der Umsatzsteuer (§ 19 UStG).",
            "external_id": "L-4711",
            "active": "on",
        },
    )
    assert resp.status_code == 302, resp.content.decode()[:2000]
    with scopes_disabled():
        p = Principal.objects.get(organizer=organizer)
    assert "§ 19" in str(p.tax_notice)
    assert c.get(LIST_URL + f"{p.pk}/").status_code == 200
    resp = c.post(LIST_URL + f"{p.pk}/delete")
    assert resp.status_code == 302
    with scopes_disabled():
        assert not Principal.objects.filter(pk=p.pk).exists()


@pytest.mark.django_db
def test_principal_notice_required(admin_team, user, organizer):
    c = login(user)
    resp = c.post(
        LIST_URL + "add",
        {
            "name": "Jane Artist",
            "street": "Main Street 1",
            "zipcode": "75000",
            "city": "Sample Town",
            "country": "DE",
            "tax_status": "small_business",
        },
    )
    assert resp.status_code == 200
    with scopes_disabled():
        assert not Principal.objects.exists()


@pytest.mark.django_db
def test_event_staff_can_not_manage_principals(event_team, user, organizer):
    c = login(user)
    assert c.get(LIST_URL).status_code == 403


@pytest.mark.django_db
def test_event_staff_selects_principal(event_team, user, event, small_business):
    c = login(user)
    assert c.get(EVENT_URL).status_code == 200
    resp = c.post(EVENT_URL, {"principal": str(small_business.pk)})
    assert resp.status_code == 302
    event.settings.flush()
    assert event.settings.get(SETTING_KEY) == str(small_business.pk)


@pytest.mark.django_db
def test_event_staff_locked_after_orders(event_team, user, event, order, small_business):
    event.settings.set(SETTING_KEY, SELF)
    c = login(user)
    resp = c.get(EVENT_URL)
    assert b"disabled" in resp.content
    c.post(EVENT_URL, {"principal": str(small_business.pk)})
    event.settings.flush()
    assert event.settings.get(SETTING_KEY) == SELF


@pytest.mark.django_db
def test_admin_may_change_after_orders(admin_team, user, event, order, small_business):
    event.settings.set(SETTING_KEY, SELF)
    c = login(user)
    resp = c.post(EVENT_URL, {"principal": str(small_business.pk)})
    assert resp.status_code == 302
    event.settings.flush()
    assert event.settings.get(SETTING_KEY) == str(small_business.pk)
    with scopes_disabled():
        assert event.logentry_set.filter(action_type="pretix_onbehalf.event.principal").exists()


@pytest.mark.django_db
def test_inactive_principal_not_selectable(event_team, user, event, small_business):
    small_business.active = False
    small_business.save()
    c = login(user)
    resp = c.post(EVENT_URL, {"principal": str(small_business.pk)})
    assert resp.status_code == 200
    event.settings.flush()
    assert event.settings.get(SETTING_KEY) == ""


@pytest.mark.django_db
def test_presale_notice(event, ticket, vat0, small_business):
    with scopes_disabled():
        ticket.tax_rule = vat0
        ticket.save()
        q = event.quotas.create(name="All", size=10)
        q.items.add(ticket)
    event.settings.set(SETTING_KEY, str(small_business.pk))
    event.live = True
    event.save()
    resp = Client().get("/shop/workshop/")
    assert resp.status_code == 200
    assert "in the name and on behalf of" in resp.content.decode()
    assert "Jane Artist" in resp.content.decode()


@pytest.mark.django_db
def test_organizer_setting(admin_team, user, organizer):
    c = login(user)
    assert organizer.settings.onbehalf_require_for_zero_tax is True
    resp = c.post(LIST_URL, {})
    assert resp.status_code == 302
    organizer.settings.flush()
    assert organizer.settings.onbehalf_require_for_zero_tax is False
