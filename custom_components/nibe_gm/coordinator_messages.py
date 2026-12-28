"""Push messages: when they are sent and what they say."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

import probatio as vol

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

from .const import (
    CONF_ADD_HEAT,
    CONF_CONNECTIVITY,
    CONF_DEGREE_MINUTES,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_NOTIFY_ACTIONS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_START_VALUE,
    CONF_SUPPLY,
    DEW_POINT_MARGIN,
    DOMAIN,
    MILD_DEFROST_FROM,
    STALE_AFTER,
)
from .coordinator_cooling import CoolingCoordinator
from .ratings import (
    MARGIN_PROBLEM,
    mild_defrosts_hint,
    mild_defrosts_unusual,
)

_LOGGER = logging.getLogger(__name__)


# BT6 may be this much below the legionella temperature while it heats up.
LEGIONELLA_BAND = 10.0


PRIORITY_HOT_WATER = 20


ADD_HEAT_ON = 0.05


DEFROST_ALERT_GAP = timedelta(hours=6)


ALERT_DELAYS: dict[str, timedelta] = {
    "alarm": timedelta(minutes=5),
    "stale": timedelta(minutes=30),
    "add_heat": timedelta(minutes=15),
    "add_heat_margin": timedelta(minutes=10),
    "hot_water_cold": timedelta(hours=2),
    "dew_point": timedelta(minutes=10),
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

    async def _async_setup_notifications(self) -> None:
        """Prepare the notifications. Errors here never stop the control."""
        actions = self.config_entry.options.get(CONF_NOTIFY_ACTIONS) or []
        try:
            self._script = await async_create_notify_script(self.hass, actions)
        except (vol.Invalid, HomeAssistantError) as err:
            _LOGGER.warning("Notification actions are invalid and not used: %s", err)

    def _alert_conditions(self, now: datetime) -> dict[str, tuple[bool, str, str]]:
        """Return each alert with its condition, title and text."""
        gm = self.number(CONF_DEGREE_MINUTES)
        current = self.number(CONF_START_VALUE)
        threshold = None if current is None else current - self.settings.add_heat_diff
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
        connected = self._is_on(CONF_CONNECTIVITY)
        code = self._alarm_code()
        dew, margin = self._dew_point(self.number(CONF_SUPPLY))
        return {
            "dew_point": (
                # Only while the heat pump cools. A cold floor in winter is no
                # risk, the air is dry then.
                self._cooling_tick is not None
                and self._cooling_tick.active
                and margin is not None
                and margin < DEW_POINT_MARGIN,
                self.texts("💧 Nibe: Taupunkt zu nah", "💧 Nibe: dew point too close"),
                self.texts(
                    f"Das Wasser zum Fußboden ist nur {self.texts.number(margin)} K "
                    f"wärmer als der Taupunkt im Raum ({self.texts.number(dew)} °C). "
                    f"Unter {DEW_POINT_MARGIN:.0f} K kann der Boden feucht werden. "
                    "Stell den Mindestvorlauf für die Kühlung höher (VVM 320: Menü "
                    "1.9.3.2) oder lüfte bei schwülem Wetter weniger.",
                    f"The water to the floor is only {self.texts.number(margin)} K "
                    f"warmer than the dew point in the room "
                    f"({self.texts.number(dew)} °C). Below {DEW_POINT_MARGIN:.0f} K "
                    "the floor can get damp. Raise the minimum supply temperature "
                    "for cooling (VVM 320: menu 1.9.3.2) or air the house less in "
                    "humid weather.",
                ),
            ),
            "alarm": (
                self.has_alarm(),
                self.texts("❗ Nibe: Alarm der Wärmepumpe", "❗ Nibe: heat pump alarm"),
                self.texts(
                    "Die Wärmepumpe meldet einen Alarm",
                    "The heat pump reports an alarm",
                )
                + (
                    self.texts(f" (Nummer {code})", f" (number {code})")
                    if code is not None
                    else ""
                )
                + self.texts(
                    ". Details in der myUplink-App. Die GM-Automatik schreibt "
                    "solange nichts.",
                    ". You find details in the myUplink app. Until it is "
                    "solved, the automation writes nothing.",
                ),
            ),
            "stale": (
                connected and self._data_age(now) > STALE_AFTER,
                self.texts("⚠️ Nibe: keine neuen Messwerte", "⚠️ Nibe: no new readings"),
                (
                    self.texts(
                        "Seit über einer Stunde kommen keine neuen Werte von myUplink. "
                        "Die GM-Automatik schreibt solange nichts. Prüfe myUplink und "
                        "das Internet.",
                        "No new values from myUplink for more than an hour. "
                        "Until they come back, the automation writes nothing. "
                        "Check myUplink and your internet.",
                    )
                ),
            ),
            "add_heat": (
                add_heat is not None and add_heat > ADD_HEAT_ON and not legionella,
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
                gm is not None
                and threshold is not None
                and gm - threshold < MARGIN_PROBLEM,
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
                top is not None and top < self.settings.hot_water_min,
                self.texts(
                    "🚿 Nibe: Warmwasser zu kalt", "🚿 Nibe: hot water too cold"
                ),
                (
                    self.texts(
                        f"Oben im Speicher (BT7) sind nur {self.texts.number(top)} "
                        "°C, seit über 2 "
                        "Stunden "
                        f"unter {self.settings.hot_water_min:.0f} °C. Prüfe die "
                        "Warmwasser-Einstellungen in der myUplink-App.",
                        f"The top of the tank (BT7) is only "
                        f"{self.texts.number(top)} °C, below "
                        f"{self.settings.hot_water_min:.0f} °C "
                        "for more than 2 hours. Check the hot water settings in "
                        "the myUplink app.",
                    )
                ),
            ),
        }

    @callback
    def _async_check_alerts(self, now: datetime) -> None:
        """Send a push once a condition holds long enough. Once per episode."""
        if self._script is None:
            return
        for name, (active, title, text) in self._alert_conditions(now).items():
            if not active or name not in self.settings.alerts:
                if name in self._alerts_sent and name == "alarm":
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
