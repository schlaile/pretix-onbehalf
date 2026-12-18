import pytest
from django.test import Client
from django_scopes import scopes_disabled
from pretix.base.models import Team

from pretix_onbehalf.models import Principal

LIST = "/control/organizer/shop/onbehalf/"
ADD = LIST + "add"
NEW = {
    "name": "New Artist", "street": "Street 2", "zipcode": "12345", "city": "Town",
    "country": "DE", "tax_status": "regular", "vat_id": "DE123456789",
    "external_id": "L-9", "active": "on",
}


def team_with(organizer, user, *perms):
    with scopes_disabled():
        t = Team.objects.create(
            organizer=organizer, name="Box office", all_events=True,
            all_event_permissions=True, all_organizer_permissions=False,
            limit_organizer_permissions={p: True for p in perms},
        )
        t.members.add(user)
    c = Client()
    c.login(email=user.email, password="staff")
    return c


@pytest.mark.django_db
def test_principals_without_admin(organizer, user):
    c = team_with(
        organizer, user,
        "organizer.onbehalf_principals:read", "organizer.onbehalf_principals:write",
    )
    page = c.get(LIST)
    assert page.status_code == 200
    html = page.content.decode()
    assert "Add an organizer" in html and "onbehalf_transition" not in html
    assert c.post(ADD, NEW).status_code == 302
    with scopes_disabled():
        assert Principal.objects.filter(name="New Artist").exists()
    # the plugin settings stay with the organizer settings
    assert c.post(LIST, {"onbehalf_settlement_prefix": "X-"}).status_code == 403


@pytest.mark.django_db
def test_principals_read_only(organizer, user, small_business):
    c = team_with(organizer, user, "organizer.onbehalf_principals:read")
    html = c.get(LIST).content.decode()
    assert "Jane Artist" in html and "Add an organizer" not in html
    assert c.get(ADD).status_code == 403
    assert c.get(LIST + f"{small_business.pk}/").status_code == 403


@pytest.mark.django_db
def test_no_access_without_permission(organizer, user):
    c = team_with(organizer, user)
    assert c.get(LIST).status_code == 403


@pytest.mark.django_db
def test_admin_keeps_access(organizer, admin_team, user):
    c = Client()
    c.login(email=user.email, password="staff")
    html = c.get(LIST).content.decode()
    assert "Add an organizer" in html and "onbehalf_transition" in html
