# Concept: evaluation of cooling (version 1.17.0)

Status: concept, agreed with the owner on 2026-12-23. All five pull requests of section 7 are done: detection, figures,
dashboard, schedule and hints. Released with version 1.17.0. The questions in section 8 are still open.

Some NIBE heat pumps can also cool through the underfloor heating. Until now the integration only looks at heating
and hot water. This concept describes how cooling gets its own readings, charts and hints.

**The most important rule:** for cooling, the integration only reads. It writes nothing to the heat pump and switches
nothing. The only value it ever writes stays the compressor start value (menu 4.9.3).

## 1. What we can reuse

| Building block | Today | For cooling |
|---|---|---|
| `StepHistory` (`history.py`) | Time-weighted means and segments | Unchanged: cooling runtime, mean frequency, supply temperature at a stop |
| `CompressorTracker` and `StartKind` | Counts starts with the start counter and sorts them into cold, after defrost and mode switch | A new kind `cooling`. The check against the counter for short runs is already there |
| `mode_of()` (`monitor.py`) | 30 = heating, 20 = hot water, everything else = idle | A fourth mode `cooling`. Today cooling counts as idle |
| `Monitor.tick` and `Day` | Sums per day for electricity, spread, flow and hot water | New fields per day, built like `hw_energy` and `spread` |
| `Day.degree_days`, `months()` | Heating degree days, table by month | Cooling degree days and new columns next to them |
| `_monitored`, `_counter`, `_minutes` (`sensor.py`) | A sensor only exists if its source is selected | The same for every cooling sensor |
| `_question`, `_charts`, `_bars`, `_lines`, `averaged` | Four questions with charts for 24 hours, 30 days and 12 months | The same four questions with charts for cooling |
| `async_detect_entities` (`config_flow.py`) | Finds myUplink entities by the end of their `unique_id` | A second table with the parameters for cooling |
| Store, repairs, `t()` | State survives a restart, German and English | Cooling season, last cooling run, chosen view |

New: three modules without Home Assistant imports. `cooling.py` holds the detection, the season, the cooling runs, the
stops at the limit and the dew point, `cooling_schedule.py` the recommended schedule and `cooling_hints.py` the hints.

Three things in today's code change **only if cooling is evaluated**:

- **Electricity for cooling counts as heating electricity today.** `months()` works out heating electricity as total
  minus hot water. In months with both heating and cooling, this raises *Heating electricity per degree day*. From
  1.17.0 on, electricity for cooling is taken out. Days recorded before cannot be corrected.
- **Cooling starts count as cold starts today**, also in *Cold starts per year* and *Runtime per cold start*. From
  1.17.0 on they are counted on their own.
- **The fallback detection needs a guard.** During a defrost, the supply is colder than the return too. So the rule
  "supply at least 0.5 K below return" only counts without a defrost and while the outdoor average is above the
  heating stop.

## 2. myUplink parameters and how the entities are found

The search works as before: entity registry, platform `myuplink`, matching domain, `unique_id` ends with
`-<number>`. Names and language do not matter. Entities that are turned off are found as well. The form and the
repair hint then name the entity that has to be turned on.

| Number | Meaning | Domain | Used for | Needed for cooling |
|---|---|---|---|---|
| 47374 | Start cooling (menu 4.9.2) | number | Cooling season | yes |
| 44270 | Calculated supply temperature for cooling | sensor | Target line, hint "target too close to the limit" | no |
| 47343 | Start active cooling (menu 1.9.5) | number | Line in the chart of the degree minutes | no |
| 44302 | Cooling energy, compressor only (kWh) | sensor | Cooling energy per day, performance factor | no |
| 40737 | Operating hours, of which cooling | sensor | Cooling hours, cross-check of the runtime | no |
| 48731, 48739, 47335 | Cooling curve, offset, time between heating and cooling | sensor / number | Shown on *Details* since 1.30.0, the curve picks the menu in the hints | no |

