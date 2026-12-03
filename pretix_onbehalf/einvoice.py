"""
The commission as a structured invoice (EN 16931, CII syntax), embedded into the
PDF document (ZUGFeRD / Factur-X).

Only the commission is our supply and part of the invoice.  It is deducted from
the ticket money, therefore nothing is due.  Ticket money is mentioned in a note.
"""
import os
from decimal import Decimal
from io import BytesIO

from django.utils.translation import gettext as _
from drafthorse.pdf import attach_xml
from lxml import etree
from PIL import ImageCms
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    create_string_object,
)

NS = "urn:un:unece:uncefact:data:standard:"
RSM = NS + "CrossIndustryInvoice:100"
RAM = NS + "ReusableAggregateBusinessInformationEntity:100"
UDT = NS + "UnqualifiedDataType:100"
NSMAP = {"rsm": RSM, "ram": RAM, "udt": UDT}


def has_invoice(data):
    """Without taxed commission there is nothing to invoice."""
    return bool(Decimal(data["commission_tax"]))


def _add(parent, tag, text=None, ns=RAM, **attrs):
    el = etree.SubElement(parent, "{%s}%s" % (ns, tag), **attrs)
    if text is not None:
        el.text = str(text)
    return el


def _date(parent, tag, iso):
    el = _add(parent, tag)
    _add(el, "DateTimeString", iso.replace("-", ""), ns=UDT, format="102")
    return el


def _party(parent, tag, name, address, tax_id, vat_id):
    el = _add(parent, tag)
    _add(el, "Name", name)
    adr = _add(el, "PostalTradeAddress")
    _add(adr, "PostcodeCode", address["zipcode"])
    lines = [x.strip() for x in address["street"].splitlines() if x.strip()]
    for key, line in zip(("LineOne", "LineTwo", "LineThree"), lines):
        _add(adr, key, line)
    _add(adr, "CityName", address["city"])
    _add(adr, "CountryID", address["country"])
    for value, scheme in ((tax_id, "FC"), (vat_id, "VA")):
        if value:
            reg = _add(el, "SpecifiedTaxRegistration")
            _add(reg, "ID", value, schemeID=scheme)


def build_xml(number, data):
    # Credit notes carry positive amounts
    credit = Decimal(data["commission_gross"]) < 0
    net, tax, gross = (
        str(abs(Decimal(data["commission_" + k]))) for k in ("net", "tax", "gross")
    )
    rate = format(Decimal(data["commission_tax_rate"]).normalize(), "f")
    currency = data["currency"]
    issuer, principal = data["issuer"], data["principal"]

    root = etree.Element("{%s}CrossIndustryInvoice" % RSM, nsmap=NSMAP)
    ctx = _add(root, "ExchangedDocumentContext", ns=RSM)
    _add(
        _add(ctx, "GuidelineSpecifiedDocumentContextParameter"),
        "ID",
        "urn:cen.eu:en16931:2017",
    )
    doc = _add(root, "ExchangedDocument", ns=RSM)
    _add(doc, "ID", number)
    _add(doc, "TypeCode", "381" if credit else "380")
    _date(doc, "IssueDateTime", data["date"])
    note = _(
        "Ticket money collected in your name: {revenue} {currency}. The commission has "
        "been settled against it."
    ).format(revenue=data["revenue"], currency=currency)
    _add(_add(doc, "IncludedNote"), "Content", note)

    trade = _add(root, "SupplyChainTradeTransaction", ns=RSM)
    line = _add(trade, "IncludedSupplyChainTradeLineItem")
    _add(_add(line, "AssociatedDocumentLineDocument"), "LineID", "1")
    _add(
        _add(line, "SpecifiedTradeProduct"),
        "Name",
        _("Commission for selling tickets: {event}").format(event=data["event"]),
    )
    price = _add(_add(line, "SpecifiedLineTradeAgreement"), "NetPriceProductTradePrice")
    _add(price, "ChargeAmount", net)
    _add(_add(line, "SpecifiedLineTradeDelivery"), "BilledQuantity", "1", unitCode="C62")
    settlement = _add(line, "SpecifiedLineTradeSettlement")
    t = _add(settlement, "ApplicableTradeTax")
    _add(t, "TypeCode", "VAT")
    _add(t, "CategoryCode", "S")
    _add(t, "RateApplicablePercent", rate)
    _add(
        _add(settlement, "SpecifiedTradeSettlementLineMonetarySummation"),
        "LineTotalAmount",
        net,
    )

    agreement = _add(trade, "ApplicableHeaderTradeAgreement")
    if principal["external_id"]:
        _add(agreement, "BuyerReference", principal["external_id"])
    _party(
        agreement, "SellerTradeParty", issuer["name"], issuer,
        issuer["tax_id"], issuer["vat_id"],
    )
    # EN 16931 knows no tax number of the buyer, only a VAT ID
    _party(
        agreement, "BuyerTradeParty", principal["name"], principal, "", principal["vat_id"]
    )
    delivery = _add(trade, "ApplicableHeaderTradeDelivery")
    _date(
        _add(delivery, "ActualDeliverySupplyChainEvent"), "OccurrenceDateTime",
        data["date_to"],
    )

    head = _add(trade, "ApplicableHeaderTradeSettlement")
    _add(head, "InvoiceCurrencyCode", currency)
    # 97: clearing between partners
    _add(_add(head, "SpecifiedTradeSettlementPaymentMeans"), "TypeCode", "97")
    t = _add(head, "ApplicableTradeTax")
    _add(t, "CalculatedAmount", tax)
    _add(t, "TypeCode", "VAT")
    _add(t, "BasisAmount", net)
    _add(t, "CategoryCode", "S")
    _add(t, "RateApplicablePercent", rate)
    total = _add(head, "SpecifiedTradeSettlementHeaderMonetarySummation")
    _add(total, "LineTotalAmount", net)
    _add(total, "TaxBasisTotalAmount", net)
    _add(total, "TaxTotalAmount", tax, currencyID=currency)
    _add(total, "GrandTotalAmount", gross)
    _add(total, "TotalPrepaidAmount", gross)
    _add(total, "DuePayableAmount", "0.00")
    if data.get("reverses"):
        ref = _add(head, "InvoiceReferencedDocument")
        _add(ref, "IssuerAssignedID", data["reverses"]["number"])
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _prepare_pdfa(pdf):
    """Adds what PDF/A requires and reportlab does not write."""
    reader = PdfReader(BytesIO(pdf))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    profile = DecodedStreamObject()
    profile.set_data(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    profile[NameObject("/N")] = NumberObject(3)
    intent = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/OutputIntent"),
            NameObject("/S"): NameObject("/GTS_PDFA1"),
            NameObject("/OutputConditionIdentifier"): create_string_object("sRGB"),
            NameObject("/Info"): create_string_object("sRGB"),
            NameObject("/DestOutputProfile"): writer._add_object(profile),
        }
    )
    writer._root_object[NameObject("/OutputIntents")] = ArrayObject(
        [writer._add_object(intent)]
    )
    # Required by PDF/A. attach_xml() keeps it.
    writer._ID = ArrayObject(ByteStringObject(os.urandom(16)) for __ in range(2))
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def embed(pdf, number, data, language):
    return attach_xml(
        _prepare_pdfa(pdf),
        build_xml(number, data),
        level="EN 16931",
        metadata={
            "title": number,
            "subject": "",
            "author": data["issuer"]["name"],
            "creator": "pretix-onbehalf",
            "keywords": "Factur-X",
        },
        lang=language,
    )
