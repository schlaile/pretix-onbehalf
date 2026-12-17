from datetime import timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.utils.timezone import now
from django_scopes import scopes_disabled
from lxml import etree
from pretix.base.models import Order
from pypdf import PdfReader

from pretix_onbehalf.models import Settlement
from pretix_onbehalf.settings import SETTING_KEY
from pretix_onbehalf.settlement import (
    SettlementError,
    calculate,
    create_settlement,
    preconditions,
    reverse_settlement,
)
from pretix_onbehalf.signals import remember_principal

URL = "/control/event/shop/workshop/onbehalf/settlements/"


@pytest.fixture
@scopes_disabled()
def ready(event, small_business):
    s = event.organizer.settings
    s.invoice_address_from_name = "Music Shop"
    s.invoice_address_from = "Shop Street 2"
    s.invoice_address_from_zipcode = "72000"
    s.invoice_address_from_city = "Shoptown"
    s.invoice_address_from_country = "DE"
    s.invoice_address_from_vat_id = "DE999999999"
    s.onbehalf_commission_tax_rate = "19"
    small_business.commission_percent = Decimal("33.00")
    small_business.save()
    event.settings.set(SETTING_KEY, str(small_business.pk))
    return event


def make_order(event, item, code, prices, status=Order.STATUS_PAID, testmode=False):
    o = Order.objects.create(
        code=code,
        event=event,
        email="customer@example.org",
        status=status,
        datetime=now(),
        expires=now() + timedelta(days=10),
        total=sum(prices),
        locale="en",
        testmode=testmode,
        sales_channel=event.organizer.sales_channels.get(identifier="web"),
    )
    for n, p in enumerate(prices):
        o.positions.create(item=item, price=p, positionid=n + 1)
    if status == Order.STATUS_PAID:
        o.payments.create(provider="manual", state="confirmed", amount=o.total)
    remember_principal(event, order=o)
    return o


def settle(event, **kwargs):
    return create_settlement(event, Decimal("33.00"), **kwargs)


def pdf_text(settlement):
    with settlement.file.open("rb") as f:
        return "\n".join(p.extract_text() for p in PdfReader(BytesIO(f.read())).pages)


D = Decimal


@pytest.mark.django_db
@scopes_disabled()
def test_amounts_and_pdf(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("25.00"), D("25.00")])
    make_order(ready, ticket, "BBBBB", [D("50.00")])
    make_order(ready, ticket, "CCCCC", [D("25.00")], status=Order.STATUS_PENDING)
    make_order(ready, ticket, "DDDDD", [D("25.00")], testmode=True)
    s = settle(ready)
    assert (s.revenue, s.commission_gross, s.commission_tax, s.payout) == (
        D("100.00"), D("33.00"), D("5.27"), D("67.00"),
    )
    assert s.number == "S-00001"
    text = pdf_text(s)
    for part in (
        "S-00001", "Jane Artist", "Main Street 1", "Music Shop", "Shop Street 2",
        "DE999999999", "Settlement and commission invoice", "27.73", "5.27", "67.00",
        "12/345/67890", "L-4711",
    ):
        assert part in text, part
    assert "customer@example.org" not in text


@pytest.mark.django_db
@scopes_disabled()
def test_one_third(ready, ticket):
    # 13 participants at 230 EUR, one third for us
    for n in range(13):
        make_order(ready, ticket, "W%04d" % n, [D("230.00")])
    s = create_settlement(ready, D("33.3333"))
    assert (s.revenue, s.commission_gross, s.commission_tax, s.payout) == (
        D("2990.00"), D("996.67"), D("159.13"), D("1993.33"),
    )
    assert "33.3333" in pdf_text(s)


@pytest.mark.django_db
@scopes_disabled()
def test_second_settlement_contains_difference(ready, ticket):
    a = make_order(ready, ticket, "AAAAA", [D("25.00"), D("25.00")])
    settle(ready)
    with pytest.raises(SettlementError):
        settle(ready)
    p = a.positions.first()
    p.canceled = True
    p.save()
    make_order(ready, ticket, "BBBBB", [D("40.00")])
    s = settle(ready)
    assert s.revenue == D("15.00")
    assert {(x["count"], x["amount"]) for x in s.data["lines"]} == {
        (-1, "-25.00"), (1, "40.00"),
    }