Already selected today and used as well: 49994 (priority), 40067 (outdoor average), 47375 (heating stop), 40008
(supply), 40012 (return), 44701 (frequency), 44064 (compressor status), 44703 (defrost), 44069 (start counter),
40941 (degree minutes) and the electricity meter.

- **All of them are only read**, also the number entities 47374, 47343 and 48739.
- **Priority 60 means cooling** according to the list of values that myUplink reports for a VVM 320. This could not be
  checked on a running system yet. That is why there is a fallback (section 3).
- **48241 "cooling permitted"** is not used as a condition. It is unclear whether it shows the one-time release of
  cooling by the installer or the current state. It only appears in the diagnostics.
- **The five points of the own cooling curve** are not needed. The hint works with the real target (44270).
- **Degree minutes:** there is no separate parameter for cooling on a system without an extra cooling accessory. The
  existing one (40941) is used.
- **The minimum supply temperature for cooling** (menu 1.9.3.2) is not reliably available in myUplink. It becomes an
  option with the factory value of 18 °C.
- **Own group:** the sources for cooling go into `COOLING_ENTITIES`, not into `EXTRA_ENTITIES`. Otherwise the
  fingerprint of the evaluation per start value would change and its counted days would be lost.

## 3. Detection

**Cooling is running** if one of these is true:

1. The priority (49994) shows 60.
2. The compressor runs (frequency above 0, or compressor status "running" without a frequency sensor), the supply is
   at least 0.5 K below the return for 3 minutes, no hot water is made, no defrost is active and the outdoor average
   (40067) is above the heating stop (47375).

**Cooling season:**

- On, if the outdoor average (40067) is at or above *Start cooling* (47374), or if the heat pump cooled within the
  last 24 hours.
- Off, if the average is below *Start cooling* and there was no cooling for 72 hours.
- In between, the state stays as it is. It survives a restart.
- The heating stop is not used to switch back. On some systems it is set so low that the summer view would stay
  until autumn.

**View:** a selection *Auto / Heating / Cooling*. A helper entity *Cooling view active* is on if the selection is
*Cooling*, or if it is *Auto* and the cooling season is on. The dashboard only needs this one condition.

## 4. New entities, options and cards

Keys never change later. Names can.

### Entities

| Type and key | German | English | Pull request |
|---|---|---|---|
| binary_sensor `cooling_active` | Kühlung läuft | Cooling running | 1 |
| binary_sensor `cooling_season` | Kühlsaison | Cooling season | 1 |
| binary_sensor `cooling_view` | Kühl-Ansicht aktiv | Cooling view active | 1 |
| select `view` | Ansicht (Auto / Heizen / Kühlen) | View (Auto / Heating / Cooling) | 1 |
| sensor `cooling_starts_today` | Kühlstarts heute | Cooling starts today | 2 |
| sensor `cooling_runtime_today` | Kühl-Laufzeit heute | Cooling runtime today | 2 |
| sensor `cooling_runtime_per_start_today` | Laufzeit pro Kühlstart heute | Runtime per cooling start today | 2 |
| sensor `cooling_runtime_per_start` | Laufzeit pro Kühlstart (7 Tage) | Runtime per cooling start (7 days) | 2 |
| sensor `cooling_aborts_today` | Abbrüche an der Grenze heute | Stops at the limit today | 2 |
| sensor `cooling_abort_share` | Anteil Abbrüche an der Grenze (7 Tage) | Share of stops at the limit (7 days) | 2 |
| sensor `cooling_spread_today` | Spreizung beim Kühlen heute | Spread while cooling today | 2 |
| sensor `cooling_flow_today` | Durchfluss beim Kühlen heute | Flow while cooling today | 2 |
| sensor `cooling_frequency_today` | Frequenz Mittel beim Kühlen heute | Mean frequency while cooling today | 2 |
| sensor `cooling_cold_today` | Kälte heute | Cooling energy today | 2 |
| sensor `cooling_electricity_today` | Kühlstrom heute | Cooling electricity today | 2 |
| sensor `cooling_performance` | Arbeitszahl Kühlen (7 Tage, Schätzung) | Cooling performance factor (7 days, estimate) | 2 |
| sensor `cooling_degree_days` | Kühlgradtage gestern | Cooling degree days yesterday | 2 |
| sensor `cooling_supply_min` | Mindestvorlauf Kühlung (from the settings, for the line in the chart) | Minimum supply temperature for cooling | 3 |
| sensor `dew_point` | Taupunkt im Raum | Dew point in the room | 2 |
| sensor `dew_point_margin` | Abstand Vorlauf zum Taupunkt | Supply margin to the dew point | 2 |
| sensor `cooling_schedule` | Empfohlenes Zeitprogramm Kühlung | Recommended cooling schedule | 4 |

