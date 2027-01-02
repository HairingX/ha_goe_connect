# go-e Connect

A Home Assistant integration for go-e EV chargers, over the charger's local HTTP API on your own
network - no cloud. With the charger's password, Home Assistant also follows the charger live, and
has every change the moment it happens.

It tells **waiting for cheaper power** from **done**, shows when the charger means to charge, and sets
everything on the charger that its owner can set.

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
- Set how much to charge, and when the car must be ready.
- Start or stop the charging, or change the current, from an automation.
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
5. Write the charger's password if you want its values at once. You can leave it empty, and add
   it later.

### Installation parameters

| Parameter | What |
|---|---|
| Address | The charger's address on your network, such as `192.0.2.10`. Give it a fixed address in your router. |
| Password | Optional. The password you have set for the charger in go-e's app. With it the charger is followed live; see [How the data is updated](#how-the-data-is-updated). It is tried before it is kept, and a password the charger does not take is told at the field. |

If the address changes, or you want to add, change or take away the password, choose
**Reconfigure** under the three dots of the integration. A password that is stored is never shown:
leave the field empty to keep it, write another to change it, or tick *Remove the stored password*
to go back to reading the charger.

If the charger later stops taking the password, Home Assistant asks you for it again under
Settings > Devices & services. Until you answer, the charger is read as without a password. Tick
*Remove the stored password* to go on that way, or leave the field empty to try the stored one once more.

### Settings

Settings > Devices & services > go-e Connect > **Configure > Settings**.

| Setting | What |
|---|---|
| Seconds between two readings | 10 by default, from 5 to 300. Used without a password, and while the live connection is down. |

### Electricity tariff

Settings > Devices & services > go-e Connect > **Configure > Electricity tariff**.

Choose where the charger takes its flexible prices from in three steps, as in go-e's app: the
country, the supplier, and the tariff. The charger is set to it when you have chosen the tariff.

## The name

The device is called what the charger is called in go-e's app, and follows when you change it there. A
name you give the device in Home Assistant is the one that is shown. The entity ids stay as they are.

## Entities

### Controls

| Entity | What it sets |
|---|---|
| Charging mode | Basic, Eco or Daily Trip, as in go-e's app |
| Ready by | The time of day the car must be ready, in Daily Trip |
| Energy to charge | How much to charge by then, in Daily Trip |
| Flexible prices, Price limit | Whether the price counts, and the highest price to charge at. The limit is on the charger's own price without tariffs and tax, in the unit of your electricity tariff as go-e's app shows it: øre/kWh (written öre/kWh for Swedish tariffs), ct/kWh or p/kWh. For a tariff that is not in go-e's list, the unit is the hundredth part of Home Assistant's own currency |
| Go on below the price limit | Charge more than *Energy to charge* when power is cheap |
| Charging current | 6 A up to the highest the charger is made for and set to allow |
| Force state | *Neutral*, *Force off* or *Force on*. Overrules the mode, but not the access: when a card is required, press *Activate charging* first. The charger goes back to *Neutral* when the car is unplugged, and when the mode is set to Basic |
| Firmware | Installs the newest finished firmware. A beta is not proposed; ask for it with the action `update.install` and its version |

### Set once

Enabled from the start as well, and shown with the configuration, as they are not changed from day to day.

| Entity | What it sets |
|---|---|
| Car | The car that charges, from the list of go-e's app. It sets what that car needs with it: the lowest current, whether and how long it is paused, and whether it has to be woken. The phases are set to one for a car that has one phase, and left for the charger to choose after such a car; otherwise they are not touched. *Unknown* is a car that is not in the list |
| Energy limit | Stop after this much, in every mode. 0 is no limit |
| Phases | One, three, or as the charger finds best |
| Cable lock | When the cable is locked to the charger |

### Sensors

