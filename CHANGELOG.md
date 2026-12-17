# Changelog

## 1.4.0

- **Change detection with events** (always on): every poll hashes the fetched plan files (SHA-256 over the raw HTML), the news texts and the documents and compares them against a fingerprint per account. Real changes — new plan, changed plan, withdrawn plan (published within the last day), new/changed news, new document — fire a `dsb_vertretungsplan_change` event per change; with configured classes, the event entries are filtered to those classes. The `?ticks=` cache-busters are ignored (verified: they change on every response while the content stays byte-identical). The first cycle after installing records the current state silently; a failed plan fetch keeps the last known hash. **Delivery is deliberately left to Home Assistant's own automations and notification helpers** — the integration only detects, the way the DSBmobile app learns about changes through its push (with the latency of the polling interval).
- New diagnostic entity **Letzte Änderung** (time of the last detected change).
- **Polling profile** option: *Fixed* = the configured interval, unchanged 1.3.0 behaviour. *Smart* = school hours (Mon–Fri, 06:00–22:00) every 5 minutes, night 30 minutes, weekend 60 minutes — never longer than the configured interval, with ±10 % jitter (Smart only). On both profiles a failed poll doubles the next retry (×2 per error, max ×8, capped at 24 h); a successful poll resets it — after an outage the retry can land later than the configured interval.
- **Action `dsb_vertretungsplan.relay_push`**: turns a notification received on a device (true push path: the Android app gets the FCM push, a relay on that phone forwards it) into a `dsb_vertretungsplan_relay_push` event. Identical title+message+link triples are dropped for 2 minutes; **Letzte Relay-Zustellung** shows the last delivery.
- **Experimental push registration** (opt-in): sends the configured push token as `pushid` with every `authid` login (like the app) and POSTs a filter registration to `apip.dsbmobile.de/filters` in the app's shape. Receiving-side only — nothing is delivered through Home Assistant. Caveats: apip's TLS certificate expired on 2024-10-25 and several endpoints answer 500, so delivery cannot be verified from outside; an optional insecure-TLS mode bypasses the certificate error. Every attempt is exposed verbatim on the Push-Status sensor.
- Fingerprint storage version 2 (outdated fingerprints are re-seeded silently); the options flow persists every option; diagnostics redact the push token and expose the detection state; German and English strings for all of it.
- Tests: change detection, polling intervals, push registration, relay events, options.

## 1.3.0

- New option **Classes**: one sensor per class (`sensor.dsbmobile_<id>_vertretungen_<class>`) with its entries in the attributes – `rows` as text lines for ESPHome displays, `entries` as a list with every field (the format of `get_entries`), `days` with counts per day. Made for devices that cannot call the action, e.g. a display in each child's room. Removing a class removes its sensor; the entry attributes are kept out of the recorder.
- Card: pick a class sensor and the card takes the class from it; the field for the class is then gone from the editor. The "Vertretungsplan" sensor with the option `class` (empty = whole school) works as before.
- README: automation that notifies about new substitutions.
- Plans that abbreviate the class column as "Kl." are recognised: the list of classes is filled again, and filtering by a whole grade (`08`) works.

## 1.2.4

- README: the disclaimer says that the integration uses the undocumented API of the DSBmobile app.
- Integration icon: Home Assistant shows it under Devices & services instead of a placeholder.

## 1.2.3

- Repository: README in the same layout as the other projects (badges, Marketplace/HACS buttons, troubleshooting), issue templates, Dependabot for GitHub Actions. CI renamed to *Validate*; the tests run again (missing frontend package in the test requirements).
- Manifest: documentation and issue tracker point to this repository, code owner set.

## 1.2.2

- The card is now registered as a Lovelace dashboard resource (storage mode), the same mechanism HACS uses. The frontend loads resources before it builds cards, which fixes the intermittent "Custom element doesn't exist: dsb-vertretungsplan-card" on slow devices and in the companion apps. The entry is created and updated automatically; with YAML managed resources the previous extra-script loading is used.

## 1.2.1

- Card file is served with cache headers (updates still arrive through the version query string). Slow devices such as wall displays and phone apps no longer re-download it on every reload, which could trip the frontend's wait for the custom element and show a "configuration error" card.
- Card: render errors are caught and shown inside the card instead of propagating into Home Assistant's error card; day data from the server is normalised before use.

## 1.2.0

- Card: new option `hide_today_after` (time). From that time on, today is hidden, e.g. once school has started; the card re-checks every minute without a reload.

## 1.1.1

- Card is now loaded by the legacy frontend build as well (older Android WebViews such as the Shelly Wall Display); previously the red "Custom element doesn't exist" card appeared there.
- Card JavaScript no longer uses optional chaining / nullish coalescing so older browsers can parse it.

## 1.1.0

- Card: consecutive lessons with identical substitution are merged into one row (e.g. `5-6. Std`). Can be disabled with the option `merge_lessons`.

## 1.0.1

- Sensor attributes now hold a per-day summary only; the full plan of a school exceeded Home Assistant's 16 kB attribute limit and attributes were no longer recorded.
- The dashboard card fetches entries through the new websocket command `dsb_vertretungsplan/entries`.
- New attribute `classes`: all classes with entries in the preview window. The card shows this list when the class filter matches nothing.
- Markdown template removed (no data source without attributes).

## 1.0.0

- Initial release.
