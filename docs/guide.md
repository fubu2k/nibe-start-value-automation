# In-depth guide

This page is for everyone who wants to know exactly how it works. For a simple start with pictures, see the [README](../README.md).

*Configure* always means: *Settings → Devices & services → NIBE Start Value Automation → gear icon*.

- [How the integration works](#how-the-integration-works)
- [Guide values in the overview](#guide-values-in-the-overview)
- [The History page](#the-history-page)
- [Temperature zones with sliders](#temperature-zones-with-sliders)
- [When it changes something](#when-it-changes-something)
- [Pause](#pause) and [weather forecast](#weather-forecast-optional)
- [Evaluation per start value](#evaluation-per-start-value)
- [Cooling](#cooling-optional): [figures](#figures-for-cooling), [hints](#hints-for-cooling), [recommended schedule](#recommended-cooling-schedule) and [dashboard](#cooling-on-the-dashboard)
- [Monitoring and push messages](#monitoring), [help for an alarm](#help-for-an-alarm)
- [If myUplink is gone for a long time](#if-myuplink-is-gone-for-a-long-time)
- [Local connection (Modbus or NibeGW)](#local-connection-modbus-or-nibegw)
- [Switch from the old automation or blueprint](#switch-from-the-old-automation-or-blueprint)
- [Language](#language) and [your own version of the dashboard](#your-own-version-of-the-dashboard)
- [Network and security](#network-and-security)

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
- It writes **only when something really has to change**. There are at least 12 hours between two writes. Every write is counted.
- It **never** writes during hot water, during a defrost or while the compressor is starting. It also does not write if the heat pump is offline or the readings do not make sense.
- After writing, it waits until the heat pump confirms the new value.
- It **never** touches the running degree minutes. These are the minus points the heat pump counts while the heating water is too cold.

> **Note for the first start:** If your current start value does not match any of the three stages, the automation writes the matching stage after 6 hours, or when you press *Check now*.

More details:

- The lock time is saved **before** writing. Even a crash does not cause a second write.
- The supply temperature (the water that flows to the heating) may be at most 5 K (degrees) away from its target while the compressor runs. The 6-hour average has to be less than 6 K away from the NIBE average. Otherwise nothing is written.
- The lock is saved before the write, and that takes a moment. **Right before the command, all checks run once more.** If a defrost or hot water has begun in between, nothing is sent and nothing is counted.
- Readings are old if the heat pump has reported nothing for 30 minutes. Only sources of the same integration as the start value count for this. An outdoor sensor of another integration cannot hide a stuck myUplink.
- Readings can also stand still while myUplink goes on reporting them. If outdoor temperature, supply temperature and degree minutes have not changed for more than 3 hours, nothing is written. This needs the degree minutes as a source. The outdoor temperature of that time does not count for the 6-hour average either, so *Check now* does not use it once the readings move again. The traffic light tells you, there is no push message. A restart of Home Assistant does not start the 3 hours again. The 3 hours are our own value: on the reference system, the longest time without any change was 1 hour 40 minutes in ten winter days.
- Temperatures that Home Assistant reports in °F are converted to °C, and a water flow in m³/h, l/h or gal/min to l/min.
- The 6-hour average needs at least **3 hours of real readings**. After a longer outage, nothing is written. If the heat pump is offline for more than 5 minutes, or myUplink reports nothing new for 30 minutes, its last values no longer count as readings (both are our own values).
- If you use an **outdoor sensor of its own** (not the one of the heat pump), nothing is written once it has reported nothing for **3 hours** (our own value). After a restart of Home Assistant, the 3 hours begin again. Some sensors only report changes and look silent in steady weather, see [Outdoor sensor](#outdoor-sensor).
- The **running degree minutes** cannot be selected as start value. They must never be written. An entity that allows values above zero is refused as well, unless its number in myUplink shows that it is the start value.
- It only writes values that the heat pump allows (minimum, maximum and step of the number entity). The sliders only take steps of 10 DM, also from a script.
- *Check now* runs **all** checks. This is different from running the actions of an automation by hand.
- After two errors in a row, the automation turns itself off and also reports it under *Repairs*. If the heat pump reports the new value up to 6 hours after the waiting time after all (our own value), it does not count as an error any more. Later, the same value counts as a change from outside. If the heat pump still has our value when it is reachable again after a longer outage, the write counts as arrived, but the error stays. Only if the automation has already turned itself off, you still have to turn it on again. If somebody changed the value in between and ours arrives within 30 minutes after the waiting time (our own value), it is not counted a second time. The error stays then, because nobody knows for sure whose value it is.

The **Status** sensor shows what is stopping a write right now, for example "Heating water, will try later" or "Waiting for the next allowed change".

**Good to know**

- On its first start, the integration reads averages, runtimes and starts from the history in Home Assistant. It also works out the **type** of each start (cold, after defrost, switch).
- The averages per day and the cold starts per year appear once there is data for at least one day.
- *Degree minutes long-term* keeps the degree minutes permanently. The myUplink sensor cannot do that.

## Guide values in the overview

The overview shows five key values and every value that is off: runtime, cold starts per day, room temperature, electricity today and hot water. The full table is the first block on the page *Details*.

| Value | Guide value | Source |
|---|---|---|
| Cold starts per day | up to 10 ✅, up to 20 ⚠️, above that ❗ | our own target, fixed |
| Cold starts per year (projected) | below 5,500 ✅, up to 8,000 ⚠️, above that ❗ | 5,500: Fraunhofer ISE, 9 out of 10 systems stay below this, measured in existing houses. 8,000: our own value, fixed |
| Runtime while heating ([what counts](#runs-for-heating-and-for-hot-water)) | Below 30 minutes always ❗, also in mild weather (such short runs need more electricity and put strain on the compressor). From 1 hour ✅. In cold weather below 45 minutes ❗. In mild weather only ⚠️ below 1 hour, because short runs are hard to avoid then. While the outdoor average is missing after an outage, the milder rule applies | our own targets. 45 minutes and 1 hour are adjustable, the 30 minutes are fixed. If you set the 45 minutes to less than 30, your value counts in mild weather too |
| Electricity today so far | for information only. Next to it: what a whole day used on earlier days with a similar outdoor temperature. Never a warning, because the day is not over and hot water differs every day | our own comparison. At least 3 earlier days, at most 2 °C warmer or colder: our own values, fixed |
| Defrosts per day | for information only, depends on the weather | |
| Longest defrost | about, for information only. ⚠️ only if there were at least 4 defrosts in 14 days and more than half of them were measured with 8 minutes or longer | the F2040 stops after 8:20 at the latest: NIBE technical manual F2040. 4 defrosts, half of them and 8 minutes: our own values |
| Defrosts in mild weather (above +7 °C) | for information only. ⚠️ with more than 3 on the same day, or from 2 above +10 °C in 14 days on ([why](#defrosts-in-mild-weather)) | our own values. The +10 °C are adjustable |
| Room temperature. Named after the sensor if it belongs to the heat pump: *Room sensor (BT50)* or *Exhaust air (BT20)* | within 1 °C of the reference, the temperature you want, ✅, more than 2 °C off ❗. You can adjust the reference, the 1 and 2 °C are fixed. As a rule of thumb, one degree more costs about 6 % more heating energy. In very well insulated houses the share can be higher, but the amount of electricity is small | our own target. Heating energy: German Environment Agency (UBA) |
| Reference room (average of 24 hours) | within 1 °C of the reference for this room ✅, otherwise ⚠️. Does not change the traffic light | our own target |
| Heating curve | 7-day room average at most 0.5 °C away from the reference ([when the reference room is too cool](#reference-room)) | our own target, fixed |
| Performance factor | only compared with earlier months **at the same outdoor temperature**: down to −5 % ✅, down to −15 % ⚠️, worse ❗ | our own target |
| Margin to the additional heat | smallest value of the day at least 300 DM, below 100 DM ❗ | NIBE: additional heat starts 700 DM below the start value (factory setting). If myUplink offers this setting as an entity (parameter 48072) and it is turned on, the integration reads it from the heat pump. Otherwise the value from *Configure* counts. 300 and 100 DM: our own targets, fixed |
| Supply minus return at low output (below 50 Hz) | 3 to 5 K, for information only. Never a warning | our own value |
| Supply minus return at high output (from 50 Hz) | 5 to 7 K ✅, 3 to 8 K ℹ️ without a warning, outside ⚠️. Only rated after 30 minutes of readings on that day | 5 to 7 K: German Heat Pump Association (BWP), *Leitfaden Hydraulik*. 3 and 8 K, 30 minutes and 50 Hz: our own values. The 50 Hz are adjustable |
| Water flow while heating | at least 7.2 l/min ✅ (adjustable), below that ⚠️. Only rated after 30 minutes of heating on that day | NIBE, F2040 installer manual (IHB 231846-8), value of the F2040-8. 30 minutes: our own value |
| Hot water at the top of the tank (BT7) | at least 38 °C (adjustable) | our own target |
| Starts for hot water (average of up to 14 days) | for information only, depends on how much hot water you use | |
| Runtime per run for hot water | for information only. The start value has no influence on these runs | |
| Avoidable starts for hot water (up to 7 days) | ⚠️ from 3 times on. Counts starts for hot water at most 30 minutes after the end of a run. Restarts after a defrost do not count. Does not change the traffic light. A schedule for hot water (menu 2.3, S series: 6.2) or a more economical comfort mode (menu 2.2) can help | our own values, fixed |
| Legionella protection | at least every 14 days (adjustable). ⚠️ *not detected yet* if no heat-up was found although there are readings of BT6 for more than 14 full days, or more than your interval if it is longer. Then check menu 2.9.1 and the selected sensor. Does not change the traffic light | our own targets |
| Additional heat | 0 hours | our own target, fixed |

For orientation only, not as a rating: the performance factor says how much heat you get from 1 kWh of electricity. 4 means: 4 kWh of heat from 1 kWh of electricity. In existing houses, the average over a year is 3.4 for air source and 4.3 for ground source heat pumps (both Fraunhofer ISE, field test 2025). For ground water, there is no reliable reference value. A single winter day is usually lower. That is why the integration does not compare one day with the yearly average.

**Cold start and warm start:** A cold start means the compressor was standing still and starts again. A warm start comes right after a defrost, or when the heat pump switches between hot water and heating. The heat pump counts both, but only a cold start begins a new run. That is why the runtime per start only uses cold starts, and why the statistics show cold starts, warm starts and defrosts separately. For starts that Home Assistant has already recorded, the integration works out the type afterwards.

### Runs for heating and for hot water

A run goes from a cold start to the next cold start, without the time in which the compressor stood still. A defrost in between does not end it. The integration sorts every run by what it began with:

- **Heating:** the degree minutes reached the start value. Only these runs depend on the start value, so only they are rated.
- **Hot water:** the tank was too cold. These runs are shown for information only. If there are only runs like that, as in summer, no runtime is rated.

A run counts as hot water if the heat pump made hot water within 3 minutes after the start. myUplink often reports this a little late. A start is matched to a run if it was reported at most 10 minutes after the compressor began to turn. If readings are missing for more than 5 minutes during a run, its length is unknown and it is left out of the average. That also applies while Home Assistant was off for more than 5 minutes. The same applies to a run that began during an outage or a restart of Home Assistant: it counts as a start, but nobody knows when it really began. The 3, 10 and 5 minutes are our own values. The name of each row says how many days the average is based on.

You can change the guide values for the runtime, the minimum water flow, the limit between low and high output and the temperature above which defrosts are rare under *Configure → Dashboard, language and guide values*.

### Defrosts in mild weather

- **Defrosts at 6 to 10 °C are normal.** The outdoor unit is always a few degrees colder than the air. In damp weather, frost can form on it even if the air is well above zero. The heat pump briefly melts it.
- **Up to +10 °C**, the overview only shows them. ⚠️ appears only with more than 3 defrosts above +7 °C **on the same day**. Defrosts above +10 °C count here too.
- **Above +10 °C**, frost is rare. One defrost is still fine, ⚠️ appears from the second one within 14 days on. You can change the +10 °C under *Configure → Dashboard, language and guide values*.
- The overview looks at the last 14 days. A ⚠️ can therefore stay for up to 14 days after the last unusual day.
- **Averages per day** (cold starts, defrosts, runs) leave out gaps of more than 3 hours without readings, because nobody saw the starts of that time. They need readings for at least half a day in total. Both are our own values.
- **If you see ⚠️:** check whether leaves or dirt are stuck to the fins of the outdoor unit and whether the air can flow freely. If it stays like this, ask your heating installer.

The +7 °C, the 3 defrosts per day, the 2 defrosts and the 14 days are our own values, NIBE does not name any.

**Why is the length only "about"?** myUplink often reports new readings only every 5 minutes. A defrost of 6 minutes then looks like 5 or 10 minutes. That is why a single long defrost says nothing. Only if most of them look long, you get a hint, and there is no push message for it.

**How a defrost is recognized:** one of these is enough.

1. The defrost sensor (parameter 44703) is on.
2. The alarm number (parameter 45001) is 183. NIBE lists it as "defrosting in progress", an operating state and no alarm. This needs the sensor for the alarm number under *Sources, evaluation and weather forecast*.
3. The start counter goes up in the middle of a run, although the heat pump neither switched between heating and hot water in the 10 minutes before nor right after. The compressor then stopped and started again between two reports of myUplink. The length of such a defrost is unknown, so it only counts, without a length. This does not apply for 10 minutes after readings were missing, because nobody knows what happened in between. The 10 minutes are our own value.

A defrost that was already running when Home Assistant started counts, but without a length, because nobody knows when it began.

**What NIBE says about the F2040** (technical manual): it usually defrosts after 37 minutes of running at the earliest and stops after 8 minutes 20 seconds at the latest.

**Open question:** according to the same manual, the F2040 returns oil to the compressor after 3 hours of heating, as a "variant of the defrost". We do not know whether myUplink reports this as a defrost. If it does, it is counted like one here. The integration does nothing special about it. If you have observed this on your heat pump, please open an [issue](https://github.com/fubu2k/nibe-start-value-automation/issues).

### Supply minus return, and the water flow

Supply minus return is the difference between the warm water that flows to the heating and the cooler water that comes back.

- **It depends on the output.** The BWP guide gives 5 to 7 K for the heat output *under design conditions*, so for the coldest day. With less output and the same water flow, the difference gets smaller. In mild weather and in well-insulated houses, 3 to 5 K are normal.
- **More is not automatically better.** For a bigger difference, the heating water would have to be hotter, and that costs electricity. What matters is that enough water flows.
- **Low and high output** are told apart by the compressor frequency. The limit of 50 Hz is our own value, NIBE does not name one. A changed limit counts for new readings only.
- **The first 15 minutes do not count** after the compressor starts, after a defrost and after hot water. The temperatures have to settle first. The same applies after a restart of Home Assistant and after a gap in the readings. The 15 minutes are our own value.
- The sensor *Spread while heating today* shows the average over low and high output together.
- **Radiators:** The BWP guide allows up to 10 K for them. A warning between 8 and 10 K can then be ignored.

**Minimum water flow while heating**, from the NIBE installer manual F2040 (IHB 231846-8). The manual gives liters per second, here in liters per minute:

| Outdoor unit | Minimum flow |
|---|---|
| F2040-6 | 5.4 l/min |
| F2040-8 (default) | 7.2 l/min |
| F2040-12 | 9.0 l/min |
| F2040-16 | 15.0 l/min |

For any other outdoor unit, enter the value from its own manual.

**If too little water flows**, go through these steps in this order. The menus are those of the VVM 320 (NIBE installer manual IHB 231357). On the VVM S320 and the S1155 they are 7.1.6.2 instead of 5.1.14 and 7.1.2.2 instead of 5.11.1.2. On the VVM 310 and VVM 500, menu 5.11.1.2 is another pump, the charge pump. Look in the manual of your heat pump if you are not sure. Steps 2 to 4 are best done together with your heating installer.

1. Clean the dirt filter, open the valves and the heating circuits, and bleed the system.
2. Check the type of the heating system in menu 5.1.14. The factory setting is *radiator*. With underfloor heating, choose *floor heat.*
3. Leave the pump on *auto* (NIBE recommends it) and raise *min. allowed speed* in menu 5.11.1.2 a little.
4. Only if that does not help: a manual speed in menu 5.11.1.2, as high as needed and not simply the maximum.

**Running the pump at full speed all the time is no solution.** It hides a blocked filter instead of cleaning it, it uses more electricity, and at low output the difference between supply and return gets even smaller.

You choose the type of your heat pump under *Configure → Sources, evaluation and weather forecast*. A slightly warmer home shows up in the table, but it only changes the traffic light if it is far off. After all, that is a matter of taste.

All guide values are for typical houses. Yours can differ without anything being wrong.

## All readings

The *Details* view shows every reading, sorted by topic, with a short explanation below each one.

New setups start with 19 rarely used entities turned off, for example the values per week, the shares by frequency and the age of the readings. The dashboard leaves them out. You can turn them on on the device page of the integration. After that, they appear in the dashboard. Setups from before version 1.18 keep all their entities.

![Details view with simulated values](details.png)

## The look of the dashboard

- **Status card:** the card at the top of the overview is a card of its own (`nibe-gm-hero`). The integration serves it itself from `/nibe_gm/nibe-gm-cards.js`. It needs no download, loads nothing from the internet and writes nothing. It reads the sensor *Summary* and the values shown in it. After an update, reload the page in the browser once.
- **Theme:** the four pages use the theme *NIBE dashboard*, which the integration adds to Home Assistant: round cards without a frame, a soft shadow and a color gradient in the background, for the light and the dark design. It only applies to this dashboard, unless you choose it for everything in your profile. Home Assistant has no official way for this. If it ever changes, the dashboard keeps working with the normal look.
- **Animations:** the color of the status card moves slowly, the fan turns while the compressor runs, and a value that changes fades in. With *reduce motion* turned on in your system, nothing moves.

## The History page

Four questions, each with charts for the last 24 hours, 7 days, 30 days and 12 months, and below them a few simple sentences about what is normal.

- **Buttons at the top:** *Time span* chooses which of the four time spans the page shows. *How much* chooses between *Key charts* (the most important chart for each question) and *All charts*. Both are entities of the integration (*Time span of the history*, *Detail of the history*). They apply to all devices at once, survive a restart and only change the display. If you turn them off, the page shows all time spans below each other.
- **Compressor and outdoor temperature:** for 24 hours and 7 days, the card has two graphs with the same time axis. They show the real course. For 7 days, only the actual frequency is shown, because the requested one would cover it. For 30 days and 12 months, you see the **runtime** of the compressor in hours per day or month, and the outdoor temperature below it. The colder it is, the longer the compressor runs. There is no average of the frequency, because it would count the breaks as 0. *All charts* adds the highest frequency, which includes hot water.
- **Runtime, starts, defrosts and electricity** are values of the integration. They begin with its setup.
- **Additional heat:** its electricity is a bar of its own next to the total. Whether your meter includes it depends on how it is connected.
- **A tap on an entry of the legend** hides or shows its line.

![Charts that show how calmly the heat pump runs, with simulated values](history.png)

- **Bars of starts, defrosts and electricity** show how much was added in each hour (24 hours), on each day (7 and 30 days) or in each month (12 months). The runtime of the compressor has bars from 7 days on. Titles with *Ø* show averages, and *Highest compressor frequency* shows the maximum. The current hour appears once it is over, because Home Assistant works out these values at the end of the hour.
- **Averages called "today"** (runtime per cold start, performance factor, supply minus return) are averages since midnight. They start again every night, so there is a gap or a jump at midnight.
- **Performance factor, supply minus return and flow over 30 days and 12 months** are averages of these daily values. They are good for trends, not for exact calculations. For 12 months they are bars, so that you see something from the first month on.
- **Charts for 30 days and 12 months need long-term statistics.** Home Assistant only keeps them for sensors with a *state class*. If your own room sensor has none, it only appears in the charts for 24 hours and 7 days. myUplink gives none for the water flow and the heating pump. For the flow, the integration uses its own sensor *Flow while heating today* instead. For the heating pump, there are only the charts for 24 hours and 7 days.
- Charts without a source are left out. Some need two: the performance factor needs heat output and electricity, supply minus return and the flow while heating need the compressor frequency too, and the runtime per cold start needs the frequency and the number of starts.

## Temperature zones with sliders

On the dashboard you set the three start values, the two thresholds and the buffer with sliders. The buffer (hysteresis) stops the value from jumping back and forth. The tile *Target for the start value* shows the result right away.

- A slider **never writes directly** to the heat pump. The change takes effect after 6 hours or when you press *Check now*, and only once the lock time is over.
- If you change the start value of the zone that applies right now, this costs one write. So feel free to try things on the slider, but do not change the heat pump every day.
- The sliders limit each other. For example, the start value for mild weather can never be higher than the one for the transition zone.
- The sliders and the form (*Configure → Stages and thresholds*) always show the same values.

## When it changes something

Every minute, the automation compares whether another start value fits the weather better. Two waiting times keep the number of writes low:

1. **Wait before a change (6 hours):** the same new value has to fit for this long. If the weather only crosses a threshold for a few hours, nothing happens. If the target changes, the wait starts again. The same applies if there are no readings for more than an hour. You can make it longer under *Configure → Times and safety*.
2. **Lock after writing (12 hours):** at least this much time passes between two writes. You set it in the Settings view under *When does it change?* or in the form, up to 24 hours. A shorter time is not possible.

When both are over, the value is written at the first moment when every safety check allows it. During hot water or a defrost, the write simply waits. *Next change at the earliest* shows the time. It is empty while nothing has to change.

*Check now* skips the first wait, but not the lock and not the safety checks.

**Why does it change the value so rarely?** The heat pump stores the start value permanently in a memory chip (EEPROM). Such chips wear out a little with every write. NIBE does not publish a limit. As a precaution, the automation changes the value only rarely. If the chip is worn out, the control board usually has to be replaced.

**Two writes in 24 hours:** this limit applies on top of the lock, and it counts everybody. If you change the start value yourself, for example in the app or on the website, one of the two is used up. After two, the automation waits until the first one is 24 hours old. The sensor *Writes in 24 hours* shows the number. A change is counted when the integration sees it.

**Why 6 hours?** This is our own value. We compared it with the two fixed checks a day of older versions, using the outdoor temperatures of 186 heating days on the reference system: 44 writes instead of 52, with the same fit to the weather. Without the wait, there would have been 74. That is why less than 6 hours is not possible.

## Pause

Choose 1, 3, 7, 14 or 30 days. The automation writes nothing until the pause ends, then it carries on by itself. *No pause* ends it at once. The pause survives a restart.

## Weather forecast (optional)

1. Go to *Configure → Sources, evaluation and weather forecast* and choose a weather entity with an hourly forecast.
2. Turn on *Use forecast* on the dashboard. The switch is off at first.

How it works: only the **change** that is forecast for the next 12 hours counts (adjustable from 6 to 24). It is added to the reading of your own outdoor sensor. So it does not matter if the weather station always shows 1 degree less than your sensor.

- The colder value decides: the 6-hour average or the forecast. The forecast can only bring a colder zone forward, never delay it.
- A colder zone from the forecast has to stay forecast for 6 hours, like every other new target.
- Still at most one stage per change (exception below). The lock time and all checks still apply.
- If the forecast is missing or older than 3 hours, the 6-hour average decides alone.
- The dashboard shows which value decides right now (*Decided by*). The push message says so too.

## Evaluation per start value

The table on the dashboard shows for each start value: starts per day, runtime per start, average outdoor temperature and the number of days evaluated. On its first start, the integration reads up to 10 days from the history in Home Assistant, if they are still there.

- Only **cold starts for heating** count, and only while it is cold enough to heat. Starts for hot water, after a defrost or when switching are left out, because the start value has no influence on them.
- **Only compare the table for the fair comparison** (*Fair comparison*). In the first table, −150 always runs in cold weather and −300 always in mild weather, so part of the difference comes from the weather. The fair comparison only lists start values that each ran for at least one day in the same temperature range (3 degrees wide).
- For something to appear there, the same range has to run with two start values. The easiest way is the [guided comparison](#compare-two-start-values).
- You find *Reset evaluation* on the device page of the integration.

### Compare two start values

*New in version 1.19.0.*

Every start value belongs to one zone, so two values normally never run in the same weather. The guided comparison changes that: two values take turns in one zone, one week each.

1. Set the *Second value* on the dashboard under *Settings → Compare two start values*.
2. Choose the zone, best the one that applies now. The second value has to lie between the start values of the neighboring zones.
3. Leave the automation on. **Your normal value goes first.** The weeks begin once the weather fits the zone and the heat pump has the normal value of that zone. Until then the comparison waits, and the dashboard says so. So starting costs no write. After one week, the second value is written after the usual 6 hours of waiting.

Comparisons that were started before version 1.21.0 keep their order and began with the second value.

**It ends by itself** when both values have run for 7 days in the same temperature ranges, but not before each had one turn (two weeks). It ends after 8 weeks at the latest. After that, your normal start value applies again. If you change a start value or the second value, or choose *No comparison*, it ends right away. It makes no difference whether you change them with a slider or in the form.

If it ends while the second value is set, that value still belongs to its zone. The automation then goes back to the normal value like from any stage, with the buffer and after the usual wait. A comparison that you end before its weeks began leaves no result.

**What is compared:** only temperature ranges (3 degrees wide) in which both values ran for at least one day. Every range has the same weight for both values. The runtime per start is worked out the same way. Days from before the comparison count too.

**What it costs:** at most one additional write per week and one at the end. The lock and all safety checks apply. If the weather changes to another zone, the start value of that zone applies as usual.

The 7 days, the 2 and 8 weeks, the change every week, the one day per range and the wait for fitting weather are our own values.

### Estimated runtime

The explanation below the sliders shows a rough runtime for each start value:

> runtime in minutes = start value ÷ (supply − calculated supply)

While the compressor runs, the heating water is warmer than needed. Every minute, that difference is subtracted from the degree minutes until they are back at zero. With a start value of −300 and water that is 3 degrees too warm, this takes 100 minutes.

- The difference is the average of the last 7 days, and only of runs that began with heating. After hot water, the supply is still hot and would distort it.
- It appears after 3 hours of such runs, and only if the difference is at least 0.5 degrees.
- It is only right for the weather of the last 7 days. In cold weather the calculated supply is higher, so all runs get longer.
- Checked on the reference system: measured runs of 86 to 106 minutes, estimates at most about 15 minutes off. Values for other start values were not measured.

The 7 days, the 3 hours and the 0.5 degrees are our own values.

### Electricity, performance, room and additional heat (optional)

Under *Configure → Sources, evaluation and weather forecast* you can add more sources. The integration suggests matching entities of your heat pump.

| Source | What for | Example |
|---|---|---|
| Electricity | kWh per day for each start value | a meter in kWh (better) or the power in kW. If you change the sensor from one to the other, the integration waits 7 hours (our own value) and then reloads itself. You can also reload it yourself |
| Heat output | performance factor = heat divided by electricity | "Heat capacity (EB101)" |
| Additional heat | minutes and kWh of the immersion heater per day | "Power internal add. heat" |
| Room temperature | comfort check and heating curve hint. A new setup uses the room sensor of the heat pump (BT50) by itself if one is connected | "Room temperature (BT50)" or your own sensor |
| Reference room | the room that should be the warmest ([which room to choose](#reference-room)). Only shown, with its own reference temperature | your own sensor |
| Hot water charging and top | hot water evaluation and warning | "Hot water charging (BT6)", "Hot water top (BT7)" |
| Legionella protection temperature | temperature of the regular heat-up | "Stop temp. per. increase" |
| Heat pump alarm, number of the active alarm | write protection, display and push message | "Alarm", "Alarms" |
| Utility lock | write protection | your own entity |

If you have added the degree minutes, the table also shows the lowest value for each start value. When you add a source, the integration evaluates the last 10 days again. This only happens for sources that the table reads: degree minutes, electricity, room, additional heat, heat output and number of the alarm. If you only rename a source entity, everything stays.

If a source is turned off or deleted, you find a message under *Settings → Repairs* that names it. Its place on the dashboard stays, so that you notice.

If you remove a source, the sensors that need it are removed with the next start of the integration. Their history stays in Home Assistant, and they come back when you add the source again.

**How to read the values**

- A good start value uses **less electricity**, keeps or improves the **performance factor**, keeps the **room temperature** and leaves the **additional heat at zero**. Fewer starts alone are not enough.
- The performance factor is rough. The electricity includes fans and controls, and the heat output is an estimate by the heat pump. It is still good enough to compare start values with each other.
- The electricity also includes hot water. In the fair comparison this evens out over several days.
- **Heating water by outdoor temperature** shows supply, return, their difference and the water flow for every 3 degrees outdoors. Only heating counts, and not the first 15 minutes after a start, a defrost or hot water. A row needs 30 minutes of heating. ⚠️ means that less water flowed than your minimum. A small difference in mild weather is normal. After the update to 1.30.0, the last 10 days are filled in from the recorder.
- **Electricity per month** comes from the long-term statistics of Home Assistant for your meter in kWh. It also covers the time before the integration was set up and includes everything the meter counts: heating, hot water, standstill and cooling. "Days" says how many days of the month the statistics know. It is read again once an hour. Without a meter in kWh, the table is left out.
- In *Performance factor per month*, "total" also counts the electricity at standstill. That is why it can be lower than the values for heating and for hot water.

## Cooling (optional)

*New in version 1.17.0.*

Some NIBE heat pumps can also cool through the underfloor heating. The integration notices this and remembers the cooling season. **It only reads for this.** It writes nothing to the heat pump and switches nothing.

**When is cooling evaluated?** You choose it under *Configure → Cooling → Evaluate cooling*:

- *Automatic* (default): as soon as the entity for *Start cooling* (myUplink parameter 47374, menu 4.9.2, S series: 7.1.10.2) is turned on in myUplink. The integration follows at once. It also counts if a source for *Start cooling* is saved in the form. The form fills in the entity it found, so saving the form selects it. If you turn a saved entity off in myUplink later, the entities for cooling stay: *Cooling season* is unavailable and *Settings → Repairs* names the entity. If you never saved the form, the entities for cooling disappear instead.
- *On*: always. *Off*: never.

Without the evaluation there are no entities and no hints about cooling.

![The sensors for cooling with simulated values](cooling-sensors.png)

**Cooling running** is on if one of these is true:

1. The priority of the heat pump (parameter 49994) shows 60. This number comes from the list of values that myUplink reports for a VVM 320. It could not be checked on a running system yet.
2. The compressor runs and the supply is at least 0.5 K colder than the return, for 3 minutes. This only counts while no hot water is made, no defrost is active and the average outdoor temperature (parameter 40067) is above the heating stop (parameter 47375). During a defrost the supply is colder than the return as well, so these guards are needed. "The compressor runs" means a frequency above 0. Only if you did not select a frequency sensor, the compressor status counts. This rule needs the sensor for the return.

**Cooling season:**

- On, if the average outdoor temperature is at or above *Start cooling*, or if the heat pump cooled within the last 24 hours.
- Off, if the average is below *Start cooling* and there was no cooling for 72 hours.
- In between, the state stays as it is. It survives a restart of Home Assistant.
- The heating stop is not used to switch back. On some systems it is set so low that the season would last until autumn.

The 0.5 K, 3 minutes, 24 hours and 72 hours are our own values.

**View:** the selection *View* has *Auto*, *Heating* and *Cooling*. *Cooling view active* is on if the view is *Cooling*, or if it is *Auto* and the cooling season is on. The dashboard uses this one entity to switch ([more](#cooling-on-the-dashboard)). You change the view on the dashboard under *Settings*, as soon as cooling is evaluated.

**Sources:** the form finds them by the end of their myUplink ID, so names and language do not matter: 47374 (start cooling), 44270 (calculated supply temperature for cooling), 47343 (start active cooling), 44302 (cooling energy), 40737 (operating hours of cooling), 48731 (cooling curve), 48739 (cooling offset) and 47335 (time between heating and cooling). The cooling curve, its offset and the time between heating and cooling are shown on the page *Details*. With curve 0, your own curve applies, and the hints then name the menu for it. A source you never set is taken from your heat pump as soon as its entity is turned on, also if you saved the form while it was still turned off. A field that was filled in and that you cleared stays empty.

- **Source not selected:** its sensor does not exist. Without *Start cooling*, there is no sensor *Cooling season*.
- **Source selected, but turned off or gone:** its sensor is unavailable, and *Settings → Repairs* names the entity to turn on. This also applies to *Automatic*. Its cards and charts are left out until the source is back. The recorded values stay.

**Minimum supply temperature for cooling:** myUplink does not report this value (menu 1.9.3.2, S series: 1.30.5), so you enter it in the form. The default of 18 °C is the factory setting of the VVM 310, VVM 320, VVM 500 and SMO 40. The stops at the limit are measured against it. The integration does not change it on the heat pump.

### Figures for cooling

They only exist while cooling is evaluated. All of them have long-term statistics.

| Sensor | What it shows | Needs |
|---|---|---|
| Cooling starts today | Compressor starts for cooling | |
| Cooling runtime today | How long the compressor cooled | |
| Runtime per cooling start, today and over 7 days | Runtime divided by starts, in minutes | |
| Stops at the limit today, and their share over 7 days | Cooling runs that ended at the minimum supply temperature | |
| Spread while cooling today | Return minus supply. While cooling, the water that comes back is the warmer one | sensor for the return |
| Flow while cooling today | Water flow while the compressor cools | sensor for the water flow |
| Mean frequency while cooling today | Compressor frequency while it cools | sensor for the frequency |
| Cooling energy today | Counter of the heat pump (parameter 44302) | *Cooling energy meter* under *Configure → Cooling* |
| Cooling electricity today | Everything the heat pump uses while it cools | electricity meter |
| Cooling performance factor (7 days, estimate) | Cooling energy divided by cooling electricity. Only times with a reading of both count, and only from 1 kWh of electricity on | both of the above |
| Cooling degree days yesterday | How much cooling the day needed | |
| Minimum supply temperature for cooling | The value from your settings. It is not read from the heat pump. The chart of the supply needs it for its line | |
| Dew point in the room, Supply margin to the dew point | See below | humidity and temperature of one room |

*7 days* means today and the six days before.

**How a cooling run is counted.** A run begins when cooling is detected while the compressor runs. It ends when the compressor stops or the heat pump switches to heating or hot water. If the detection drops out for a moment, the run goes on. The same applies while myUplink delivers no reading of the compressor: an outage is no stop. After 30 minutes without a reading, the run is dropped without counting an end.

**Cooling starts** come from the start counter of the heat pump (parameter 44069). myUplink often reports only every few minutes, so a short run can be over before the integration sees it. The counter still counts it. The runs the integration saw itself are counted too, and the higher number of the day applies. On a warm day, a new start waits until the integration knows what the heat pump does. A cooling run makes it a cooling start. So does the cooling mode of the heat pump, or cooling within the 5 minutes before, once the readings had 90 seconds to settle: the run itself may be over before myUplink reports it. Hot water makes it a cold start. After 10 minutes without any of these it is a cold start. That way no counter ever goes down again. If myUplink never names cooling (priority 60) and a run is over before it is seen, its start stays a cold start. The 10 minutes, 5 minutes and 90 seconds are our own values.

**While cooling is evaluated, two figures for heating change:**

- Cooling starts are no longer cold starts. *Cold starts per day*, *Cold starts per year* and *Runtime per cold start* leave them and their runtime out. For the 14 days of *Runtime per cold start*, the cooling runtime of the first day is counted in proportion.
- Electricity for cooling no longer counts in *Heating electricity per degree day*. Everything the heat pump uses while cooling is detected counts as cooling, also in standby.

Without the evaluation of cooling, everything is counted as before.

**A stop at the limit** is a cooling run that ends with the compressor stopping while the supply was at most 0.3 K above the *Minimum supply temperature for cooling*. After the stop the supply warms up at once, so the coldest reading of the last 5 minutes of the run counts. A run that hands over to hot water is no stop at the limit. Many stops at the limit mean that the floor cannot take up the cold fast enough: the water gets too cold and the heat pump switches off.

**Dew point.** Air always holds some water. On a surface that is colder than the dew point, this water settles. The integration works out the dew point from the humidity and the temperature of one room (Magnus formula). *Supply margin to the dew point* is the supply temperature minus the dew point. The push message *Dew point too close* comes if the margin stays below 2 K for 10 minutes while the heat pump cools. It then helps to raise the minimum supply temperature for cooling (menu 1.9.3.2, S series: menu 1.30.5). Choose a room that is cooled and where the air is rather damp. If one of the two sensors is turned off or gone, there is no dew point and no warning. *Settings → Repairs* then names it.

| Value | Guide value | Source |
|---|---|---|
| Runtime per cooling start | at least 60 minutes (adjustable) | our own target |
| Cooling starts per day | at most 10 (adjustable) | our own target |
| Water flow while cooling | at least 9.0 l/min (adjustable) | NIBE installer manual F2040 (IHB EN 1848-8, page 65), value of the F2040-8: 0.15 l/s. For the other sizes it says 0.11 (F2040-6), 0.20 (F2040-12) and 0.32 l/s (F2040-16). Times 60 gives l/min |
| Minimum supply temperature for cooling | 18 °C (adjustable) | factory setting of the VVM 310, VVM 320, VVM 500 and SMO 40 |
| Stop at the limit | at most 0.3 K above the minimum supply, coldest reading of the last 5 minutes | our own values, fixed |
| Spread while cooling | only counted once a run has lasted 5 minutes, because supply and return have to settle first | our own value, fixed |
| Margin to the dew point | at least 2 K | our own value, fixed. Trade sources name 1 to 2 K |
| Cooling degree days | average outdoor temperature of the day minus 21 °C, only on days with an average of 24 °C or more | Eurostat, data set *nrg_chdd* |

The four adjustable values are under *Configure → Cooling*. The sensors show them as attributes, and the overview shows them next to your values. The [hints](#hints-for-cooling) are measured against them.

### Hints for cooling

In the cooling view, the block *Cooling* on the overview shows a hint if something is off. Each one says what is wrong, what you can change and in which menu. **You change it on the display yourself.** The integration writes and switches nothing. While nothing is wrong, there is no card. The attribute `hints` of the sensor *Cooling view active* holds the same texts.

![Hints for cooling with simulated values](cooling-hints.png)

| Hint | Appears if |
|---|---|
| The cooling curve is too close to the limit | the target for the supply (parameter 44270) is less than 2 K above the minimum supply, on average over the cooling time of 7 days |
| Many runs end at the limit | at least half of the runs of the last 7 days were stops at the limit, and the runtime per cooling start (7 days) is below your target |
| The cooling runs are short | the runtime per cooling start (7 days) is below three quarters of your target, so below 45 minutes with a target of 60. The recommended schedule uses the same line |
| Many starts while cooling | more starts per day than your target, on average over the days with cooling. Today does not count, because it is not over yet |
| Too little water flows while cooling | the water flow while cooling today is below the minimum from your settings, with at least 30 minutes of readings |
| The floor can get damp | the supply was less than 2 K above the dew point for at least 10 minutes in total today, while the heat pump cooled |
| Warm enough, but no cooling | on at least 3 of the last 7 full days, the average outdoor temperature (parameter 40067) was at or above *Start cooling* for 6 hours or more, and there was no cooling in these days or today |

- **Warm, but no cooling:** any sign of cooling removes this hint, also if only the priority (parameter 49994) shows it.
- **Only with enough readings:** the first five need at least 10 cooling runs that ended within 7 days. The last two do not depend on runs.
- **Sources:** the minimum water flow comes from NIBE (see the table above). The targets for runs and starts are our own and adjustable. All other numbers in this section are our own values and fixed. They only decide when a hint shows.
- **One hint, not two:** while the hint about the limit shows, the hints about short runs and many starts are left out. The limit is the cause then. If the runs are short, it names the runtime.
- **Long runs are fine:** if the runs reach your target, there is no hint about the limit. A pause can end a long run while the water is cold. That is no problem.
- **No contradiction with the schedule:** the hints never name times. They point to the card *Recommended cooling schedule*. If the card says to check the cooling curve first, the hints say so too and advise to leave the pauses as they are.
- **After a change,** most hints need a few days to go away, because they look at the last 7 days. Only change one value at a time.
- The traffic light only looks at heating. The hints do not change it.

**The menus:**

| Setting | VVM, SMO | S series |
|---|---|---|
| Cooling curve | 1.9.1.2 | 1.30.2 |
| Own cooling curve (only with curve 0) | 1.9.7.2 | 1.30.7 |
| Minimum supply temperature for cooling | 1.9.3.2 | 1.30.5 |
| Start active cooling | 1.9.5 | 7.1.10.3 |
| Speed of the heating pump while cooling | 5.11.1.2 (only VVM 320) | 7.1.2.2 (VVM S320 and S1155) |
| Start cooling | 4.9.2 | 7.1.10.2 |
| Operating mode | 4.2 | 4.1 |
| Cooling schedule | 1.3.2 | 6.2 |
| Release of cooling (F2040) | 5.11.1.1 | 7.3.2.1 |

Sources: user manual VVM 320 (UHB EN 2028-7), installer manual VVM 320 (IHB EN 2028-11), installer manual VVM S320 (IHB EN 2327-1) and installer manual F2040 (IHB EN 1848-8, page 46). On the F2120 (IHB EN 2214-1) and the S2125 (IHB EN 2525-1), cooling is released with position 4 of the DIP switch S1 in the outdoor unit. This is a job for the installer: the unit must have no power.

**The limit of 18 °C.** The minimum supply temperature for cooling keeps the floor from getting damp. 18 °C is the factory setting of the VVM 320. NIBE says that it must be limited with underfloor cooling to prevent condensation (UHB EN 2028-7, page 36). If the supply falls to this limit, the heat pump switches off. So do not lower it to get longer runs. Set the cooling curve instead so that the water stays warmer. A target of 19 °C is only 1 K above the limit, and a run soon ends there. With 20 °C or more, the compressor can slow down before it reaches the limit.

**Why pauses help.** A floor can only take up a certain amount of cold per hour. The heat pump often gives more than that, even at its lowest speed. The floor gets colder and colder, so the water comes back colder. The supply is a few degrees below the return and reaches the limit. During a pause, the floor takes up heat from the room again. After that, a run can last longer.

### Recommended cooling schedule

The sensor *Recommended cooling schedule* and the card on the page *History* suggest when the heat pump should cool and when it should pause. **You enter the times on the display yourself.** The integration writes and switches nothing.

![The recommended cooling schedule with simulated values](cooling-schedule.png)

**Where to enter them:**

- **VVM and SMO: menu 1.3.2.** It takes up to two periods per day. A period **blocks** cooling: this is what the user manuals of the VVM 310 (UHB DE 2235-1), VVM 500 (UHB DE 2321-2) and SMO 40 (UHB EN 1918-6) say. The one of the VVM 320 (UHB EN 2028-7) is not clear about what a period means. On page 31, it is a time in which cooling is allowed. On page 32, it is a time in which cooling is blocked. On our reference system, a VVM 320 E, a period **blocks** cooling. So enter the **pauses**. Other software versions could differ, so look at the chart *Compressor frequency* the next day. If the heat pump cooled during the pauses instead, enter the times for cooling. The card names both.
- **S series: menu 6.2** (installer manual VVM S320, IHB DE 2327-1, page 51). There you create a mode and give it its times. The manual names cooling and blocking as settings of a mode, but does not explain them for cooling. **So it is not confirmed whether a period blocks or allows cooling.** Look in your manual first or ask your heating installer. The card says so too.

**First suggestion:** cool from 8:00 to 12:00 and from 18:00 to 22:00, pause in between and at night. This is our own suggestion, not one from NIBE. It comes from one house with underfloor heating, in which more than 5 hours of cooling in one go made the floor too cold and the runs too short.

**With readings,** the integration looks at the last 14 days with cooling, once a day. Every hour from 7:00 to 23:00 gets points:

| What is true for the hour? | Points |
|---|---|
| It is part of the present suggestion / it is not | +1 / −1 |
| At least two thirds of the runs that ended in it were stops at the limit | −5 |
| Otherwise: the runs lasted at least as long as your target on average / they were shorter than three quarters of it / in between | +1 / −2 / 0 |
| Solar surplus on at least half of the days / less often | +3 / −1 |

The two periods with the most points win. Each one lasts at least 2 hours and at most as long as the setting *Hours of cooling in one go at most* (4 by default). There are at least 4 hours between them.

- **Example 1:** All runs are long, but between 11:00 and 12:00 and between 21:00 and 22:00 most of them end at the limit. The present suggestion gets 6 × 2 − 2 × 4 = 4 points. 8:00 to 11:00 and 18:00 to 21:00 get 6 × 2 = 12 points. This is the new suggestion.
- **Example 2:** All runs are long, and there is solar surplus from 10:00 to 17:00. The present suggestion gets 6 × 1 + 2 × 5 = 16 points. 10:00 to 14:00 and 18:00 to 22:00 get 2 × 5 + 2 × 2 + 4 × 1 = 18 points. This is the new suggestion.

**It stays calm:**

- It only changes after at least 7 days with cooling since the last change, and only if other times are better by at least 2 points. A sentence says why.
- An hour that was given up because of many stops at the limit stays rated like that until the end of the year, unless new runs show something else. Without this, it would come back as soon as you pause there.
- If more than half of the rated hours in the suggestion are bad (short runs or stops at the limit), the integration looks at when it goes wrong. If a period only goes wrong after 2 hours or more, it is made shorter. If it goes wrong right at the beginning, other times hardly help. The suggestion then stays, and the card says to check the cooling curve first (menu 1.9.1.2, S series: menu 1.30.2).
- It survives a restart. If you change a setting so that the suggestion no longer fits, it starts with the first suggestion again and needs 7 new days.

**What counts:**

- A run belongs to the hour in which it ended. Because myUplink reports late, 5 minutes are taken off. An hour is rated from 5 runs on. Long runs do not end in every hour, so some hours have no rating. A run that ends in the first hour of a period cannot last an hour, so with a target of 60 minutes this hour never counts as short. With a longer target, this can be true for more hours.
- Runs that hand over to hot water or heating do not count, and neither do runs that end within 20 minutes after a suggested period. The schedule ended those.
- *Sensor for solar surplus* (optional): a sensor for power in W or kW that is positive while your solar panels have power left over. An average of at least 500 W counts. It is only measured while the compressor is off, because the heat pump would use the surplus itself. An hour counts from 4 days on with at least 10 minutes of readings each. **The surplus moves the suggestion only once.** A change that the runs alone would have made as well does not count. After that, only the runs can change it, until you choose another sensor or a setting resets the suggestion. The reason: while the heat pump cools, it hides the surplus of these hours. The hours outside would always look sunnier, and the suggestion would swing back and forth. If the sensor is gone or turned off, the suggestion goes on without it.
- *Cool at night* (off by default): the second period is then always 22:00 to 24:00, and the first one ends at 18:00 at the latest. The floor needs two to three hours to react. To fall asleep in a cool room, cooling in the afternoon helps more. Electricity from the grid at night also costs more than your own solar power.

The sums per hour are stored for at most 14 days with cooling, and only while cooling is evaluated. All numbers in this section are our own values. You can change the longest period and the target for the runtime, the others are fixed. They only affect the suggestion.

**Known limits.** The rule was tested with simulated readings only. Real readings follow in summer. In these cases, the suggestion is less reliable:

- **Runs of about 45 to 50 minutes** (with a target of 60): they are close to the line between short and in between. Chance can decide whether the periods get shorter.
- **Stops at the limit without a pattern:** if they happen at random hours, the suggestion can change several times per summer. If the heat pump cools around the clock instead of following the schedule, it can change more often and also go back to earlier times.
- **Very short runs in periods of only 2 hours:** the advice to check the cooling curve does not appear, because only one of the two hours can count as short.
- **A target of 120 minutes:** the periods can get shorter than they need to be.

All of this only affects the suggestion, never the heat pump.

**Does it fit?** Look at the chart *Cooling starts and stops at the limit* after a week. There should be fewer stops at the limit, and the runtime per cooling start should be longer.

### Cooling on the dashboard

While *Cooling view active* is on:

- **Overview:** the block *Cooling* appears with the main figures and their targets.
- **History:** the four questions show their charts for cooling. Otherwise they show the charts for heating. Below them is the [recommended cooling schedule](#recommended-cooling-schedule).

It switches at once, without reloading the page. If the sensor has no state, the charts for heating show. The page *Details* shows the topic *Cooling* with every reading while the cooling view applies. If you turn the sensor *Cooling view active* off, the charts for heating stay and the selection *View* disappears. If cooling is not evaluated, the dashboard looks exactly as in 1.16.0.

![Charts for cooling with simulated values](cooling-history.png)

- **Supply and return:** the line *Minimum supply* is the value from your settings, not a reading. *Supply target for cooling* needs parameter 44270 and the dew point needs its two sensors. Without them, their lines are left out.
- **Degree minutes:** the line *Start active cooling* is parameter 47343. We expect the degree minutes to rise to this line while the heat pump waits to cool. This could not be checked on a running system in winter.
- **Cooling degree days:** each bar shows the average of the sensor *Cooling degree days yesterday*. So the bar of a day belongs to the day before. For 12 months, it is the average per day of the month.
- **Runtime per cooling start and performance factor** are averages over 7 days, so their lines react slowly.

**Not used:** *Cooling permitted* (parameter 48241). It is unclear whether it shows the one-time release of cooling by the installer or the current state. It only appears in the diagnostics.

## Monitoring

### Write protection

The automation writes nothing while

- the heat pump reports an **alarm** (only if you chose the alarm sensor in the sources),
- there have been no new readings for more than **30 minutes**, even though myUplink says it is connected, or they have **not changed for more than 3 hours**,
- an outdoor sensor that does not belong to the heat pump has reported nothing for more than **3 hours**,
- the compressor **stopped less than 30 minutes ago**. NIBE names this time in the user manual of the VVM 500. The heat pump does not start again then anyway,
- the **additional heat could start** because of the new value. Its start point moves along with the start value. Nothing is written if the degree minutes are less than 100 DM above the new point (our own value). This needs the source *degree minutes*. If you chose one and it says nothing, no value closer to zero is written,
- there were already **two writes in 24 hours**,
- your **electricity grid operator blocks** the heat pump (only with your own entity for this, see below),
- a sensor you chose for the alarm, the alarm number or the utility lock is **unavailable or unknown**. It could hide an alarm. The status then shows *Readings missing*,
- Home Assistant **cannot save the lock time**, for example because the disk is full. The integration reads the saved file again before it writes.

The start value never gets closer to zero than **−60**, the factory setting of NIBE. Saved values from older versions that are closer to zero are set to −60. The warmer zones then keep at least 10 DM of distance.

Every write is **checked, not repeated**. After a command, the integration waits until the heat pump reports the new value. If it does not come in time, this counts as an error, and nothing is written again before the lock is over. If the value arrives late, the error is taken back. If myUplink refuses the command (code 400 to 499, except 408, which means that it took too long), waiting would be pointless. Then the message comes at once and names the reason, for example that Premium has ended (code 401 or 403). The integration cannot see beforehand whether Premium is active. But myUplink only offers the start value as a number entity if it can be changed.

Readings that cannot be real count as missing, for example an outdoor temperature below −100 or above 250 °C. These limits are our own and very wide. They only keep broken readings out of the statistics.

If the stored data about the last write is damaged, the automation turns itself off and the lock time starts again. The log names the damaged part.

The clock of Home Assistant can be wrong, for example right after a start. That is why the lock does not follow the clock. A timer counts it, but only while Home Assistant runs. It goes on after a restart. So the lock can never end too early, but it can last longer: if Home Assistant was off for an hour, the lock is an hour longer. For a change from before version 1.20.0, the clock still counts.

**If you remove the integration,** its evaluations and settings are deleted. Three things stay in a small file: the time of the last change, the lock and the counter of writes. If you set it up again, the lock goes on and the counter does not start again. The automation is off after every new setup.

The target value stays visible. The traffic light in the overview shows the reason. If the connection to the heat pump is gone, the light only turns red after **10 minutes** (our own value), because short interruptions are common. Nothing is written from the first second on.

The alarm number **183** is no alarm. It means that a defrost is running. Nothing is written then either.

### Outdoor sensor

This part is only for you if you chose an outdoor sensor that does not belong to the heat pump. The sensor of the heat pump needs nothing.

The outdoor temperature decides which start value is set. So the integration has to know that the sensor is still alive. If it has reported nothing for 3 hours, nothing is written, and the traffic light turns red.

- **Check the battery and the connection first.**
- **Some sensors only report when the temperature changes.** If it stays the same for 3 hours, for example in fog, they look silent although they are fine. As soon as the temperature changes, they are back. The 6-hour average then needs up to 3 hours of new readings.
    - **Template, group and other helpers:** choose the real sensor behind the helper instead.
    - **MQTT:** set `force_update: true` for the sensor. It then reports every message, also with the same temperature.
    - **Or choose the outdoor sensor of the heat pump.** It reports every few minutes.

There is no exception for such sensors. The integration cannot tell steady weather from an empty battery, and a wrong temperature would lead to a wrong start value.

### Help for an alarm

If the heat pump reports an alarm, the top of the overview shows what it means, what you can check yourself, where you find it and when to call the service. The push message says the same, only without the places. Without an alarm, nothing is shown.

- **You need** the source *Heat pump alarm* or *Number of the active alarm* ([sources](#electricity-performance-room-and-additional-heat-optional)). With the number, the help is more exact.
- **Help for a number** exists for systems of the F series with an outdoor unit: 1 to 3, 6, 7, 10 to 12, 15, 16, 20 to 22, 25 to 29, 31, 33 to 39 (a sensor without a usable reading), 52, 156, 162, 163, 180, 184, 220, 221, 223, 224, 227 to 230, 232, 254, 261 to 268, 271, 272, 277 to 281, 341, 344, 346 and 404. The number has to come from parameter 45001 of myUplink or register 45001 of a local connection. The S series uses other numbers for the same faults, so it gets the general help, as do ground source and ground water heat pumps.
- **High and low pressure (220, 221, 344, 346)** mean the refrigerant circuit, not the water pressure of the heating. Topping up water does not help against low pressure. Only a professional may work on the refrigerant circuit.
- **Water pressure:** 0.5 to 1.5 bar is normal. If it often drops to 0 or rises to 2.5 bar, call your installer (NIBE, user manual VVM 320, UHB EN 2028-7, page 21).
- **Filter alarm (184)** is a reminder that the air filter of the ventilation has to be cleaned. The time between two reminders is set on the heat pump, so it comes back regularly.
- **Overheating protection (52)** of the additional heat is reset by the service, because it is behind the screwed front.
- **Where to find it:** the places of the display, the serial number and the menus are those of the VVM 320. The manuals do not describe where the pressure gauge, the filters and the grille are, so the help says where they usually are.
- **What the display says always counts more** than the help of the integration.
- The integration does not reset an alarm. While one is active, it writes nothing.

Sources: installer manual F2040 (IHB EN 1848-8, alarm list), service manual F2040 (SEM GB 1503-1) and installer manual F2120 for the meaning of the numbers, the alarm list "Emmy display" (1747-1) for the sensors, 180 and 184, user manual F750 (UHB EN 1835-1) and installer manual VVM 320 (IHB EN 2028-11) for 52, and the user manuals VVM 320 (UHB EN 2028-7), F2040 (UHB EN 1826-5), F135, F370 and F750 (air filter) for the steps. To switch a fuse on again only once is our own, careful advice.

### Push messages

Choose them under *Configure → Monitoring and push messages*. They are sent with the actions you entered under *Notification*, once per event.

| Message | When |
|---|---|
| Heat pump alarm | alarm active for more than 5 minutes, with [what you can check yourself](#help-for-an-alarm), plus a message when it ends |
| No new readings | nothing new for one hour, or the heat pump has been offline for one hour (our own value) |
| Additional heat outside legionella protection | additional heat on for 15 minutes, but not while the hot water is heated up against legionella |
| Additional heat about to start | degree minutes less than 100 DM above the point where the additional heat starts, for 10 minutes |
| Hot water too cold | top of the tank (BT7) below the minimum for 2 hours |
| Dew point too close | while the heat pump cools, the supply is less than 2 K above the dew point in the room for 10 minutes. Needs the two sensors for the dew point ([more](#figures-for-cooling)). Off for setups from before version 1.17.0 until you select it |
| Many cold starts | the average of the last 14 days is above 15 cold starts a day ([more](#many-cold-starts)). Off for existing setups until you select it |
| Unusual defrost | a defrost in mild weather begins, and it is the 4th or later above +7 °C on this day, or at least the 2nd above +10 °C (adjustable) in 14 days. At most every 6 hours. Never because of the length ([why](#defrosts-in-mild-weather)) |

- **If a reading is missing**, for example because a sensor is unavailable for a moment, everything stays as it is. An alarm is not reported as ended, and the waiting time of a message does not start again. Only if the reading is missing for more than 15 minutes, a waiting time that has not led to a message yet starts again. The 15 minutes are our own value.
- **After a restart of Home Assistant**, the integration still knows what it has reported. A running alarm is not reported again, and you still get the message when it ends. Waiting times start again.
- **If you turn a message off**, nothing more is sent for it, also no "alarm ended".

If you already have your own automation for cold hot water, turn one of the two off. Otherwise you get the message twice.

**Example for a message to your phone.** Enter this under *Configure → Notification*. Replace `my_phone` with the name of your phone in the Home Assistant app:

```yaml
- action: notify.mobile_app_my_phone
  data:
    title: "{{ title }}"
    message: "{{ message }}"
```

### Margin to the additional heat

The additional heat starts when the degree minutes fall a certain amount below the start value of the compressor. The factory setting is 700 DM on the VVM and 400 DM on the SMO 40 and F1255 (menu 4.9.3, S series: menu 7.1.10.3, *Relative DM start additional heat*). The integration shows this point, the margin right now and the smallest margin of the day. If the smallest margin is below 300 DM, the heat pump could hardly keep up with the heating. This can happen on very cold days. If it happens more often, check the dirt filter and the heating curve or ask your heating installer. Another start value does not help here, because the point where the additional heat starts moves along with it. If your heat pump has another number than 700 DM, enter it in the settings as well.

The smallest margin of the day is worked out with the start value that applied at that moment. So it does not shrink when the automation changes the start value during the day.

### Hot water

With the sensors BT6 (charging) and BT7 (top), the integration shows how often and how long hot water was made each day, how much electricity it used and its share of the total. It also shows when the tank was last hot enough for legionella protection. It reads that temperature from the heat pump if you added the source, and shows it on the page *Details* as *Legionella protection heats to*. Otherwise the value from the settings applies. If no such heat-up was found in more than 14 full days of readings, the overview shows ⚠️ *not detected yet*. This line does not change the traffic light. Then check whether the periodic increase is turned on (menu 2.9.1) and whether the right sensor is selected for *Hot water charging (BT6)* under *Configure → Sources, evaluation and weather forecast*. If you choose another sensor, the days are counted again. Days recorded before version 1.15.1 do not count, because the readings of BT6 were not counted per day yet.

### Efficiency over months

- **Heating electricity per degree day:** Degree days measure how cold a month was (20 °C inside, heating below 15 °C outside, VDI 3807). Dividing the heating electricity by them makes months with different weather comparable. Lower is better. Only complete days count. The electricity for hot water is left out, because it hardly depends on the weather. In a well-insulated house it would otherwise make up a large part of the value. Everything the heat pump uses while it makes hot water counts as hot water, also the immersion heater. Standby electricity counts as heating. Your electricity meter should report a new value at least every 15 minutes, better every 5. The integration counts each step for what the heat pump is doing at that moment, so with a meter that only reports once an hour, part of the hot water can end up under heating. A sensor for the power in kW does not have this problem if it reports often. Until version 1.15.1, hot water was included, so the values were higher. Days from that time are corrected if a sensor for the compressor frequency was selected. Only hot water made by the immersion heater alone is still included for these days. Without a sensor for the frequency, they still include all hot water.
- **Performance factor per month**, separate for heating and hot water (each needs at least 1 kWh of electricity in the month, our own value), plus a table by outdoor temperature (in steps of 3 degrees). This is an **estimate to show trends**. Only the current month is rated, against earlier months in the same temperature range.
- **Electricity during an outage:** if myUplink cannot be reached or Home Assistant restarts, the meter goes on counting. When it is back, the integration adds the difference to the day, but only up to 6 hours later. After that, nobody knows on which day the electricity was used. It counts as hot water or cooling if the heat pump did that before and after. An outage over midnight is shared between the two days by its time. The meter for the cooling energy is treated the same way. Neither goes into a performance factor, also not into the one of today, because the heat of that time is unknown. If you choose another meter, the count starts again with it. This needs a meter in kWh. The 6 hours are our own value.
- On its first start, the integration fills the tables with the last 10 days from the history. After that it keeps days for a little over a year and months for two years.

### Heating curve

If you added a room temperature, the integration compares the 7-day average with the reference, the temperature you want. If it is more than half a degree too warm, it suggests to check lowering the heating curve by 1. If it is too cold, it suggests raising it by 1. You find the heating curve on the heat pump (menu 1.9.1.1, S series: menu 1.30.1). The integration never changes the heating curve itself.

### Reference room

The reference room is optional. Choose the room that should be the warmest and that gets too cool first when all valves are fully open. Often this is the bathroom. If it is warm enough there, it is usually warm enough in the other rooms too. The room is only shown and does not change anything on the heat pump. It is not the room that happens to be the warmest right now. Sun, a stove or many devices distort the reading.

Without a reference room, only the room temperature counts, usually the room sensor of the heat pump (BT50). The reference room has its own reference temperature. The overview compares the average of the last 24 hours with it. The value appears once there are 12 hours of readings, with the history of Home Assistant usually at once.

**If the reference room is too cool** (more than 1 °C, our own value), go through these steps in this order. Wait one to two days after each step.

1. Are the valves in this room fully open?
2. If other rooms are too warm, close them a little at the heating manifold. Then more water flows here. Enough water has to flow overall ([minimum water flow](#supply-minus-return-and-the-water-flow)).
3. If that is not enough, raise the heating curve by 1. The overview leaves this step out if the house is already too warm on average.

**If the reference room is too warm,** turn down its thermostat first. The heating curve affects the whole house.

**If the house is too warm on average, but the reference room is too cool,** the integration does not suggest lowering the heating curve, because that would make the reference room even cooler. It suggests distributing the heat better first. The sensor *Heating curve* then shows "fine". Apart from this case, the hint for the heating curve only uses the room temperature. The reference room never changes the start value or the traffic light.

### Change log

The Settings view shows 30 changes, the newest first: when, what, from which value to which, and by whom. If there are more, the changes of one sender within 24 hours fill at most 20 rows (our own value), as long as there are others to show. The newest change of each setting comes first. So nobody can hide a change by making many others. It contains:

- **The start value of the heat pump.** The last 100 changes are kept, with the outdoor temperature or the forecast that decided, and the result. *Check now* is named if you pressed it. After 10 changes from outside by the same sender within a day (our own value), further ones are added to the newest entry, with their number. All of them count for the limit of two writes per day.
- **The settings of this integration:** the switch *Automation*, the pause, the comparison, the weather forecast and the sliders for zones, buffer, lock and reference temperatures. It does not matter whether you use the dashboard, an automation or the form. The last 200 changes are kept.
- **The other settings of the heat pump,** for example the ventilation speed or the hot water temperatures. The integration watches every number, selection and switch that myUplink (or *Nibe Heat Pump*) offers for your heat pump. So it also notices what you change in the app or on the display. The entity has to be turned on in Home Assistant, otherwise nobody can see the change. Settings that myUplink does not offer are missing.
- **Values that you add yourself** under *Sources, evaluation and weather forecast → More values in the change log*, for example of another device.

The integration only watches these values and never changes them. It looks once a minute, so a change that is undone right away can be missing. A change that happened while Home Assistant was off is listed with the time of the restart. For each entity and each setting, at most 10 changes by the same sender are kept within a day (our own value), so that a restless value does not push everything else out of the list. Changes by hand, from outside and those of each automation count separately. After 10 of them, only the newest further one is kept, so the list always ends with the real value. If you choose the same pause or comparison again, it begins anew, and the log says *started again*.

**By whom?** If an automation or a script did it, you see its name. myUplink can report a change some minutes later without saying who made it. That is why the integration remembers who sent a command to one of these entities in Home Assistant, and compares it with a change within the next 5 minutes (our own value). If nobody did, the change came "from outside": from the app, the display or another system. The name can be wrong if you change the same value in the app in just that time. Moving a slider several times within 5 minutes is one line.

The names of your automations stay in your Home Assistant. They are left out of the diagnostics file.

Changes of the start value that did not come from the integration are listed too (✋), for example from the app, the display, a script or another system. For an automation or a script you see the name (⚙️). They also count as EEPROM writes, because they wear out the memory just the same. The integration compares the value once a minute, so it can miss a change that is undone right away. If it happens at least twice in 7 days while the automation is on, you find a message under *Repairs*. The 2 and the 7 days are our own values.

### Utility lock

In some countries the grid operator may switch heat pumps off for a while. myUplink has values that look like this (for example "Blocked compressors"), but their meaning is not documented. So the integration does **not detect this by itself**. If you have a signal for it, for example a contact on the ripple control receiver as a `binary_sensor`, enter it as *Utility lock* in the sources.

**The integration never controls such a lock.** A lock by the grid operator (in Germany § 14a EnWG) or a signal for cheap or solar power (SG Ready) belongs on the inputs of the heat pump. Your installer connects a contact there. That works without Home Assistant, and it does not wear out the memory of the heat pump, as writing settings all the time would.

### Many cold starts

The push message *Many cold starts* comes if the average of the last 14 days is above 15 a day. That is 5,500 a year, and 9 out of 10 systems in the field test of the Fraunhofer ISE stayed below it. It comes once. The next one is only possible after the average was at 10 or lower, our own target. New setups have it turned on.

### Water flow while defrosting

To melt the ice, the heat pump needs a lot of water from the heating circuit. For the F2040-8, NIBE names at least 0.19 l/s, which is 11.4 l/min, and a volume of at least 50 liters. The overview compares the average of the defrosts of the last 14 days with it, once there are 15 minutes of readings (our own value). You can change the minimum. The volume cannot be measured. So keep the heating circuits open, above all with underfloor heating.

### Left out on purpose

Raw pressure and refrigerant values, Smart Price Adaption and noise measurement. Raw values without context do not help with the settings, and the other two have nothing to do with the start value.

## If myUplink is gone for a long time

The heat pump does not need the internet. It keeps heating with the last start value, and everything on the display works. The integration writes nothing in that time, also not with *Check now* or after restarts of Home Assistant.

- After one hour you get the push message *No new readings*, once per outage.
- After one day, the overview says which start value fits which weather. Then you can set it on the display yourself (menu 4.9.3, S series: menu 7.1.10.3). When the connection is back, this counts as a change from outside.
- When the connection is back, the integration first collects 3 hours of outdoor temperatures. By itself it only writes after the new value has fitted for 6 hours. All other checks apply too.
- Starts from the time of the outage count for the day on which the connection came back, without a kind. The averages per day leave the time out.

**If myUplink was hacked or you do not trust it:** turn the switch *Automation* off, change your password there, and remove access of apps you do not know. This integration only writes your own three start values (or the value of a comparison), and not if there were already two writes in 24 hours. But whoever has access to your myUplink account can change settings of the heat pump directly. Nothing in Home Assistant can prevent that. If in doubt, disconnect the heat pump from the internet. A [local connection](#local-connection-modbus-or-nibegw) works without the cloud.

## Local connection (Modbus or NibeGW)

Instead of myUplink, you can use the integration [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) of Home Assistant. **This is new and was only tested with simulated values, not on a real heat pump.** Please report what you find. If you have both, myUplink is suggested.

1. Turn on the entities there. They are all off at first. The form of the setup lists the ones it found.
2. Leave *Connection of the heat pump* empty, there is no such sensor. While the entity of the start value is unavailable, the heat pump counts as offline.
3. Priority, compressor and defrost can be words there (for example HEAT, STOPPED, NO). The integration translates them. It treats an unknown word as a missing reading and writes nothing.

| Series | Start value | What to know |
|---|---|---|
| F730, F750 | 47206 | The form finds everything. |
| S1155/S1255, S1156/S1256, S330/S332, S2125 | 40098 | The form finds everything that is needed. With S330/S332 and S2125, the compressor frequency is missing, so there are no runtimes. |
| VVM 225 to 500 | 47206 | The register library describes the compressor status (44457) only as "On/Off". If your heat pump reports 0 and 1 there, the status stays at "compressor is starting" and nothing is written. Please report which numbers you see. |
| SMO 20/40, SMO S40 | 47206, 40098 | There is no register for the supply temperature BT2. Choose the sensor that measures your supply by hand. For the SMO 20/40, the note about the compressor status applies too. |
| F1145 to F1355, F1155/F1255 | 47206 | There is no register that says whether a defrost is running, and the setup needs one. So the setup cannot be finished yet. |
| S320/S325, S735, VVM S320/S325, VVM S500, F370/F470 | not in the library | The start value cannot be set this way. |

The integration only accepts these two registers as start value. The integration *Nibe Heat Pump* shows a new value at once, also if the heat pump refused it. That is why a write only counts as confirmed with the next reading.

The dashboard, the messages and the forms do not mention myUplink then. They name the display of the heat pump or *Nibe Heat Pump* instead. Cooling and the additional sources are not found by themselves, choose them by hand.

## Switch from the old automation or blueprint

This project used to be a blueprint. The integration replaces it, and the blueprint is no longer maintained. An existing automation keeps running until you turn it off. The old files are still available in [version v.1.0.0](https://github.com/fubu2k/nibe-start-value-automation/tree/v.1.0.0).

1. Turn the old automation **off** before you turn on the new one. Otherwise both change the heat pump. If another active automation still uses the start value, the integration warns you under *Repairs*.
2. The setup copies the values of your running automation (the blueprint or the hand-written version it came from): stages, thresholds, hysteresis, lock time, waiting time, the limits for the safety checks and the counter of write commands. The form tells you which automation they come from. Anything that cannot be read safely keeps its default value.
3. The length of the lock is copied, but at least 12 hours apply. A lock that is running right now is not copied. If the old automation has just changed something, wait 12 hours before you turn on the new one.
4. Enter your notification under *Configure → Notification*. Use the variables `title` and `message`. The old names `nachricht_titel` and `nachricht_text` still work.
5. If everything runs well for a few days, you can delete the old automation, the helper package and the old dashboard.

## Language

Go to *Configure → Dashboard, language and guide values* and choose *Same as Home Assistant*, *Deutsch* or *English*. This sets the language of the dashboard texts, the ratings and the push messages for everyone at home.

Names of entities and the settings forms always follow the language in your own Home Assistant profile. If your Home Assistant uses another language, you get English.

## Menus of your heat pump

NIBE uses two different menus. Texts, hints and push messages name the numbers of yours. The table *Menus of your heat pump* on the page *Settings* shows the most important settings and what can be selected. The rows for cooling only show while cooling is evaluated.

| Menus | Heat pumps | Start value |
|---|---|---|
| VVM, SMO and F series | VVM 225 to 500, SMO 20/40, F series | menu 4.9.3 |
| S series | VVM S320 and other VVM S, SMO S30/S40, S1155, S1255 and others | menu 7.1.10.3 |

**How the series is recognized:** with myUplink by the name of the model, with a local connection by the register of the start value. If neither says it, both numbers are shown. You can choose the series under *Configure → Dashboard, language and guide values*. This only changes the texts, nothing on the heat pump.

**Sources:** NIBE manuals of the VVM 225, VVM 310, VVM 320, VVM 500, SMO 40, F1255, VVM S320, SMO S40 and S1155. The document numbers are in `menus.py`. For other models of a series, the numbers were not checked one by one. Ranges and factory settings can differ with the model and the software version.

**Numbers that do not fit every model** name the model: menu 5.11.1.2 sets the speed of the heating pump on the VVM 320, but of the charge pump on the VVM 310 and VVM 500. The SMO S40 has no menu 7.1.2.2.

## Your own version of the dashboard

"NIBE heat pump" appears in the sidebar by itself. Cards for entities you did not select are left out. If you rename an entity, the dashboard still works. You cannot edit it directly. To make your own version, run the action `nibe_gm.get_dashboard` in the developer tools and paste the result into a dashboard of your own. You can hide the built-in one under *Configure → Dashboard, language and guide values*.

## Network and security

The integration opens no connections of its own and knows no passwords. It reads states in Home Assistant, calls `number.set_value` and sends push messages only through the actions you enter yourself. Only myUplink talks to the cloud. You do not need extra firewall rules.
