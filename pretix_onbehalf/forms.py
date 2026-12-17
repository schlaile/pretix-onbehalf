from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _, ngettext_lazy
from pretix.base.forms import I18nModelForm, SettingsForm
from pretix.control.forms import ExtFileField

from .models import Principal
from .settings import SELF


class PrincipalForm(I18nModelForm):
    class Meta:
        model = Principal
        fields = [
            "name",
            "street",
            "zipcode",
            "city",
            "country",
            "tax_id",
            "vat_id",
            "tax_status",
            "tax_notice",
            "external_id",
            "commission_percent",
            "bank_account_holder",
            "bank_iban",
            "bank_bic",
            "active",
        ]
        widgets = {
            "street": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        self.organizer = kwargs.pop("organizer")
        kwargs["event"] = self.organizer
        super().__init__(*args, **kwargs)
        self.fields["tax_notice"].widget.attrs["rows"] = 2

    def clean_bank_iban(self):
        # validated without spaces, as printed on bank statements
        return self.cleaned_data["bank_iban"].replace(" ", "").upper()

    def clean_bank_bic(self):
        return self.cleaned_data["bank_bic"].replace(" ", "").upper()

    def clean_external_id(self):
        value = (self.cleaned_data.get("external_id") or "").strip()
        if value:
            qs = Principal.objects.filter(organizer=self.organizer, external_id=value)
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(_("This external ID is already in use."))
        return value

    def clean(self):
        data = super().clean()
        if data.get("tax_status") and data["tax_status"] != Principal.TAX_REGULAR:
            if not str(data.get("tax_notice") or "").strip():
                self.add_error(
                    "tax_notice",
                    _("A tax notice is required if the organizer does not charge VAT."),
                )
        return data


COMMISSION_KEYS = ("onbehalf_commission_account", "onbehalf_commission_tax_rate")


class EventPrincipalForm(forms.Form):
    onbehalf_commission_account = forms.CharField(
        label=_("Account for your commission"),
        required=False,
        max_length=50,
        help_text=_("Leave empty to use the value of the organizer account."),
    )
    onbehalf_commission_tax_rate = forms.DecimalField(
        label=_("VAT rate on your commission (%)"),
        required=False,
        min_value=0,
        max_value=100,
        max_digits=5,
        decimal_places=2,
        help_text=_("Leave empty to use the value of the organizer account."),
    )

    principal = forms.ChoiceField(
        label=_("Organizer of the event"),
        required=True,
        help_text=_(
            "Tickets are sold in the name and on behalf of this party. Shop pages, "
            "tickets and emails show it to the customer. After the first order, only "
            "users who may change the settings of the organizer account can change it."
        ),
    )

    def __init__(self, *args, **kwargs):
        self.event = kwargs.pop("event")
        self.locked = kwargs.pop("locked")
        may_change_commission = kwargs.pop("may_change_commission")
        super().__init__(*args, **kwargs)
        for key in COMMISSION_KEYS:
            if not may_change_commission:
                del self.fields[key]
                continue
            self.fields[key].widget.attrs["placeholder"] = (
                self.event.organizer.settings.get(key) or ""
            )
        choices = [
            ("", "---------"),
            (
                SELF,
                _("{name} (this organizer account itself)").format(
                    name=self.event.organizer.name
                ),
            ),
        ]
        current = self.initial.get("principal")
        for p in Principal.objects.filter(organizer=self.event.organizer):
            if p.active or str(p.pk) == current:
                label = p.name if p.active else _("{name} (inactive)").format(name=p.name)
                choices.append((str(p.pk), label))
        self.fields["principal"].choices = choices
        if self.locked:
            self.fields["principal"].disabled = True


class SettlementForm(forms.Form):
    commission_percent = forms.DecimalField(
        label=_("Commission (%)"),
        min_value=0,
        max_value=100,
        max_digits=7,
        decimal_places=4,
        localize=True,
        help_text=_(
            "Your share of the ticket price, VAT on the commission included. For one "
            "third, enter 33.3333."
        ),
    )
    other_description = forms.CharField(
        label=_("Other ticket sales"),
        required=False,
        max_length=200,
        help_text=_("Tickets you sold for this event outside of pretix, e.g. at the till."),
    )
    other_amount = forms.DecimalField(
        label=_("Amount"), required=False, max_digits=10, decimal_places=2, localize=True
    )
    advance_description = forms.CharField(
        label=_("Amounts already paid to the organizer of the event"),
        required=False,
        max_length=200,
        help_text=_("E.g. advance payments, or money collected by the organizer of the event."),
    )
    advance_amount = forms.DecimalField(
        label=_("Amount"), required=False, max_digits=10, decimal_places=2, localize=True
    )

    def clean(self):
        data = super().clean()
        for key in ("other", "advance"):
            if bool(data.get(key + "_amount")) != bool(data.get(key + "_description")):
                self.add_error(
                    key + "_amount", _("Enter both a description and an amount, or neither.")
                )
        return data


# pretix' own invoice issuer settings.  pretix only offers them per event;
# set on the organizer account they are the default for all of its events,
# including those the account organizes itself.
ISSUER_FIELDS = [
    "invoice_address_from_name",
    "invoice_address_from",
    "invoice_address_from_zipcode",
    "invoice_address_from_city",
    "invoice_address_from_country",
    "invoice_address_from_tax_id",
    "invoice_address_from_vat_id",
    "invoice_footer_text",
]


class OrganizerOnBehalfSettingsForm(SettingsForm):
    auto_fields = ISSUER_FIELDS

    onbehalf_transition = forms.BooleanField(
        label=_("Transition mode"),
        help_text=_(
            "While this is checked, events are sold even if their organizer has not been "
            "selected yet or does not match the tax rules. Use it to enter the organizers "
            "of running events. Settlements are possible for every event without a "
            "problem. It can only be unchecked once no upcoming event has a problem."
        ),
        required=False,
    )
    onbehalf_require_for_zero_tax = forms.BooleanField(
        label=_("Events of this organizer account must not sell products without VAT"),
        help_text=_(
            "If checked, products without VAT can only be sold for events that are "
            "organized by someone else who does not charge VAT. Uncheck this only if "
            "this organizer account itself sells VAT exempt tickets."
        ),
        required=False,
    )
    onbehalf_commission_tax_rate = forms.DecimalField(
        label=_("VAT rate on your commission (%)"),
        required=False,
        min_value=0,
        max_value=100,
        help_text=_("Required for settlements. Can be changed per event."),
    )
    onbehalf_commission_account = forms.CharField(
        label=_("Account for your commission"),
        required=False,
        max_length=50,
        help_text=_(
            "Number of the revenue account in your accounting system. It is passed on "
            "through the API and not printed. Can be changed per event."
        ),
    )
    onbehalf_settlement_prefix = forms.CharField(
        label=_("Prefix of settlement numbers"), required=False, max_length=30
    )
    onbehalf_letterhead = ExtFileField(
        label=_("Letterhead"),
        ext_whitelist=(".pdf",),
        max_size=settings.FILE_UPLOAD_MAX_SIZE_OTHER,
        required=False,
        help_text=_(
            "A PDF in A4 that is printed under every page of a settlement. Its fonts must "
            "be embedded, as settlements are archived as PDF/A."
        ),
    )
    onbehalf_letterhead_top = forms.IntegerField(
        label=_("Space for the letterhead at the top (mm)"),
        min_value=10, max_value=150, required=False,
    )
    onbehalf_letterhead_bottom = forms.IntegerField(
        label=_("Space for the letterhead at the bottom (mm)"),
        min_value=10, max_value=150, required=False,
    )

    def clean_onbehalf_letterhead(self):
        value = self.cleaned_data.get("onbehalf_letterhead")
        if value and hasattr(value, "content_type"):  # a new upload
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError

            try:
                PdfReader(value).pages[0]
            except (PdfReadError, IndexError, ValueError):
                raise forms.ValidationError(_("This is not a valid PDF."))
            value.seek(0)
        return value

    def clean_invoice_address_from_vat_id(self):
        # as in pretix' invoice settings of an event
        from pretix.base.models.tax import VAT_ID_COUNTRIES

        value = self.cleaned_data.get("invoice_address_from_vat_id")
        country = self.cleaned_data.get("invoice_address_from_country")
        if value and country and country not in VAT_ID_COUNTRIES:
            return ""
        return value

    def clean_onbehalf_commission_tax_rate(self):
        # Stored as text: an empty value must stay readable for hierarkey,
        # which compares the old value converted to the type of the new one.
        value = self.cleaned_data.get("onbehalf_commission_tax_rate")
        return "" if value is None else format(value.normalize(), "f")

    def clean_onbehalf_transition(self):
        from .checks import blocking_events

        value = self.cleaned_data.get("onbehalf_transition")
        if not value:
            count = len(blocking_events(self.obj))
            if count:
                raise forms.ValidationError(
                    ngettext_lazy(
                        "The transition can not be finished: %(count)d upcoming event "
                        "still has a problem.",
                        "The transition can not be finished: %(count)d upcoming events "
                        "still have a problem.",
                        count,
                    )
                    % {"count": count}
                )
        return value
