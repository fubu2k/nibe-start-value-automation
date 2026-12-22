# NIBE Start Value Automation for Home Assistant

[![Validate](https://github.com/fubu2k/nibe-start-value-automation/actions/workflows/validate.yml/badge.svg)](https://github.com/fubu2k/nibe-start-value-automation/actions/workflows/validate.yml)
[![Release](https://img.shields.io/github/v/release/fubu2k/nibe-start-value-automation)](https://github.com/fubu2k/nibe-start-value-automation/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

A custom integration for NIBE heat pumps with myUplink. It adjusts one setting of the heat pump, the compressor start value (menu 4.9.3), to the outdoor temperature. A ready-made dashboard is included.

In a German Home Assistant, the integration is called "NIBE Startwert-Automatik".

[![Open in the Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fubu2k&repository=nibe-start-value-automation&category=integration)
[![Set up the integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=nibe_gm)

> ⚠️ **Use at your own risk.** This project changes a setting in your heat pump. The default values come from **one** system (VVM 320 E with F2040 outdoor unit and underfloor heating). They are **not** right for every house. There is **no warranty and no liability** (see the [disclaimer](DISCLAIMER.md)). This project is not connected to NIBE or myUplink.

> 🌍 **English and German:** Setup, settings, entities, dashboard and push messages are available in both languages. By default, the integration uses the language of your Home Assistant. You can also choose the language of the dashboard and the push messages yourself ([how to](#language)).

![Overview with simulated values](docs/overview.png)

## In short (no technical knowledge needed)

**What does it do?** A heat pump does not start for every small bit of heat your house needs. It first collects the demand, a bit like a piggy bank. Once enough has been collected, it starts. This integration sets how much it collects: more in mild weather, less when it is cold.

**Why?** Every start puts strain on the heat pump. Fewer but longer runs are easier on it and often save electricity.

**What do I see?** The dashboard has four views:

- **Overview** for everyone at home: a traffic light with a few simple sentences, the on/off switch, a pause and a table that shows how well the heat pump runs compared with guide values from experts.
- **Details** for experts: all readings and evaluations, sorted by topic.
- **History**: charts for the last 24 hours, 30 days and 12 months.
- **Settings**: switch, pause, sliders, check times and the change log.

**What do I have to do?** Usually nothing. If the light is 🟡 or 🔴, the overview tells you why. The heat pump keeps heating in any case, even when the automation is off.

### Words used on this page

| Word | Meaning |
|---|---|
| Degree minutes (DM) | How much heat the house is missing right now. The further below zero, the more is missing. |
| Start value | When the degree minutes fall to this number, the compressor starts. A lower number means fewer starts and longer runs. |
| Compressor | The motor in the heat pump that produces the heat. |
| Additional heat | The electric immersion heater. It helps out when the heat pump is not enough and uses a lot of electricity. |
| Defrost | The outdoor unit melts its own ice. This is normal in cold, damp weather. |
| Supply and return | The water that flows to the heating, and the cooler water that comes back. |
| Performance factor | How many kWh of heat you get from 1 kWh of electricity. Higher is better. |

### Guide values in the overview

| Value | Guide value | Source |
|---|---|---|
| Cold starts per day | up to 12 | Manufacturer information |
| Cold starts per year (projected) | below 5,500 | Fraunhofer ISE: 9 out of 10 systems stay below this |
| Runtime per cold start | Below 10 minutes always ❗ (proven to be harmful). From 1 hour ✅. In cold weather below 45 minutes ❗. In mild weather only ⚠️ below 1 hour, because short runs are hard to avoid then | 10 minutes: EA Technology, BWP. 45 minutes and 1 hour: our own target, adjustable |
| Defrosts per day | for information only, depends on the weather | |
| Longest defrost | below 8 minutes (the F2040 stops after 8:20) | NIBE |
| Defrosts above +7 °C | none | |
| Room temperature | within 1 °C of the temperature you want ✅, more than 2 °C off ❗. You can adjust the wanted temperature, the 1 and 2 °C are fixed. Each extra degree costs about 6 % more heating energy | our own target. Heating energy: German Environment Agency (UBA) |
| Reference room (average of 24 hours) | within 1 °C of the temperature you want for this room ✅, otherwise ⚠️. Does not change the traffic light | our own target |
| Heating curve | 7-day room average within ± 0.5 °C of the temperature you want | |
| Performance factor | only compared with earlier months **at the same outdoor temperature**: down to −5 % ✅, down to −15 % ⚠️, worse ❗ | our own target |
| Margin to the additional heat | smallest value of the day at least 300 DM, below 100 DM ❗ | NIBE: additional heat starts 700 DM below the start value |
| Supply minus return while heating | 5 to 7 K with underfloor heating | BWP, VdZ |
| Water flow while heating | at least 6.7 l/min (400 l/h) | NIBE, VVM 320 installer manual |
| Hot water at the top of the tank (BT7) | at least 38 °C (adjustable) | |
| Legionella protection | at least every 14 days (adjustable) | |
| Additional heat | 0 hours | |

For orientation only, not as a rating: the average performance factor over a year is 3.4 for air source and 4.3 for ground source heat pumps (both Fraunhofer ISE, field test 2025). For ground water, the trade press gives 4.5 to 5.0. A single winter day is always lower. That is why the integration does not compare one day with the yearly average.

**Cold start and warm start:** A cold start means the compressor was standing still and starts again. A warm start comes right after a defrost, or when the heat pump switches between hot water and heating. The heat pump counts both, but only a cold start begins a new run. That is why the runtime per start only uses cold starts, and why the statistics show cold starts, warm starts and defrosts separately. For starts that Home Assistant has already recorded, the integration works out the type afterwards.

You can change the guide values for the runtime under *Configure → Dashboard, language and guide values*.

You choose the type of your heat pump under *Configure → Sources, evaluation and weather forecast*. A slightly warmer home shows up in the table, but it only changes the traffic light if it is far off. After all, that is a matter of taste.

All guide values are for typical houses. Yours can differ without anything being wrong.

## Install

**You need:** Home Assistant 2026.12 or newer, the myUplink integration and myUplink Premium (without Premium, nobody can change values).

**With the Marketplace**

1. Click the button at the top of this page that opens the repository. Or do it by hand: go to *Settings → Marketplace*, choose *Add from link*, enter this address and pick "Integration" as the type:
   `https://github.com/fubu2k/nibe-start-value-automation`
2. For a repository added by link, Home Assistant asks you once to connect to GitHub.
3. Install "NIBE Start Value Automation" and restart Home Assistant.

After that, Home Assistant tells you about updates by itself.

**With HACS, if you still use it:** *HACS → three dots → Custom repositories*, same address, type "Integration".

**By hand:** Copy the folder `custom_components/nibe_gm` to `/config/custom_components/nibe_gm` and restart Home Assistant.

## Set up

1. Turn on the entities of your heat pump in myUplink ([list](#turn-on-the-entities-in-myuplink)).
2. Go to *Settings → Devices & services → Add integration → NIBE Start Value Automation*.
3. The entities are already filled in. The integration recognises them by their myUplink parameter number, so language and your own names do not matter. Anything that is still turned off is listed in the form.
4. Check the stages and thresholds. **Write down your current start value.** The form shows it.
5. After the setup, the automation is **off**. Look at the *Target value* on the dashboard first. Then turn on the switch *Automation*.

### Turn on the entities in myUplink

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

How to do it: go to *Settings → Devices & services → myUplink → Entities* and set the filter to show disabled entities. Open the entity, tap the gear icon and turn on **Enabled**. It appears after about a minute. The names can be slightly different on your system.

## Switch from the old automation or blueprint

This project used to be a blueprint. The integration replaces it, and the blueprint is no longer maintained. An existing automation keeps running until you turn it off. The old files are still available in [version v.1.0.0](https://github.com/fubu2k/nibe-start-value-automation/tree/v.1.0.0).

1. Turn the old automation **off** before you turn on the new one. Otherwise both change the heat pump. If another active automation still uses the start value, the integration warns you under *Repairs*.
2. The setup copies the values of your running automation (the blueprint or the hand-written version it came from): stages, thresholds, hysteresis, check times, lock time, waiting time, the limits for the safety checks and the counter of write commands. The form tells you which automation they come from. Anything that cannot be read safely keeps its default value.
3. The length of the lock is copied, but not a lock that is running right now. If the old automation has just changed something, wait 11 hours before you turn on the new one.
4. Enter your notification under *Configure → Notification*. Use the variables `title` and `message`. The old names `nachricht_titel` and `nachricht_text` still work.
5. If everything runs well for a few days, you can delete the old automation, the helper package and the old dashboard.

## Dashboard

The dashboard has four views:

- **Overview**: traffic light, the reasons for its color, simple sentences, guide values. For everyone at home.
- **Details**: all readings, one row per topic: degree minutes and additional heat, runtime and cold starts, defrosts and warm starts, compressor frequency, heating circuit, temperatures, hot water, efficiency, safety.
- **History**: the last 24 hours, 30 days and 12 months. It shows supply temperature (actual and target) together with the return temperature, compressor frequency, starts by type, defrosts, runtime per cold start, hot water, electricity and outdoor temperature.
- **Settings**: switch, pause and status of the automation, sliders for the temperature zones, check times and lock, weather forecast, change log.

![Details view with simulated values](docs/details.png)

"NIBE heat pump" appears in the sidebar by itself. Cards for entities you did not select are simply left out. If you rename an entity, the dashboard still works.

You cannot edit it directly. To make your own version, run the action `nibe_gm.get_dashboard` in the developer tools and paste the result into a dashboard of your own. You can hide the built-in one under *Configure → Dashboard, language and guide values*.

## Language

Go to *Configure → Dashboard, language and guide values* and choose *Same as Home Assistant*, *Deutsch* or *English*. This sets the language of the dashboard texts, the ratings and the push messages for everyone at home.

Names of entities and the settings forms always follow the language in your own Home Assistant profile. If your Home Assistant uses another language, you get English.

## Check times and lock time

You set the four check times (2 checks, each with one retry) and the lock time in the Settings view under *Check times and lock*. Tap a time to change it. The new time applies at once, without a restart.

**Why does it change the value so rarely?** The heat pump stores the start value permanently in a memory chip (EEPROM). Such chips wear out a little with every write. NIBE does not publish a limit. Common chips last for roughly 100,000 writes. If the chip is worn out, the control board usually has to be replaced. With the default settings, there are at most two changes a day, about 700 a year.

**Tried and tested:** checks at 00:00 and 12:00, each repeated one hour later, and a lock of 11 hours. The lock should be a little shorter than the time between the two checks. Otherwise every second change is skipped.

## Temperature zones with sliders

On the dashboard you set the three start values, the two thresholds and the hysteresis with sliders. The hysteresis is a small buffer that stops the value from jumping back and forth. The tile *Target value* shows the result right away.

- A slider **never writes directly** to the heat pump. The change takes effect at the next check or when you press *Check now*, and only once the lock time is over.
- If you change the start value of the zone that applies right now, this costs one write. So feel free to try things on the slider, but do not change the heat pump every day.
- The sliders limit each other. For example, the start value for mild weather can never be higher than the one for the transition zone.
- The sliders and the form (*Configure → Stages and thresholds*) always show the same values.

## Evaluation per start value

The table on the dashboard shows for each start value: starts per day, runtime per start, average outdoor temperature and the number of days evaluated. On its first start, the integration reads up to 10 days from the history in Home Assistant, if they are still there.

- Only **cold starts for heating** count, and only while it is cold enough to heat. Starts for hot water, after a defrost or when switching are left out, because the start value has no influence on them.
- **Only compare the table for the fair comparison** (*Fair comparison*). In the first table, −150 always runs in cold weather and −300 always in mild weather, so part of the difference comes from the weather. The fair comparison only lists start values that each ran for at least one day in the same temperature range (3 degrees wide).
- For something to appear there, the same range has to run with two start values. For example, move one threshold for one or two weeks.
- You find *Reset evaluation* on the device page of the integration.

### Electricity, performance, room and additional heat (optional)

Under *Configure → Sources, evaluation and weather forecast* you can add more sources. The integration suggests matching entities of your heat pump.

| Source | What for | Example |
|---|---|---|
| Electricity | kWh per day for each start value | a meter in kWh (better) or the power in kW |
| Heat output | performance factor = heat divided by electricity | "Heat capacity (EB101)" |
| Additional heat | minutes and kWh of the immersion heater per day | "Power internal add. heat" |
| Room temperature | comfort check and heating curve hint | "Room temperature (BT50)" or your own sensor |
| Reference room | a second room to keep an eye on, for example the bathroom. Only shown, with its own wanted temperature | your own sensor |
| Hot water charging and top | hot water evaluation and warning | "Hot water charging (BT6)", "Hot water top (BT7)" |
| Legionella protection temperature | temperature of the regular heat-up | "Stop temp. per. increase" |
| Heat pump alarm, number of active alarms | write protection, display and push message | "Alarm", "Alarms" |
| Utility lock | write protection | your own entity |

If you have added the degree minutes, the table also shows the lowest value for each start value. When you add a source, the integration evaluates the last 10 days again, except for the reference room.

**How to read the values**

- A good start value uses **less electricity**, keeps or improves the **performance factor**, keeps the **room temperature** and leaves the **additional heat at zero**. Fewer starts alone are not enough.
- The performance factor is rough. The electricity includes fans and controls, and the heat output is an estimate by the heat pump. It is still good enough to compare start values with each other.
- The electricity also includes hot water. In the fair comparison this evens out over several days.

## Monitoring

### Write protection

The automation writes nothing while

- the heat pump reports an **alarm**,
- there have been no new readings for more than **30 minutes**, even though myUplink says it is connected,
- your **electricity grid operator blocks** the heat pump (only with your own entity for this, see below).

The target value stays visible. The traffic light in the overview shows the reason.

### Push messages

Choose them under *Configure → Monitoring and push messages*. They are sent with the actions you entered under *Notification*, once per event.

| Message | When |
|---|---|
| Heat pump alarm | alarm active for more than 5 minutes, plus a message when it ends |
| No new readings | nothing new for one hour |
| Additional heat outside legionella protection | additional heat on for 15 minutes, but not while the hot water is heated up against legionella |
| Additional heat about to start | degree minutes less than 100 DM above the point where the additional heat starts, for 10 minutes |
| Hot water too cold | top of the tank (BT7) below the minimum for 2 hours |
| Unusual defrost | defrost above +7 °C or up to the time limit, at most every 6 hours |

If you already have your own automation for cold hot water, turn one of the two off. Otherwise you get the message twice.

**Example for a message to your phone.** Enter this under *Configure → Notification*. Replace `my_phone` with the name of your phone in the Home Assistant app:

```yaml
- action: notify.mobile_app_my_phone
  data:
    title: "{{ title }}"
    message: "{{ message }}"
```

### Margin to the additional heat

The additional heat starts when the degree minutes fall a certain amount below the start value of the compressor. The NIBE default is 700 DM (menu 4.9.3). The integration shows this point, the margin right now and the smallest margin of the day. If the smallest margin is below 300 DM, do not lower the start value for cold weather any further. If you changed the 700 DM on your heat pump, enter your number in the settings as well.

### Hot water

With the sensors BT6 (charging) and BT7 (top), the integration shows how often and how long hot water was made each day, how much electricity it used and its share of the total. It also shows when the tank was last hot enough for legionella protection. It reads that temperature from the heat pump if you added the source. Otherwise the value from the settings applies.

### Efficiency over months

- **Electricity per degree day:** Degree days measure how cold a month was (20 °C inside, heating below 15 °C outside, VDI 3807). Dividing the electricity by them makes months with different weather comparable. Lower is better. Only complete days count.
- **Performance factor per month**, separate for heating and hot water, plus a table by outdoor temperature (in steps of 3 degrees). This is an **estimate to show trends**. Only the current month is rated, against earlier months in the same temperature range.
- On its first start, the integration fills the tables with the last 10 days from the history. After that it keeps days for a little over a year and months for two years.

### Heating curve

If you added a room temperature, the integration compares the 7-day average with the temperature you want. If it is half a degree or more too warm, it suggests to check lowering the heating curve by 1. If it is too cold, it suggests raising it by 1 (menu 1.30.1). The integration never changes the heating curve itself.

### Reference room

You can add the sensor of a second room, for example the bathroom. It has its own wanted temperature, because a bathroom is usually warmer than the rest of the house. The overview compares the average of the last 24 hours with it. If only this room is too warm or too cold, adjust its thermostat first. If the room is too cold although the thermostat is fully open, check the water flow for this room at the heating manifold. The value appears once there are 12 hours of readings, with the history of Home Assistant usually at once. The heating curve affects the whole house, so its hint only uses the room temperature above.

### Change log

The last 100 writes with time, old and new start value, outdoor temperature, whether the forecast decided, and the result. The Settings view shows the last 30.

### Utility lock

In some countries the grid operator may switch heat pumps off for a while. myUplink has values that look like this (for example "Blocked compressors"), but their meaning is not documented. So the integration does **not detect this by itself**. If you have a signal for it, for example a contact on the ripple control receiver as a `binary_sensor`, enter it as *Utility lock* in the sources.

### Left out on purpose

Raw pressure and refrigerant values, Smart Price Adaption and noise measurement. Raw values without context do not help with the settings, and the other two have nothing to do with the start value.

## Pause

Choose 1, 3, 7, 14 or 30 days. The automation writes nothing until the pause ends, then it carries on by itself. *No pause* ends it at once. The pause survives a restart.

## Weather forecast (optional)

1. Go to *Configure → Sources, evaluation and weather forecast* and choose a weather entity with an hourly forecast.
2. Turn on *Use forecast* on the dashboard. The switch is off at first.

How it works: only the **change** that is forecast for the next 12 hours counts (adjustable from 6 to 24). It is added to the reading of your own outdoor sensor. So it does not matter if the weather station always shows 1 degree less than your sensor.

- The colder value decides: the 6-hour average or the forecast. The forecast can only bring a colder zone forward, never delay it.
- Still at most one stage per change (exception below). The lock time and all checks still apply.
- If the forecast is missing or older than 3 hours, the 6-hour average decides alone.
- The dashboard shows which value decides right now (*Decided by*). The push message says so too.

## How the integration works

It looks at the average outdoor temperature of the last 6 hours:

| Outdoor temperature (6-hour average) | Start value (default) |
|---|---|
| above 5 °C | −300 |
| 2 to 5 °C | −220 |
| below 2 °C | −150 |

**Built-in safety:**

- It only works **while it is cold enough to heat**. If it is warmer than the heating stop of the heat pump, it does nothing.
- A small **buffer** at the thresholds (0.75 degrees) prevents jumping back and forth. Each change moves at most **one stage**. Only exception: if the current value is not one of your three stages, it goes straight to the matching one.
- It writes **only when something really has to change**. With the default settings, there are at least 11 hours between two writes. Every write is counted.
- It **never** writes during hot water, during a defrost or while the compressor is starting. It also does not write if the heat pump is offline or the readings do not make sense.
- After writing, it waits until the heat pump confirms the new value.
- It **never** touches the running degree minutes.

> **Note for the first start:** If your current start value does not match any of the three stages, the automation writes the matching stage at the first check.

More details:

- The lock time is saved **before** writing. Even a crash does not cause a second write.
- The supply temperature may be at most 5 K away from its target while the compressor runs. The 6-hour average may be at most 6 K away from the NIBE average. Otherwise nothing is written.
- The 6-hour average needs at least **3 hours of real readings**. After a longer outage, nothing is written.
- It only writes values that the heat pump allows (minimum and maximum of the number entity).
- *Check now* runs **all** checks. This is different from running the actions of an automation by hand.
- After two errors in a row, the automation turns itself off and also reports it under *Repairs*.

The **Status** sensor shows what is stopping a write right now, for example "Heating water, will try later" or "Waiting for the next allowed change".

**Good to know**

- On its first start, the integration reads averages, runtimes and starts from the history in Home Assistant. It also works out the **type** of each start (cold, after defrost, switch).
- The averages per day and the cold starts per year appear once there is data for at least one day.
- *Degree minutes long-term* keeps the degree minutes permanently. The myUplink sensor cannot do that.

## Supported heat pumps and limits

- **Tested with one system:** VVM 320 E with the outdoor unit F2040 and underfloor heating. Other NIBE heat pumps should work if myUplink shows the entities from the [list](#turn-on-the-entities-in-myuplink). They are not tested. Please report what you find.
- **myUplink Premium is needed.** Without it, nobody can change values, and the start value stays as it is.
- **Everything goes through the myUplink cloud.** Readings arrive about once a minute. If myUplink or your internet connection is down, the integration writes nothing and waits.
- **One heat pump per Home Assistant.** The integration can be set up once.
- **German and English only.** Other languages get English.
- The integration does not detect a block by the grid operator by itself ([utility lock](#utility-lock)).

## Troubleshooting

| What you see | What to do |
|---|---|
| The setup form does not find an entity | It is still turned off in myUplink. Turn it on ([how to](#turn-on-the-entities-in-myuplink)), wait a minute and open the form again. |
| Nothing is written | Look at the sensor *Status*. It names the reason, for example hot water, defrost, lock time or old readings. Most reasons end by themselves. Is the switch *Automation* on, and is no pause active? |
| Status stays at "Heat pump offline" or "Readings outdated, no change" | Check in the myUplink app whether the heat pump is online. Then reload the myUplink integration under *Devices & services*. |
| The automation turned itself off | The heat pump did not confirm a new value several times in a row. Home Assistant shows this under *Settings → Repairs*. Check the start value in myUplink or on the display, then turn the switch *Automation* on again. |
| *Repairs* warns about a second automation | Another automation also uses the start value. Turn it off. Only one may write. |
| No push messages arrive | Run your actions under *Configure → Notification* once by hand in the developer tools. Check which messages are selected under *Configure → Monitoring and push messages*. |
| The dashboard is missing in the sidebar | Turn on *Show dashboard in the sidebar* under *Configure → Dashboard, language and guide values*. |
| A chart or a card is missing | Its source entity is not selected. Add it under *Configure* or through *Reconfigure*. |

**More details for a bug report:** open the integration under *Devices & services*, choose *Enable debug logging*, wait until the problem shows up again and turn it off. Home Assistant then offers the log as a download. When the heat pump goes offline and when it is back, the log gets one line each.

## Network and security

The integration opens no connections of its own and knows no passwords. It reads states in Home Assistant, calls `number.set_value` and sends push messages only through the actions you enter yourself. Only myUplink talks to the cloud. You do not need extra firewall rules.

## Undo and remove

1. Turn off the switch *Automation*.
2. Set the start value (menu 4.9.3) back to the number you wrote down. You can do this on the heat pump display or with the number entity.
3. To remove the integration, delete it under *Devices & services* and then in the Marketplace.

## Help and license

Please report bugs and ideas as an [issue](https://github.com/fubu2k/nibe-start-value-automation/issues), in English or German. It helps to attach the diagnostics file, which you can download from the integration under *Devices & services*. The [changelog](CHANGELOG.md) lists what has changed. Please report security problems privately, see the [security policy](SECURITY.md).

The code is under the [MIT license](LICENSE). Please also read the [disclaimer](DISCLAIMER.md).
