# Changelog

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
