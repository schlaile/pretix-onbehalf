# pretix-onbehalf

A [pretix](https://pretix.eu) plugin for organizer accounts that sell tickets
**in the name and on behalf of** the party that actually organizes an event,
for example a venue or music shop selling tickets for an artist.

In pretix, an organizer account is one seller. If some of its events are in
fact organized by someone else, that party is the customer's contract partner,
and its VAT status decides how the tickets are taxed. A typical case in
Germany is an artist who is a small business owner (§ 19 UStG) and therefore
does not charge VAT: the tickets are sold without VAT, but only if the customer
can see that the contract is concluded with the artist and not with the shop.

## Features

- **Organizers of events** (organizer account → Settings → Organizers of
  events): name, address, tax number, VAT ID, VAT status (regular, small
  business, other exemption), a translatable tax notice and an external ID for
  accounting/ERP systems.
- **Mandatory selection per event** (event settings → Organizer of the event):
  either the organizer account itself or one of the organizers above. Once
  orders exist, only users with permission to change the organizer account
  settings can change it, and the change is logged.
- **Consistency checks** that keep an event from going live, refuse checkout
  and show a warning on the event dashboard if
  - no organizer has been selected,
  - an organizer who does not charge VAT is combined with taxed products, or
    has no tax notice,
  - an organizer who charges VAT is combined with zero-rated products,
  - the organizer account itself sells zero-rated products (can be switched
    off for accounts that legitimately sell VAT exempt tickets).

  Only active products with a price above zero are checked. Products without
  a tax rule count as zero-rated.
- **Your invoice address on organizer level**: pretix offers the invoice
  issuer (name, address, tax number, VAT ID) and the invoice footer only per
  event. The plugin's
  settings page sets it for the organizer account, as default for all events,
  including those the account organizes itself; events can still override it.
- **Letterhead**: a PDF (A4, fonts embedded) uploaded on the settings page
  is put under every page of a settlement; the space it needs at the top and
  the bottom is adjustable. To convert an EPS:
  `gs -dNOPAUSE -dBATCH -dSAFER -sPAPERSIZE=a4 -dFIXEDMEDIA -sDEVICE=pdfwrite
  -sColorConversionStrategy=RGB -dEmbedAllFonts=true -sOutputFile=letterhead.pdf letterhead.eps`
- **Permissions**: the team permission "Organizers of events" (organizer
  level: view, or view and change) grants the list and editing of organizers
  without the organizer settings, which still grant everything and are needed
  for the plugin settings. Settlements follow the order permissions of the
  event (view: read, issue and reverse: change).
- **Transition mode** (organizer account → Settings → Organizers of events),
  on by default after installation: events are sold even if they have a
  problem and the shop shows no statement for events without a selection.
  Settlements can be issued for every event without a problem, in transition
  mode as well as after it. The settings page lists all upcoming events
  with problems. The transition can only be finished once that list is empty.
  Orders placed before the organizer of their event was selected follow the
  later selection; settlements list them in a warning.
- **Customer facing statement** on the event front page, the checkout
  confirmation page and the order page, e.g. "Music Shop sells tickets for
  this event in the name and on behalf of the organizer of the event: Jane
  Artist, Main Street 1, 75000 Sample Town, Germany. Tax ID: … No VAT is
  charged …"
- **Snapshot per order**: the organizer data valid at the time of the order is
  stored in the order and used for tickets, emails and the API, even if the
  master data changes later.
- **Placeholders** for email texts (`{onbehalf_name}`, `{onbehalf_address}`,
  `{onbehalf_statement}`) and ticket PDF layouts (same names).
- **Settlements** (event → Orders → Settlement): ticket money collected on
  behalf of the organizer of the event, less your commission with VAT, as a PDF
  with a consecutive number. Issued settlements are never changed, but can be
  reversed. Cancellations and orders after a settlement are part of the next
  one. The PDF contains the commission as e-invoice (ZUGFeRD / Factur-X,
  profile EN 16931). Sales outside of pretix and advance payments can be added. Requires your
  invoice address and the VAT rate on the commission in the settings. VAT rate
  and revenue account of the commission can be set per event.
- **REST API**
  - `/api/v1/organizers/{organizer}/onbehalf_settlements/`: list issued
    settlements in order of issue, with all amounts and the order positions they
    contain. Fetch new ones with `?sequence__gt=`. `…/{id}/pdf/` returns the
    document.
  - `/api/v1/organizers/{organizer}/onbehalf_principals/`: list, create,
    update and delete organizers (filters: `external_id`, `active`). Writing
    requires the permission to change organizer settings. Organizers in use
    can only be deactivated.
  - Event setting `onbehalf_principal` in
    `/api/v1/organizers/{organizer}/events/{event}/settings/` (`""`, `"self"`
    or the ID of an organizer). It can not be changed through the API once
    orders exist.
  - `plugin_data.onbehalf` in the order resource contains the snapshot.

## Installation

The plugin works on organizer level and therefore applies to all events of an
organizer account, including events created later.

1. Install the package into the pretix environment, e.g.
   `pip install pretix-onbehalf`, and run `python -m pretix migrate` and
   `python -m pretix rebuild`.
2. Enable the plugin in the organizer account settings (Plugins). Sales go
   on in transition mode.
3. Enter the organizers of events and select the organizer in every event
   until the list of upcoming events with problems is empty.
4. Add `{onbehalf_statement}` to your email texts and the corresponding
   variable to your ticket layout.
5. Finish the transition mode.

Requires pretix 2026.1 or newer. Tested with pretix 2026.9.

## Limitations

- The organizer is chosen per event, not per date of an event series.
- Fees (service fees, payment fees) are not part of the consistency checks.
- Invoices issued by pretix are not changed yet. If you let pretix issue
  invoices, the invoice issuer needs to be configured separately.
- Settlements do not support a principal in a different country (no reverse
  charge). The e-invoice covers the taxed commission only.
- The plugin does not give legal or tax advice. Whether tickets are sold as an
  agent, and which tax notice is required, depends on your contracts and your
  jurisdiction.

## Development

```
python -m venv venv
venv/bin/pip install pretix pytest pytest-django
venv/bin/pip install -e .
venv/bin/python -m pytest tests
```

Update translations with `make localegen` and compile them with `make`.

## License

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
