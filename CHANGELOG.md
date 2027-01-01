# Changelog

## 1.40.2

**In short:** a second security check led to twelve small fixes. None of them was urgent. Most of them only matter if a sensor is faulty or a user with a login misbehaves on purpose.

**Change log**
- **Fixed: somebody who switched many things on and off could hide other changes.** If there are more than 30 changes, those of one person, automation or source within 24 hours now fill at most 20 rows, as long as there are others to show. The newest change of each setting comes first.
- **Fixed: a start value that jumps back and forth pushed all other entries out.** After 10 changes from outside within 24 hours, further ones by the same sender are added to the newest entry, for example *from outside, 25 changes*. All of them still count for the limit of two writes per day.
- **Fixed: some changes by hand were listed as *from outside*,** for example if a command named several entities in one text, or *all*.
- **Fixed: a change by hand could be listed under the name of an automation** that was only turned on or off at the same moment.
- **New: if you choose the same pause or the same comparison again, the log says so** (*started again*). The pause already lasted longer before, but nobody could see why.
- For the settings of the heat pump, the limit of 10 changes per day now counts for each sender separately, and the newest change is always kept.
- Web and mail addresses in names from other integrations are never shown as links.

**Load**
- **Fixed: very many commands could slow down Home Assistant.** The switches, selections, sliders and *Check now* now save and calculate at most once a second, and *Check now* fetches the forecast at most every 10 seconds. A command that changes nothing does nothing.
- **Fixed: a start counter that changes all the time could block Home Assistant for minutes during the first setup.** The recorded starts are now evaluated much faster and in the background, with the same results.
- **Fixed: the list of the writes within 24 hours and very long names from other integrations had no limit.**

**For developers**
- `AGENTS.md` has new rules, so that such problems do not come back.

Good to know: nothing changes in what is written to the heat pump and when. Your settings and your history stay. Version 1.40.1 was never published, its change is part of this version.

## 1.40.1

**In short:** the temperature of the legionella protection now has its unit.

- **Fixed: on the page *Details*, *Legionella protection heats to* only showed a number, for example 57 instead of 57 °C.** myUplink reports this setting without a unit. The integration now brings its own sensor for it, *Legionella protection heats to*. It is only there if you selected this temperature under *Sources, evaluation and weather forecast*.

Good to know: the integration only reads this temperature and never changes it. Nothing changes in what is written to the heat pump and when.

## 1.40.0

**In short:** the help for an alarm now appears by itself, also on a tablet on the wall where the page is always open. The status card is easier to read. A security check of the whole integration led to seven fixes, so that a faulty sensor or too many commands can no longer slow down Home Assistant. None of them was urgent.

**Overview and dashboard**
- **Fixed: the help for an alarm only appeared after you loaded the page again.** If the overview was already open when the alarm came, it only showed that there is an alarm, but not what you can check. The help now appears and disappears by itself. The push message was not affected.
- **Fixed: the same for the hints for cooling** on the overview.
- **Easier to read: the status card at the top of the overview.** The colors are darker, and the text on yellow is now dark instead of white. The card only redraws when one of its own values changes.
- **Fixed: the integration did not recognize a heat pump whose name myUplink splits in two,** for example *VVM* and *320 E*. It then showed the menus of both series. Now it only shows yours.
- **Fixed: on tablets and many notebooks, some names on the overview were cut off,** such as *Cold starts today*. Tiles with a long name now use the whole row there.

**Fixes from the security check**

Most of them only matter if a sensor is faulty or a user with a login misbehaves on purpose.

- **Fixed: very many or very long commands could fill the memory of Home Assistant.** The integration now only remembers 20 commands per sender for each entity, and no long texts.
- **Fixed: a source that keeps dropping out or flickers could slow down Home Assistant,** for example the heat output, the compressor frequency or the operating mode. The evaluation is now much faster, with the same results.
- **Fixed: the lists of starts and defrosts could grow without a limit.** Now the newest 5000 are kept. That is far more than a heat pump needs in 15 days.
- **Fixed: switching something on and off again and again pushed older entries out of the change log.** After 10 changes of the same setting by hand, or by the same automation, within 24 hours, only the newest further one is kept.
- **Fixed: the push message about an alarm could be held back** if the electricity source kept changing its unit between kWh and kW. The integration then reloaded again and again. Now it waits until the unit has stayed the same for 7 hours. Until then, the electricity shows no new values. If you changed the unit yourself, you can reload the integration right away.

**For developers**
- The large files of the integration and the tests are now sorted by topic. Everything that writes to the heat pump is in one file of its own.
- The rules for working on this repository are now in `AGENTS.md`, so that other tools and people find them too.

Good to know: nothing changes in what is written to the heat pump and when. Your settings and your history stay. The versions 1.33.3 and 1.33.4 were never published, their changes are part of this version.

## 1.33.2

- **Fixed: on narrow phones, for example with 360 pixels, some names were cut off,** such as *Cold starts today* on the overview and *Does the heat flow well?* on the page *History*. Tiles with a long name now use the whole row there. Next to a long heading, the small values only show where there is room for both. On wider phones, tablets and computers, the overview looks as before.

Good to know: only the look of the dashboard changes. Nothing changes in what is written to the heat pump and when.

## 1.33.1

- **Fixed: the name *Next change from* on the page *Settings* was cut off on a phone in German.** Its tile now uses the full width, like the other tiles with long names.

Good to know: only the look of the dashboard changes. Nothing changes in what is written to the heat pump and when.

## 1.33.0

**In short:** if the heat pump reports an alarm, you now see in simple words what you can check yourself. The page *History* has a new view for 7 days and no longer shows an average of the compressor. The integration names the menus of your heat pump, for the VVM, SMO and F series as well as for the S series.

**Alarm of the heat pump**
- **New: help for an alarm,** at the top of the overview and in the push message. It says what the alarm means, what you can check step by step, where you find it (for example the pressure gauge), and when to call the service. For many alarm numbers of the F series with an outdoor unit, the help fits the number, for example *High pressure*, *Fan fault* or *Clean the air filter*. For all others there is a general list: the text on the display, filters, the grille of the outdoor unit, heating circuits, water pressure, fuses.
- The push message for an alarm is not new. You turn it on under *Configure → Monitoring and push messages*. The integration only shows the help. It does not reset an alarm and writes nothing while one is active.

**History**
- **New: 7 days.** It shows the real course like *24 hours*, and electricity, starts, defrosts and runtime per day.
- **Changed: no average of the compressor any more.** For 30 days and 12 months, you now see how many hours it ran, and under *All charts* its highest frequency. The average counted the breaks as 0 and said little. The runtime is only known since the setup of the integration.
- **New: the additional heat in the chart for electricity.** It should be at 0 almost all the time. This needs the sources for the additional heat and for the electricity.
- **New: hot water for 30 days and 12 months,** with the lowest and the highest value.
- Titles now say whether a bar is the total of one hour, one day or one month.

**Menus**
- **New: a table *Menus of your heat pump* on the page *Settings*.** It shows the most important settings, their menu numbers and what can be selected, with the factory settings if NIBE names them. All of it comes from NIBE manuals.
- **New: the right menu numbers for your series.** NIBE uses two different menus. The start value, for example, is in menu 4.9.3 on a VVM 320 and in menu 7.1.10.3 on a VVM S320. The integration recognizes the series by the model or the register. If it cannot, it shows both numbers.
- **New setting *Menus of your heat pump*** under *Configure → Dashboard, language and guide values*. There you can choose the series yourself.

**Texts**
- Explanations, hints, forms and push messages speak of NIBE heat pumps in general and no longer only of the VVM 320 and F2040. Minimum water flows are different for each model, so look yours up in the manual. The default values did not change.
- **Fixed: some hints only named the menu of the VVM 320,** for example for legionella protection, the schedule for hot water and the minimum supply temperature for cooling.
- The factory setting for the start of the additional heat is 700 DM on the VVM, but 400 DM on the SMO 40 and F1255. The form says so now. Check your value there.
- The card with the cooling schedule names the menus of both series. For the S series, it says that the NIBE manual does not explain whether a period blocks or allows cooling.
- "From outside" in the change log can be the app, the website, the display or another system.
- The help for an alarm names the menus of both series too.