| Entity | What it shows |
|---|---|
| Status | Not connected, Waiting for the car, Charging, Waiting for cheaper power, Waiting for a price below the limit, Waiting for the scheduler, Activation required, Paused, Done, Held back or Error |
| Planned start, Planned end | The hours the charger has chosen itself |
| Planned charging time | How long it means to charge |
| Planned slots | How many hours or quarters the charger has chosen. The attribute `slots` has the start of each, and `slot_minutes` how long each is: *Planned start* and *Planned end* do not tell which ones between them |
| Planned deadline | The next time the car must be ready |
| Reason | Why the charger gives power, or does not, in its own words |
| Car, Charging, Problem | Whether a car is connected, is charging, and whether the charger reports a fault |
| Power, Total energy, Energy since connected | What it measures |
| Price country, Electricity supplier, Electricity tariff | Where the charger takes its flexible prices from, as go-e's app shows it. Diagnostic sensors. Unknown for a tariff that is not in go-e's list; *Price area number* then has its number |
| Present price | The price now, in the same unit as *Price limit* and without tariffs and tax as well |
| Price list until, Price list | The charger's own prices, which it plans by. *Price list until* is when the last price it has ends: it moves a day ahead when the charger gets the next day's prices. *Price list* is how many prices it has, with each price's start and price in the attribute `prices`, kept in the history so that you can see afterwards what the charger planned by; each price lasts until the next one starts. Diagnostic sensors. The charger only sends its prices over the live connection, so they need the password, and are unknown while the charger is asked |
| Connection | How the charger is followed now: *Live*, as it sends its values, or *Polling*, by asking it. A diagnostic sensor. |

### Disabled until you enable them

Most owners need none of these, so they are there but disabled. Open the device, choose the
disabled entities, and enable what you want; Home Assistant remembers it. What your charger
does not give, is not there at all.