- A **stop at the limit** is the end of a cooling run at which the supply was at most 0.3 K above the minimum supply
  temperature. The heat pump then switches off and sets the degree minutes to 0.
- The **performance factor** only exists over 7 days. The counter for the cooling energy counts in coarse steps, so a
  value per day would jump.
- The **cooling hours** (40737) are shown straight from myUplink, without an own sensor.
- Every new value gets a `state_class`, so that the charts for 30 days and 12 months work.

### Options: new menu item "Kühlung" / "Cooling"

| Key | German | English | Default |
|---|---|---|---|
| `cooling` | Kühlung auswerten (Automatisch / An / Aus) | Evaluate cooling (Automatic / On / Off) | Automatic |
| eight sources | one field per parameter, filled in by the `unique_id` | the same | found or empty |
| `cooling_supply_min` | Mindestvorlauf Kühlung | Minimum supply temperature for cooling | 18 °C |
| `cooling_runtime_good` | Ziel: Minuten pro Kühllauf (eigener Zielwert) | Target: minutes per cooling run (own target) | 60 |
| `cooling_starts_max` | Ziel: höchstens Kühlstarts pro Tag (eigener Zielwert) | Target: cooling starts per day at most (own target) | 10 |
| `cooling_flow_min` | Mindestdurchfluss beim Kühlen | Minimum water flow while cooling | 9.0 l/min |
| `humidity`, `dew_room` | Luftfeuchte und Temperatur im Raum (optional, für den Taupunkt) | Humidity and temperature in the room (optional, for the dew point) | empty |
| `pv_surplus` | Sensor für PV-Überschuss (optional, für das empfohlene Zeitprogramm) | Sensor for solar surplus (optional, for the recommended schedule) | empty |
| `cooling_at_night` | Nachts kühlen | Cool at night | off |
| `cooling_hours_max` | Höchstens Stunden am Stück kühlen (eigener Wert) | Hours of cooling in one go at most (own value) | 4 |

*Automatic* means: cooling is evaluated as soon as the entity for *Start cooling* (47374) is turned on in myUplink.

A new push message `dew_point` ("Taupunkt zu nah" / "Dew point too close") warns below 2 K. For existing setups it is
off until the user selects it.

### Guide values and their sources

| Value | Source |
|---|---|
| Minimum supply 18 °C | Factory value of the VVM 320. NIBE: with underfloor cooling, the minimum supply temperature must be limited to prevent condensation |
| Minimum flow while cooling 9 l/min for the F2040-8 | NIBE installer manual F2040 (IHB EN 1848-8, page 65: 0.15 l/s), checked again on 2026-12-24 |
| Cooling degree days: base 21 °C, only days with a mean of 24 °C or more | Eurostat |
| At least 60 minutes per cooling run, at most 10 cooling starts per day | Our own targets, adjustable |
| Stop at the limit: at most 0.3 K above the minimum supply | Our own value |
| Dew point margin 2 K | Our own value. Trade sources name 1 to 2 K |

### Dashboard (only cards that Home Assistant brings along)

- **Overview:** a block "Kühlung" / "Cooling" with starts, runtime per start, stops at the limit, water flow and the
  margin to the dew point, next to their targets. Only visible in the cooling view.
- **History:** the four questions stay. In the cooling view, each one shows its version for cooling:

