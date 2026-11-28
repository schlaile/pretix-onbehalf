from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied

from .models import Principal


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
            "active",
        )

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
    write_permission = "organizer.settings.general:write"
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