**Names on the dashboard**
- **Changed: clear names for all readings on the page *Details*.** *Cold today* is now *Cold starts today*, *Counter* is *Compressor starts since installation*, *PF heating* is *Performance factor heating only*. To make room for them, there are three tiles in a row on a computer, two on a tablet and one on a phone.
- **Changed: *Runtime per cold start today*** shows *0 starts* instead of *Unknown* as long as the heat pump has not started today.
- **Changed: *Reference* instead of *target* or *wanted temperature*** for the temperatures you want. If the room temperature comes from a sensor of the heat pump, its name is shown, for example *Room sensor (BT50)* or *Exhaust air (BT20)*.
- *Pause* is now *Pause the automation*, with a sentence on what it does. *Paused until* only shows during a pause.
- The advice for the heating curve says *fine, change nothing* instead of only *fine*.
- *Legionella protection heats to* is the temperature set on the heat pump, not a finding. The text says so now.

**Guide values**
- **Changed: a run should last at least 30 minutes in mild weather as well,** before it was 10. Shorter runs are marked red. If you have set a lower minimum than 30 minutes, yours counts.
- **Changed: up to 10 cold starts a day are fine,** before it was 12. A message about many starts also only ends at 10.

Good to know: nothing changes in what is written to the heat pump and when. Your settings stay as they are. Entity names change, entity IDs do not. Other models than the VVM 320 E with F2040 are still not tested on a real system, so please report what you find.

## 1.32.0

**In short:** a review of the whole code and a look at the dashboard on a real system found some mistakes. They are fixed here. The most important ones are about counting changes that somebody else makes to the start value.

**Protection of the heat pump**
- **Fixed: several changes from outside within one minute counted as one or not at all,** for example if somebody changed the start value and changed it back right away. Now each one counts. So there are never more than two writes in 24 hours, also in this case.
- **Fixed: a change by hand could be taken for a late confirmation.** If a write was never confirmed and somebody set the same value days later, that change was not counted. A write can now arrive up to 6 hours late. After that, the same value is a change from outside, unless the heat pump was not reachable in between and comes back with our value.
- **Fixed: after a reload right behind a write, the old value could count as a change from outside.** myUplink sometimes shows it for a short time.
- **Fixed: changes from outside during a write of our own could be lost** if the integration was reloaded in that moment. They are kept now.

**Figures**
- **Fixed: values "today" fell a little after an outage** (runtime, electricity from a power sensor, additional heat). After a bigger fall, Home Assistant could then add the whole day a second time to its long-term statistics. Values that are already wrong there stay as they are.
- **Fixed: a start right before a crash of Home Assistant could be missing.**
- **Fixed: *Long-term monitoring* showed 11 days right after the setup.** Now it only counts days with readings.
- **Fixed: the runtime per cold start was too high for 14 days** after you turned off the evaluation of cooling.
- **Fixed: a warning next to a value that looks fine.** The rating now uses the same rounded value that you see. A value exactly at the limit is fine.

**Change log**
- **Fixed: if you changed two settings quickly one after the other, the second one could be listed as "from outside".** A change from outside that comes first no longer takes the place of your command either.

**Dashboard**
- **Compressor and outdoor temperature are two charts now for 30 days and 12 months,** below each other. Before, both were in one chart, which labeled the temperature with "Hz".
- **Fixed: empty charts for 12 months in the first month after the setup** (runtime per cold start, performance factor, supply minus return, flow). They are bars now, because a line needs two months.
- Numbers and their units stay on one line in the table of the overview.
- The status card and the look also work if you turned off the dashboard in the sidebar and use your own copy. If you disable the integration, both go away.
- The space bar opens a value of the status card as well, not only the enter key.

The rules for writing did not change: the lock time, the 24 hours and all checks are the same. They only see more of what happened. Reload the page in your browser once after the update.

## 1.31.0

**In short:** the dashboard has a new look and a much shorter page *History*. The change log on the page *Settings* now shows everything that was changed, and by whom.

**New look of the dashboard**
- **New: an animated status at the top of the overview.** It replaces the card with the traffic light. Its color shows the state: green and blue for "all good", yellow for "have a look", red for "action needed". While the compressor runs, the fan turns and the waves move faster. Below the text you see the temperature outdoors and indoors, the compressor and the supply. A tap on a value opens its history.
- **New: round cards on a soft color gradient,** in the light and in the dark design. The look only applies to this dashboard. The rest of your Home Assistant stays as it is. Home Assistant lists it as the theme *NIBE dashboard*.
- **New: the page *History* shows one time span at a time.** Choose *24 hours*, *30 days* or *12 months* with the buttons at the top. Before, all three were below each other, and the page was about four times as long.
- **New: *Key charts* or *All charts*.** With *Key charts*, every question shows one chart. *All charts* adds the others, two side by side on a computer and a tablet.
- **New: compressor and outdoor temperature in one chart.** For 24 hours they are one above the other with the same time axis. For 30 days and 12 months they are two lines in one chart. So you see whether the compressor only works harder when it gets colder.
- **New: the current values next to each question** of the page *History*, for example the room temperature or the cold starts of today.
- **New: a small line of the last 24 hours** in the tiles *Indoors*, *Reference room*, *Outdoors* and *Hot water* on the overview.
- Shorter texts on the overview. The list of the sources of the guide values moved to the end of the page *Details*.
- Charts with only one line or one kind of bar have no legend anymore. The title already says what they show.
- A time span without a chart for a question says so instead of staying empty.

Good to know:
- **Reload the page in your browser once after the update** (in the app: close and open it), so that it loads the new card. Until then, the top of the overview shows an error instead of the status.
- The two selections *Time span of the history* and *Detail of the history* are entities of the integration. They apply to all your devices at once and survive a restart. They only change the display.
- If you turn these two entities off, the page *History* shows everything below each other, as before.
- The status card is a card of its own that comes with the integration. It loads nothing from the internet. If you turned off animations in your system, it does not move.
- Home Assistant has no official way for an integration to bring a theme. If this ever stops working, the dashboard only loses its look.

**Change log**

- **New: sliders, switches and the pause are in the change log too.** Before, it only had the start value of the heat pump. It also lists the comparison, the weather forecast and what you change in the form for the zones.
- **New: the column *By*** says who made a change: the automation, *Check now*, somebody by hand, an automation or script of yours with its name, or somebody from outside (app, display, another system).
- **New: the other settings of the heat pump are listed too,** for example the ventilation speed, the hot water temperatures or the heating stop. It does not matter whether you change them in the app, on the display or with an automation. You do not have to select anything. The entity of the setting only has to be turned on in Home Assistant. You can add values of other devices under *Sources, evaluation and weather forecast*. The integration only watches.
- Moving a slider several times within 5 minutes is one line. A pause that is over ends "by itself".
- If myUplink reports a change some minutes later, the integration still knows who made it, because it remembers who sent the command in Home Assistant.
- The list begins with this version. Older changes of the start value are still there.

Nothing changes in the control. The sensor *Change log* keeps its attribute `changes` and gets a new one, `history`. The new look writes nothing and reads nothing new.

## 1.30.0

**In short:** the automation never writes if there were already two writes in 24 hours, no matter who made them. New protection rules, a setup for local connections (Modbus, NibeGW), and a table that shows supply, return and water flow by outdoor temperature. The dashboard was checked page by page on a computer and a phone. Home Assistant 2026.12.2 or newer is needed, because it fixes critical security problems.

**Safety**
- **New: changes from outside use up the two writes of a day too.** Before, only the own writes were limited. If you change the start value in the app, the automation may wait longer now.
- **New: the start value never gets closer to zero than -60,** the factory setting of NIBE. Saved values closer to zero are set to -60, the warmer zones to at least 10 below the next one.
- **New: nothing is written in the first 30 minutes after the compressor stopped.**
- **New: nothing is written if the additional heat could start because of it.** Its start point moves along with the start value. The page *Settings* now shows where it is for each zone.
- **New: if myUplink refuses a command, the message says so at once,** for example because myUplink Premium has ended. Before, the integration waited and only said "not confirmed".
- If you chose a sensor for the degree minutes and it says nothing, the automation does not set a value closer to zero.
- The form for the zones no longer accepts a value between two steps, like the sliders.
- If the start value shows a text instead of a number, this text no longer appears in messages.

**Local connection (new, not tested on a real heat pump)**
- **The setup works with the integration "Nibe Heat Pump"** (Modbus TCP, NibeGW). It finds the registers of the F series and the S series, understands words like "HEAT", and does not need the sensor for the connection.
- **A refused command is noticed.** That integration shows a new value before the heat pump has confirmed it. Now only the next reading counts.
- Only the real start value can be selected, not for example the start of the additional heat. A heat meter is no longer suggested as electricity meter.
- **The dashboard, the messages and the forms no longer mention myUplink** if you do not use it. They name the display of the heat pump or the integration "Nibe Heat Pump" instead.
- Nothing changes with myUplink.

