# go-e Connect

A Home Assistant integration for go-e EV chargers, over the charger's local HTTP API on your own
network - no cloud.

It tells **waiting for cheaper power** from **done**, and shows when the charger means to charge.

This version only reads the charger: nothing is changed on it.

## Supported chargers

| Charger | Tested on a real one |
|---|---|
| Gemini 2.0 and Gemini flex 2.0 (V5) | yes, with firmware 59.4 |
| Gemini and Gemini flex (V4) | no |
| HOME+ and HOMEfix (V3) | no |
| CORE and PRO | no |

Those not tested most likely work too, as they share the local HTTP API v2. The charger must be on
your network by Wi-Fi or Ethernet; a mobile connection alone is not enough. Does a value look wrong or is
one missing? See [Map the charger](#map-the-charger).

## What you can use it for

- Show on a dashboard that the car waits for cheaper power, and when it starts.
- Get a message when the car is done, and not each time the charger pauses.
- Follow the energy charged on the Energy dashboard: use *Total energy*.

## Installation

You need Home Assistant 2026.11 or newer.

1. In go-e's app, switch on the local HTTP API v2.
2. In Home Assistant's Marketplace, add `https://github.com/HairingX/ha_goe_connect` as a custom
   repository of the type Integration.
3. Install go-e Connect, and restart Home Assistant.
4. If the charger is found by itself, it is under Settings > Devices & services; choose **Add**. Else
   go to **Settings > Devices & services > Add integration**, choose go-e Connect, and write the
   charger's address.

### Installation parameters

| Parameter | What |
|---|---|
| Address | The charger's address on your network, such as `192.0.2.10`. Give it a fixed address in your router. |

If the address changes, choose **Reconfigure** under the three dots of the integration.

### Settings

Settings > Devices & services > go-e Connect > **Configure > Settings**.

| Setting | What |
|---|---|
| Seconds between two readings | 10 by default, from 5 to 300 |

## Entities

| Entity | What it shows |
|---|---|
| Status | Not connected, Waiting for the car, Charging, Waiting for cheaper power, Waiting for a price below the limit, Waiting for the scheduler, Activation required, Paused, Done, Held back or Error |
| Planned start, Planned end | The hours the charger has chosen itself |
| Planned charging time | How long it means to charge |
| Ready by | When the charge must be finished |
| Charging mode | Basic, Eco or Daily Trip, as in go-e's app |
| Reason | Why the charger gives power, or does not, in its own words |
| Car, Charging, Problem | Whether a car is connected, is charging, and whether the charger reports a fault |
| Power, Total energy, Energy since connected | What it measures |
| Energy to charge, Charging current | What it is set to |
| Temperature 1, 2, … | The charger's own temperature sensors |

Disabled until you enable them: power, voltage and current per phase, grid frequency, allowed
current, the cable's limit, signal strength, restarts and *Offers power*.

### The plan

The four entities of the plan have a value only while a car is connected and not done, the charging
mode is *Daily Trip*, and nobody has started or stopped the charger by hand. The plan is the charger's
own: Home Assistant shows it and calculates nothing. The charger works it out again all the time, so
it can change, for example when new prices arrive.

With one hour or quarter in the plan, *Planned end* is when the charging is over. With more, the charger does
not say which of them it uses only a part of, so *Planned end* is the end of the last one.

### Done

The charger itself does not know when a car is full. go-e Connect says *Done* when the car takes no
more of the power it is offered, or when the energy asked for is delivered.

## Examples

Send a message when the car is done:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.charger_status
    to: done
    not_from:
      - unavailable
      - unknown
actions:
  - action: notify.send_message
    target:
      entity_id: notify.my_phone
    data:
      message: >-
        The car is done: {{ states('sensor.charger_energy_since_connected', with_unit=true) }}
```

## Map the charger

A charger has several hundred values, and only some of them are understood. You can help:
Settings > Devices & services > go-e Connect > **Configure > Map the charger**. It only reads the
charger.

- **Write what the app shows:** pick a value in go-e's app, such as "Charging limit 8.1 kWh". The
  guide lists the charger's values that can be it.
- **Make a test:** change one thing in go-e's app, such as the charging current. The guide shows
  which values changed. Remember to change it back.

Then download the diagnostics and send them in a
[mapping report](https://github.com/HairingX/ha_goe_connect/issues/new?template=mapping.yml).

## Diagnostics

Settings > Devices & services > go-e Connect > the three dots > **Download diagnostics**. The file
has every value the charger gives, also those nobody knows yet, how they were understood, and what
you found with *Map the charger*.

The serial number, the charger's name and address, networks, cards, keys and server addresses are
taken out, also where you wrote them in *Map the charger*. Of a value nobody knows, only its shape
and its whole numbers are kept. Look the file through before you share it all the same.

## How the data is updated

The charger is asked every 10 seconds for the values the entities use. If it does not answer, all
entities are unavailable until it does: an old value is never shown as the present one.

## Known limitations

- Nothing can be changed on the charger from this integration.
- If Home Assistant restarts, or the settings are changed, while a full car is still connected, and the charger waits for its next
  hour, the status is *Waiting for cheaper power* until the charger offers power again.
- When the car stops within a minute after it was offered power, *Done* comes when that minute is
  over.

## Troubleshooting

| Problem | What to do |
|---|---|
| "The device answers, but gives no values" | Switch on the local HTTP API v2 in go-e's app. |
| "Nothing answers at this address" | Check the address, and that Home Assistant can reach the charger's network. |
| It worked, and now it gives no values | Turn the charger's power off and on: some firmware stops answering until then. |
| The entities are unavailable now and then | Look at *Signal strength*, and give the charger a fixed address. |

For anything else, open an [issue](https://github.com/HairingX/ha_goe_connect/issues) and attach the
diagnostics.

## Removing it

Go to Settings > Devices & services > go-e Connect, choose **Delete** under the three dots, then
remove it in the Marketplace and restart Home Assistant.

## License

MIT, see [LICENSE](LICENSE). This project is not affiliated with go-e.
