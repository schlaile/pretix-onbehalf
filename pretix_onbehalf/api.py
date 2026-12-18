from django.db import transaction
from django.http import FileResponse
from django_filters.rest_framework import CharFilter, DjangoFilterBackend, FilterSet, NumberFilter
from pretix.base.models import Device
from pretix.base.models.organizer import TeamAPIToken
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS

from .models import Principal, Settlement, SettlementPosition
from .permissions import PRINCIPALS_WRITE


class PrincipalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Principal
        fields = (
            "id",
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
        )

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        for key in ("bank_iban", "bank_bic"):
            if isinstance(data.get(key), str):
                data[key] = data[key].replace(" ", "").upper()
        return super().to_internal_value(data)

    def validate_external_id(self, value):
        value = (value or "").strip()
        if value:
            qs = Principal.objects.filter(
                organizer=self.context["organizer"], external_id=value
            )
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError("This external ID is already in use.")
        return value

    def validate(self, data):
        status = data.get("tax_status", getattr(self.instance, "tax_status", None))
        notice = data.get("tax_notice", getattr(self.instance, "tax_notice", None))
        if status and status != Principal.TAX_REGULAR and not str(notice or "").strip():
            raise serializers.ValidationError(
                {"tax_notice": ["A tax notice is required if the organizer does not charge VAT."]}
            )
        return data


class PrincipalViewSet(viewsets.ModelViewSet):
    serializer_class = PrincipalSerializer
    queryset = Principal.objects.none()
    permission = None

    def _get_permission_name(self, request):
        if request.method in SAFE_METHODS:
            return self.permission
        # Any of PRINCIPALS_WRITE.  pretix itself checks a tuple on organizer
        # level against the event permissions, so name the one that is held.
        holder = request.auth if isinstance(request.auth, (TeamAPIToken, Device)) else request.user
        for perm in PRINCIPALS_WRITE:
            if holder.has_organizer_permission(request.organizer, perm, request=request):
                return perm
        return PRINCIPALS_WRITE[0]
    filter_backends = (DjangoFilterBackend,)
    filterset_fields = ("external_id", "active")

    def get_queryset(self):
        return Principal.objects.filter(organizer=self.request.organizer)

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["organizer"] = self.request.organizer
        return ctx

    @transaction.atomic
    def perform_create(self, serializer):
        inst = serializer.save(organizer=self.request.organizer)
        inst.log_action(
            "pretix_onbehalf.principal.added",
            user=self.request.user,
            auth=self.request.auth,
            data=self.request.data,
        )

    @transaction.atomic
    def perform_update(self, serializer):
        inst = serializer.save(organizer=self.request.organizer)
        inst.log_action(
            "pretix_onbehalf.principal.changed",
            user=self.request.user,
            auth=self.request.auth,
            data=self.request.data,
        )

    @transaction.atomic
    def perform_destroy(self, instance):
        if instance.is_in_use():
            raise PermissionDenied(
                "This organizer is used by events and can only be deactivated."
            )
        instance.log_action(
            "pretix_onbehalf.principal.deleted",
            user=self.request.user,
            auth=self.request.auth,
        )
        instance.delete()


class SettlementPositionSerializer(serializers.ModelSerializer):
    order = serializers.CharField(source="position.order.code", read_only=True)
    position = serializers.IntegerField(source="position_id", read_only=True)
    positionid = serializers.IntegerField(source="position.positionid", read_only=True)

    class Meta:
        model = SettlementPosition
        fields = ("order", "position", "positionid", "amount")


class SettlementFilter(FilterSet):
    number = CharFilter(field_name="number")
    sequence__gt = NumberFilter(field_name="sequence", lookup_expr="gt")
    # Not a model choice filter: that needs a scope at import time
    principal = NumberFilter(field_name="principal_id")


class SettlementSerializer(serializers.ModelSerializer):
    event = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    external_id = serializers.CharField(source="principal.external_id", read_only=True)
    reverses = serializers.SlugRelatedField(slug_field="number", read_only=True)
    date = serializers.CharField(source="data.date", read_only=True)
    currency = serializers.CharField(source="data.currency", read_only=True)
    commission_net = serializers.CharField(source="data.commission_net", read_only=True)
    commission_tax_rate = serializers.CharField(
        source="data.commission_tax_rate", read_only=True
    )
    commission_account = serializers.CharField(
        source="data.commission_account", read_only=True
    )
    positions = SettlementPositionSerializer(many=True, read_only=True)

    class Meta:
        model = Settlement
        fields = (
            "id",
            "sequence",
            "number",
            "date",
            "created",
            "event",
            "principal",
            "external_id",
            "reverses",
            "currency",
            "revenue",
            "commission_net",
            "commission_tax_rate",
            "commission_tax",
            "commission_gross",
            "commission_account",
            "payout",
            "positions",
            "data",
        )


class SettlementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SettlementSerializer
    queryset = Settlement.objects.none()
    permission = "organizer.settings.general:write"
    filter_backends = (DjangoFilterBackend,)
    filterset_class = SettlementFilter

    def get_queryset(self):
        return (
            Settlement.objects.filter(organizer=self.request.organizer)
            .select_related("event", "principal", "reverses")
            .prefetch_related("positions__position__order")
            .order_by("sequence")
        )

    @action(detail=True, methods=["GET"])
    def pdf(self, request, **kwargs):
        settlement = self.get_object()
        return FileResponse(
            settlement.file.open("rb"),
            filename="{}.pdf".format(settlement.number),
            content_type="application/pdf",
        )
