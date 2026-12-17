from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from django_scopes import ScopedManager
from i18nfield.fields import I18nTextField
from localflavor.generic.validators import BICValidator, IBANValidator
from pretix.base.models import LoggedModel
from pretix.helpers.countries import FastCountryField


class Principal(LoggedModel):
    """
    The party an event is actually organized by.  The pretix organizer account
    sells tickets in the name and on behalf of this party.
    """

    TAX_REGULAR = "regular"
    TAX_SMALL_BUSINESS = "small_business"
    TAX_EXEMPT = "exempt"
    TAX_STATUS_CHOICES = (
        (TAX_REGULAR, _("Charges VAT (regular taxation)")),
        (TAX_SMALL_BUSINESS, _("Small business, does not charge VAT")),
        (TAX_EXEMPT, _("Exempt from VAT for other reasons")),
    )

    id = models.BigAutoField(primary_key=True)
    organizer = models.ForeignKey(
        "pretixbase.Organizer",
        related_name="onbehalf_principals",
        on_delete=models.CASCADE,
    )
    name = models.CharField(max_length=255, verbose_name=_("Name"))
    street = models.TextField(verbose_name=_("Address"))
    zipcode = models.CharField(max_length=30, verbose_name=_("ZIP code"))
    city = models.CharField(max_length=255, verbose_name=_("City"))
    country = FastCountryField(verbose_name=_("Country"))
    tax_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Tax ID"),
        help_text=_("Domestic tax number, if any."),
    )
    vat_id = models.CharField(max_length=255, blank=True, verbose_name=_("VAT ID"))
    tax_status = models.CharField(
        max_length=30,
        choices=TAX_STATUS_CHOICES,
        default=TAX_REGULAR,
        verbose_name=_("VAT status"),
    )
    tax_notice = I18nTextField(
        null=True,
        blank=True,
        verbose_name=_("Tax notice"),
        help_text=_(
            "Shown together with the organizer on shop pages, tickets and emails. "
            "Required if the organizer does not charge VAT, e.g. "
            "\"No VAT is charged as the organizer is a small business owner "
            "(§ 19 UStG).\""
        ),
    )
    external_id = models.CharField(
        max_length=190,
        blank=True,
        verbose_name=pgettext_lazy("onbehalf", "External ID"),
        help_text=_(
            "Reference to this party in your accounting or ERP system. Must be "
            "unique within the organizer account."
        ),
    )
    bank_account_holder = models.CharField(
        max_length=255, blank=True, verbose_name=_("Account holder"),
        help_text=_("If different from the name."),
    )
    bank_iban = models.CharField(
        max_length=64, blank=True, verbose_name=_("IBAN"), validators=[IBANValidator()],
        help_text=_("Printed on settlements as the account the payout goes to."),
    )
    bank_bic = models.CharField(
        max_length=11, blank=True, verbose_name=_("BIC"), validators=[BICValidator()],
    )
    active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("Inactive entries can not be selected for events any more."),
    )

    commission_percent = models.DecimalField(
        null=True,
        blank=True,
        max_digits=7,
        decimal_places=4,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Commission (%)"),
        help_text=_(
            "Your share of the ticket price, VAT on the commission included. Can be "
            "changed for each settlement. For one third, enter 33.3333."
        ),
    )

    objects = ScopedManager(organizer="organizer")

    class Meta:
        ordering = ("name", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("organizer", "external_id"),
                condition=~Q(external_id=""),
                name="pretix_onbehalf_principal_unique_external_id",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def charges_vat(self):
        return self.tax_status == self.TAX_REGULAR

    def address_lines(self):
        lines = [line.strip() for line in self.street.splitlines() if line.strip()]
        lines.append(" ".join(p for p in (self.zipcode, self.city) if p))
        if self.country:
            lines.append(str(self.country.name))
        return [line for line in lines if line]

    def save(self, *args, **kwargs):
        self.bank_iban = self.bank_iban.replace(" ", "").upper()
        self.bank_bic = self.bank_bic.replace(" ", "").upper()
        super().save(*args, **kwargs)

    def is_in_use(self):
        from .settings import events_using_principal

        return events_using_principal(self).exists() or self.settlements.exists()


def settlement_filename(instance, filename):
    return "onbehalf_settlements/{}/{}-{}.pdf".format(
        instance.organizer.slug, instance.sequence, get_random_string(16)
    )


class Settlement(LoggedModel):
    """
    A statement to the principal: ticket money collected on their behalf, less
    our commission.  ``data`` is frozen, issued documents are never changed.
    """

    id = models.BigAutoField(primary_key=True)
    organizer = models.ForeignKey(
        "pretixbase.Organizer", related_name="onbehalf_settlements", on_delete=models.PROTECT
    )
    event = models.ForeignKey(
        "pretixbase.Event", related_name="onbehalf_settlements", on_delete=models.PROTECT
    )
    principal = models.ForeignKey(
        Principal, related_name="settlements", on_delete=models.PROTECT
    )
    reverses = models.OneToOneField(
        "self", null=True, blank=True, related_name="reversed_by", on_delete=models.PROTECT
    )
    sequence = models.PositiveIntegerField()
    number = models.CharField(max_length=100)
    created = models.DateTimeField(auto_now_add=True)
    revenue = models.DecimalField(max_digits=13, decimal_places=2)
    commission_gross = models.DecimalField(max_digits=13, decimal_places=2)
    commission_tax = models.DecimalField(max_digits=13, decimal_places=2)
    payout = models.DecimalField(max_digits=13, decimal_places=2)
    data = models.JSONField(encoder=DjangoJSONEncoder)
    file = models.FileField(upload_to=settlement_filename, max_length=255)

    objects = ScopedManager(organizer="organizer")

    class Meta:
        ordering = ("-sequence",)
        constraints = [
            models.UniqueConstraint(
                fields=("organizer", "sequence"),
                name="pretix_onbehalf_settlement_unique_sequence",
            ),
            models.UniqueConstraint(
                fields=("organizer", "number"),
                name="pretix_onbehalf_settlement_unique_number",
            ),
        ]

    def __str__(self):
        return self.number


class SettlementPosition(models.Model):
    """
    What a settlement accounted for per order position.  A later settlement
    contains the difference to the sum of these amounts.
    """

    id = models.BigAutoField(primary_key=True)
    settlement = models.ForeignKey(
        Settlement, related_name="positions", on_delete=models.CASCADE
    )
    position = models.ForeignKey(
        "pretixbase.OrderPosition", related_name="+", on_delete=models.PROTECT
    )
    amount = models.DecimalField(max_digits=13, decimal_places=2)
