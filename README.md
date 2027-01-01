# NIBE Start Value Automation for Home Assistant

[![Validate](https://github.com/fubu2k/nibe-start-value-automation/actions/workflows/validate.yml/badge.svg)](https://github.com/fubu2k/nibe-start-value-automation/actions/workflows/validate.yml)
[![Release](https://img.shields.io/github/v/release/fubu2k/nibe-start-value-automation)](https://github.com/fubu2k/nibe-start-value-automation/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

A custom integration for NIBE heat pumps with myUplink or, new, a [local connection](docs/guide.md#local-connection-modbus-or-nibegw) (Modbus, NibeGW). It adjusts one setting of the heat pump, the compressor start value (menu 4.9.3, on the S series 7.1.10.3), to the outdoor temperature. A ready-made dashboard is included.

In a German Home Assistant, the integration is called "NIBE Startwert-Automatik". There is also a [page with pictures in German](docs/bilder.md).

[![Open in the Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fubu2k&repository=nibe-start-value-automation&category=integration)
[![Set up the integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=nibe_gm)

> ⚠️ **Use at your own risk.** This project changes a setting in your heat pump. The default values come from **one** system (VVM 320 E with F2040 outdoor unit and underfloor heating). They are **not** right for every house. There is **no warranty and no liability** (see the [disclaimer](DISCLAIMER.md)). This project is not connected to NIBE or myUplink.

> 🌍 **English and German:** Setup, settings, entities, dashboard and push messages are available in both languages. By default, the integration uses the language of your Home Assistant. You can also choose the language of the dashboard and the push messages yourself ([how to](docs/guide.md#language)).

![The overview with sample values](docs/overview.png)

*All pictures on this page show made-up sample values.*

## What does it do?

A heat pump does not start for every small bit of heat your house needs. It works out how warm the heating water should be. If the water is colder, it collects minus points every minute, a bit like coins in a piggy bank. Once there are enough, it starts.

This integration sets **how many points it takes**: more in mild weather, fewer when it is cold.

**Why?** Every start puts strain on the heat pump. Fewer but longer runs are easier on it and often save electricity.

**Can your heat pump also cool?** Then the integration shows how well that works and gives you hints ([more](#11-cooling-is-the-heat-pump-cooling-optional)). For cooling it only reads.

**What do I have to do?** Usually nothing. The heat pump keeps heating in any case, even when the automation is off.

## The functions in pictures

### 1. The traffic light: is everything fine?

![Traffic light with a short text](docs/traffic-light.png)

- 🟢 Everything is fine.
- 🟡 Have a look when you have time.
- 🔴 Please take care of it soon.

The colored card at the top of the overview is the traffic light. While the compressor runs, the fan in it turns. A tap on one of its values opens the history of that value.

Below the title you read what is off and what you can do about it. The table below it compares the most important values of your heat pump with [guide values from experts](docs/guide.md#guide-values-in-the-overview). Everything that is off appears there too. You find all values on the page *Details*.

**If the heat pump reports an alarm,** a list appears below the card: what the alarm means, what you can check yourself, where you find it (for example the pressure gauge) and when to call the service ([more](docs/guide.md#help-for-an-alarm)).

![What you can check during an alarm](docs/alarm.png)

### 2. Temperature zones: which start value for which weather?

![Sliders for the temperature zones](docs/zones.png)

You set three zones with sliders: **mild**, **transition** and **cold**. Each has its own start value. The number says how long the heat pump waits before it starts. −300 means it waits long, −150 means it starts sooner.

The **buffer** keeps the automation from switching back and forth all the time when the temperature is right at a threshold.

Moving a slider does not change anything on the heat pump right away. The automation sets the new value within the next hours.

Below the sliders you see how long a run will roughly take with each value, and at which point the electric heater would start.

The start value only decides when a run for heating begins. That is why the overview rates the runs for heating. The page *Details* also shows how many starts are only for hot water and how long those runs take. The start value has no influence on them.

**Not sure which value is better?** Let two values take turns, one week each. Your normal value goes first, and the comparison waits by itself until the weather fits. It ends by itself and tells you the result ([how it works](docs/guide.md#compare-two-start-values)).

![Comparison of two start values](docs/compare-values.png)

### 3. On, off, pause

![Switch, pause and check now](docs/automation.png)

- **Automation** turns everything on or off.
- **Pause the automation** stops it for 1 to 30 days, for example while a technician is there. Then it carries on by itself.
- **Check now** sets a better fitting start value right away, if all safety checks allow it.
- **Writes in total (EEPROM)** counts how often a value was written to the heat pump, also by you, for example in the app, or by another system. The tile next to it, **Writes in 24 h (EEPROM)**, shows the last 24 hours. If there were two already, the automation writes nothing.

### 4. When does it change something?

![Next change, last change and lock](docs/check-times.png)

The automation follows the weather all the time. If another start value has fitted better for 6 hours, it sets that value. This rarely happens, and that is on purpose: the heat pump keeps the value in a memory that wears out a little with every write. NIBE does not publish a limit. The **lock** makes sure that enough time passes between two writes.

**What was changed, and by whom?** The change log at the end of the page *Settings* lists every change: the start value, the sliders and switches of this integration, and the other settings of the heat pump, for example the ventilation. It also notices what you change in the app or on the display ([how it works](docs/guide.md#change-log)).

![Change log with time, change and who made it](docs/change-log.png)

### 5. Reference temperatures: is it warm enough?

![Sliders for the reference temperatures](docs/rooms.png)

Say how warm you want it. The overview then tells you whether it is too warm or too cool. This is only a comparison, the heat pump does not change because of it.

A new setup uses the room sensor of your heat pump (BT50) by itself if it is turned on in myUplink. You can also choose another sensor.

**Reference room (optional):** Choose the room that should be the warmest and that gets too cool first when all valves are fully open. Often this is the bathroom. If it is warm enough there, it is usually warm enough in the other rooms too. The room is only shown and does not change anything on the heat pump. It is not the room that happens to be the warmest right now. Sun, a stove or many devices distort the reading. You set its reference temperature with its own slider. If the room is too cool, the overview tells you [what to do step by step](docs/guide.md#reference-room).

### 6. History: what did the heat pump do?

![Charts that show how calmly the heat pump runs](docs/history.png)

The page answers four questions. With the buttons at the top you choose the time span: the last 24 hours, 7 days, 30 days or 12 months. *Key charts* shows the most important chart for each question, *All charts* shows the others too.

- **Is it warm enough?** Rooms, outdoor temperature and hot water.
- **Does it run calmly?** The compressor together with the outdoor temperature, so you see whether it only works harder when it gets colder. For 24 hours and 7 days, a few wide blocks are good, many narrow ones are not. For 30 days and 12 months, you see how many hours it ran. *All charts* adds the starts, the runtime and the defrosts.
- **How much electricity does it need?** Total, the part for hot water, the additional heat (an electric heater that should almost never run) and the performance factor.
- **Does the heat flow well?** Supply and return, their difference, the water flow and the heating pump.

A few simple sentences below each question say what is normal.

![Electricity per month with the part for hot water](docs/history-electricity.png)

### 7. Comparison: which start value is best for my house?

![Tables per start value](docs/compare.png)

The tables show for each start value how often the heat pump starts, how long it runs and how much electricity it needs. Only look at the **fair comparison** in the second row (on a phone further down): there, the values ran in the same weather.

### 8. Weather forecast: react before it gets cold

![Tiles for the weather forecast](docs/forecast.png)

If it is about to get cold, the automation can react earlier. This is optional: choose a weather service, then turn on *Use forecast*. *Decided by* shows what counts right now ([how it works](docs/guide.md#weather-forecast-optional)).

### 9. Push messages: only when something is wrong

![Choice of the push messages](docs/push-messages.png)

You choose what you want to hear about, for example an alarm, hot water that is too cold or the electric heater running ([when each message is sent](docs/guide.md#push-messages)). Some messages need their sensor, for example the alarm or the hot water temperature. You choose it under *Sources, evaluation and weather forecast*. The message for an alarm also says what you can check yourself.

### 10. Details: every reading for experts

![Details with all readings](docs/details.png)

At the top, a table compares all values with their guide values. *Electricity today so far* stands next to what a whole day used in similar weather. The margin to the additional heat uses the value from your heat pump if myUplink offers it. Further down, the table *Electricity per month* shows what your meter counted in the last months, also from before the setup. Below that, every reading sorted by topic, with a short explanation below each one: additional heat, runtime and starts, defrosts, compressor, heating circuit, temperatures, hot water, comparison and safety.

The table *Heating water by outdoor temperature* shows supply, return, their difference and the water flow in the weather they belong to. So you can see whether enough water flows on cold days too:

![Table with supply, return, difference and water flow by outdoor temperature](docs/heating-water.png)

### 11. Cooling: is the heat pump cooling? (optional)

*New in version 1.17.0.*

![The sensors for cooling](docs/cooling-sensors.png)

Some NIBE heat pumps can also cool through the underfloor heating. If yours does, the integration notices it. It only reads for this. It changes nothing on the heat pump.

- **Cooling running** is on while the heat pump cools.
- **Cooling season** is on while it is warm enough for cooling, or while the heat pump cooled in the last 24 hours.
- **View** lets you choose *Auto*, *Heating* or *Cooling*. **Cooling view active** shows which one applies right now.

**The dashboard follows the season.** In the cooling season, the page *History* shows charts for cooling instead of heating. The four questions stay the same: Is it cool enough? Does it run calmly? How much electricity does it need? Does the cold flow well? After the season, the charts for heating come back by themselves.

![Charts for cooling: frequency, degree minutes, starts and stops at the limit](docs/cooling-history.png)

With *View* on the page *Settings* you can switch by hand:

![The selection of the view on the Settings page](docs/cooling-view.png)

**Figures for cooling.** In the cooling view, the overview shows the most important ones next to their targets:

![Figures for cooling with their targets on the overview](docs/cooling-figures.png)

While the heat pump cools, the integration counts:

- **Cooling starts** and the **runtime per cooling start**, today and over 7 days. Cooling starts no longer count as cold starts.
- **Stops at the limit**: cooling runs that end because the water to the floor got too cold. Many of them mean that the heat pump cools in short bursts.
- **Spread, water flow and compressor frequency** while cooling.
- **Cooling energy, cooling electricity** and the **cooling performance factor** over 7 days. Electricity for cooling no longer counts as heating electricity.
- **Cooling degree days**: how much cooling a day needed.
- **Dew point** (optional): with a humidity and a temperature sensor from one room, you see how far the water to the floor is above the dew point. Below 2 K the floor can get damp. A push message can warn you.

You find all of them on the page *Details* under *Cooling*:

![Every reading for cooling on the Details page](docs/cooling-details.png)

Our own targets are 60 minutes per cooling run and at most 10 cooling starts per day. You can change both ([details and sources](docs/guide.md#figures-for-cooling)).

**Hints in simple words.** If something is off, the overview says what is wrong, what you can change and in which menu of the heat pump:

![Hints for cooling with the menu numbers](docs/cooling-hints.png)

The hints about the runs only appear after 10 cooling runs within 7 days. If everything is fine, nothing is shown ([thresholds and sources](docs/guide.md#hints-for-cooling)).

**When should it cool?** Below the charts, a card suggests times for the cooling schedule of your heat pump: two short periods with two pauses. During a pause, the floor takes up heat again, so the next run can last longer.

![The recommended cooling schedule with its times and pauses](docs/cooling-schedule.png)

You enter the pauses on the display yourself (menu 1.3.2, on the S series 6.2). The integration writes and switches nothing. The first suggestion is our own. After at least 7 days with cooling, your readings can change it, and one sentence says why ([how it works](docs/guide.md#recommended-cooling-schedule)).

This starts by itself as soon as the entity for *Start cooling* (number 47374) is turned on in myUplink. Without it, nothing new appears. You can change this under *Cooling* in the settings ([how it works](docs/guide.md#cooling-optional)):

![The form for cooling in the settings](docs/cooling.png)

## Is it safe for my heat pump?

- It changes **one single value** and never touches anything else.
- It never writes if there were already **two writes within 24 hours**. What you change in the app yourself counts too. By itself, it only writes if another value has fitted better for 6 hours. *Check now* skips these 6 hours, but no other check.
- The start value never gets **closer to zero than −60**, the factory setting of NIBE. That would only lead to more starts.
- It writes **nothing** while hot water is being made, during a defrost, in the first 30 minutes after the compressor stopped or when readings are missing.
- It writes nothing if the **electric heater** could start because of the new value. For this it needs the degree minutes.
- It also writes nothing during an **alarm** if you chose the alarm sensor of your heat pump under *Sources, evaluation and weather forecast*. We recommend that. If that sensor is unavailable, nothing is written either.
- It writes nothing if Home Assistant cannot save the lock time, for example because the disk is full.
- After two errors in a row it turns itself off and tells you.
- For **cooling** it only reads. It writes nothing and switches nothing.

You find all safety checks in the [in-depth guide](docs/guide.md#how-the-integration-works).

## Install

**You need:** Home Assistant 2026.12.2 or newer, the myUplink integration and myUplink Premium (without Premium, nobody can change values). Or a [local connection](docs/guide.md#local-connection-modbus-or-nibegw) instead of myUplink.

**With the Marketplace**

1. Click the button at the top of this page that opens the repository. Or do it by hand: go to *Settings → Marketplace*, choose *Add from link*, enter this address and pick "Integration" as the type:
   `https://github.com/fubu2k/nibe-start-value-automation`
2. For a repository added by link, Home Assistant asks you once to connect to GitHub.
3. Install "NIBE Start Value Automation" and restart Home Assistant.

After that, Home Assistant tells you about updates by itself.

**With HACS, if you still use it:** *HACS → three dots → Custom repositories*, same address, type "Integration".

**By hand:** Copy the folder `custom_components/nibe_gm` to `/config/custom_components/nibe_gm` and restart Home Assistant.

## Set up

1. Turn on the entities of your heat pump in myUplink (list below). With a local connection, do it in the integration *Nibe Heat Pump* ([how to](docs/guide.md#local-connection-modbus-or-nibegw)).
2. Go to *Settings → Devices & services → Add integration → NIBE Start Value Automation*.
3. Your heat pump is recognised by itself, the fields are already filled in. Language and your own names do not matter. Anything that is still turned off is listed in the form.
4. **Write down your current start value.** The form shows it. Then check the zones.
5. After the setup, the automation is **off**. Look at the *Target for the start value* on the dashboard first. Then turn on the switch *Automation*.

Did you use the old blueprint or your own automation before? Read [how to switch](docs/guide.md#switch-from-the-old-automation-or-blueprint) first.

<details>
<summary><b>Which entities do I have to turn on in myUplink?</b></summary>

myUplink creates a lot of entities, and most of them are off. You need these:

| What for | Name (usually) |
|---|---|
| Compressor start value (number) | `…start_compressor` |
| Heating stop (number) | `…stop_heating` |
| Outdoor temperature now | `…outdoor_temperature` |
| Outdoor temperature, NIBE average (BT1) | `…average_outdoor_temp_bt1` |
| Connection | `…connectivity` (binary_sensor, in German `…konnektivitat`) |
| Priority (what the heat pump is doing right now) | `…priority` |
| Compressor status | `…status_compressor_eb101` |
| Defrost | `…defrosting_eb101_ep14` |
| Supply temperature (BT2) | `…supply_line_bt2` |
| Calculated supply temperature, heating circuit 1 | `…calculated_supply_climate_system_1` |
| *Optional, for dashboard and evaluation:* degree minutes | `…degree_minutes` |
| *Optional:* compressor frequency, current and requested | `…current_compressor_frequency_eb101`, `…requested_compressor_freq_eb101` |
| *Optional:* number of starts | `…number_of_starts` |
| *Optional:* return temperature (BT3), for supply minus return while heating and cooling | parameter 40012 |
| *Optional:* water flow | parameter 40072 |
| *Optional:* pump speed (GP1) | parameter 44396 |
| *Optional:* room temperature (BT50) | `…room_temperature_bt50` |

**If your heat pump can cool,** turn these on as well. The number is at the end of the unique ID in myUplink. Only the first one is needed, each of the others adds something:

| What for | Name (usually) | Number |
|---|---|---|
| Start cooling (number). Turns the evaluation of cooling on | `…start_cooling` | 47374 |
| Calculated supply temperature for cooling: line in the chart, hint about the cooling curve | `…calculated_cooling_supply_climate_system_1` | 44270 |
| Start active cooling (number): line in the chart of the degree minutes | `…start_active_cooling` | 47343 |
| Cooling energy, compressor only: cooling energy and performance factor | `…cooling_compressor_only` | 44302 |
| Operating hours of cooling | `…of_which_cooling` | 40737 |

How to do it: go to *Settings → Devices & services → myUplink → Entities* and set the filter to show disabled entities. Open the entity, tap the gear icon and turn on **Enabled**. It appears after about a minute. The names can be slightly different on your system.

</details>

## Change settings and choose sensors

The sliders and times are on the dashboard under *Settings*. Everything else is in the settings of Home Assistant:

**1.** Go to *Settings → Devices & services → NIBE Start Value Automation* and click the **gear icon**.

![The gear icon opens the settings](docs/open-settings.png)

**2.** Choose what you want to change.

![Menu with all settings](docs/settings-menu.png)

| You want to | Choose |
|---|---|
| choose a room sensor, the electricity meter or the weather | Sources, evaluation and weather forecast |
| turn push messages on or off | Monitoring and push messages |
| say where push messages go | Notification |
| turn the evaluation of cooling on or off, choose its sources | Cooling |
| change the targets for cooling, choose the sensors for the dew point | Cooling |
| choose a sensor for solar surplus, cool at night | Cooling |
| change the language of the dashboard | Dashboard, language and guide values |
| choose the menus of your heat pump: VVM, SMO and F series, or S series | Dashboard, language and guide values |
| enter the minimum water flow of your outdoor unit ([values](docs/guide.md#supply-minus-return-and-the-water-flow)) | Dashboard, language and guide values |
| change from which temperature on defrosts count as rare ([why](docs/guide.md#defrosts-in-mild-weather)) | Dashboard, language and guide values |

**Example:** the sensors for the house and for the reference room are under *Sources, evaluation and weather forecast*:

![Fields for the room sensors](docs/choose-sensors.png)

### Where is it on the display?

NIBE uses two different menus: one for the VVM, SMO and F series, and one for the S series (e.g. VVM S320, SMO S40, S1255). The dashboard names the menus of your heat pump. At the bottom of the page *Settings*, a table shows the most important ones with their options:

![Table with the menus of the heat pump and their options](docs/menus.png)

The integration recognizes the series by itself if it can. If not, it shows both, and you can [choose yours](docs/guide.md#menus-of-your-heat-pump). It only ever changes the start value of the compressor.

## Supported heat pumps and limits

- **Tested with one system:** VVM 320 E with the outdoor unit F2040 and underfloor heating. Other NIBE heat pumps, also with a VVM, an SMO or of the S series, should work if myUplink shows the entities from the [list](#set-up). They are not tested. Please report what you find.
- **With myUplink, Premium is needed.** Without it, nobody can change values, and the start value stays as it is.
- **A local connection is new and not tested on a real heat pump** ([what works](docs/guide.md#local-connection-modbus-or-nibegw)).
- **With myUplink, everything goes through its cloud.** Readings arrive about once a minute. If myUplink or your internet connection is down, the integration writes nothing and waits. The heat pump keeps heating ([what to do if it takes longer](docs/guide.md#if-myuplink-is-gone-for-a-long-time)).
- **One heat pump per Home Assistant.** The integration can be set up once.
- **German and English only.** Other languages get English.
- The integration does not detect a block by the grid operator by itself ([utility lock](docs/guide.md#utility-lock)).

## Troubleshooting

| What you see | What to do |
|---|---|
| The setup form does not find an entity | It is still turned off in myUplink. Turn it on ([list](#set-up)), wait a minute and open the form again. |
| Nothing is written | Look at the sensor *Status*. It names the reason, for example hot water, defrost, lock time or old readings. Most reasons end by themselves. Is the switch *Automation* on, and is no pause active? |
| Status stays at "Heat pump offline" or "Readings outdated, no change" | Check in the myUplink app whether the heat pump is online. Then reload the myUplink integration under *Devices & services*. |
| Status stays at "Outdoor sensor reports nothing, no change" | You use an outdoor sensor of your own, and it has been silent for more than 3 hours. Check its battery and its connection. If both are fine, it probably only reports changes: see [Outdoor sensor](docs/guide.md#outdoor-sensor). |
| The traffic light says the lock time could not be saved | Home Assistant cannot write its files. Check the free disk space and the log. Nothing was sent to the heat pump. |
| The automation turned itself off | The heat pump did not confirm a new value several times in a row. Home Assistant shows this under *Settings → Repairs*. Check the start value in myUplink or on the display, then turn the switch *Automation* on again. |
| A message says that myUplink refused the command | Check in the myUplink app whether Premium is still active and whether you can change the start value there. |
| Status stays at "2 writes in 24 hours already, waiting" | Somebody changed the start value from outside, or the automation has written twice. It goes on by itself. |
| *Repairs* warns about a second automation | Another automation also uses the start value. Turn it off. Only one may write. |
| *Repairs* says the start value was changed from outside | If you changed it yourself, everything is fine. Otherwise a script or another system writes too. Turn it off. |
| *Repairs* says a source is missing | A sensor you selected is turned off or no longer exists. Turn it on again. If you do not need it, choose another one or clear its field. |
| *Repairs* says a source for cooling is missing | The named entity is turned off in myUplink or no longer exists. Turn it on under *Devices & services → myUplink → Entities*. If you do not need it, clear its field under *Configure → Cooling*. |
| *Repairs* says a sensor for the dew point is missing | The humidity or temperature sensor you chose is turned off or no longer exists. Turn it on again, choose another one under *Configure → Cooling*, or clear both fields. |
| No push messages arrive | Run your actions under *Configure → Notification* once by hand in the developer tools. Check which messages are selected under *Configure → Monitoring and push messages*. |
| The dashboard is missing in the sidebar | Turn on *Show dashboard in the sidebar* under *Configure → Dashboard, language and guide values*. |
| The top of the overview shows an error after an update | Your browser still has the old card. Reload the page once. In the app: close it and open it again. |
| A chart or a card is missing | Its source entity is not selected. Add it under *Configure* or through *Reconfigure*. Some charts need a second source or a sensor with long-term statistics ([which ones](docs/guide.md#the-history-page)). |

**More details for a bug report:** open the integration under *Devices & services*, choose *Enable debug logging*, wait until the problem shows up again and turn it off. Home Assistant then offers the log as a download. When the heat pump goes offline and when it is back, the log gets one line each.

## Words used here

| Word | Meaning |
|---|---|
| Degree minutes (DM) | The heat pump works out how warm the heating water should be. If the water is colder, it counts minus points every minute, the degree minutes. If it is warmer, the count goes back toward zero. At the start value, the compressor starts. |
| Start value | When the degree minutes fall to this number, the compressor starts. A lower number means fewer starts and longer runs. |
| Compressor | The motor in the heat pump that produces the heat. |
| Additional heat | The electric immersion heater. It helps out when the heat pump is not enough and uses a lot of electricity. |
| Defrost | The outdoor unit melts its own ice. This is normal in damp weather, even at 6 to 10 °C ([more](docs/guide.md#defrosts-in-mild-weather)). |
| Supply and return | The water that flows to the heating, and the cooler water that comes back. While cooling it is the other way round: the water that comes back is warmer. |
| Performance factor | How much heat you get from 1 kWh of electricity. 4 means: 4 kWh of heat from 1 kWh of electricity. Higher is better. |

## Undo and remove

1. Turn off the switch *Automation*.
2. Set the start value (menu 4.9.3, on the S series 7.1.10.3) back to the number you wrote down. You can do this on the heat pump display or with the number entity.
3. To remove the integration, delete it under *Devices & services* and then in the Marketplace. A small file stays, so that the lock and the counter of writes are not lost if you set it up again ([details](docs/guide.md#write-protection)).

## Help and license

All technical details are in the [in-depth guide](docs/guide.md).

The integration follows the rules of the [Home Assistant Quality Scale](https://www.home-assistant.io/docs/quality_scale/). Home Assistant only grades its own built-in integrations, so this is not an official grade. Our own checklist is in [`quality_scale.yaml`](custom_components/nibe_gm/quality_scale.yaml).

Please report bugs and ideas as an [issue](https://github.com/fubu2k/nibe-start-value-automation/issues), in English or German. It helps to attach the diagnostics file, which you can download from the integration under *Devices & services*. The [changelog](CHANGELOG.md) lists what has changed. Please report security problems privately, see the [security policy](SECURITY.md).

The code is under the [MIT license](LICENSE). Please also read the [disclaimer](DISCLAIMER.md).