@pytest.mark.django_db
@scopes_disabled()
def test_canceled_order_after_settlement_is_payable_to_us(ready, ticket):
    a = make_order(ready, ticket, "AAAAA", [D("100.00")])
    settle(ready)
    a.status = Order.STATUS_CANCELED
    a.save()
    s = settle(ready)
    assert (s.revenue, s.commission_gross, s.payout) == (D("-100.00"), D("-33.00"), D("-67.00"))
    assert "Payable to us" in pdf_text(s)


@pytest.mark.django_db
@scopes_disabled()
def test_price_change(ready, ticket):
    a = make_order(ready, ticket, "AAAAA", [D("30.00")])
    settle(ready)
    p = a.positions.first()
    p.price = D("20.00")
    p.save()
    s = settle(ready)
    assert s.revenue == D("-10.00")
    assert s.data["lines"][0]["count"] == 0


@pytest.mark.django_db
@scopes_disabled()
def test_orders_of_other_principal_are_excluded(ready, ticket, regular, vat19):
    make_order(ready, ticket, "AAAAA", [D("30.00")])
    ready.settings.set(SETTING_KEY, str(regular.pk))
    # who charges VAT needs taxed products, or the event has a problem
    ticket.tax_rule = vat19
    ticket.save()
    make_order(ready, ticket, "BBBBB", [D("50.00")])
    assert settle(ready).revenue == D("50.00")


