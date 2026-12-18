from django.utils.translation import gettext_lazy

from . import __version__

try:
    from pretix.base.plugins import PLUGIN_LEVEL_ORGANIZER, PluginConfig
except ImportError:
    raise RuntimeError("Please use pretix 2025.1 or above to run this plugin!")


class PluginApp(PluginConfig):
    default = True
    name = "pretix_onbehalf"
    verbose_name = "On behalf of"

    class PretixPluginMeta:
        name = gettext_lazy("Sales on behalf of the event organizer")
        author = "Musik Schlaile"
        description = gettext_lazy(
            "Sell tickets in the name and on behalf of the actual event organizer "
            "(e.g. an artist who is a small business owner), show the organizer on "
            "shop pages, tickets and emails, and refuse inconsistent tax settings."
        )
        visible = True
        version = __version__
        category = "FEATURE"
        level = PLUGIN_LEVEL_ORGANIZER
        compatibility = "pretix>=2026.1.0"

    def ready(self):
        from . import permissions, signals  # NOQA
