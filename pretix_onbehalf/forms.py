from django import forms
from django.utils.translation import gettext_lazy as _
from pretix.base.forms import I18nModelForm, SettingsForm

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


class EventPrincipalForm(forms.Form):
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
        super().__init__(*args, **kwargs)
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


class OrganizerOnBehalfSettingsForm(SettingsForm):
    onbehalf_require_for_zero_tax = forms.BooleanField(
        label=_("Events of this organizer account must not sell products without VAT"),
        help_text=_(
            "If checked, products without VAT can only be sold for events that are "
            "organized by someone else who does not charge VAT. Uncheck this only if "
            "this organizer account itself sells VAT exempt tickets."
        ),
        required=False,
    )