| Question | 24 hours | 30 days and 12 months |
|---|---|---|
| Ist es kühl genug? / Is it cool enough? | Room, reference room, outdoor | Room, cooling degree days |
| Läuft sie ruhig? / Does it run calmly? | Frequency; degree minutes with the line *Start active cooling*; cooling starts per hour | Starts, runtime per start, stops at the limit |
| Wie viel Strom braucht sie? / How much electricity does it need? | Cooling electricity per hour | Cooling energy, cooling electricity, performance factor |
| Fließt die Kälte gut ab? / Does the cold flow well? | Supply, target for cooling, return, line of the minimum supply, dew point | Spread and flow while cooling |

- **History, below the questions:** the card "Empfohlenes Zeitprogramm Kühlung" / "Recommended cooling schedule"
  (section 5).
- **Details:** a new topic "Kühlung" / "Cooling" with all readings and a short explanation.
- **Settings:** the selection *View*.

The switch uses the visibility condition that sections bring along, on the entity *Cooling view active*. It works at
once, without reloading the page. The current Home Assistant documentation has to be checked before this is built.
If it does not work as expected, the dashboard decides while it is loaded. It is rebuilt on every request anyway.

## 5. Pauses: the integration recommends, the user sets them

Pauses matter for underfloor cooling. While the heat pump pauses, the floor takes up heat from the room again. Without
pauses, the floor gets cold quickly, the supply temperature drops to the minimum and the heat pump switches off after
a short run.

Decision of the owner: **the integration does not switch or write anything for this.** It shows which time periods
to enter in the cooling schedule of the heat pump (menu 1.3.2, S series: 6.2). The user enters them on the display, once.

The card shows:

1. Up to two time periods per day, in the form of the menu, with the menu number.
2. Without readings: a first suggestion. Cool from 8:00 to 12:00 and from 18:00 to 22:00, pause in between and at
   night. It is marked as our own suggestion. (Until 2026-12-24 the plan was one period from 10:00 to 17:00. The owner's
   experience: after about 5 hours in one go, the floor is too cold and the runs get short.)
3. With readings: a suggestion from the hours in which runs end at the limit, from the runtime per cooling start and,
   if selected, from a sensor for solar surplus (hours with surplus).
4. The option *Cool at night* makes the second period 22:00 to 24:00.
5. The suggestion only changes if at least 7 days with cooling clearly speak for other times. A sentence says why.
6. A short reason in simple words, and how to tell after a week whether it helped: fewer stops at the limit, longer
   runs.
7. Both the times for cooling and the times of the pause. The NIBE manual is not clear about whether a period in menu
   1.3.2 allows or blocks cooling. Checked again on 2026-12-24: pages 31 and 32 of the user manual UHB EN 2028-7
   contradict each other. The manuals of the VVM 310, VVM 500 and SMO 40 say that it blocks cooling. For the S
   series it is menu 6.2. Its manual does not explain what a period means, so the card says that this is not confirmed.

