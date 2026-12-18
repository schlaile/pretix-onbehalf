from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import CreateView, FormView, ListView, UpdateView
from pretix.control.permissions import (
    EventPermissionRequiredMixin,
    OrganizerPermissionRequiredMixin,
)
from pretix.control.views.event import EventSettingsViewMixin
from pretix.control.views.organizer import OrganizerDetailViewMixin
from pretix.helpers.compat import CompatDeleteView

from .checks import blocking_events, event_issues
from .forms import (
    COMMISSION_KEYS,
    ISSUER_FIELDS,
    EventPrincipalForm,
    OrganizerOnBehalfSettingsForm,
    PrincipalForm,
    SettlementForm,
)
from .models import Principal, Settlement
from .settings import SETTING_KEY, events_using_principal, get_selection, in_transition
from .settlement import (
    SettlementError,
    calculate,
    create_settlement,
    fingerprint,
    preconditions,
    reverse_settlement,
)
from .signals import validate_selection

from .permissions import PRINCIPALS_READ, PRINCIPALS_WRITE, SETTINGS


def _changes(form, obj):
    return {k: str(getattr(obj, k)) for k in form.changed_data}


class PrincipalMixin(OrganizerDetailViewMixin, OrganizerPermissionRequiredMixin):
    model = Principal
    permission = PRINCIPALS_WRITE

    def may(self, permission):
        return self.request.user.has_organizer_permission(
            self.request.organizer, permission, request=self.request
        )

    def get_object(self, queryset=None):
        return get_object_or_404(
            Principal, organizer=self.request.organizer, pk=self.kwargs.get("principal")
        )

    def get_success_url(self):
        return reverse(
            "plugins:pretix_onbehalf:principals",
            kwargs={"organizer": self.request.organizer.slug},
        )


