from django.urls import re_path
from pretix.api.urls import orga_router

from . import views
from .api import PrincipalViewSet, SettlementViewSet

urlpatterns = [
    re_path(
        r"^control/organizer/(?P<organizer>[^/]+)/onbehalf/$",
        views.PrincipalListView.as_view(),
        name="principals",
    ),
    re_path(
        r"^control/organizer/(?P<organizer>[^/]+)/onbehalf/add$",
        views.PrincipalCreateView.as_view(),
        name="principal.add",
    ),
    re_path(
        r"^control/organizer/(?P<organizer>[^/]+)/onbehalf/(?P<principal>\d+)/$",
        views.PrincipalUpdateView.as_view(),
        name="principal.edit",
    ),
    re_path(
        r"^control/organizer/(?P<organizer>[^/]+)/onbehalf/(?P<principal>\d+)/delete$",
        views.PrincipalDeleteView.as_view(),
        name="principal.delete",
    ),
    re_path(
        r"^control/event/(?P<organizer>[^/]+)/(?P<event>[^/]+)/onbehalf/$",
        views.EventPrincipalView.as_view(),
        name="event.settings",
    ),
    re_path(
        r"^control/event/(?P<organizer>[^/]+)/(?P<event>[^/]+)/onbehalf/settlements/$",
        views.SettlementView.as_view(),
        name="settlements",
    ),
    re_path(
        r"^control/event/(?P<organizer>[^/]+)/(?P<event>[^/]+)/onbehalf/settlements/(?P<settlement>\d+)/pdf$",
        views.SettlementPDFView.as_view(),
        name="settlement.pdf",
    ),
    re_path(
        r"^control/event/(?P<organizer>[^/]+)/(?P<event>[^/]+)/onbehalf/settlements/(?P<settlement>\d+)/reverse$",
        views.SettlementReverseView.as_view(),
        name="settlement.reverse",
    ),
]

orga_router.register("onbehalf_principals", PrincipalViewSet)
orga_router.register("onbehalf_settlements", SettlementViewSet)