The rule with its points and two examples is in the [guide](guide.md#recommended-cooling-schedule). It lives in
`cooling_schedule.py`, without Home Assistant imports. The sums per hour are kept for at most 14 days with cooling.
The known limits of the rule are listed there too. Check them again with real readings in summer 2027.

Background on day and night. The card only names the second and third point, and only with *Cool at night*:

- At night the heat pump works a little more efficiently, because the air is cooler. NIBE states for the F2040-8 at
  full output an EER of 3.50 at 27 °C outside and 3.08 at 35 °C.
- Electricity from your own solar panels usually costs far less than electricity from the grid. This outweighs the
  better efficiency at night, unless you have a battery or a cheap night tariff.
- A floor needs two to three hours to react. Cooling in the afternoon makes the evening and the night pleasant.
  Cooling at 2 a.m. mostly cools the next morning.

Not planned: blocking cooling with a relay at an input of the heat pump, and writing *Start cooling* (47374). Both
were looked at. Writing a second value would break the first rule of `CLAUDE.md`.

## 6. Without cooling, everything stays as it is

- **One switch for everything:** cooling is only evaluated if the option is *On*, or if it is *Automatic* and the
  entity for 47374 is turned on. Otherwise there are no new entities, no repair hints and no new cards.
- **Dashboard test:** without cooling, the built dashboard is exactly the same as in 1.16.0. Sections for heating only
  get a visibility condition if sections for cooling exist.
- **Calculation test:** the same readings without sources for cooling give the same sums per day, starts and values
  per month as before. The new mode and the new kind of start only exist while cooling is evaluated.
- **Stored data:** only new keys with a default. `STORAGE_VERSION` stays 1. No existing key and no `unique_id`
  changes.
- **Missing sources:** if cooling is evaluated and a source is missing, the entity is unavailable, its card is left
  out and a repair hint names the myUplink entity to turn on.
- **Heat pump:** no new way to write. `coordinator_write.py` stays the only place that writes, and only the start value.
  During cooling it does not write today either: the priority is neither heating nor idle, and the outdoor average
  is above the heating stop. A test keeps it that way.

## 7. Pull requests

| Pull request | Branch | Content | Most important tests |
|---|---|---|---|
| 1 | `feature/cooling-detection` | `cooling.py`, table of parameters, menu item "Cooling", the two detection sensors, *Cooling view active*, selection *View*, repair hints | Detection with and without priority 60, a defrost does not count, season survives a restart, no entity without cooling, nothing is written |
| 2 | `feature/cooling-figures` | Mode and kind of start `cooling`, fields per day, all figures, dew point, push message | Stop at minimum + 0.3 K, short runs through the counter, heating figures unchanged without cooling |
| 3 | `feature/cooling-dashboard` | History switches, tile on the overview, topic on the details page, new pictures | Dashboard without cooling equals 1.16.0, German and English |
| 4 | `feature/cooling-schedule` | Card and sensor *Recommended cooling schedule*, options for solar surplus and night | First suggestion without readings, suggestion stays calm, nothing is written or switched |
| 5 | `feature/cooling-hints` | Hints with menu numbers, `docs/guide.md`, README, changelog complete | Every hint says what is wrong and what to do |

- Pull request 1 sets version 1.17.0 and starts the section in the changelog. The others add to it. The version is
  released at the end, when the owner asks for it.
- Every pull request runs `ruff`, `mypy`, `pytest` with at least 97 % coverage, the code review and the security scan.
  Findings go to the owner first.

Hints of pull request 5, each with the menu number for both NIBE menus (VVM and SMO, S series). The owner agreed to the thresholds
on 2026-12-24. All of them, with their sources, are in the [guide](guide.md#hints-for-cooling):

- The target of the cooling curve is less than 2 K above the minimum supply temperature.
- Many runs end at the limit. Check the cooling curve, the pauses and the speed of the heating pump while cooling (menu
  5.11.1.2): more flow lets the supply temperature drop more slowly.
- Cooling runs are short, or there are many starts.
- The water flow is below the minimum from the settings.
- The margin to the dew point is too small.
- The heat pump never cools although it is warm enough. Cooling has to be released once: on the F2040 in the installer
  menu (5.11.1.1), on the F2120 and the S2125 with a DIP switch. This is a job for the installer.

They live in `cooling_hints.py`, without Home Assistant imports, and show in the block "Cooling" on the overview. They
are an attribute of *Cooling view active*, so there is no new entity. They never name times and follow the card with the
schedule. The integration cannot see the schedule on the display.

Also in pull request 5: a repair hint (`dew_source_missing`) if a selected sensor for the dew point is turned off or gone.

## 8. Open questions for the first warm week

- Does the priority really show 60 while cooling, and do the degree minutes count upwards?
- ~~Does a period in menu 1.3.2 allow or block cooling?~~ Answered by the owner on 2026-12-24: on the reference system
  (VVM 320 E) it blocks cooling. The card says to enter the pauses.
- What does 48241 "cooling permitted" show?
- In which steps does the counter for the cooling energy (44302) count?
- myUplink reports every few minutes. How many short runs are missed, and does the start counter close the gap?