class PrincipalListView(PrincipalMixin, ListView):
    template_name = "pretix_onbehalf/principals.html"
    context_object_name = "principals"
    permission = PRINCIPALS_READ

    def get_queryset(self):
        return Principal.objects.filter(organizer=self.request.organizer)

    def get_settings_form(self):
        return OrganizerOnBehalfSettingsForm(
            obj=self.request.organizer,
            data=self.request.POST if self.request.method == "POST" else None,
            files=self.request.FILES if self.request.method == "POST" else None,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["may_write"] = self.may(PRINCIPALS_WRITE)
        ctx["may_settings"] = self.may(SETTINGS)
        if ctx["may_settings"]:
            ctx["settings_form"] = kwargs.get("settings_form") or self.get_settings_form()
            ctx["issuer_fields"] = [ctx["settings_form"][k] for k in ISSUER_FIELDS]
        ctx["transition"] = in_transition(self.request.organizer)
        ctx["blocking"] = blocking_events(self.request.organizer)
        return ctx

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        if not self.may(SETTINGS):
            raise PermissionDenied()
        form = self.get_settings_form()
        if form.is_valid():
            form.save()
            if form.has_changed():
                request.organizer.log_action(
                    "pretix.organizer.settings",
                    user=request.user,
                    data={k: form.cleaned_data.get(k) for k in form.changed_data},
                )
            messages.success(request, _("Your changes have been saved."))
        else:
            messages.error(request, _("Your changes could not be saved."))
            self.object_list = self.get_queryset()
            return self.render_to_response(self.get_context_data(settings_form=form))
        return redirect(self.get_success_url())


class PrincipalFormMixin(PrincipalMixin):
    form_class = PrincipalForm
    template_name = "pretix_onbehalf/principal_edit.html"
    context_object_name = "principal"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["organizer"] = self.request.organizer
        return kwargs

    def form_invalid(self, form):
        messages.error(self.request, _("Your changes could not be saved."))
        return super().form_invalid(form)


class PrincipalCreateView(PrincipalFormMixin, CreateView):
    def get_object(self, queryset=None):
        return None

    @transaction.atomic
    def form_valid(self, form):
        form.instance.organizer = self.request.organizer
        ret = super().form_valid(form)
        self.object.log_action(
            "pretix_onbehalf.principal.added",
            user=self.request.user,
            data=_changes(form, self.object),
        )
        messages.success(self.request, _("The organizer has been created."))
        return ret


class PrincipalUpdateView(PrincipalFormMixin, UpdateView):
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["events"] = events_using_principal(self.object)
        return ctx

    @transaction.atomic
    def form_valid(self, form):
        if form.has_changed():
            self.object.log_action(
                "pretix_onbehalf.principal.changed",
                user=self.request.user,
                data=_changes(form, self.object),
            )
        messages.success(self.request, _("Your changes have been saved."))
        return super().form_valid(form)


class PrincipalDeleteView(PrincipalMixin, CompatDeleteView):
    template_name = "pretix_onbehalf/principal_delete.html"
    context_object_name = "principal"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["is_allowed"] = not self.object.is_in_use()
        return ctx

    @transaction.atomic
    def delete(self, request, *args, **kwargs):
        self.object = self.get_object()
        if self.object.is_in_use():
            messages.error(
                request,
                _("This organizer is used by events and can only be deactivated."),
            )
        else:
            self.object.log_action("pretix_onbehalf.principal.deleted", user=request.user)
            self.object.delete()
            messages.success(request, _("The selected object has been deleted."))
        return redirect(self.get_success_url())


class EventPrincipalView(EventSettingsViewMixin, EventPermissionRequiredMixin, FormView):
    template_name = "pretix_onbehalf/event_settings.html"
    form_class = EventPrincipalForm
    permission = "event.settings.general:write"

    def may_change_after_sales(self):
        return self.request.user.has_organizer_permission(
            self.request.organizer, PRINCIPALS_WRITE, request=self.request
        )

    def has_orders(self):
        return self.request.event.orders.exists()

    def is_locked(self):
        return self.has_orders() and not self.may_change_after_sales()

    def get_initial(self):
        # Only what the event overrides, not what it inherits
        own = self.request.event.settings._cache()
        rv = {k: own[k] for k in COMMISSION_KEYS if own.get(k)}
        rv["principal"] = get_selection(self.request.event)
        return rv

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["event"] = self.request.event
        kwargs["locked"] = self.is_locked()
        kwargs["may_change_commission"] = self.may_change_after_sales()
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["locked"] = self.is_locked()
        ctx["has_orders"] = self.has_orders()
        ctx["issues"] = event_issues(self.request.event)
        return ctx

    def get_success_url(self):
        return reverse(
            "plugins:pretix_onbehalf:event.settings",
            kwargs={
                "organizer": self.request.organizer.slug,
                "event": self.request.event.slug,
            },
        )

    @transaction.atomic
    def form_valid(self, form):
        if self.is_locked():
            messages.error(self.request, _("The organizer of the event can not be changed any more."))
            return redirect(self.get_success_url())
        event = self.request.event
        old = get_selection(event)
        try:
            new = validate_selection(
                event, form.cleaned_data["principal"], may_change_after_sales=True
            )
        except ValidationError as e:
            for msgs in e.message_dict.values():
                for m in msgs:
                    form.add_error("principal", m)
            return self.form_invalid(form)
        if new != old:
            event.settings.set(SETTING_KEY, new)
            event.log_action(
                "pretix_onbehalf.event.principal",
                user=self.request.user,
                data={"old": old, "new": new, "after_sales": self.has_orders()},
            )
        changed = [k for k in COMMISSION_KEYS if k in form.changed_data]
        for key in changed:
            value = form.cleaned_data[key]
            if value in (None, ""):
                event.settings.delete(key)
            else:
                event.settings.set(key, str(value))
        if changed:
            event.log_action(
                "pretix_onbehalf.event.commission",
                user=self.request.user,
                data={k: str(form.cleaned_data[k] or "") for k in changed},
            )
        messages.success(self.request, _("Your changes have been saved."))
        return redirect(self.get_success_url())

    def form_invalid(self, form):
        messages.error(self.request, _("We could not save your changes. See below for details."))
        return super().form_invalid(form)


def settlements_url(event):
    return reverse(
        "plugins:pretix_onbehalf:settlements",
        kwargs={"organizer": event.organizer.slug, "event": event.slug},
    )


def _pair(data, key):
    if data.get(key + "_amount"):
        return data[key + "_description"], data[key + "_amount"]


class SettlementView(EventPermissionRequiredMixin, FormView):
    permission = "event.orders:read"
    template_name = "pretix_onbehalf/settlements.html"
    form_class = SettlementForm

    def may_write(self):
        return self.request.user.has_event_permission(
            self.request.organizer, self.request.event, "event.orders:write", request=self.request
        )

    def get_initial(self):
        principal, errors = preconditions(self.request.event)
        if principal:
            return {"commission_percent": principal.commission_percent}
        return {}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        event = self.request.event
        principal, ctx["errors"] = preconditions(event)
        ctx["may_write"] = self.may_write()
        ctx["issues"] = event_issues(event)
        ctx["event_settings_url"] = reverse(
            "plugins:pretix_onbehalf:event.settings",
            kwargs={"organizer": event.organizer.slug, "event": event.slug},
        )
        ctx["settlements"] = Settlement.objects.filter(event=event).select_related(
            "principal", "reverses", "reversed_by"
        )
        if ctx["errors"]:
            return ctx
        form = ctx["form"]
        cleaned = None
        if form.is_bound:
            if form.is_valid():
                cleaned = form.cleaned_data
        elif form.initial.get("commission_percent") is not None:
            cleaned = {"commission_percent": form.initial["commission_percent"]}
        if cleaned:
            ctx["data"], __, ctx["warnings"] = calculate(
                event,
                principal,
                cleaned["commission_percent"],
                _pair(cleaned, "other"),
                _pair(cleaned, "advance"),
            )
            ctx["expected"] = fingerprint(ctx["data"])
        return ctx

    def post(self, request, *args, **kwargs):
        if not self.may_write():
            messages.error(request, _("You do not have permission to do this."))
            return redirect(settlements_url(request.event))
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        if self.request.POST.get("action") != "create":
            return self.render_to_response(self.get_context_data(form=form))
        try:
            settlement = create_settlement(
                self.request.event,
                form.cleaned_data["commission_percent"],
                _pair(form.cleaned_data, "other"),
                _pair(form.cleaned_data, "advance"),
                expected=self.request.POST.get("expected", ""),
                user=self.request.user,
            )
        except SettlementError as e:
            messages.error(self.request, str(e))
            return self.render_to_response(self.get_context_data(form=form))
        messages.success(
            self.request, _("Settlement {number} has been issued.").format(number=settlement.number)
        )
        return redirect(settlements_url(self.request.event))


class SettlementPDFView(EventPermissionRequiredMixin, View):
    permission = "event.orders:read"

    def get(self, request, *args, **kwargs):
        settlement = get_object_or_404(Settlement, event=request.event, pk=kwargs["settlement"])
        return FileResponse(
            settlement.file.open("rb"),
            filename="{}.pdf".format(settlement.number),
            content_type="application/pdf",
        )


class SettlementReverseView(EventPermissionRequiredMixin, View):
    permission = "event.orders:write"

    def post(self, request, *args, **kwargs):
        settlement = get_object_or_404(Settlement, event=request.event, pk=kwargs["settlement"])
        try:
            reversal = reverse_settlement(settlement, user=request.user)
        except SettlementError as e:
            messages.error(request, str(e))
        else:
            messages.success(
                request,
                _("Settlement {number} has been issued.").format(number=reversal.number),
            )
        return redirect(settlements_url(request.event))
