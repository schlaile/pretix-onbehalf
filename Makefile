all: localecompile

localecompile:
	cd pretix_onbehalf && django-admin compilemessages

localegen:
	cd pretix_onbehalf && django-admin makemessages --keep-pot -l de

.PHONY: all localecompile localegen
