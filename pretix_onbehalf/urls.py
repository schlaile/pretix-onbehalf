from django.urls import re_path
from pretix.api.urls import orga_router

from . import views
from .api import PrincipalViewSet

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
]

orga_router.register("onbehalf_principals", PrincipalViewSet)
