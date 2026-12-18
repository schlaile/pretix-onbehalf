import pytest
from django_scopes import scopes_disabled

from pretix_onbehalf.models import Principal
from pretix_onbehalf.settings import SETTING_KEY

BASE = "/api/v1/organizers/shop/onbehalf_principals/"

PAYLOAD = {
    "name": "New Artist",
    "street": "Street 2",
    "zipcode": "12345",
    "city": "Town",
    "country": "DE",
    "tax_status": "small_business",
    "tax_notice": {"de": "Kein Ausweis der Umsatzsteuer (§ 19 UStG).", "en": "No VAT (§ 19 UStG)."},
    "external_id": "L-1",
}


@pytest.mark.django_db
def test_list(api_client, small_business):
    resp = api_client.get(BASE)
    assert resp.status_code == 200
    assert resp.data["results"][0]["external_id"] == "L-4711"


@pytest.mark.django_db
def test_filter_external_id(api_client, small_business, regular):
    resp = api_client.get(BASE + "?external_id=L-4711")
    assert [r["name"] for r in resp.data["results"]] == ["Jane Artist"]


@pytest.mark.django_db
def test_create_and_update(api_client, organizer):
    resp = api_client.post(BASE, PAYLOAD, format="json")
    assert resp.status_code == 201, resp.data
    pk = resp.data["id"]
    resp = api_client.patch(BASE + f"{pk}/", {"city": "Other Town"}, format="json")
    assert resp.status_code == 200
    with scopes_disabled():
        assert Principal.objects.get(pk=pk).city == "Other Town"


@pytest.mark.django_db
def test_notice_required(api_client, organizer):
    resp = api_client.post(BASE, dict(PAYLOAD, tax_notice=None), format="json")
    assert resp.status_code == 400


@pytest.mark.django_db
def test_unique_external_id(api_client, small_business):
    resp = api_client.post(BASE, dict(PAYLOAD, external_id="L-4711"), format="json")
    assert resp.status_code == 400


@pytest.mark.django_db
def test_write_requires_organizer_permission(readonly_api_client, small_business):
    assert readonly_api_client.get(BASE).status_code == 200
    resp = readonly_api_client.post(BASE, PAYLOAD, format="json")
    assert resp.status_code == 403


@pytest.mark.django_db
def test_delete_in_use_is_refused(api_client, event, small_business):
    event.settings.set(SETTING_KEY, str(small_business.pk))
    resp = api_client.delete(BASE + f"{small_business.pk}/")
    assert resp.status_code == 403
    resp = api_client.patch(BASE + f"{small_business.pk}/", {"active": False}, format="json")
    assert resp.status_code == 200


@pytest.mark.django_db
def test_event_setting_via_api(api_client, event, small_business):
    url = "/api/v1/organizers/shop/events/workshop/settings/"
    resp = api_client.patch(url, {SETTING_KEY: str(small_business.pk)}, format="json")
    assert resp.status_code == 200, resp.data
    assert resp.data[SETTING_KEY] == str(small_business.pk)
    resp = api_client.patch(url, {SETTING_KEY: "424242"}, format="json")
    assert resp.status_code == 400


@pytest.mark.django_db
def test_event_setting_locked_after_orders_via_api(api_client, event, order, small_business, regular):
    url = "/api/v1/organizers/shop/events/workshop/settings/"
    event.settings.set(SETTING_KEY, str(small_business.pk))
    resp = api_client.patch(url, {SETTING_KEY: str(regular.pk)}, format="json")
    assert resp.status_code == 400
    # Unchanged values and other settings stay writable
    resp = api_client.patch(url, {SETTING_KEY: str(small_business.pk)}, format="json")
    assert resp.status_code == 200
    resp = api_client.patch(url, {"contact_mail": "info@example.org"}, format="json")
    assert resp.status_code == 200


@pytest.mark.django_db
def test_order_api_contains_snapshot(api_client, event, order, small_business):
    from pretix_onbehalf.signals import remember_principal

    event.settings.set(SETTING_KEY, str(small_business.pk))
    with scopes_disabled():
        remember_principal(event, order=order)
    resp = api_client.get("/api/v1/organizers/shop/events/workshop/orders/ABC12/")
    assert resp.status_code == 200
    assert resp.data["plugin_data"]["onbehalf"]["external_id"] == "L-4711"


@pytest.mark.django_db
def test_bank_account(api_client, organizer):
    data = dict(PAYLOAD, bank_iban="de89 3704 0044 0532 0130 00", bank_bic="cobadeffxxx")
    resp = api_client.post(BASE, data, format="json")
    assert resp.status_code == 201, resp.data
    assert resp.data["bank_iban"] == "DE89370400440532013000"
    assert resp.data["bank_bic"] == "COBADEFFXXX"
    resp = api_client.post(
        BASE, dict(PAYLOAD, external_id="L-2", bank_iban="DE00 1234"), format="json"
    )
    assert resp.status_code == 400 and "bank_iban" in resp.data


@pytest.mark.django_db
def test_write_with_principals_permission(organizer):
    from pretix.base.models import Team
    from rest_framework.test import APIClient

    with scopes_disabled():
        t = Team.objects.create(
            organizer=organizer, name="Sync", all_events=False,
            limit_organizer_permissions={
                "organizer.onbehalf_principals:read": True,
                "organizer.onbehalf_principals:write": True,
            },
        )
        token = t.tokens.create(name="sync")
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION="Token " + token.token)
    assert c.post(BASE, PAYLOAD, format="json").status_code == 201