@pytest.mark.django_db
@scopes_disabled()
def test_other_sales_and_advance(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    s = settle(ready, other=("Till", D("50.00")), advance=("Advance", D("20.00")))
    assert (s.revenue, s.commission_gross, s.payout) == (D("150.00"), D("49.50"), D("80.50"))
    assert "less Advance" in pdf_text(s)
    r = reverse_settlement(s)
    assert (r.revenue, r.payout) == (D("-150.00"), D("-80.50"))


@pytest.mark.django_db
@scopes_disabled()
def test_reversal(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    s = settle(ready)
    r = reverse_settlement(s)
    assert r.number == "S-00002"
    assert r.commission_tax == D("-5.27")
    assert "reverses settlement S-00001" in pdf_text(r)
    for x in (s, r):
        with pytest.raises(SettlementError):
            reverse_settlement(x)
    again = settle(ready)
    assert (again.number, again.revenue) == ("S-00003", D("100.00"))


@pytest.mark.django_db
@scopes_disabled()
def test_preview_changed_meanwhile(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    with pytest.raises(SettlementError):
        settle(ready, expected="0.00|0.00|0.00|0.00")
    assert not Settlement.objects.exists()


@pytest.mark.django_db
@scopes_disabled()
def test_preconditions(ready, small_business):
    assert preconditions(ready)[1] == []
    small_business.country = "FR"
    small_business.save()
    assert len(preconditions(ready)[1]) == 1
    small_business.country = "DE"
    small_business.save()
    ready.organizer.settings.delete("invoice_address_from_vat_id")
    assert len(preconditions(ready)[1]) == 1
    ready.organizer.settings.delete("onbehalf_commission_tax_rate")
    assert len(preconditions(ready)[1]) == 2


@pytest.mark.django_db
@scopes_disabled()
def test_fees_are_excluded_with_warning(ready, ticket, small_business):
    o = make_order(ready, ticket, "AAAAA", [D("100.00")])
    o.fees.create(fee_type="service", value=D("3.00"), tax_rate=D("0"), tax_value=D("0"))
    data, __, warnings = calculate(ready, small_business, D("33"))
    assert data["revenue"] == "100.00"
    assert any("Fees of 3.00" in str(w) for w in warnings)


@pytest.mark.django_db
def test_views(ready, ticket, event_team, user, client):
    with scopes_disabled():
        make_order(ready, ticket, "AAAAA", [D("100.00")])
    client.login(email=user.email, password="staff")
    resp = client.get(URL)
    assert b"67.00" in resp.content
    resp = client.post(URL, {"commission_percent": "40", "action": "preview"})
    assert b"60.00" in resp.content
    with scopes_disabled():
        assert not Settlement.objects.exists()
    resp = client.post(
        URL,
        {"commission_percent": "40", "action": "create",
         "expected": resp.context["expected"]},
    )
    assert resp.status_code == 302
    with scopes_disabled():
        s = Settlement.objects.get()
    resp = client.get(URL + f"{s.pk}/pdf")
    assert resp["Content-Type"] == "application/pdf"
    assert b"".join(resp.streaming_content).startswith(b"%PDF")
    assert client.get(URL + f"{s.pk}/reverse").status_code == 405
    assert client.post(URL + f"{s.pk}/reverse").status_code == 302
    with scopes_disabled():
        assert Settlement.objects.count() == 2
    assert client.get(URL).status_code == 200


@pytest.mark.django_db
def test_read_only_user_can_not_issue(ready, ticket, event_team, user, client):
    with scopes_disabled():
        make_order(ready, ticket, "AAAAA", [D("100.00")])
        event_team.all_event_permissions = False
        event_team.limit_event_permissions = {"event.orders:read": True}
        event_team.save()
    client.login(email=user.email, password="staff")
    assert client.get(URL).status_code == 200
    client.post(URL, {"commission_percent": "33", "action": "create"})
    with scopes_disabled():
        assert not Settlement.objects.exists()


@pytest.mark.django_db
def test_api(ready, ticket, api_client, readonly_api_client):
    with scopes_disabled():
        make_order(ready, ticket, "AAAAA", [D("100.00")])
        s = settle(ready)
    base = "/api/v1/organizers/shop/onbehalf_settlements/"
    row = api_client.get(base).data["results"][0]
    assert row["number"] == "S-00001"
    assert row["external_id"] == "L-4711"
    assert row["commission_tax"] == "5.27"
    assert row["commission_net"] == "27.73"
    assert (row["currency"], row["commission_tax_rate"]) == ("EUR", "19")
    assert row["date"] == s.data["date"]
    assert [(p["order"], p["positionid"], p["amount"]) for p in row["positions"]] == [
        ("AAAAA", 1, "100.00")
    ]
    with scopes_disabled():
        reverse_settlement(s)
    rows = api_client.get(base).data["results"]
    assert [r["number"] for r in rows] == ["S-00001", "S-00002"]
    rows = api_client.get(base + "?sequence__gt=1").data["results"]
    assert [(r["number"], r["reverses"]) for r in rows] == [("S-00002", "S-00001")]
    assert rows[0]["positions"][0]["amount"] == "-100.00"
    assert api_client.get(f"{base}{s.pk}/pdf/").status_code == 200
    assert api_client.post(base, {}).status_code in (403, 405)
    assert readonly_api_client.get(base).status_code == 403
    assert readonly_api_client.get(f"{base}{s.pk}/pdf/").status_code == 403


def invoice_xml(settlement):
    with settlement.file.open("rb") as f:
        reader = PdfReader(BytesIO(f.read()))
    assert "/OutputIntents" in reader.trailer["/Root"]
    return etree.fromstring(reader.attachments["factur-x.xml"][0])


def value(xml, tag):
    return [e.text for e in xml.iter("{*}" + tag)]


@pytest.mark.django_db
@scopes_disabled()
def test_e_invoice(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    s = settle(ready)
    xml = invoice_xml(s)
    assert "S-00001" in value(xml, "ID")
    assert "380" in value(xml, "TypeCode")
    for tag, expected in (
        ("TaxBasisTotalAmount", "27.73"),
        ("TaxTotalAmount", "5.27"),
        ("GrandTotalAmount", "33.00"),
        ("TotalPrepaidAmount", "33.00"),
        ("DuePayableAmount", "0.00"),
    ):
        assert value(xml, tag) == [expected], tag
    r = invoice_xml(reverse_settlement(s))
    assert "381" in value(r, "TypeCode")
    assert value(r, "GrandTotalAmount") == ["33.00"]
    assert "S-00001" in value(r, "IssuerAssignedID")


@pytest.mark.django_db
@scopes_disabled()
def test_no_e_invoice_without_commission(ready, ticket):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    s = create_settlement(ready, D("0"))
    with s.file.open("rb") as f:
        assert not PdfReader(BytesIO(f.read())).attachments


EVENT_URL = "/control/event/shop/workshop/onbehalf/"


@pytest.mark.django_db
def test_commission_settings_per_event(
    ready, ticket, admin_team, user, client, small_business, api_client
):
    with scopes_disabled():
        ready.organizer.settings.onbehalf_commission_account = "8140"
        make_order(ready, ticket, "AAAAA", [D("100.00")])
        first = settle(ready)
        assert first.data["commission_account"] == "8140"
        reverse_settlement(first)
    client.login(email=user.email, password="staff")
    post = {
        "principal": str(small_business.pk),
        "onbehalf_commission_account": "8548",
        "onbehalf_commission_tax_rate": "7.00",
    }
    assert b'placeholder="8140"' in client.get(EVENT_URL).content
    assert client.post(EVENT_URL, post).status_code == 302
    assert b'value="8548"' in client.get(EVENT_URL).content
    with scopes_disabled():
        ready = type(ready).objects.get(pk=ready.pk)
        s = settle(ready)
        # issued ones stay, and so does their reversal
        assert (s.data["commission_account"], s.commission_tax) == ("8548", D("2.16"))
        assert [
            x.data["commission_account"] for x in Settlement.objects.order_by("sequence")
        ] == ["8140", "8140", "8548"]
    rows = api_client.get("/api/v1/organizers/shop/onbehalf_settlements/").data["results"]
    assert rows[2]["commission_account"] == "8548"
    post["onbehalf_commission_account"] = post["onbehalf_commission_tax_rate"] = ""
    client.post(EVENT_URL, post)
    with scopes_disabled():
        ready = type(ready).objects.get(pk=ready.pk)
        assert ready.settings.get("onbehalf_commission_account") == "8140"
        assert ready.settings.get("onbehalf_commission_tax_rate") == "19"


@pytest.mark.django_db
def test_event_staff_can_not_change_commission_settings(ready, event_team, user, client, small_business):
    client.login(email=user.email, password="staff")
    assert b"onbehalf_commission_account" not in client.get(EVENT_URL).content
    client.post(
        EVENT_URL,
        {"principal": str(small_business.pk), "onbehalf_commission_account": "1"},
    )
    with scopes_disabled():
        ready = type(ready).objects.get(pk=ready.pk)
        assert not ready.settings.get("onbehalf_commission_account")


def _letterhead_pdf():
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas

    buf = BytesIO()
    c = Canvas(buf, pagesize=A4)
    c.drawString(100, 800, "LETTERHEAD-MARK")
    c.save()
    return buf.getvalue()


@pytest.mark.django_db
@scopes_disabled()
def test_letterhead(ready, ticket):
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    name = default_storage.save("letterhead.pdf", ContentFile(_letterhead_pdf()))
    ready.organizer.settings.set("onbehalf_letterhead", "file://" + name)
    make_order(ready, ticket, "AAAAA", [D("25.00")])
    s = settle(ready)
    text = pdf_text(s)
    assert "LETTERHEAD-MARK" in text and "S-00001" in text
    # the e-invoice is still attached
    s.file.open("rb")
    reader = PdfReader(BytesIO(s.file.read()))
    assert "factur-x.xml" in reader.attachments
    assert len(reader.pages) == 1


@pytest.mark.django_db
@scopes_disabled()
def test_footer(ready, ticket):
    ready.organizer.settings.invoice_footer_text = (
        "Music Shop GmbH, managing director: Jane Doe\nLocal court Mannheim, HRB 12345"
    )
    make_order(ready, ticket, "AAAAA", [D("25.00")])
    text = pdf_text(settle(ready))
    assert "managing director: Jane Doe" in text and "HRB 12345" in text


@pytest.mark.django_db
@scopes_disabled()
def test_empty_event_values_fall_back_to_organizer(ready, ticket):
    from i18nfield.strings import LazyI18nString

    from pretix_onbehalf.settlement import issuer_data

    ready.organizer.settings.invoice_footer_text = "HRB 12345"
    ready.organizer.settings.invoice_address_from_tax_id = "35000/1"
    # what saving the invoice settings of the event leaves behind
    ready.settings.invoice_footer_text = LazyI18nString({"en": "", "de": ""})
    ready.settings.invoice_address_from_tax_id = ""
    issuer = issuer_data(ready)
    assert issuer["footer"] == "HRB 12345" and issuer["tax_id"] == "35000/1"
    ready.settings.invoice_footer_text = "Event footer"
    assert issuer_data(ready)["footer"] == "Event footer"


@pytest.mark.django_db
@scopes_disabled()
def test_payment_text(ready, ticket, small_business):
    make_order(ready, ticket, "AAAAA", [D("100.00")])
    text = pdf_text(settle(ready)).replace("\n", " ")
    assert "We will transfer €67.00 to you within the next few days." in text
    small_business.bank_iban = "DE89 3704 0044 0532 0130 00"
    small_business.save()
    make_order(ready, ticket, "BBBBB", [D("100.00")])
    text = pdf_text(settle(ready)).replace("\n", " ")
    assert "IBAN DE89 3704 0044 0532 0130 00" in text
    assert "account holder: Jane Artist" in text
