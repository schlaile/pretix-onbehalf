# Changelog

## 0.2.0 (unreleased)

- Settlements with the organizer of the event: ticket money less commission
  with VAT, PDF document with consecutive number and embedded e-invoice
  (ZUGFeRD / Factur-X), reversal, REST API.
- Transition mode, on by default: enabling the plugin does not stop sales,
  upcoming events with problems are listed on the settings page.
- Settlements only for events without a problem, independent of the
  transition mode.
- No statement and no order snapshot for events without a selection.
- Commission with four decimal places, e.g. 33.3333 % for one third.
- Fix: saving the organizer settings for the first time failed with an error.
- Letterhead: a PDF under every page of a settlement, with adjustable space
  at the top and the bottom.
- Own team permission "Organizers of events" (view / view and change), so
  that managing them does not need the organizer settings. Teams with the
  organizer settings keep full access; the plugin settings still need them.
- Bank account of the organizer of the event (IBAN, BIC, account holder), also
  through the API; settlements say where and when the payout is transferred.
- Empty values in the invoice settings of an event no longer hide those of
  the organizer account on settlements.
- Footer (pretix' invoice footer, e.g. managing directors and commercial
  register) on every page of a settlement, settable on organizer level.
- Your invoice address and tax IDs on organizer level, as default for all
  events (pretix only offers them per event).

## 0.1.0 (unreleased)

- Organizers of events with address, tax data, VAT status, tax notice and
  external ID, managed on organizer level and through the REST API.
- Mandatory selection of the organizer per event, locked once orders exist.
- Consistency checks between the VAT status of the organizer and the tax rules
  of the products: events can not go live, checkout is refused and the event
  dashboard shows a warning.
- Statement "sold in the name and on behalf of" on the event page, checkout
  confirmation and order page, placeholders for emails and ticket PDFs.
- Snapshot of the organizer per order, exposed as `plugin_data.onbehalf` in
  the order API.
- German translation.