**Dashboard and messages**
- **New: sensor *Writes in 24 hours*.**
- **New: table *Heating water by outdoor temperature*** on the page *Details*: supply, return, their difference and the water flow. The last 10 days are filled in after the update.
- **New: water flow while defrosting,** with its own minimum. The default is 11.4 l/min (F2040-8). You can change it under *Dashboard, language and guide values*.
- **New push message: many cold starts,** more than 5,500 a year. Existing setups turn it on under *Monitoring and push messages*.
- The cooling curve, its offset and the switching time are shown now. The hints use the curve to name the right menu.
- **Fixed: with the sidebar open, two tiles under *When does it change?* were not side by side.** Some names of tiles were cut off and are shorter now.
- **Fixed: after a restart in the middle of a long outage, the overview said "all good" for 10 minutes.** Outages of several days with restarts were simulated: nothing is written, and one push message comes.
- **New: if the connection is gone for more than a day,** the overview says how long and which start value you can set on the display in the meantime. The guide says what to do if myUplink is gone for a long time or was hacked.
- Fixed: after an outage of more than about 10 days, the averages (such as cold starts per day) counted the outage as days without a start.
- "0 of 0 starts for hot water" is no longer shown. It said nothing.
- If somebody changes the start value in the very moment in which the automation prepares a write, the automation steps back, and the change is counted.

**Marketplace**
- The manifest says that the integration works through the cloud (`connectivity`), so the Marketplace can filter on it.

## 1.22.3

**In short:** a review of the whole repository found rare cases around writing, wrong ratings and texts that did not fit. Nothing here leads to more writes.

**Safety**
- **Fixed: an outdoor temperature that stood still for hours went on counting** after myUplink reported new readings again. *Check now* could then write a value that did not fit the weather. The time in which nothing moved is left out of the 6-hour average now.
- **Fixed: a reload forgot that the readings stand still,** and the automation could write with them.
- **Fixed: with the weather forecast on, an error in the figures stopped the control.** Nothing wrong was written, but nothing right either.
- A script can no longer set a start value between two steps of the slider. The integration also never writes a value between two steps of the heat pump.
- **Fixed: removing the integration deleted the counter of writes** if the start value had only been changed from outside.
- **Fixed: an own write that arrives late, after a change in the app, was counted twice.**
- If an entity allows values above zero, the setup no longer claims that it is the degree minutes. It says what is wrong, and it is still refused.

**Ratings and messages**
- **New: a push message if the heat pump has been offline for an hour.** It belongs to *No new readings*. Before, it only came if myUplink still said "connected".
- **Fixed: in summer, runs for hot water turned the traffic light yellow or red** and suggested a lower start value. Only runs for heating are rated now.
- **Fixed: the comparison of the performance factor used rounded numbers** and could show ⚠️ too early.
- **Fixed: right after an outage, short runs in mild weather were rated too strictly.**
- **Fixed: starts and defrosts around a short outage.** A defrost that began unseen counts without a length. Starts that myUplink reports right after an outage have no kind. A start that waits for its kind when an outage begins no longer becomes a cold start.
- During an outage, "above 75 Hz" and the degree minutes no longer show old values.
- A new source that the evaluation per start value does not read, for example the alarm, no longer deletes its older days.

**Dashboard and forms**
- The list of changes shows the forecast next to the measured temperature if the forecast decided.
- Explanations are only shown if there is something to explain. The texts for "Unknown" and for a table without values fit all cases now. Tables and texts no longer show "-0.0".
- **New: if a source is turned off or deleted, *Repairs* names it.**
- During the setup, a cleared field stays empty after an error. The form for the sources can suggest sensors that you turn on later. The forms under *Configure* say if an entity does not exist.
- A counter of more than 100,000 writes can be imported.

## 1.22.2

**In short:** small fixes from the code review of 1.22.1. Nothing here leads to more writes.

- An outdoor sensor of its own that only reports changes, for example a template or an MQTT sensor, can look silent in steady weather. The traffic light, the README and the guide now say what to do then.
- **Fixed: starts that myUplink reported a moment after an outage** could still count as cold starts, with a rate per day that was too high.
- **Fixed: a compressor stop in the very last report before an outage** was forgotten.
- A comparison that waits has its own text for a pause. Before, it told you to turn on an automation that was already on.
- The form for the sources under *Configure* also says so if a sensor shows text instead of a number.
- If you press *Reset evaluation* because of the alarm number (see 1.22.1): the days of a running comparison are deleted as well.

## 1.22.1

**In short:** a review of the whole code found rare cases in which the automation could write a wrong value, and figures that were wrong after an outage or a longer pause. Nothing here leads to more writes.

**Safety**
- **Fixed: the running degree minutes could be selected as start value** and were then overwritten. The form refuses them now. A setup that already uses them does not start any more and says what to do.
- **Fixed: an outdoor sensor of its own that stands still, for example with an empty battery, went on deciding.** After 3 hours without a report, nothing is written any more, and the overview says so. The 3 hours are our own value. The outdoor sensor of the heat pump was already watched.
- **Fixed: old readings after an outage.** myUplink can keep showing the last values while the heat pump is offline. They no longer count for the 6-hour average, the runtimes, the evaluation and the messages. *Check now* right after an outage of several hours no longer counts the old outdoor temperature for the time of the outage.
- **Fixed: a finished comparison could cost one additional write much later,** if its second value was used again for another zone.

**History**
- **Fixed: a new sensor for the alarm number wiped out the cold starts** of the days before, also in the comparison. If that happened to you, you can press *Reset evaluation*. This deletes the evaluation per start value, and it begins again.
- **Fixed: cold starts and defrosts per day were too low after a long outage.** Gaps of more than 3 hours (our own value) no longer count.
- The evaluation of recorded days leaves out the time in which Home Assistant was off, knows cooling starts, and counts starts during an outage like the running evaluation.
- **Fixed: an error of the database at the very first start** left the monthly figures empty for good.
- **Fixed: one damaged entry in the stored data** could keep the integration from starting.

**Units and messages**
- **Fixed: a changed unit of an electricity or power sensor** (kW to W) made the electricity of that day wrong by a factor of 1000.
- The water flow is now also right with sensors in m³/h, l/h or gal/min. A room sensor in °F is found during the setup.
- If a sensor shows text instead of a number, the forms of the setup and of *Reconfigure* say so. For models that show the operating mode as text, it suggests the number next to it.
- **Fixed: a second "cannot save" was still not reported** if another check came in between.
- A comparison that waits says so if the automation is off or paused.

**Figures**
- **Fixed: the cooling performance factor was too low after an outage or a restart.** The electricity of that time was added, the cooling energy was not. Now both are added to the day, and neither goes into the performance factor.
- **Fixed: "Performance factor today" was too low after an outage or a restart.** The meter goes on counting, but nobody knows the heat of that time. Now only times with a reading of both count. Values that were already recorded stay as they are.
- **Fixed: "7 days" could mean days from months ago.** After a longer pause, old days counted for the room temperature, the advice for the heating curve and the estimated runtime. The same for "last month" next to the electricity per degree day.
- **Fixed: "Additional heat today 0.0 h ✅" without any reading today.** It is unknown then.

## 1.22.0

**In short:** the automation no longer turns itself off because of late confirmations, and it notices when somebody else changes the start value. Nothing here leads to more writes.