| Group | What |
|---|---|
| Solar panels and home battery | *Solar surplus*, *Zero feed-in*, start power, grid target and the other limits; the power and energy from the sun, the battery and the grid |
| Scheduler, before firmware 60 | For weekdays, Saturday and Sunday: what it does, and two times from and to |
| Cards | Activate or end the activation; for each of ten cards its name, and to activate with it, learn it, delete it and reset its energy |
| Load balancing | On and off, type, limits, priority, fallback current and how the phases are wired |
| MQTT, Modbus, OCPP, cloud | On and off, how they behave, and whether they are connected |
| The charger itself | Name, host name, local time, country with its limit for an uneven load of the phases, light and its colours, button, access, time zone, clock, restart |
| Limits and pauses | The highest and lowest current, shortest charging time and pause, delays, phase switching |
| Measurements | Voltage, current, power and power factor per phase, frequency, temperatures, signal strength |
| Connection | The local API that Home Assistant uses, the cloud, Wi-Fi and the hotspot, as far as the charger has them |
| For the electrician | How the ground check and the limits of the grid are set. See [Consumer or installer](#consumer-or-installer) |

*Highest current that can be set* protects your installation. Never set it higher than what your
electrician allows. *Maximum 1-phase charging current* is what a single-phase adapter gets at most, as in go-e's app. The limits with an adapter stop at 16 A, which is what its plug is made for.

Some of them need a word:

| Entity | What it is |
|---|---|
| Temperature 1, 2, … | The charger's own temperature sensors |
| Last started | When the charger last started, by how long it says it has run. Home Assistant shows how long ago that is. A difference of up to a minute is taken for the two clocks drifting apart, and does not change it |
| Sync clock from the internet | Lets the charger set its clock from its time server now. It needs the internet. For a charger without it there is *Set the clock to Home Assistant's* |
| Clock last synchronised | When the charger was last seen to set its clock from a time server, which it does once an hour with *Time from the internet* on. It says so for part of a second only, so one can be missed, and it is seldom seen while the charger is asked and not followed. Kept over a restart. |
| Clock deviation | How many seconds the charger's clock is ahead of Home Assistant's, below 0 when it is behind. It is asked for once a minute. The charger plans the cheap hours by its own clock. |
| HTTP | Whether the charger's web server answers, seen once a minute. Everything you set goes through it, also while the charger is followed live. It stays available when nothing else can be read. |
| Price list updated | When the charger last sent other prices than it had; unknown when they came while the charger was not followed or Home Assistant was stopped. Needs the password, as *Price list* does |

A changed Modbus port counts when Modbus is switched off and on again.

*Temporary current limit* is taken off by the charger about 10 minutes after it was last set.

### A car that is not in the list

Choose *Standard* in *Car*, and set what your car needs one by one: *Lowest charging current*, *Pausing
allowed*, *Shortest pause*, *Simulate unplugging* and *Phases*. All but *Phases* are disabled until you
enable them (see *Disabled until you enable them*). That is all the list holds for a car: how
it is paused and woken. How fast it charges is up to the car and *Charging current*.

Another name than those of the list is never given to the charger, as go-e's app stops working on a
charger whose car has a name the app does not know.

### Consumer or installer

Settings > Devices & services > go-e Connect > **Configure > Consumer or installer**.

- **Consumer**, which it is until you change it: you see how the ground check and the limits of the
  grid are set, and there are no controls for them.
- **Installer:** they get controls as well. You have to confirm that you are a qualified electrician.
  Go back to *Consumer* when you are done, and the controls are removed again.

**The ground check protects against electric shock. A wrong setting can kill.** It counts after a restart
of the charger. The limits of the grid are set by the rules of your grid.

### Wi-Fi and cards

Under **Configure > Wi-Fi networks** you give the charger a network or let it forget one, and under
**Configure > Number of a card** you add a card you do not have at hand. Neither is kept by Home
Assistant. Keep the network the charger uses until a new one works.

*Local API* is Home Assistant's own connection. Switch it off, and it can only be switched on again in
go-e's app. Some chargers also have *Local API over Wi-Fi*, *Wi-Fi* and *Login on the local API*: the first
two cut the connection when switched off, and the login when switched on.

### Servers and groups

The MQTT server, the OCPP server, the load balancing group and the hotspot's password are private. They are set under
Settings > Devices & services > go-e Connect > **Configure > Servers and groups**: Home Assistant
keeps what entities and actions are set to, and it does not keep this. Under *Empty these* you take
one away again.

### Solar panels

The charger can charge with surplus solar power without go-e's own controller when it is told the
house's power. Enable *Solar surplus* and *Pausing allowed* and switch both on, set *Charging mode* to
Eco or Daily Trip. Then choose the sensors of your house's power under **Configure > The house's power**,
and Home Assistant sends them every 5 seconds. A sensor that is above 0 where the charger wants
below 0 can be turned round there. When the grid's sensor says nothing, the charger is told 0 once,
as it may go on with the last numbers.

To send something else, leave the form empty and call the action `goe_connect.send_power` about every
5 seconds yourself. Send a `grid` of 0 when you stop.

| Field | What |
|---|---|
| `grid` | W from the grid, below 0 when power is fed in. Required |
| `solar` | W from the panels |
| `battery` | W from the home battery, below 0 while it charges |
| `config_entry_id` | Which charger, when you have more than one |

### The scheduler of firmware 60

From firmware 60 the charger has a new scheduler with rules, and the older one counts only while there
are none. The actions `goe_connect.get_schedule`, `goe_connect.set_schedule` and
`goe_connect.delete_schedule` show and change them. A request to the charger has room for two rules; set
more in go-e's app.

| Field | What |
|---|---|
| `number` | Which rule, from 1. One more than there are adds it |
| `days` | `monday` to `sunday`, one or more |
| `begin`, `end` | The times of day |
| `charging` | `allow`, `block`, `allow_from_grid` or `block_from_grid` |
| `enabled` | Whether the rule counts; it does when left out |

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

Stop the charging while the oven is on, and let the charger decide again afterwards:

```yaml
triggers:
  - trigger: state
    entity_id: switch.oven
    to:
      - "on"
      - "off"
actions:
  - action: select.select_option
    target:
      entity_id: select.charger_start_or_stop_by_hand
    data:
      option: "{{ 'off' if trigger.to_state.state == 'on' else 'neutral' }}"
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
you found with *Map the charger*. It also tells

- what is not understood, and what your charger does not have;
- what each new firmware added, removed or changed;
- the latest changes made from Home Assistant, and the latest errors with the charger's own words;
- how the charger is followed, and what its live connection was seen to do: the longest silence, how
  many messages could not be read, how it answered when it was set, why it is not used when it is
  not, the names of the values whose changes it did not send or sent late, the names of the values
  that only one of the two connections has, and the names of those that differ between the two. For the last, the charger is compared twice, 3 seconds apart, so the
  download takes that much longer.
- the charger's own list of prices (`price_list`), which it plans by and only sends over the live
  connection: when it ends tells whether the charger has the next day's prices yet.

Does something stop working after an update of the charger or of Home Assistant? This file is what we
need to find out why.

The serial number, the charger's name, address and password, networks, cards, keys and server
addresses are taken out, also where you wrote them in *Map the charger*. Of a value nobody knows, only its shape
and its whole numbers are kept. Look the file through before you share it all the same.

## How the data is updated

Without a password the charger is asked every 10 seconds for the values the entities use. If it
does not answer, all entities are unavailable until it does: an old value is never shown as the
present one. What seldom changes, such as the settings, is read every half minute.

With the charger's password, Home Assistant holds a live connection to it, the one go-e's app uses.
The charger then sends each change by itself, the entities follow at once, and it is asked only once
a minute, for its time, to see that it answers. When that connection is lost, the charger is asked every 10 seconds as above, and the live
connection is made again as soon as the charger takes it. The sensor *Connection* tells which of
the two is in use. A wrong password never stops the entities: the charger is read, and you are
asked for the password.

The live connection is only used when it is fit for it. Each time it is made, what it has is
compared with what the charger answers when asked: if it lacks a value, or its values cannot be
read, the charger is asked every 10 seconds as without a password, *Connection* stays *Polling*,
and the diagnostics tell why. While it is used, the two are compared again every 5 minutes, and
a setting you change is seen to show in it. A value the connection did not send a change of is
asked for every half minute from then on, until the connection is made anew, so a value cannot
stay old for long; everything else still comes live. The diagnostics name such values under
`did_not_send`. A connection that leaves out more than 5 values is not used at all. While a
connection is not used, the charger is asked at the interval only, never for each message it
sends. Setting the charger up never waits for the live connection: it is read first, and followed
from when the connection is there.

The charger itself has only a number for its electricity tariff. The country, the supplier, the
tariff and the unit of the prices come from the list of tariffs go-e publishes for its app. A copy
of that list comes with the integration, so it works without the internet. About once a week
Home Assistant reads go-e's present list from `data.v3.go-e.io`, with nothing about you or your
charger sent along, and keeps it, so it is there after a restart. What is read is only put on top
of what is known: a tariff go-e takes off its list stays known for a charger that is set to it, and is no
longer offered to choose, and an answer that is not the list is
not used. The diagnostics tell when the list was last read.

While a firmware is installed the charger is neither read nor followed, and all entities but the
firmware are unavailable until it runs the new one.

When you set something, the value is sent to the charger and read back, and the entity shows what the
charger then has. If the charger refuses or does not change within 5 seconds, you get an error.

## Known limitations

- A price list of your own and certificates cannot be set: they are longer than what the charger takes in
  a request. Let an automation start and stop the charging by your own prices instead.
- go-e's controller, chargers that only go-e's cloud can reach, and chargers before V3 are not supported.
- go-e does not document the live connection. It is built on what other projects have found, and
  is in use on one real charger, a go-eCharger_V5 with firmware 59.4.
- *Country* and its limit can be seen and not set: go-e's app sets the limits of the grid along with the
  country, and which, go-e does not say. Choose the country in go-e's app.
  They are only there while the charger is followed live.
- Several live connections at once are reported to trouble a charger: go-e's app holds one while it
  is open, and another integration for the same charger may hold one too. If the charger or the app
  misbehaves, take the password away under **Reconfigure**.
- A charger without a password is read, not followed live. A password written for a charger that
  does not ask for one is not stored.
- Installing firmware, Wi-Fi networks, the numbers of cards, the electrician's settings, and the scheduler
  and cards of firmware 60 are made after go-e's
  own lists and what other owners have seen. They have not been tried on a real charger.
- If Home Assistant restarts, or the settings are changed, while a full car is still connected, and the charger waits for its next
  hour, the status is *Waiting for cheaper power* until the charger offers power again.
- When the car stops within a minute after it was offered power, *Done* comes when that minute is
  over.

## Repairs

Home Assistant tells you under Settings > System > Repairs when one of these has lasted 10 minutes, and
takes it away when it is over:

- the charger is followed live and does not answer over HTTP, so it cannot be set
- its clock is more than a minute wrong
- its live connection lacks values and is not used
- the electricity tariff it is set to is no longer in go-e's list

## Troubleshooting

| Problem | What to do |
|---|---|
| "The device answers, but gives no values" | Switch on the local HTTP API v2 in go-e's app. |
| "Nothing answers at this address" | Check the address, and that Home Assistant can reach the charger's network. |
| It worked, and now it gives no values | Turn the charger's power off and on: some firmware stops answering until then. |
| The entities are unavailable now and then | Look at *Signal strength*, and give the charger a fixed address. |
| "The charger does not take this password" | Write the password that is set for the charger in go-e's app, or leave the field empty: the charger is then read every 10 seconds. |
| "The charger answers, but the live connection for instant values could not be made" | Close go-e's app and other integrations for the same charger, and try again. To go on without instant values, leave the password empty, or tick *Remove the stored password* when one is stored. An address alone can be changed without the live connection: leave the password empty. |
| "The charger does not ask for a password" | No password is set on the charger. Leave the field empty, or set a password in go-e's app first. |
| *Connection* says *Polling* although the password is given | The live connection is down, and is made again by itself, or it lacks values or left out many changes, and is not used. If it stays so, download the diagnostics: `not_live_because` tells why. |

For anything else, open an [issue](https://github.com/HairingX/ha_goe_connect/issues) and attach the
diagnostics.

## Removing it

Go to Settings > Devices & services > go-e Connect, choose **Delete** under the three dots, then
remove it in the Marketplace and restart Home Assistant.

## License

MIT, see [LICENSE](LICENSE). This project is not affiliated with go-e.
