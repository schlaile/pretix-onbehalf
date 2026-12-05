from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Event, Order, Organizer, Team, User
from rest_framework.test import APIClient

from pretix_onbehalf.models import Principal


@pytest.fixture
@scopes_disabled()
def organizer(db):
    o = Organizer.objects.create(name="Music Shop", slug="shop", plugins="pretix_onbehalf")
    # Most tests check the strict behaviour after the transition
    o.settings.set("onbehalf_transition", False)
    return o


@pytest.fixture
@scopes_disabled()
def event(organizer):
    e = Event.objects.create(
        organizer=organizer,
        name="Workshop",
        slug="workshop",
        date_from=datetime(2027, 3, 1, 18, 0, tzinfo=timezone.utc),
        plugins="pretix.plugins.banktransfer,pretix.plugins.ticketoutputpdf",
        is_public=True,
    )
    e.settings.locales = ["en", "de"]
    return e


@pytest.fixture
@scopes_disabled()
def vat19(event):
    return event.tax_rules.create(name="VAT", rate=Decimal("19.00"), code="S/standard")


@pytest.fixture
@scopes_disabled()
def vat0(event):
    return event.tax_rules.create(name="No VAT", rate=Decimal("0.00"), code="E")


@pytest.fixture
@scopes_disabled()
def ticket(event):
    return event.items.create(name="Ticket", default_price=Decimal("25.00"))


@pytest.fixture
@scopes_disabled()
def small_business(organizer):
    return Principal.objects.create(
        organizer=organizer,
        name="Jane Artist",
        street="Main Street 1",
        zipcode="75000",
        city="Sample Town",
        country="DE",
        tax_id="12/345/67890",
        tax_status=Principal.TAX_SMALL_BUSINESS,
        tax_notice="No VAT is charged (small business, § 19 UStG).",
        external_id="L-4711",
    )


@pytest.fixture
@scopes_disabled()
def regular(organizer):
    return Principal.objects.create(
        organizer=organizer,
        name="Big Promoter Ltd",
        street="Harbour 5",
        zipcode="20000",
        city="Port",
        country="DE",
        vat_id="DE123456789",
        tax_status=Principal.TAX_REGULAR,
    )


@pytest.fixture
@scopes_disabled()
def order(event, ticket):
    o = Order.objects.create(
        code="ABC12",
        event=event,
        email="customer@example.org",
        status=Order.STATUS_PENDING,
        datetime=now(),
        expires=now() + timedelta(days=10),
        total=Decimal("25.00"),
        locale="en",
        sales_channel=event.organizer.sales_channels.get(identifier="web"),
    )
    o.positions.create(item=ticket, price=Decimal("25.00"))
    return o


@pytest.fixture
def user(db):
    return User.objects.create_user("staff@example.org", "staff")


@pytest.fixture
@scopes_disabled()
def admin_team(organizer, user):
    t = Team.objects.create(
        organizer=organizer,
        name="Admins",
        all_events=True,
        all_event_permissions=True,
        all_organizer_permissions=True,
    )
    t.members.add(user)
    return t


@pytest.fixture
@scopes_disabled()
def event_team(organizer, user):
    """Users who may manage events, but not the organizer account."""
    t = Team.objects.create(
        organizer=organizer,
        name="Event staff",
        all_events=True,
        all_event_permissions=True,
        all_organizer_permissions=False,
    )
    t.members.add(user)
    return t


@pytest.fixture
@scopes_disabled()
def api_client(organizer):
    t = Team.objects.create(
        organizer=organizer,
        name="API",
        all_events=True,
        all_event_permissions=True,
        all_organizer_permissions=True,
    )
    token = t.tokens.create(name="test")
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION="Token " + token.token)
    return c


@pytest.fixture
@scopes_disabled()
def readonly_api_client(organizer):
    t = Team.objects.create(
        organizer=organizer,
        name="API read",
        all_events=True,
        all_event_permissions=True,
        all_organizer_permissions=False,
    )
    token = t.tokens.create(name="test")
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION="Token " + token.token)
    return c