- **Fixed: late confirmations turned the automation off.** If myUplink needed longer than the waiting time (5 minutes by default), the write counted as an error, even if the value arrived a minute later. Two of them in a row turned the automation off. Now the error is taken back as soon as the heat pump reports the new value, unless the automation is already off. The lock time does not change.
- **Fixed: an error in the figures could stop the control.** The control now runs before the evaluations, and nothing that only concerns the display can come between the saved lock and the command.
- **New: nothing is written while the readings stand still.** myUplink can go on reporting the same old values. If outdoor temperature, supply temperature and degree minutes have not changed for more than 3 hours, nothing is written until they move again. The 3 hours are our own value ([details](docs/guide.md#write-protection)).
- **New: changes from outside are counted.** If the start value is changed in the app, on the display, by a script or by another system, it appears in the change log (✋) and counts as an EEPROM write. From the second time in 7 days on, *Repairs* tells you. Both numbers are our own values.
- **Less work for Home Assistant:** recalculating the values takes about a third of the time.

## 1.21.1

**In short:** fixes for older problems that a line-by-line review of the whole code found. Nothing here leads to more writes.

**Traffic light and messages**
- **Fixed: green light although the heat pump was offline**, if the automation was off or paused. The same if it has reported nothing new for 30 minutes.
- **Fixed: no hint if the heat pump does not allow a start value.** The light stayed green and promised a change that never came. Now it says what to do.
- **Fixed: a second "cannot save" was not reported** if the first write was not needed any more in between.
- **Fixed: a reload in the moment the lock was saved counted an error** for a command that was never sent.
- **Fixed: decimal point in German push messages** ("0.0 °C", "-300.0").
- **Fixed: ratings at their limits.** A performance factor exactly 5 % or 15 % lower was often rated one level too bad. A few minutes of additional heat read "0.0 h" next to the guide value "0 h", now "below 0.1 h". The margin to the additional heat is rated as it is shown.
- The text for warm weather no longer says the automation is waiting while it is off.

**Figures**
- **Fixed: "defrosts per day" by outdoor temperature was far too low after a longer pause.**
- **Fixed: the performance factor was too low if myUplink dropped out for a minute or two.** Electricity counted while a reading was missing no longer goes into it.
- **Fixed: performance factors of a few minutes.** A month needs at least 1 kWh of electricity for heating or for hot water before its factor is shown. The 1 kWh is our own value.
- **Fixed: cold starts.** A mode switch right after a restart counted as a cold start, and the first evaluation from the history could invent a defrost after an outage.
- **Fixed: a run that began with hot water counted as a heating run after a missing reading.** This shifted the estimated runtime a little.
- **Fixed: a cooling run that ended during an outage was rated with old readings** as a stop at the limit.
- **Fixed: a unit changed while Home Assistant ran** (for example kW to W) was only noticed after a reload.
- **Fixed: "Cold starts per day 0.0 ✅" without a sensor for the number of starts.** Without the counter, the row is left out.
- A new comparison that is chosen while the way back from the last one is not written yet no longer drops the zone of the old second value.

**Dashboard and forms**
- **Fixed: tiles and tables without their second source** stayed "unknown" or showed only dashes: runtime per start, supply minus return, flow, performance factor and the tables per month. They are left out now, like everywhere else.
- The tiles *Of these today* and *Of these, week* are now called *Starts after it today* and *Starts after it, week*. In new setups the tile they referred to is off.
- Sentences about a warning for hot water and about the wanted room temperature only appear with their sensor.
- **Fixed: the import from an old blueprint with default values lost the counter of writes.** The import now only looks at an automation that writes exactly this start value.
- **Fixed: saving *Monitoring* turned on the message for the dew point** in setups from before version 1.6.
- Three sources for cooling (cooling curve, offset, time between heating and cooling) said "only for hints", but nothing uses them yet. The text says so now, and a missing one no longer appears under *Repairs*.


## 1.21.0

**In short:** the overview is much shorter, runs for heating and for hot water are shown separately, and a comparison of two start values now begins with your normal value.

- **Changed: a shorter overview.** The table *How well does it run?* now shows five key values and everything that is off: runtime while heating, cold starts per day, room temperature, electricity today and hot water. The full table with all values is the first block on the page *Details*.
- **New: runtime while heating.** The start value only decides when a run for heating begins. So the overview now rates the runs that began with heating. Runs that began with hot water are shown separately and for information only. Two new sensors: *Runtime while heating* and *Runtime with hot water first*. Their tiles need the sensors for the compressor frequency and the number of starts. If the split is not known yet, the overview shows the runtime per cold start as before.
- **New: electricity compared with the weather.** *Electricity today so far* shows next to it what a whole day used at a similar outdoor temperature, for example "whole day at 9 °C: about 5.0 kWh". It needs at least 3 earlier days that were at most 2 degrees warmer or colder. It is for information only and never a warning. The 3 days and the 2 degrees are our own values.
- **New: electricity per month from your meter.** The page *Details* shows the electricity of the last months from the long-term statistics of Home Assistant, also for the time before the integration was set up. "Days" says how many days of the month they know. It needs a meter in kWh.
- **New: the margin to the additional heat is read from the heat pump.** If myUplink offers the entity for the start of the additional heat (parameter 48072) and it is turned on, its value counts. Otherwise the value from the settings counts, as before.
- **Changed: a comparison of two start values begins with your normal value.** It waits until the weather fits the chosen zone and the heat pump has the normal value of that zone. Only then do the weeks begin. So starting costs no write, and no week passes in the wrong weather. A comparison that is already running keeps its order.
- **Changed: the rows for the runtime while heating and for hot water say how many days they are based on**, for example "Starts for hot water (Ø 3 days)" instead of always "7 days". The table for the heating electricity per degree day has a column *Days*, and a sentence explains why the total performance factor can be lower than the ones for heating and hot water.
- **Removed from the dashboard:** the tile *Last result* (since 1.18.0 it only changed when a write was due; *Status* shows what holds a write back right now, and the text below the traffic light says if the lock time could not be saved or the automation turned itself off), the second tile *Errors in a row* on the page *Settings*, and the tile for all starts of the week. The block *Cooling* on the page *Details* only appears in the cooling view. The entities are still there.
- **Fixed: a start during a restart had no type.** If the compressor started from standstill while Home Assistant restarted or myUplink could not be reached, the start only counted as "all starts". Cold starts per day were then too low and the runtime per cold start too long. Now a single start from standstill counts as a cold start. Several missed starts still have no type. Nobody knows when such a run really began, so it is left out of the average runtime.
- **Fixed: a start found right after a restart was missing in the evaluation per start value.**
- **Fixed: "alarm ended" although the alarm went on.** If the sensor for the alarm was unavailable for a moment, you got the all-clear and then the same alarm again. Now everything stays as it is while a reading is missing.
- **Fixed: missing warnings.** Every short outage started the waiting time of a message again. Hot water that was too cold for hours was then never reported. Now the waiting time only starts again if the reading is missing for more than 15 minutes (our own value) or after a restart.
- **Fixed: an alarm was reported again after a restart**, and its end was not reported if it ended during the restart. The integration now remembers what it has reported.
- **Fixed: renaming a source deleted the evaluation per start value.** Everything older than 10 days was lost. Now it stays.
- **Fixed: the smallest margin to the additional heat was too small after a change of the start value.** It is now worked out with the start value that applied at that moment.
- **Fixed: a defrost that began during a restart looked too short.** It now counts without a length.
- **Fixed: sensors of a removed source stayed "unavailable".** They are now removed with the next start. Their history stays, and they come back when you add the source again.
- **Fixed: *Reconfigure* suggested fields again that you had cleared.**
- **Fixed: electricity used during an outage or a restart was missing** in the figures for hot water and per month. With a meter in kWh, the difference is now added, up to 6 hours later. The 6 hours are our own value.
- **Fixed: changing the second value or a start value in the form did not end a running comparison.** A slider already did.
- **Fixed: a write could go out right after a defrost or hot water began.** The lock is saved before every write, and that takes a moment. The checks are now repeated right before the command. If something speaks against the write then, nothing is sent and nothing is counted.
- **Fixed: one write too many after a comparison.** If a comparison ended while its second value was set, the way back ignored the buffer and could go to another zone first. Now the second value still belongs to its zone until the normal value is set.
- **Fixed: old readings went unnoticed with an outdoor sensor of another integration.** If myUplink was stuck, that sensor went on reporting, and the integration took the readings for fresh. Now only readings of the heat pump decide.
- **Fixed: temperatures in °F were read as °C.** This only happens if Home Assistant uses US units or you changed the unit of a sensor. They are converted now.
- **Fixed: after a clock that was ahead for a moment, new readings were ignored** until the real time had caught up.
- **Fixed: a run that was going when Home Assistant stopped got the whole downtime as runtime.** Readings count as unknown while Home Assistant was off for more than 5 minutes.
- **Fixed: the messages for the dew point and for the additional heat came again after a short outage**, or without reason while the priority or the hot water sensor was missing.
- **Fixed: electricity of an outage.** An outage over midnight is shared between the two days, cooling counts as cooling, and the time of the outage is added too. So the share for hot water stays below 100 % and the comparison with similar days is not too high.
- **Fixed: a comparison that was ended before it began was described as if it had taken place.**
- Smaller fixes: a start that waits for its type no longer cuts a run for two minutes, a very short run no longer counts with 0 minutes, the table for the electricity per month appears at once when the meter is ready late, and the texts of *Reconfigure* and of the view selection say what really happens.
- What this means for writes: the checks before a write are stricter (they are repeated right before the command, and old readings and the time Home Assistant was off are noticed), a comparison costs one write less when it begins and at most one less when it ends, and temperatures in °F and readings after a wrong clock are now read correctly. Nothing else changes when the integration writes, and nothing leads to more writes.


## 1.20.2

**In short:** electricity, heat and the additional heat no longer stay empty if myUplink needs a little longer after a restart.

- **Fixed: missing figures after a restart.** If the sensors for electricity, heat output or additional heat were not ready when the integration started, it ignored them until the next restart. The performance factor of the day was then unknown. Now it looks again every minute and also takes over the earlier readings of the day. Until they are loaded, the figures stay unknown.
- **Fewer warnings.** The log only says that a sensor has no suitable unit if the sensor really shows a number.

## 1.20.1

**In short:** a short connection problem no longer adds a hot water charge that did not happen.

- **Fixed: hot water charges counted twice.** If myUplink could not be reached for a moment while the heat pump made hot water, the same charge was counted again afterwards. Now it counts once. Charges that were already counted twice stay in the figures.

## 1.20.0

**In short:** you now see how often the compressor starts only for hot water, and which of these starts could be avoided.

- **New: starts for hot water.** The overview shows how many starts a day are only for hot water, as an average of 7 days. The start value has no influence on them.
- **New: hot water soon after a run.** If the compressor starts for hot water at most 30 minutes after the end of a run, the hot water would have fitted into that run. From 3 times in 7 days on, the overview gives a hint with the menu numbers of the VVM 320 (2.3 for the schedule, 2.2 for the comfort mode). The hint does not change the traffic light. The 30 minutes and the 3 times are our own values.
- Two new sensors: *Starts for hot water today* and *Hot water soon after a run today*. You find them on the page *Details* under *Hot water*. They need the sensor for the compressor frequency.
- Restarts after a defrost do not count. The values start with the update and appear in the overview after one day.
- Unchanged: the integration only reads for this. It changes nothing about the hot water.
- **Fixed: a restart of Home Assistant lost up to 15 minutes of the daily figures**, for example the runtime and the electricity for hot water. Now they are saved when Home Assistant stops.
- **Changed: the lock after a write no longer depends on the clock at all**, also after a restart. A timer counts it, but only while Home Assistant runs. So a wrong clock can neither end the lock too early nor lock twice. If Home Assistant was off, the lock lasts that much longer. For the last change before this update, the clock still counts once.
- **Changed: removing the integration no longer deletes the lock and the counter of writes.** If you set it up again, both go on. All evaluations are still deleted.
- **Fixed: a file that Home Assistant could not read at all made the integration forget the lock.** Now the lock starts again and the automation is off until you turn it on.

## 1.19.0

**In short:** you can now find out which start value suits your house better, and the sliders show how long a run will roughly take.

- **New: compare two start values.** Until now, the fair comparison stayed empty, because every start value belongs to its own weather. Now two values can take turns in the same zone, one week each. Under *Settings → Compare two start values* you set a second value and choose the zone.
  - It ends by itself: when there are 7 days of both values in the same weather (after two weeks at the earliest), or after 8 weeks. Then your normal start value applies again, and you get a message with the result.
  - The result shows starts per day, runtime, electricity and room temperature for both values, only for the same outdoor temperatures.
  - **It costs at most one additional write per week and one at the end.** All safety checks, the 6 hours of waiting and the lock apply as always. Nothing happens unless you start it.
  - The second value has to fit between the start values of the neighboring zones. If you change a start value or the second value, the comparison ends.
  - The 7 days, the 2 and 8 weeks and the change every week are our own values.
- **New: estimated runtime for each zone.** The explanation below the sliders shows how many minutes a run will roughly take with each start value. It is the start value divided by how much warmer the heating water is than needed. On the reference system, runs from −300 took 86 to 106 minutes, and the estimate was at most about 15 minutes off. It is for the weather of the last 7 days and for heating only. It appears after 3 hours of heating.
- New entities: *Compare start values* and *Second value for the comparison*. They only exist if the evaluation per start value is on.
- Unchanged: without a comparison, the automation works exactly as in 1.18.0.

## 1.18.0

**In short:** the automation no longer has fixed check times. It follows the weather all the time and writes even less often. New setups start with fewer entities.

**Breaking changes**

- **The four check times are gone**, together with their entities (*1st check*, *Retry 1st check*, *2nd check*, *Retry 2nd check*). They disappear with the update. If you use one of them in your own automation or dashboard, please remove it there.
- **The lock time is now at least 12 hours.** A saved shorter time, for example the old default of 11 hours, counts as 12. So there are never more than two writes within 24 hours.

**Changed**

- **The automation compares every minute** whether another start value fits the weather better. Once the same new value has fitted for 6 hours, it is written. If hot water is being made or a defrost is running at that moment, the write waits until it is over. Until now, a missed check could cost half a day.
- **Fewer writes:** the 6 hours keep out short swings around a threshold. We calculated both ways with the outdoor temperatures of 186 heating days on the reference system: 44 writes instead of 52. Other places can differ.
- You can make the 6 hours longer under *Configure → Times and safety → Wait before a change* (6 to 24 hours). The 6 hours are our own value.
- ***Check now* does not wait** for the 6 hours, but it still runs all safety checks and respects the lock.
- *Next check* is now called *Next change at the earliest*. It is empty while nothing has to change. The entity ID stays the same.
- New status: *Another value fits better, waiting to see*.
- If the lock time cannot be saved, the next try follows after an hour.
- With the weather forecast, a colder zone also has to stay forecast for 6 hours.
- If the stored time of the wait is damaged or lies in the future, only the 6 hours start again.

**Fewer entities for new setups**

- 19 rarely used entities are turned off in new setups, for example the values per week and the shares by frequency. The dashboard leaves them out. You can turn them on under *Settings → Devices & services → NIBE Start Value Automation*.
- **Existing setups keep all their entities.** If you want fewer, turn them off yourself on the device page.
- Unchanged: the three start values, the thresholds, the buffer and all safety checks. The only value ever written is still the compressor start value.

## 1.17.3

**In short:** the lock time also holds if the clock of Home Assistant is wrong. A security review found this. It was rated low.

- **Fixed: a wrong clock could end the lock too early.** Some computers start with an old time and only correct it a little later. Then the lock could end before its time. Now a second timer runs along that does not follow the clock. Nothing is written until both are over.
- **Fixed: a clock that was ahead could lock the automation for days.** Now it is locked for the normal lock time, and once more when the clock reaches the stored time.
- The guide now explains what happens to the lock and the counter if you remove the integration.
- Unchanged: all limits and your settings.

## 1.17.2

**In short:** a normal defrost is no longer reported as an alarm, defrosts are counted completely, and the traffic light no longer turns red because of a short interruption.

- **Fixed: a defrost was treated as an alarm.** The sensor *Alarms* of myUplink shows the number of the alarm, not how many there are. NIBE uses the number 183 for "defrosting in progress". That is normal operation (NIBE technical manual F2040). Until now, the traffic light turned red for a few minutes with every such defrost, a push message could follow, and a check at that moment ended with *Alarm*. Now 183 counts as a defrost. **Nothing is written during a defrost, as before.** Every other number is still an alarm, and the push message names it.
- **Fixed: defrosts were missing in the statistics.** The defrost sensor of myUplink misses some of them. Now the alarm number 183 counts too. A defrost that both of them miss is found with the start counter: if the compressor starts again in the middle of a run and the heat pump did not switch between heating and hot water, it was a defrost. Its length is unknown and is left out of the averages.
- **You will probably see more defrosts than before, and fewer *Mode switch starts*.** Your heat pump does not defrost more often, they are only counted now. Starts and defrosts that were counted before the update stay as they are and disappear from the averages after 14 days.
- A start of a running compressor now gets its kind after about 90 seconds. Until then it only counts in the total.
- **Changed: the traffic light stays calm during short interruptions.** If the connection to the heat pump is gone, it turns red only after 10 minutes. The text says so right away. **The write protection still applies from the first second.** The 10 minutes are our own value.
- **Changed: *Age of readings* moves in steps of 5 minutes.** Before, it could jump between 0 and 1 more than a thousand times a day and fill the database.
- Unchanged: all limits, your settings and everything that is written to the heat pump.

## 1.17.1

**In short:** this version protects your heat pump better against broken readings, damaged data and bad timing. A security review of version 1.17.0 found the problems. All of them were rated low. Please update.

**Writing to the heat pump**

- **Fixed: a broken reading could make Home Assistant forget the lock time.** After an impossible reading, for example an outdoor temperature with 20 digits, nothing could be saved any more. After a restart, the automation could write again too early, or be on again although you had turned it off. Impossible readings now count as missing. The limits are our own and far away from any real value.
- **New: nothing is written if the lock time cannot be saved**, for example because the disk is full. The sensor *Last check result* then shows *Lock time could not be saved, nothing written*, and you get a push message.
- **Changed: a selected sensor for the alarm, the number of alarms or the utility lock must work.** Until now, a sensor that was unavailable counted as "no alarm" or "not locked". Now nothing is written until it is back, and the status shows *Readings missing*. If you see this for a long time, check the sensor or clear its field under *Sources, evaluation and weather forecast*. If you selected none of them, nothing changes for you.
- **Fixed: turning off or pausing at the last moment.** If you did it while the automation was just about to write, this one value was still sent.
- **Fixed: a restart while the heat pump had not confirmed yet did not count as an error.** Now the integration goes on waiting after the restart. If the heat pump does not report the new value in time, it counts as an error. So the automation also turns itself off after repeated errors if Home Assistant restarts in between.
- **Fixed: a push message that never ends blocked all further checks.** Messages are now sent on their own.

**Data and settings**

- **Fixed: damaged stored data could keep the integration from starting.** Damaged entries are now left out and named in the log. If the data about the last write is damaged, the automation turns itself off and the lock time starts again. Then turn it on again by hand.
- **Fixed: the sliders accepted a value that is not a number.** The app and the dashboard never send one, but other programs could. If one was saved before, the default is used. If it does not fit your other thresholds, all three get their defaults. Then please check them once.
- **Fixed: a broken reading could stop the display of all values** for hours, delete the learned times for cooling or break the list of all states in Home Assistant.
- **Fixed: a broken humidity sensor or a wrong unit** at the sensors for the dew point could stop the check and the push messages.
- **Fixed: the setup form failed** if the write counter of the old automation was not a usable number.
- **Less work for Home Assistant:** if many readings arrive at once, the values are calculated once per second at most. Readings that follow each other within seconds are merged, about half a minute for the compressor frequency. myUplink reports once a minute, so nothing is lost there.
- Unchanged: your settings, all limits, the counted days and the lock time.

## 1.17.0

**In short:** if your heat pump can cool, the integration now shows how well that works, gives you hints with the menu numbers and suggests times for pauses. It only reads for this. If your heat pump does not cool, almost nothing changes for you.

- **New: the integration notices when your heat pump cools.** Some NIBE heat pumps can cool through the underfloor heating. Four new entities show it:
  - *Cooling running*: on while the heat pump cools. myUplink reports this with the priority 60. As a second way, it also counts if the compressor runs and the water to the floor is at least 0.5 K colder than the water coming back, for 3 minutes. Hot water and defrosts do not count, and this second way only applies while the average outdoor temperature is above the heating stop.
  - *Cooling season*: on if the average outdoor temperature is at or above *Start cooling* (menu 4.9.2 on the VVM 320), or if the heat pump cooled in the last 24 hours. Off if it is below and there was no cooling for 72 hours. It keeps its state when Home Assistant restarts.
  - *View*: choose *Auto*, *Heating* or *Cooling* on the dashboard under *Settings*. It decides whether the dashboard shows the charts for heating or for cooling.
  - *Cooling view active*: on if the view is *Cooling*, or if it is *Auto* and the cooling season is on.
- **New menu item *Cooling* in the settings:** *Evaluate cooling* (Automatic, On or Off), the sources and the *Minimum supply temperature for cooling* (18 °C, the factory setting of the VVM 320, because myUplink does not report it). The sources are found by their myUplink parameter number and filled in for you.
- ***Automatic* is the default, also for existing setups:** cooling is evaluated as soon as the entity for *Start cooling* is turned on in myUplink, or if a source for it is saved in the form *Cooling*. If it is turned off or your heat pump has none, and you saved no source, **nothing changes for you**: no new entities, no new hints.
- If a source for cooling is selected but turned off or gone, its sensor is unavailable and Home Assistant names the entity to turn on under *Settings → Repairs*. A source that is not selected simply leaves its sensor out.
- **New: figures for cooling.** They only exist while cooling is evaluated. All of them have long-term statistics, so the charts over 30 days and 12 months work.
  - *Cooling starts today*, *Cooling runtime today* and *Runtime per cooling start* (today and over 7 days). The starts come from the start counter of the heat pump (parameter 44069). It also sees runs that are over before myUplink reports them. The runs the integration saw itself count as well, and the higher number applies.
  - *Stops at the limit today* and their share over 7 days. A stop at the limit is a cooling run that ends while the water to the floor is at most 0.3 K above the *Minimum supply temperature for cooling*. The heat pump then switches off because the water got too cold. The coldest reading of the last 5 minutes of the run counts. The 0.3 K and the 5 minutes are our own values.
  - *Spread while cooling today* (return minus supply, counted once a run has lasted 5 minutes), *Flow while cooling today* and *Mean frequency while cooling today*.
  - *Cooling energy today* from the counter of the heat pump (parameter 44302), *Cooling electricity today* from your electricity meter and the *Cooling performance factor* over 7 days. It is an estimate: the counter of the heat pump counts in coarse steps, so a value per day would jump.
  - *Cooling degree days yesterday*. They say how much cooling a day needed: the average outdoor temperature minus 21 °C, but only on days with an average of 24 °C or more. This is the definition of Eurostat (data set *nrg_chdd*).
  - The table by month gets the columns for cooling electricity, cooling energy and cooling degree days.
- **New: the dashboard switches to cooling.** While *Cooling view active* is on:
  - The page *History* shows charts for cooling instead of heating, with the same four questions. For 24 hours: supply, its target, return, the minimum supply and the dew point, the compressor frequency, and the degree minutes with the line *Start active cooling*. For 30 days and 12 months: starts, stops at the limit, runtime per start, cooling energy, electricity, performance factor and cooling degree days.
  - The overview gets the block *Cooling* with your values next to their targets. It says which targets are our own.
  - After the cooling season, the charts for heating come back by themselves.
- **New: a recommended cooling schedule.** A card on the page *History* suggests when the heat pump should cool and when it should pause: two short periods per day. The new sensor *Recommended cooling schedule* has the same text.
  - **You enter the times on the display yourself** (VVM 320: menu 1.3.2, S series: menu 6.2). The integration writes and switches nothing.
  - The card names both, the times for cooling and the pauses. The manual of the VVM 320 is not clear about whether a period allows or blocks cooling. On our reference system, a VVM 320 E, it blocks cooling, so the card says to enter the pauses.
  - The first suggestion is our own: cool from 8:00 to 12:00 and from 18:00 to 22:00.
  - With readings, the stops at the limit, the runtime per cooling start and, if you like, your solar surplus decide. It only changes after at least 7 days with cooling that clearly speak for other times. One sentence says why. The solar surplus moves it only once. It survives a restart. [How it works](docs/guide.md#recommended-cooling-schedule).
  - New settings under *Configure → Cooling*: *Hours of cooling in one go at most* (4, our own value), *Cool at night* (off) and *Sensor for solar surplus* (empty).
- **New: hints for cooling.** In the cooling view, the block *Cooling* on the overview says what is wrong, what you can change and in which menu (VVM 320 and S series). There are hints for:
  - a cooling curve that is too close to the limit,
  - many runs that end at the limit,
  - short runs or many starts, measured against your own targets,
  - too little water flow,
  - water that is too close to the dew point,
  - several warm days without any cooling. Cooling has to be released once by the installer.
  - The runs are only rated after 10 cooling runs within 7 days. While nothing is wrong, nothing is shown. The thresholds are our own values, except for the minimum water flow. [All thresholds and sources](docs/guide.md#hints-for-cooling).
  - The hints never name times for the cooling schedule. They point to the card on the page *History*. The traffic light for heating does not change.
- **New: a hint under *Settings → Repairs* if a sensor for the dew point is missing.** If a selected sensor is turned off or gone, Home Assistant names it.
- **New topic *Cooling* on the page *Details*** with every reading and a short explanation. It is there all year round.
- New sensor *Minimum supply temperature for cooling*. It only repeats the value from your settings, because a chart needs an entity to draw a line.
- **Changed while cooling is evaluated: cooling starts are no longer cold starts.** Until now, every start for cooling counted as a cold start. That made *Cold starts per day*, *Cold starts per year* and *Runtime per cold start* look worse in summer than your heating really is. Now they have their own counter, and the runtime of the cooling runs is left out of *Runtime per cold start*. On a warm day, a new start can wait up to 10 minutes until the integration knows whether it belongs to cooling. Starts counted before the update keep their kind.
- **Changed while cooling is evaluated: electricity for cooling is no longer heating electricity.** Until now it was part of *Heating electricity per degree day*, which raised the value in months with both heating and cooling. Now everything the heat pump uses while it cools is counted on its own and taken out. Days recorded before the update cannot be corrected.
- **Without cooling, nothing changes.** If cooling is not evaluated, every figure is counted exactly as in 1.16.0, and the dashboard looks the same. Tests compare both.
- **Optional: the dew point.** Choose a sensor for the humidity and one for the temperature of the same room under *Configure → Cooling*. You then get *Dew point in the room* and *Supply margin to the dew point*. If the water to the floor gets colder than the dew point, the floor can get damp. A new push message *Dew point too close* warns if the margin stays below 2 K for 10 minutes while the heat pump cools. **For existing setups it is off** until you select it under *Monitoring and push messages*. This also applies to very old setups that never saved their choice of messages. The 2 K are our own value.
- **New settings under *Configure → Cooling*:**
  - *Minimum water flow while cooling*: 9.0 l/min, the value for the F2040-8 from the NIBE installer manual F2040 (IHB EN 1848-8, page 65: 0.15 l/s). If you have another outdoor unit, please enter its value.
  - *Target: minutes per cooling run* (60) and *Target: cooling starts per day at most* (10). **Both are our own targets, not values from NIBE.**
  - The sensors show these three values as attributes. The hints use them too.
- The value *Cooling permitted* (parameter 48241) only appears in the diagnostics. It is unclear what it shows, so nothing depends on it.
- The concept behind this version is in [docs/cooling-concept.md](docs/cooling-concept.md).
- The 0.5 K, 3 minutes, 24 hours and 72 hours are our own values. Priority 60 for cooling comes from the list of values that myUplink reports for a VVM 320. It could not be checked on a running system in winter.
- **For cooling, the integration only reads.** It writes nothing to the heat pump and switches nothing. The only value it ever writes stays the compressor start value.
- **Fixed: wrong value of *Spread while heating today* in °C.** If you had changed the unit of this sensor to °C, it showed about −270 °C instead of 3 °C. It was treated as a temperature, not as a difference between two temperatures. The long-term statistics continue. If you had never changed the unit, nothing changes for you. If you had, one value from the time of the update can be wrong, and values that were recorded in °C stay as they were. You can correct them under *Developer tools → Statistics*.
- Unchanged: all limits, your settings, the evaluation per start value with its counted days, and everything that is written to the heat pump.

## 1.16.0

- **Fixed: the electricity per degree day included hot water.** Hot water hardly depends on the weather. In well-insulated houses it distorted the value a lot. Now only the electricity for heating counts, and the value is called *Heating electricity per degree day*. **The value is lower than before.** Your heat pump does not suddenly need less electricity. With a sensor for the compressor frequency, the value drops on the day of the update, and the table by month is corrected for the past months too. Without one, the value goes down little by little over the first weeks. The entity ID stays the same.
- **Fixed: hot water made by the immersion heater alone was missing** in the electricity for hot water. Without a sensor for the compressor frequency, the electricity for hot water was always missing. Both now count, so *Hot water electricity today* and the share of hot water can be higher than before. Days recorded before the update cannot be corrected in these two cases, so the months up to now still include this hot water.
- **The History page now answers four questions:** Is it warm enough? Does it run calmly? How much electricity does it need? Does the heat flow well? Each one has charts for 24 hours, 30 days and 12 months, and a few simple sentences about what is normal.
- **New charts for 30 days and 12 months:** room and reference room, supply minus return, water flow while heating, performance factor, and the electricity for hot water next to the total.
- New charts for 24 hours: electricity per hour, performance factor, runtime per cold start and supply minus return.
- Starts and defrosts of the last 24 hours are now bars per hour instead of a rising line. The current hour appears once it is over.
- No more gaps between the charts on a small laptop screen.
- No more empty charts: sensors without long-term statistics are left out of the charts for 30 days and 12 months, and charts whose sensor needs a second source only appear if you have selected both. Cards of a source that you no longer use disappear from the dashboard.
- Unchanged: all limits, your settings and everything that is written to the heat pump.

## 1.15.1

- **Fixed: missing legionella protection was not shown.** If the tank never got hot enough, the overview simply left the line out. Now it shows ⚠️ *not detected yet* after more than 14 full days of readings (or more than your own interval, if it is longer) and says what to check: menu 2.9.1 and the selected sensor (BT6). **For existing setups, the 14 days start with this update.**
- **The line about the legionella protection no longer turns the traffic light yellow.** It is a hint now. The overview still shows ⚠️ and what to do. If the electric immersion heater helps with the heat-up, its own line still turns the light yellow on that day, as before.
- **Clearer texts everywhere:** almost every warning and push message now says what to do. Technical terms are explained where they appear first. The *hysteresis* is now called *buffer* in the settings and in the name of the slider too, as on the dashboard. The entity ID stays the same.
- **Fixed: wrong advice about the additional heat.** If the degree minutes came close to the point where the additional heat starts, the texts said not to lower the start value any further. But this point moves along with the start value, so that does not help. Now the texts say what to check: dirt filter and heating curve.
- **Degree minutes are explained correctly.** They do not show how much heat the house is missing. The heat pump counts them from the difference between the calculated and the real temperature of the heating water.
- **Guide values: honest about the sources.**
  - Runs below 10 minutes: they need more electricity and put strain on the compressor. The limit is our own target.
  - Up to 12 cold starts per day is our own target, not manufacturer information.
  - The numbers from Fraunhofer ISE (starts per year, performance factor) were measured in existing houses. The texts now say so.
  - Ground water heat pumps: the number 4.5 to 5.0 is gone, because there is no reliable reference value.
  - 6 % more heating energy per degree is a rule of thumb. In very well insulated houses the share can be higher.
  - At least 38 °C hot water and legionella protection every 14 days are our own targets.
- The number of writes a memory chip can take is gone from the texts, because NIBE does not publish a limit.
- The comparison with Fraunhofer ISE now says that the institute counts all starts and this integration only the cold starts.
- Unchanged: all other limits, your settings and everything that is written to the heat pump.

## 1.15.0

- **Fixed: contradicting hints about the heating curve.** If the house was too warm on average but the reference room more than 1 °C too cool, the overview and the sensor *Heating curve* suggested lowering the heating curve. That would have made the reference room even cooler. Now the overview says: distribute the heat better first. The sensor then shows "fine". If you use this sensor in your own automations, it no longer shows `lower` in this case.
- **Fixed: wrong menu number for the heating curve.** Menu 1.30.1 belongs to the NIBE S series. On the VVM 320 it is menu 1.9.1.1. All texts now name both.
- **The reference room is explained better:** you now read which room to choose in the settings, on the dashboard, in the README and in the [guide](docs/guide.md#reference-room). The last three also say why it is not the room that happens to be the warmest right now.
- Clearer hint if the reference room is too cool: three steps in the right order, from the valves to the heating curve. If the house is already too warm on average, the step "raise the heating curve" is left out. If the room fits, the row carries no hint any more, also not in the attributes of the sensor.
- Unchanged: the reference room does not change the start value or the traffic light, and nothing new is written to the heat pump.

## 1.14.0

- **Fixed: false warnings about defrosts in mild weather.** Until now, every defrost above +7 °C was a warning. But the outdoor unit is a few degrees colder than the air, so in damp weather frost can form even at 6 to 10 °C. This is normal. The new rules:
  - Up to +10 °C: only shown. ⚠️ only with more than 3 defrosts above +7 °C on the same day.
  - Above +10 °C: ⚠️ from 2 defrosts in 14 days on.
  - These are our own values. The +10 °C can be changed under *Configure → Dashboard, language and guide values*. **They also apply to existing setups.**
- **Fixed: false warnings about long defrosts.** myUplink often reports only every 5 minutes, so a defrost of 6 minutes can look like 10. The length is now shown as "about 5 min". ⚠️ appears only if there were at least 4 defrosts in 14 days and more than half of them were measured with 8 minutes or longer. It is never ❗ any more.
- The push message *Unusual defrost* follows the same rules for mild weather. There is no message any more because of a single long defrost.
- The line in the overview is now called *Defrosts in mild weather (14 days)*, and its hint says what to check.
- The Details page explains why defrosts in mild weather are normal. The [guide](docs/guide.md#defrosts-in-mild-weather) has all rules and an open question about the oil return of the F2040.
- Unchanged: during a defrost, the integration writes nothing to the heat pump.

## 1.13.0

- **Supply minus return is now rated by output.** Until now, the overview always expected 5 to 7 K and said that the heating pump runs faster than necessary if it was less. But 5 to 7 K are meant for full output on the coldest day. At low output, a small difference is normal, especially in well-insulated houses.
  - Below 50 Hz: only shown, with 3 to 5 K for orientation. A small difference is never a warning.
  - From 50 Hz: 5 to 7 K is good, 3 to 8 K gives no warning, outside of that ⚠️. It is only rated after 30 minutes of readings on that day.
  - The 50 Hz are our own value. You can change them under *Configure → Dashboard, language and guide values*.
- The first 15 minutes after a compressor start, after a defrost and after hot water no longer count, because the temperatures have to settle first. This also applies to the sensor *Spread while heating today*. It keeps its name and its history, but it can show slightly different values than before.
- **New setting: minimum water flow while heating**, in the same place. The default is 7.2 l/min, the value for the F2040-8 from the NIBE installer manual. The old limit of 400 l/h for the VVM 320 is gone, because we found no proof for it in the NIBE manual. **The new limit also applies to existing setups.** If you have another outdoor unit, please enter its value ([list](docs/guide.md#supply-minus-return-and-the-water-flow)).
- Too little water flow is now always ⚠️ and no longer ❗. On automatic, the heating pump regulates the flow itself, so check the dirt filter and the valves first. It is only rated after 30 minutes of heating on that day.
- The water flow is now also evaluated if no return sensor is selected.
- Clearer hint if too little water flows. If the flow is not measured, the hint only says "maybe". The [guide](docs/guide.md#supply-minus-return-and-the-water-flow) lists what to do step by step and why full pump speed is no solution.
- New: a simple explanation of supply minus return on the Details page.

## 1.12.1

- Two tiles on the Details page have shorter names, so a phone no longer cuts them off: *After defrost Ø* (warm starts after a defrost, average per day) and *PF today* (performance factor of today, an estimate).

## 1.12.0

- **New sliders for the wanted temperatures** on the Settings page: one for the house, one for the reference room. A link leads straight to the place where you choose the sensors.
- **The temperature zones are explained in simple words** below their sliders: zones, start value, thresholds and buffer, with your own numbers as the example.
- New setups use the room sensor of the heat pump (BT50) by themselves if one is connected. Without a reference room, only the room temperature counts. Existing setups keep their choice.
- New README: short, in simple words and with a picture for every function. The technical details moved to the [in-depth guide](docs/guide.md).

## 1.11.0

- **Fixed: push messages could stop without notice.** If you had entered notification actions and a reading was missing, the monitoring sent no message, not even for an alarm. Messages about a changed start value still came. This happened without the sensor for the top of the hot water tank (BT7) or the degree minutes, and whenever the heat pump was offline. The values on the dashboard then also updated less often. The control of the start value was not affected.
- **Home Assistant 2026.12 or newer is needed now** (before: 2026.10). The tests run with 2026.12.0 and with the newest 2026.12 version.
- The diagnostics file no longer contains the name of your weather entity. It often gives away where you live.
- Every field in the setup and under *Configure* now has a sentence that says what it is for.
- With debug logging turned on, the log gets one line when the heat pump goes offline or stops sending readings, and one line when it is back.
- README: new sections *Supported heat pumps and limits* and *Troubleshooting*, and an example for a message to your phone.
- Under the hood: ready for the new validation library of Home Assistant, strict type checks, tests with the official test tools of Home Assistant.

## 1.10.1

- Better hint for a reference room that is too cool: if its thermostat is already fully open, check the water flow for this room at the heating manifold.

## 1.10.0

- **New: reference room (optional).** Choose the temperature sensor of a second room you want to keep an eye on, for example the bathroom: *Configure → Sources, evaluation and weather forecast*. Set the temperature you want there under *Configure → Monitoring and push messages*.
- The overview compares the average of the last 24 hours with this temperature, so a hot shower hardly counts. The room is only shown. It does not change the traffic light, the heating curve hint or the start value.
- Fixed: if the same sensor was chosen for the outdoor temperature and for a room, the 6-hour average of the outdoor temperature no longer changed.

## 1.9.0

- **New name of the repository and in the Marketplace:** `nibe-start-value-automation` and "NIBE Start Value Automation". Old links lead to the new address. Your entities, settings and history stay as they are.
- **New layout of the dashboard without empty spaces.** Details and History now use the whole width, with one block per topic and charts of the same height.
- New **Settings** page: switch, pause, sliders, check times, weather forecast and change log. The Details page now only shows readings.
- The overview lists every value that is off below the traffic light, so you see why it is yellow or red. The table shows these values first.
- New target for the runtime per cold start: good from 1 hour (before: 2 hours), too short in cold weather below 45 minutes (before: 1.5 hours). If you already use the integration, your saved values stay. Change them under *Configure → Dashboard, language and guide values*.
- The room temperature is compared with the temperature you want, no longer with a fixed 20 °C.
- The counter of write commands is now called "EEPROM writes" on the dashboard and is easier to find.
- New chart for the defrosts of the day. The charts for starts, hot water and room temperature now show 24 hours (before: 48).
- Push messages in German use a decimal comma.

## 1.8.0

- **The whole integration is now available in English and German.** This includes the dashboard, the sentences and ratings in the overview and the push messages. Before, these were German only.
- New setting for the language: same as Home Assistant (default), German or English.
- Notification actions can use the variables `title` and `message`. The old names `nachricht_titel` and `nachricht_text` still work.
- New setups get an English device name if Home Assistant runs in English.
- README, changelog and disclaimer in simple English.

## 1.7.0

- The setup copies the values of your running automation (blueprint or hand-written version): stages, thresholds, hysteresis, check times, lock time, waiting time, the limits for the safety checks and the counter of write commands.
- Check times as time entities and the lock time as a slider on the dashboard. A changed time applies at once.
- Explains in simple words why the value is changed so rarely: the heat pump stores it in an EEPROM, which only lasts for a limited number of writes.
- The default lower threshold is now +2 °C instead of −3 °C.
- Ready for the Home Assistant Marketplace (2026.11 or newer): category, license and instructions.
- The disclaimer is now in `DISCLAIMER.md`, and the license is plain MIT.
- **Removed:** the blueprint, the helper package and the old YAML dashboard. The integration replaces them. Existing automations keep running, and the files are still available in version `v.1.0.0`.

## 1.6.0

**New**

- Write protection: no writes during a heat pump alarm, with readings older than 30 minutes or during a utility lock (your own entity). The target value stays visible.
- Push messages that you can turn off one by one: alarm (and its end), no new readings, additional heat outside legionella protection, additional heat close to starting, hot water too cold, unusual defrost.
- Margin to the additional heat: the point where it starts (start value minus start difference, default 700 DM), the margin now and the smallest margin of the day, with a rating.
- Difference between supply and return and the water flow, only measured while the compressor is heating. Guide values: 5 to 7 K and at least 6.7 l/min.
- Hot water: BT6, BT7, number of charges, runtime, electricity and share per day, last legionella protection.
- More about defrosts: duration, longest defrost, time between defrosts and a table by outdoor temperature.
- Efficiency over months: electricity per degree day, performance factor per month for heating and hot water, and by outdoor temperature.
- Heating curve hint from the 7-day average of the room temperature.
- Change log of the last 100 writes.
- New settings page "Monitoring and push messages".

**Changed**

- The runtime rating depends on the outdoor temperature: below 10 minutes always ❗, otherwise at most ⚠️ in mild weather.
- The performance factor is now called an estimate. A single day is no longer rated against the yearly average. Only the month is rated, against earlier months in the same temperature range.
- The forecast "50,000 starts reached" is replaced by "Cold starts per year (projected)" with a guide value of 5,500 (Fraunhofer ISE). The old entity and the start limit setting are removed.
- Note on the share up to 30 Hz: the F2040 raises its minimum frequency in frost.

**Fixed (code review)**

- A defrost that was running during a restart no longer counts the downtime and no longer causes a false warning. Defrosts longer than 15 minutes are treated as a gap in the readings and dropped.
- If the heat output was 0 in earlier months, the calculation of all values stopped (division by zero). Without heat there is now simply no comparison.

## 1.5.0

- Runtime per cold start with adjustable guide values (1.5 and 2 hours).
- Cold starts, warm starts after a defrost, starts from switching and defrosts are counted separately, also for data that is already recorded.
- New history view with charts for the day and long-term.

## 1.4.0

- An overview for everyone and a details view for experts, with guide values for each type of heat pump.

## 1.3.0

- Electricity, performance factor, room temperature and additional heat for each start value.

## 1.2.0

- Evaluation per start value, pause with an end date, weather forecast.

## 1.1.0

- Sliders for start values, thresholds and hysteresis.

## 1.0.0

- Custom integration with dashboard, based on the blueprint.
