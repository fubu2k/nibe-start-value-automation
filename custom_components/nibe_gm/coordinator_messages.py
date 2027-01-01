"""Push messages: when they are sent and what they say."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

import probatio as vol

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import (
    Context,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    config_validation as cv,
)
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.util import dt as dt_util

from .alarm_help import as_message
from .const import (
    CONF_ADD_HEAT,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_CONNECTIVITY,
    CONF_DEGREE_MINUTES,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_NOTIFY_ACTIONS,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_START_VALUE,
    CONF_SUPPLY,
    DEW_POINT_MARGIN,
    DOMAIN,
    MILD_DEFROST_FROM,
    STALE_AFTER,
    STARTS_WINDOW,
    UNSEEN_MIN,
)
from .coordinator_cooling import CoolingCoordinator
from .history import StartKind, restore_items, stored_time
from .ratings import (
    DAYS_PER_YEAR,
    MARGIN_PROBLEM,
    STARTS_GOOD,
    STARTS_PER_YEAR,
    mild_defrosts_hint,
    mild_defrosts_unusual,
)

_LOGGER = logging.getLogger(__name__)


# BT6 may be this much below the legionella temperature while it heats up.
LEGIONELLA_BAND = 10.0


PRIORITY_HOT_WATER = 20


ADD_HEAT_ON = 0.05


DEFROST_ALERT_GAP = timedelta(hours=6)

# Without a reading for longer than this, the wait of a message starts again (our
# own value).
ALERT_GAP_MAX = timedelta(minutes=15)


ALERT_DELAYS: dict[str, timedelta] = {
    "alarm": timedelta(minutes=5),
    "stale": timedelta(minutes=30),
    "add_heat": timedelta(minutes=15),
    "add_heat_margin": timedelta(minutes=10),
    "hot_water_cold": timedelta(hours=2),
    "dew_point": timedelta(minutes=10),
    # The average covers 14 days, so there is no hurry.
    "many_starts": timedelta(hours=6),
}


async def async_create_notify_script(
    hass: HomeAssistant, actions: list[dict[str, Any]]
) -> Script | None:
    """Validate the notification actions and turn them into a script."""
    if not actions:
        return None
    sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(actions))
    return Script(
        hass, sequence, "Notification", DOMAIN, script_mode="queued", logger=_LOGGER
    )


class MessagesCoordinator(CoolingCoordinator):
    """Adds the push messages."""

    # Since when the heat pump has not delivered anything, also across a restart
    _gone_since: datetime | None = None

    def _note_outage(self, until: datetime) -> None:
        """Remember a long outage that is over."""
        since, self._gone_since = self._gone_since, None
        if since is not None and until - since >= UNSEEN_MIN:
            self._outages = (*self._outages, (since, until))
        oldest = until - STARTS_WINDOW
        self._outages = tuple(item for item in self._outages if item[1] >= oldest)

    async def _async_setup_notifications(self) -> None:
        """Prepare the notifications. Errors here never stop the control."""
        # Since when the reading for a message is missing
        self._alert_unknown: dict[str, datetime] = {}
        actions = self.config_entry.options.get(CONF_NOTIFY_ACTIONS) or []
        try:
            self._script = await async_create_notify_script(self.hass, actions)
        except (vol.Invalid, HomeAssistantError) as err:
            _LOGGER.warning("Notification actions are invalid and not used: %s", err)

    def _unknown(self, *keys: str) -> bool:
        """Return whether a selected source says nothing right now.

        A sensor that is gone for a moment must not count as "all fine".
        """
        for key in keys:
            if key not in self.entities:
                continue
            if key in (CONF_ALARM, CONF_CONNECTIVITY):
                state = self._state(key)
                if state is None or state.state not in (STATE_ON, STATE_OFF):
                    return True
            elif self.number(key) is None or self.silent(key):
                return True
        return False

    def _gone_for(self, now: datetime) -> timedelta:
        """Return for how long the heat pump has not delivered anything new.

        Offline, myUplink can go on reporting the last values. Then the time since
        the connection was lost counts. It only ends with a connection and fresh
        readings: a failed poll or a restart of Home Assistant in between does not
        make it a new outage.
        """
        age = self._data_age(now)
        connected, since = self._connection()
        if connected and age <= STALE_AFTER:
            self._note_outage(now - age)
            return age
        if self._gone_since is not None and self._gone_since <= now:
            return now - self._gone_since
        if connected is False and since is not None:
            self._gone_since = min(now - age, since)
        elif age > STALE_AFTER:
            self._gone_since = now - age
        else:
            # Only the sensor for the connection says nothing. The readings go on.
            return age
        return now - self._gone_since

    def _cold_starts_per_day(self, now: datetime) -> float | None:
        """Return the average of the last 14 days, None without the counter."""
        if CONF_NUMBER_OF_STARTS not in self.entities:
            return None
        return self._tracker.per_day(now, StartKind.COLD, unseen=self._unseen_time(now))

    @staticmethod
    def _many_starts(per_day: float | None) -> bool | None:
        """Return whether there are too many starts.

        Between our own target and the value of the field test, a message that was
        sent stays sent. Otherwise it would come again and again around the limit.
        """
        if per_day is None or STARTS_GOOD < per_day <= STARTS_PER_YEAR / DAYS_PER_YEAR:
            return None
        return per_day > STARTS_GOOD

    def _alert_conditions(
        self, now: datetime
    ) -> dict[str, tuple[bool | None, str, str]]:
        """Return each alert with its condition, title and text.

        The condition is None while the reading it needs is missing. Then nobody
        knows whether it still holds.
        """

        def known(condition: bool, *keys: str) -> bool | None:
            """Return the condition, None if it is not met and a source is silent.

            The last value of a source that stands still proves nothing. An alarm
            and the connection itself are different: they stay true.
            """
            if any(
                key in self.entities
                and key not in (CONF_ALARM, CONF_ALARM_COUNT, CONF_CONNECTIVITY)
                and self.silent(key)
                for key in keys
            ):
                return None
            return None if not condition and self._unknown(*keys) else condition

        gm = self.number(CONF_DEGREE_MINUTES)
        current = self.number(CONF_START_VALUE)
        threshold = None if current is None else current - self.add_heat_diff
        add_heat = self.value(CONF_ADD_HEAT)
        priority = self.number(CONF_PRIORITY)
        charging = self.number(CONF_HOT_WATER_CHARGING)
        # During the legionella run the heater is meant to help. Without the
        # charging sensor every hot water run counts as such.
        legionella = (
            priority is not None
            and round(priority) == PRIORITY_HOT_WATER
            and (charging is None or charging >= self.legionella_temp - LEGIONELLA_BAND)
        )
        top = self.number(CONF_HOT_WATER_TOP)
        offline = self._connection()[0] is False and CONF_CONNECTIVITY in self.entities
        dew, margin = self._dew_point(self.number(CONF_SUPPLY))
        cooling = self._cooling_tick is not None and self._cooling_tick.active
        starts = self._cold_starts_per_day(now)
        limit = self.texts.thousands(STARTS_PER_YEAR)
        return {
            "many_starts": (
                self._many_starts(starts),
                self.texts("⚠️ Nibe: viele Kaltstarts", "⚠️ Nibe: many cold starts"),
                self.texts(
                    f"Im Schnitt der letzten 14 Tage startet der Verdichter "
                    f"{self.texts.number(starts)} Mal am Tag aus dem Stillstand. Aufs "
                    f"Jahr gerechnet sind das mehr als {limit}. So viele hatte im "
                    "Feldtest des Fraunhofer ISE nur eine von zehn Anlagen. Ein "
                    "tieferer Startwert senkt die Zahl. Prüfe auch, ob alle Heizkreise "
                    "offen sind.",
                    f"On average over the last 14 days, the compressor starts "
                    f"{self.texts.number(starts)} times a day from standstill. Over a "
                    f"year, that is more than {limit}. Only one in ten systems in the "
                    "Fraunhofer ISE field test had that many. A lower start value "
                    "brings the number down. Also check that all heating circuits are "
                    "open.",
                ),
            ),
            "dew_point": (
                # Only while the heat pump cools. A cold floor in winter is no
                # risk, the air is dry then.
                None
                if self._cooling_unknown or (cooling and margin is None)
                else cooling and margin is not None and margin < DEW_POINT_MARGIN,
                self.texts("💧 Nibe: Taupunkt zu nah", "💧 Nibe: dew point too close"),
                self.texts(
                    f"Das Wasser zum Fußboden ist nur {self.texts.number(margin)} K "
                    f"wärmer als der Taupunkt im Raum ({self.texts.number(dew)} °C). "
                    f"Unter {DEW_POINT_MARGIN:.0f} K kann der Boden feucht werden. "
                    "Stell den Mindestvorlauf für die Kühlung höher "
                    f"({self.texts.menu('min_supply_cooling')}) oder lüfte bei "
                    "schwülem Wetter weniger.",
                    f"The water to the floor is only {self.texts.number(margin)} K "
                    f"warmer than the dew point in the room ({self.texts.number(dew)} "
                    f"°C). Below {DEW_POINT_MARGIN:.0f} K the floor can get damp. "
                    "Raise the minimum supply temperature for cooling "
                    f"({self.texts.menu('min_supply_cooling')}) or air the house less "
                    "in humid weather.",
                ),
            ),
            "alarm": (
                known(self.has_alarm(), CONF_ALARM, CONF_ALARM_COUNT),
                self.texts("❗ Nibe: Alarm der Wärmepumpe", "❗ Nibe: heat pump alarm"),
                self._alarm_message(),
            ),
            "stale": (
                known(self._gone_for(now) > STALE_AFTER, CONF_CONNECTIVITY),
                self.texts("⚠️ Nibe: keine neuen Messwerte", "⚠️ Nibe: no new readings"),
                self.texts(
                    "Seit über einer Stunde kommen keine neuen Werte von der "
                    "Wärmepumpe. ",
                    "No new values from the heat pump for more than an hour. ",
                )
                + (
                    self.texts(
                        "<<myUplink meldet sie als offline|Sie ist offline>>. ",
                        "<<myUplink reports it as offline|It is offline>>. ",
                    )
                    if offline
                    else ""
                )
                + self.texts(
                    "Die GM-Automatik schreibt solange nichts. Prüfe "
                    "<<myUplink und das Internet|Verbindung und Netzwerk>>.",
                    "Until this is over, the automation writes nothing. "
                    "Check <<myUplink and your internet|the connection and your "
                    "network>>.",
                ),
            ),
            "add_heat": (
                # Priority and BT6 decide whether it is the legionella protection.
                None
                if self._unknown(CONF_ADD_HEAT, CONF_PRIORITY, CONF_HOT_WATER_CHARGING)
                else add_heat is not None and add_heat > ADD_HEAT_ON and not legionella,
                self.texts(
                    "⚠️ Nibe: Heizstab läuft", "⚠️ Nibe: additional heat is running"
                ),
                (
                    self.texts(
                        "Der elektrische Heizstab hilft außerhalb des "
                        "Legionellenschutzes "
                        "aus. Das kostet viel Strom. Prüfe Schmutzfilter und "
                        "Heizkurve.",
                        "The electric immersion heater is helping out, and not "
                        "for the legionella protection. That uses a lot of "
                        "electricity. Check the dirt filter and the heating "
                        "curve.",
                    )
                ),
            ),
            "add_heat_margin": (
                known(
                    gm is not None
                    and threshold is not None
                    and gm - threshold < MARGIN_PROBLEM,
                    CONF_DEGREE_MINUTES,
                    CONF_START_VALUE,
                ),
                self.texts(
                    "⚠️ Nibe: Heizstab kurz vor dem Einsatz",
                    "⚠️ Nibe: additional heat about to start",
                ),
                (
                    self.texts(
                        f"Die Gradminuten ({self.texts.number(gm)} GM) liegen "
                        "weniger als "
                        f"{MARGIN_PROBLEM} GM "
                        f"über dem Einsatzpunkt des Heizstabs "
                        f"({self.texts.number(threshold)} GM). An sehr "
                        "kalten Tagen kann das vorkommen. Passiert es öfter, prüfe "
                        "Schmutzfilter und Heizkurve oder frag deinen Heizungsbauer.",
                        f"The degree minutes ({self.texts.number(gm)} DM) are less "
                        "than "
                        f"{MARGIN_PROBLEM} DM above the point where the "
                        f"additional heat starts ({self.texts.number(threshold)} DM). "
                        "This can happen on very cold days. If it happens more often, "
                        "check the dirt filter and the heating curve or ask your "
                        "heating installer.",
                    )
                ),
            ),
            "hot_water_cold": (
                known(
                    top is not None and top < self.settings.hot_water_min,
                    CONF_HOT_WATER_TOP,
                ),
                self.texts(
                    "🚿 Nibe: Warmwasser zu kalt", "🚿 Nibe: hot water too cold"
                ),
                (
                    self.texts(
                        f"Oben im Speicher (BT7) sind nur {self.texts.number(top)} "
                        "°C, seit über 2 "
                        "Stunden "
                        f"unter {self.settings.hot_water_min:.0f} °C. Prüfe die "
                        "Warmwasser-Einstellungen <<in der myUplink-App|am Display>>.",
                        f"The top of the tank (BT7) is only "
                        f"{self.texts.number(top)} °C, below "
                        f"{self.settings.hot_water_min:.0f} °C "
                        "for more than 2 hours. Check the hot water settings "
                        "<<in the myUplink app|on the display>>.",
                    )
                ),
            ),
        }

    def _alarm_message(self) -> str:
        """Return what an alarm means and what the user can check."""
        if (found := self._alarm_help()) is None:
            return ""
        return f"{found['title']}. {as_message(found, self.texts)}\n\n" + self.texts(
            "Details <<in der myUplink-App|am Display>>. Die GM-Automatik "
            "schreibt solange nichts.",
            "You find details <<in the myUplink app|on the display>>. Until it "
            "is solved, the automation writes nothing.",
        )

    @callback
    def _async_check_alerts(self, now: datetime) -> None:
        """Send a push once a condition holds long enough. Once per episode.

        Without a reading, everything stays as it is: no all-clear, and the wait
        does not start again after a short gap.
        """
        # The overview needs to know this too, also without messages.
        gone = self._gone_since
        self._gone_for(now)
        if gone != self._gone_since:
            self._save_later()
        if self._script is None:
            return
        before = (dict(self._alert_since), set(self._alerts_sent))
        for name, (active, title, text) in self._alert_conditions(now).items():
            selected = name in self.settings.alerts
            if active is None and selected:
                self._wait_for_reading(name, now)
                continue
            self._alert_unknown.pop(name, None)
            if not active or not selected:
                if name in self._alerts_sent and name == "alarm" and selected:
                    self._send(
                        self.texts("✅ Nibe: Alarm beendet", "✅ Nibe: alarm ended"),
                        self.texts(
                            "Die Wärmepumpe meldet keinen Alarm.",
                            "The heat pump no longer reports an alarm.",
                        ),
                    )
                self._alert_since.pop(name, None)
                self._alerts_sent.discard(name)
                continue
            since = self._alert_since.setdefault(name, now)
            if name not in self._alerts_sent and now - since >= ALERT_DELAYS[name]:
                self._alerts_sent.add(name)
                self._send(title, text)
        if before != (self._alert_since, self._alerts_sent):
            self._save_later()

    def _wait_for_reading(self, name: str, now: datetime) -> None:
        """Keep a message while its reading is missing.

        After a longer gap, a wait that has not led to a message yet starts again.
        Otherwise the message would claim a time that nobody has seen.
        """
        unknown = self._alert_unknown.setdefault(name, now)
        if name not in self._alerts_sent and now - unknown > ALERT_GAP_MAX:
            self._alert_since.pop(name, None)

    def _alerts_as_dict(self) -> dict[str, Any]:
        """Return what was reported, so a restart does not report it again."""
        return {
            "since": {
                name: moment.isoformat() for name, moment in self._alert_since.items()
            },
            "sent": sorted(self._alerts_sent),
            "gone": self._gone_since.isoformat() if self._gone_since else None,
            "outages": [
                [since.isoformat(), until.isoformat()] for since, until in self._outages
            ],
        }

    def _restore_alerts(self, data: Any) -> None:
        """Take over what was reported before a restart. Damaged parts are left out.

        A wait that has not led to a message yet only goes on after a short break, as
        with a missing reading. After a longer one, nobody knows what happened.
        """
        if not isinstance(data, dict):
            return
        sent = data.get("sent")
        self._alerts_sent = {
            name
            for name in (sent if isinstance(sent, list) else ())
            if isinstance(name, str) and name in ALERT_DELAYS
        }
        try:
            self._gone_since = stored_time(data["gone"])
        except KeyError, TypeError, ValueError:
            # Not offline, or stored before version 1.22.3
            self._gone_since = None
        outages = data.get("outages")
        self._outages = tuple(
            restore_items(
                "outages",
                outages if isinstance(outages, list) else (),
                lambda item: (stored_time(item[0]), stored_time(item[1])),
            )
        )
        now = dt_util.utcnow()
        short = (
            self._saved_at is not None
            and timedelta(0) <= now - self._saved_at <= ALERT_GAP_MAX
        )
        since = data.get("since")
        for name, moment in since.items() if isinstance(since, dict) else ():
            waiting = short and name in ALERT_DELAYS
            if name in self._alerts_sent or name == "defrost" or waiting:
                try:
                    self._alert_since[name] = min(stored_time(moment), now)
                except TypeError, ValueError:
                    continue

    @callback
    def _async_defrost_alert(self, timestamp: datetime) -> None:
        """Warn when a defrost begins and there are too many in mild weather.

        Same rules as in the overview. But the overview looks back 14 days, while a
        message needs a new reason: this defrost itself has to be one of them.
        """
        if "defrost" not in self.settings.alerts or self._script is None:
            return
        last = self._alert_since.get("defrost")
        if last is not None and timestamp - last < DEFROST_ALERT_GAP:
            return
        outdoor = self.number(CONF_OUTDOOR)
        if outdoor is None or outdoor <= MILD_DEFROST_FROM:
            return
        mild = self._mild_defrosts(timestamp)
        above_limit = (
            mild.above_limit if outdoor > self.settings.mild_defrost_limit else 0
        )
        if mild_defrosts_unusual(mild.today, above_limit):
            self._alert_since["defrost"] = timestamp
            self._send(
                self.texts("❄️ Nibe: auffällige Abtauung", "❄️ Nibe: unusual defrost"),
                mild_defrosts_hint(self.texts),
            )

    def _send(self, title: str, text: str) -> None:
        """Send a notification in the background."""
        self.config_entry.async_create_background_task(
            self.hass, self._async_notify(title, text), f"{DOMAIN} alert"
        )

    def _send_not_saved(self) -> None:
        """Tell the user that nothing was written because saving failed."""
        self._send(
            self.texts("⚠️ Nibe: Speichern geht nicht", "⚠️ Nibe: cannot save"),
            self.texts(
                "Home Assistant konnte die Sperrzeit nicht speichern. Deshalb "
                "wurde nichts an die Wärmepumpe geschrieben. Prüfe den freien "
                "Speicherplatz und das Protokoll von Home Assistant.",
                "Home Assistant could not save the lock time. That is why nothing "
                "was written to the heat pump. Check the free disk space and the "
                "log of Home Assistant.",
            ),
        )

    async def _async_notify(self, title: str, message: str) -> None:
        """Run the notification actions. Errors never stop the control."""
        if self._script is None:
            return
        try:
            await self._script.async_run(
                {
                    "title": title,
                    "message": message,
                    # Names of the blueprint, still used in existing actions
                    "nachricht_titel": title,
                    "nachricht_text": message,
                },
                Context(),
            )
        except Exception:
            # User-defined actions can raise anything.
            _LOGGER.exception("Notification failed")
