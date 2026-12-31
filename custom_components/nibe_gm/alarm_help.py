"""Help for an alarm of the heat pump in simple words, without Home Assistant.

It says what the alarm means and what the user can check before calling the
service. The integration only shows it. Nothing here resets an alarm, writes or
switches anything.

Sources, all from NIBE:
- Meaning and causes of the numbers: installer manual F2040 (IHB EN 1848-8, chapter
  "Alarm list"), service manual F2040 (SEM GB 1503-1, pages 29 to 41) and installer
  manual F2120 (chapter "Alarm list", for 156, 227 to 229, 232, 341, 344 and 346)
- What users may do themselves: user manual VVM 320 (UHB EN 2028-7, pages 21, 22 and
  77 to 82) and user manual F2040 (UHB EN 1826-5, pages 15, 16 and 20)
- Air filter of the ventilation: user manual F370 and F750

The numbers belong to the F series. The S series uses other numbers for the same
faults, so it only gets the general help. How often a fuse may be switched on again
is our own, careful advice.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypedDict

from .texts import Texts

_Text = tuple[str, str]


class AlarmHelp(TypedDict):
    """What the dashboard and the push message show."""

    title: str
    text: str
    steps: list[str]
    service: str


class _Step(Enum):
    """One thing that a user can check without tools."""

    READ = (
        "Lies am Display den Text zum Alarm. Oft steht dort auch, was zu tun ist.",
        "Read the text of the alarm on the display. It often says what to do as well.",
    )
    AIR_FILTER = (
        "Nennt der Text den Luftfilter der Lüftung? Dann reinige oder wechsle ihn.",
        (
            "Does the text name the air filter of the ventilation? Then clean or "
            "replace it."
        ),
    )
    AIR = (
        (
            "Geh zur Außeneinheit. Räum Laub, Schnee und alles andere vor dem Gitter "
            "weg. Greif nicht hinein. Ist innen Eis, ruf den Service."
        ),
        (
            "Go to the outdoor unit. Clear away leaves, snow and anything else in "
            "front of the grille. Do not reach inside. If there is ice inside, call "
            "the service."
        ),
    )
    FLOW = (
        "Öffne alle Heizkreise und Thermostate ganz, damit genug Wasser fließt.",
        "Open all heating circuits and thermostats fully, so that enough water flows.",
    )
    PRESSURE = (
        (
            "Schau auf die Druckanzeige der Heizung. Normal sind 0,5 bis 1,5 bar. Bei "
            "weniger muss Wasser nachgefüllt werden. Weißt du nicht wie, frag den "
            "Service. Ruf ihn auch, wenn der Druck oft auf 0 fällt oder auf 2,5 bar "
            "steigt."
        ),
        (
            "Look at the pressure gauge of the heating. 0.5 to 1.5 bar is normal. "
            "Below that, water has to be topped up. If you do not know how, ask the "
            "service. Call it too if the pressure often drops to 0 or rises to 2.5 bar."
        ),
    )
    DIRT_FILTER = (
        (
            "Ist der Schmutzfilter im Heizkreis voll, fließt zu wenig Wasser. Reinige "
            "ihn nur selbst, wenn dir das ein Fachmann gezeigt hat."
        ),
        (
            "If the dirt filter in the heating circuit is full, too little water "
            "flows. Only clean it yourself if a professional has shown you how."
        ),
    )
    FUSES = (
        (
            "Schau in den Sicherungskasten. Ist eine Sicherung oder der FI-Schalter "
            "gefallen, schalte ihn einmal wieder ein. Fällt er noch einmal, lass ihn "
            "aus und ruf den Service."
        ),
        (
            "Look into the fuse box. If a fuse or the residual current breaker has "
            "tripped, switch it on again once. If it trips again, leave it off and "
            "call the service."
        ),
    )
    RESET = (
        "Setz den Alarm am Display einmal zurück. Kommt er wieder, ruf den Service.",
        "Reset the alarm on the display once. If it comes back, call the service.",
    )
    WAIT = (
        "Warte etwas ab. Dieser Alarm geht von selbst weg, wenn die Ursache weg ist.",
        "Wait a little. This alarm goes away by itself once the cause is gone.",
    )
    PLAUSIBLE = (
        (
            "Passt die Meldung nicht zum Wetter, ist vielleicht ein Fühler defekt. "
            "Dann ruf den Service."
        ),
        (
            "If the message does not fit the weather, a sensor may be broken. Then "
            "call the service."
        ),
    )


@dataclass(frozen=True, slots=True)
class _Alarm:
    """A kind of alarm."""

    name: _Text
    meaning: _Text
    steps: tuple[_Step, ...]


_GENERAL = _Alarm(
    ("Alarm der Wärmepumpe", "Heat pump alarm"),
    (
        (
            "Die Wärmepumpe meldet eine Störung. Das kannst du selbst prüfen, bevor du "
            "den Service rufst."
        ),
        (
            "The heat pump reports a fault. You can check this yourself before you "
            "call the service."
        ),
    ),
    (
        _Step.READ,
        _Step.AIR_FILTER,
        _Step.AIR,
        _Step.FLOW,
        _Step.PRESSURE,
        _Step.DIRT_FILTER,
        _Step.FUSES,
        _Step.RESET,
    ),
)
_SENSOR = _Alarm(
    ("Fühler meldet nichts Brauchbares", "Sensor without a usable reading"),
    (
        "Ein Fühler der Wärmepumpe ist defekt oder hat keinen Kontakt.",
        "A sensor of the heat pump is broken or has no contact.",
    ),
    (_Step.RESET,),
)
_ELECTRONICS = _Alarm(
    ("Fehler in der Elektronik", "Fault in the electronics"),
    (
        (
            "Die Elektronik für den Verdichter meldet einen Fehler. Das kann auch nach "
            "einer Störung im Stromnetz passieren."
        ),
        (
            "The electronics for the compressor report a fault. This can also happen "
            "after a disturbance in the power supply."
        ),
    ),
    (_Step.RESET,),
)
_CONNECTION = _Alarm(
    ("Verbindung gestört", "Connection lost"),
    (
        (
            "Zwei Teile der Anlage können nicht miteinander reden. Vielleicht hat die "
            "Außeneinheit keinen Strom."
        ),
        (
            "Two parts of the system cannot talk to each other. Maybe the outdoor unit "
            "has no power."
        ),
    ),
    (_Step.FUSES, _Step.RESET),
)
_TOO_HOT = _Alarm(
    ("Kältekreis zu heiß", "Refrigerant circuit too hot"),
    (
        (
            "Im Kältekreis wird es zu heiß. Vielleicht bekommt die Außeneinheit zu "
            "wenig Luft."
        ),
        (
            "It gets too hot in the refrigerant circuit. Maybe the outdoor unit does "
            "not get enough air."
        ),
    ),
    (_Step.AIR, _Step.DIRT_FILTER, _Step.RESET),
)
_HIGH = _Alarm(
    ("Hochdruck", "High pressure"),
    (
        (
            "Der Druck im Kältekreis ist zu hoch. Das ist nicht der Wasserdruck "
            "der Heizung. Oft fließt zu wenig Wasser, oder es fehlt Luft."
        ),
        (
            "The pressure in the refrigerant circuit is too high. This is not the "
            "water pressure of the heating. Often too little water flows, or there "
            "is not enough air."
        ),
    ),
    (
        _Step.FLOW,
        _Step.PRESSURE,
        _Step.AIR,
        _Step.DIRT_FILTER,
        _Step.RESET,
    ),
)
_LOW = _Alarm(
    ("Niederdruck", "Low pressure"),
    (
        (
            "Der Druck im Kältekreis ist zu niedrig. Das ist nicht der Wasserdruck "
            "der Heizung. Wasser nachfüllen hilft hier nicht. Kommt der Alarm "
            "wieder, muss eine Fachkraft den Kältekreis prüfen."
        ),
        (
            "The pressure in the refrigerant circuit is too low. This is not the "
            "water pressure of the heating. Topping up water does not help here. "
            "If the alarm comes back, a professional has to check the refrigerant "
            "circuit."
        ),
    ),
    (_Step.AIR, _Step.RESET),
)
_FLOW_TOO_LOW = _Alarm(
    ("Zu wenig Durchfluss", "Not enough water flow"),
    (
        "Es fließt wohl zu wenig warmes Wasser durch die Wärmepumpe.",
        "Probably not enough warm water flows through the heat pump.",
    ),
    (_Step.FLOW, _Step.PRESSURE, _Step.DIRT_FILTER, _Step.RESET),
)
_REFRIGERANT = _Alarm(
    ("Kältemittel prüfen lassen", "Have the refrigerant checked"),
    (
        (
            "Vielleicht fehlt Kältemittel. Das darf nur eine Fachkraft prüfen und "
            "nachfüllen. Selbst kannst du hier nichts tun."
        ),
        (
            "Refrigerant may be missing. Only a professional may check and refill it. "
            "There is nothing you can do yourself."
        ),
    ),
    (),
)
_AIR_BLOCKED = _Alarm(
    ("Taut zu oft ab", "Defrosts too often"),
    (
        (
            "Die Außeneinheit musste sich mehrmals durch Abtauen schützen. Meist kommt "
            "zu wenig Luft durch, wegen Laub, Schmutz, Schnee oder Eis."
        ),
        (
            "The outdoor unit had to protect itself by defrosting several times. "
            "Usually not enough air gets through, because of leaves, dirt, snow or ice."
        ),
    ),
    (_Step.AIR, _Step.RESET),
)

ALARMS: dict[int, _Alarm] = {
    156: _FLOW_TOO_LOW,
    162: _Alarm(
        ("Heizwasser zu heiß", "Heating water too hot"),
        (
            (
                "Das Heizwasser kommt zu heiß aus der Wärmepumpe. Meist fließt zu "
                "wenig Wasser, oder die Temperatur ist zu hoch eingestellt."
            ),
            (
                "The heating water leaves the heat pump too hot. Usually too little "
                "water flows, or the temperature is set too high."
            ),
        ),
        (_Step.WAIT, _Step.FLOW, _Step.PRESSURE, _Step.DIRT_FILTER),
    ),
    163: _Alarm(
        ("Rücklauf zu warm", "Return too warm"),
        (
            (
                "Das Wasser kommt zu warm zur Wärmepumpe zurück, zum Beispiel weil "
                "noch etwas anderes heizt. Meist musst du nichts tun."
            ),
            (
                "The water comes back to the heat pump too warm, for example because "
                "something else heats as well. Usually you do not have to do anything."
            ),
        ),
        (_Step.WAIT,),
    ),
    220: _HIGH,
    221: _LOW,
    223: _CONNECTION,
    224: _Alarm(
        ("Ventilator gestört", "Fan fault"),
        (
            (
                "Der Ventilator der Außeneinheit dreht nicht richtig. Vielleicht "
                "blockiert ihn etwas."
            ),
            (
                "The fan of the outdoor unit does not turn properly. Maybe something "
                "blocks it."
            ),
        ),
        (_Step.AIR, _Step.RESET),
    ),
    230: _TOO_HOT,
    254: _CONNECTION,
    261: _TOO_HOT,
    228: _FLOW_TOO_LOW,
    229: _FLOW_TOO_LOW,
    232: _REFRIGERANT,
    266: _REFRIGERANT,
    341: _AIR_BLOCKED,
    344: _LOW,
    346: _HIGH,
    271: _Alarm(
        ("Draußen zu kalt", "Too cold outside"),
        (
            (
                "Draußen ist es kälter, als die Wärmepumpe arbeiten darf. Sie macht "
                "weiter, wenn es wärmer wird."
            ),
            (
                "It is colder outside than the heat pump is allowed to work at. It "
                "goes on when it gets warmer."
            ),
        ),
        (_Step.WAIT, _Step.PLAUSIBLE),
    ),
    272: _Alarm(
        ("Draußen zu warm", "Too warm outside"),
        (
            (
                "Draußen ist es wärmer, als die Wärmepumpe arbeiten darf. Sie macht "
                "weiter, wenn es kühler wird."
            ),
            (
                "It is warmer outside than the heat pump is allowed to work at. It "
                "goes on when it gets cooler."
            ),
        ),
        (_Step.WAIT, _Step.PLAUSIBLE),
    ),
    **dict.fromkeys((3, 12, 15, 227, 277, 278, 279, 280, 281, 404), _SENSOR),
    **dict.fromkeys((262, 263, 264, 265, 267, 268), _ELECTRONICS),
}

_SERVICE: _Text = (
    (
        "Bleibt der Alarm oder kommt er wieder, ruf den Service. Halte den Text am "
        "Display und die Seriennummer bereit. Wird es zu kalt, kannst du am Display "
        "den „Hilfsbetrieb“ wählen. Dann heizt der Heizstab, das kostet viel Strom. "
        "Schraub nichts auf. Bei Rauch, Brandgeruch "
        "oder sichtbaren Schäden halte Abstand und ruf sofort Hilfe."
    ),
    (
        "If the alarm stays or comes back, call the service. Have the text on the "
        "display and the serial number ready. If it gets too cold, you can choose “aid "
        "mode” on the display. The additional heat then does the heating, which needs "
        "a lot of electricity. Do not unscrew anything. If there is smoke, a smell "
        "of burning or visible damage, keep away and call for help at once."
    ),
)


def alarm_help(
    code: int | None, *, f_series: bool, outdoor_unit: bool, t: Texts
) -> AlarmHelp:
    """Return the help for an alarm.

    The numbers are those of an outdoor unit of the F series. For every other heat
    pump and for a number that is not in the list, the general help applies. Without
    an outdoor unit, the steps for it are left out.
    """
    alarm = _GENERAL
    if code is not None and f_series and outdoor_unit:
        alarm = ALARMS.get(code, _GENERAL)
    name = t(*alarm.name)
    if code is not None:
        name += t(f" (Nummer {code})", f" (number {code})")
    return {
        "title": name,
        "text": t(*alarm.meaning),
        "steps": [
            t(*step.value)
            for step in alarm.steps
            if outdoor_unit or step is not _Step.AIR
        ],
        "service": t(*_SERVICE),
    }


def as_message(help_: AlarmHelp, t: Texts) -> str:
    """Return the help as plain text for a push message."""
    steps = "\n".join(
        f"{number}. {step}" for number, step in enumerate(help_["steps"], start=1)
    )
    parts = [help_["text"]]
    if steps:
        parts.append(t("Das kannst du prüfen:", "You can check this:") + f"\n{steps}")
    return "\n\n".join([*parts, help_["service"]])
