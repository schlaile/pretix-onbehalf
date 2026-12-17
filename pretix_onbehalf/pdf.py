from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.files import File
from django.core.files.storage import default_storage
from django.utils.formats import date_format, localize
from django.utils.html import escape
from django.utils.translation import gettext as _
from pretix.base.invoicing.pdf import BaseReportlabInvoiceRenderer, NumberedCanvas
from pretix.base.templatetags.money import money_filter
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Frame, Paragraph, Spacer, Table, TableStyle


FOOTER_LINE = 3 * mm


def _date(value):
    return date_format(date.fromisoformat(value), "SHORT_DATE_FORMAT")


def _underlay(pdf, letterhead):
    """Puts the first page of the letterhead under every page, scaled to it."""
    # hierarkey hands out the file opened in text mode
    with default_storage.open(letterhead.name, "rb") as f:
        background = PdfReader(BytesIO(f.read())).pages[0]
    reader = PdfReader(BytesIO(pdf))
    writer = PdfWriter()
    bw, bh = float(background.mediabox.width), float(background.mediabox.height)
    for page in reader.pages:
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        scale = min(w / bw, h / bh)
        page.merge_transformed_page(
            background,
            Transformation()
            .translate(-float(background.mediabox.left), -float(background.mediabox.bottom))
            .scale(scale)
            .translate((w - bw * scale) / 2, (h - bh * scale) / 2),
            over=False,
        )
        writer.add_page(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def _percent(value):
    text = format(Decimal(value).normalize(), "f")
    return localize(Decimal(text))


class _Canvas(NumberedCanvas):
    """NumberedCanvas with the page number at an adjustable height: a letterhead
    may have its footer where pretix puts it."""

    page_number_y = 10 * mm

    def drawRightString(self, x, y, text, *args, **kwargs):
        if getattr(self, "_numbering", False):
            y = self.page_number_y
        return super().drawRightString(x, y, text, *args, **kwargs)

    def draw_page_number(self, page_count):
        self._numbering = True
        try:
            super().draw_page_number(page_count)
        finally:
            self._numbering = False


class SettlementRenderer(BaseReportlabInvoiceRenderer):
    identifier = "onbehalf_settlement"

    def canvas_class(self, *args, **kwargs):
        kwargs["font_regular"] = self.font_regular
        # PDF/A: no reference to the standard font, which is not embedded
        kwargs["initialFontName"] = self.font_regular
        canvas = _Canvas(*args, **kwargs)
        if self.letterhead:
            canvas.page_number_y = self.bottom_margin - 6 * mm
        return canvas

    def render(self, settlement):
        self.settlement = settlement
        self.data = settlement.data
        settings = self.event.organizer.settings
        self.letterhead = settings.get("onbehalf_letterhead", as_type=File)
        if self.letterhead:
            self.top_margin = settings.get("onbehalf_letterhead_top", as_type=int) * mm
            self.bottom_margin = settings.get("onbehalf_letterhead_bottom", as_type=int) * mm
        buffer = BytesIO()
        self._build_doc(buffer)
        pdf = buffer.getvalue()
        if self.letterhead:
            pdf = _underlay(pdf, self.letterhead)
        return pdf

    def _footer_lines(self):
        # settlements issued before the footer existed have none
        return [line.strip() for line in self.data["issuer"].get("footer", "").splitlines()]

    def _on_other_page(self, canvas, doc):
        lines = self._footer_lines()
        if not lines:
            return
        canvas.saveState()
        canvas.setFont(self.font_regular, 7)
        for i, line in enumerate(reversed(lines)):
            canvas.drawCentredString(
                self.pagesize[0] / 2, self.bottom_margin + i * FOOTER_LINE, self._normalize(line)
            )
        canvas.restoreState()

    _on_first_page = _on_other_page

    def _get_first_page_frames(self, doc):
        return self._get_other_page_frames(doc)

    def _get_other_page_frames(self, doc):
        lines = self._footer_lines()
        return [
            Frame(
                doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                leftPadding=0, rightPadding=0, topPadding=0,
                bottomPadding=(len(lines) * FOOTER_LINE + 4 * mm) if lines else 0,
                id="normal",
            )
        ]

    def _p(self, text, style="Normal"):
        text = escape(self._normalize(str(text))).replace("\n", "<br/>")
        return Paragraph(text, self.stylesheet[style])

    def _money(self, value):
        return money_filter(Decimal(value), self.data["currency"])

    def _table(self, rows, widths, total_rows=()):
        style = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (0, -1), 0),
            ("RIGHTPADDING", (-1, 0), (-1, -1), 0),
        ]
        for r in total_rows:
            style.append(("LINEABOVE", (0, r), (-1, r), 0.5, colors.black))
        return Table(rows, colWidths=widths, style=TableStyle(style), hAlign="LEFT")

    def _get_story(self, doc):
        d = self.data
        issuer = d["issuer"]
        principal = d["principal"]

        def tax_numbers(party):
            rv = []
            if party["vat_id"]:
                rv.append(_("VAT ID: {vat_id}").format(vat_id=party["vat_id"]))
            if party["tax_id"]:
                rv.append(_("Tax ID: {tax_id}").format(tax_id=party["tax_id"]))
            return rv

        sender = [
            issuer["name"],
            issuer["street"],
            "{} {}".format(issuer["zipcode"], issuer["city"]),
        ] + tax_numbers(issuer)
        recipient = [principal["name"]] + principal["address_lines"] + tax_numbers(principal)
        meta = [
            _("Number: {number}").format(number=self.settlement.number),
            _("Date: {date}").format(date=_date(d["date"])),
        ]
        if principal["external_id"]:
            meta.append(_("Your number: {number}").format(number=principal["external_id"]))

        story = [
            self._table([["", self._p("\n".join(sender), "NormalRight")]], [85 * mm, 80 * mm]),
            Spacer(1, 10 * mm),
            self._table(
                [[self._p("\n".join(recipient)), self._p("\n".join(meta), "NormalRight")]],
                [105 * mm, 60 * mm],
            ),
            Spacer(1, 12 * mm),
        ]
        if d.get("reverses"):
            story += [
                self._p(_("Reversal of settlement"), "Heading1"),
                self._p(
                    _("This document reverses settlement {number} of {date}.").format(
                        number=d["reverses"]["number"], date=_date(d["reverses"]["date"])
                    )
                ),
            ]
        else:
            story.append(self._p(_("Settlement and commission invoice"), "Heading1"))
        period = _date(d["date_from"])
        if d["date_to"] != d["date_from"]:
            period += " – " + _date(d["date_to"])
        story += [
            Spacer(1, 3 * mm),
            self._p(_("Event: {event}").format(event=d["event"])),
            self._p(_("Date of supply: {date}").format(date=period)),
            Spacer(1, 6 * mm),
            self._p(_("Ticket money collected in your name and on your behalf"), "Bold"),
        ]

        rows = [
            [
                self._p(_("Product"), "Bold"),
                self._p(_("Quantity"), "BoldRight"),
                self._p(_("Your VAT rate"), "BoldRight"),
                self._p(_("Amount"), "BoldRight"),
            ]
        ]
        for line in d["lines"]:
            rows.append(
                [
                    self._p(line["name"]),
                    self._p(line["count"] or "", "NormalRight"),
                    self._p(
                        "" if line["tax_rate"] is None else _percent(line["tax_rate"]) + " %",
                        "NormalRight",
                    ),
                    self._p(self._money(line["amount"]), "NormalRight"),
                ]
            )
        rows.append(
            [self._p(_("Total"), "Bold"), "", "", self._p(self._money(d["revenue"]), "BoldRight")]
        )
        story += [
            self._table(
                rows, [80 * mm, 20 * mm, 30 * mm, 35 * mm], (1, len(rows) - 1)
            ),
            Spacer(1, 8 * mm),
            self._p(_("Our commission for selling the tickets"), "Bold"),
        ]
        widths = [130 * mm, 35 * mm]
        story += [
            self._table(
                [
                    [
                        self._p(_("{percent} % of the ticket money, net amount").format(
                            percent=_percent(d["commission_percent"])
                        )),
                        self._p(self._money(d["commission_net"]), "NormalRight"),
                    ],
                    [
                        self._p(_("plus {rate} % VAT").format(
                            rate=_percent(d["commission_tax_rate"])
                        )),
                        self._p(self._money(d["commission_tax"]), "NormalRight"),
                    ],
                    [
                        self._p(_("Commission including VAT"), "Bold"),
                        self._p(self._money(d["commission_gross"]), "BoldRight"),
                    ],
                ],
                widths,
                (2,),
            ),
            Spacer(1, 8 * mm),
        ]
        payout = Decimal(d["payout"])
        rows = [
            [self._p(_("Ticket money")), self._p(self._money(d["revenue"]), "NormalRight")],
            [
                self._p(_("less commission")),
                self._p(self._money(-Decimal(d["commission_gross"])), "NormalRight"),
            ],
        ]
        if d["advance"]:
            rows.append(
                [
                    self._p(_("less {description}").format(description=d["advance"]["name"])),
                    self._p(self._money(-Decimal(d["advance"]["amount"])), "NormalRight"),
                ]
            )
        rows.append(
            [
                self._p(
                    _("Payable to you") if payout >= 0 else _("Payable to us"), "Bold"
                ),
                self._p(self._money(abs(payout)), "BoldRight"),
            ]
        )
        story.append(self._table(rows, widths, (len(rows) - 1,)))
        if not d.get("reverses"):
            text = self._payment_text(payout)
            if text:
                story += [Spacer(1, 6 * mm), self._p(text)]
        return story

    def _payment_text(self, payout):
        principal = self.data["principal"]
        amount = self._money(abs(payout))
        if payout < 0:
            return _("Please transfer {amount} to us.").format(amount=amount)
        if payout == 0:
            return ""
        iban = principal.get("bank_iban")
        if not iban:
            return _("We will transfer {amount} to you within the next few days.").format(
                amount=amount
            )
        account = ["IBAN " + " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))]
        if principal.get("bank_bic"):
            account.append("BIC " + principal["bank_bic"])
        account.append(
            _("account holder: {name}").format(
                name=principal.get("bank_account_holder") or principal["name"]
            )
        )
        return _(
            "We will transfer {amount} to your account within the next few days: {account}."
        ).format(amount=amount, account=", ".join(account))
