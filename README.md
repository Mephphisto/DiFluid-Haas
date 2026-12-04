# DiFluid for Home Assistant

Unofficial custom integration for **DiFluid R2 Extract** (TDS refractometer) and
**DiFluid Microbalance / Microbalance Ti** (smart coffee scale) over Bluetooth.

It saves:

- **Every TDS reading from the R2**: as sensors (kept in HA history) and as rows in
  `config/difluid/tds_log.csv`.
- **Every brew's flow graph from the scale**: weight and flow rate over time, saved as
  `config/difluid/brews/<id>.json` and `.csv`, plus a rendered graph at
  `config/www/difluid/brews/<id>.svg` (viewable at `/local/difluid/brews/<id>.svg`).
  The newest graph is also an image entity.

A TDS reading taken during a brew, or up to an hour after it ends, is attached to that brew.
If you set **Coffee dose** on the scale, the integration also works out the extraction yield
(`TDS × beverage weight ÷ dose`).

Built from DiFluid's own published protocol
([DiFluid/difluid-sdk-demo](https://github.com/DiFluid/difluid-sdk-demo), MIT).
It does not use the DiFluid cloud.

## Requirements

- Home Assistant with working Bluetooth: a local adapter or an ESPHome Bluetooth proxy
  that supports active connections.
- Firmware: R2 Extract V2.1.2 or newer, Microbalance V300 or newer, Microbalance Ti V010
  or newer. Older firmware may keep the open ("cleartext") channel switched off.
- Close the DiFluid phone app. A BLE device usually allows only one connection at a time.

## Install

**HACS:** HACS → ⋮ → Custom repositories → add this repo's URL with category
*Integration*, install **DiFluid**, then restart Home Assistant.

**Manual:** copy `custom_components/difluid` into your `config/custom_components/`
folder, then restart.

Switch the devices on. Home Assistant should discover them. If it doesn't, go to
Settings → Devices & services → Add integration → **DiFluid**.

## Entities

| R2 Extract | Microbalance |
| --- | --- |
| TDS (%), with `readings` and `brew_id` attributes | Weight, Flow rate, Timer (live, at most one update per second) |
| Refractive index | Brew recording (`recording` / `idle`) |
| Prism and sample temperature | Last brew weight (attributes: summary and `graph_url`) |
| Test status (diagnostic) | Last brew duration, Last brew extraction yield |
| Buttons: Single test, Average test, Calibrate (disabled by default) | Last brew flow graph (image) |
| Number: Average test count (1–10) | Buttons: Tare, Start timer, Stop timer |
| | Number: Coffee dose (g) |
| | Battery, Scale status (diagnostic) |

Readings started on the R2 itself (its button or auto-test) are also captured, as long as
Home Assistant is connected at the time.

### Events

- `difluid_tds_measured`: the TDS row (tds_percent, refractive_index, temperatures, mode, readings, brew_id)
- `difluid_brew_finished`: the brew summary plus `svg_url`
- `difluid_error`: R2 errors such as `no_liquid` or `beyond_range`

## How a brew is detected

The integration records while the **scale's timer is running**. Start the timer on the scale
(or with the *Start timer* button, or let the scale's auto-start detect the pour). The brew ends
when the timer resets to 0, stops moving for 10 seconds, or the scale disconnects. Brews
shorter than 5 seconds are discarded.

## Known limits / not yet verified on hardware

This was written from DiFluid's protocol documents and tested against the example frames
in those documents. It has **not yet been run against a real device**.

- The documents don't say what unit the scale's timer uses. The graph's time axis uses Home
  Assistant's clock, and the raw timer value is saved alongside.
- Flow rate is shown in the scale's display unit per second. Set the scale to grams to get g/s.
- The documents name different write channels for the Microbalance (`FF01`) and the
  Microbalance Ti / R2 (`AA01`). The integration tries both and keeps the one that answers.

Turn on debug logging to see the traffic:

```yaml
logger:
  logs:
    custom_components.difluid: debug
```

## Development

```bash
pip install homeassistant pytest
pytest tests
```

## License

MIT
