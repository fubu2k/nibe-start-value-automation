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
- Air filter of the ventilation: user manuals F135 (UHB EN 2450-1), F370 and F750 (UHB
  EN 1835-1, page 23)
- Sensors (1 to 39), 52, 180 and 184: alarm list "Emmy display" (version 1747-1), user
  manual F750 (page 57) and installer manual VVM 320 (IHB EN 2028-11, page 21)
- Where to find things: user manual VVM 320 (pages 8, 12, 13, 54 and 77). The manuals do
  not describe the place of the gauge, the filters and the grille, so those hints say
  "usually".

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
    # Where to find what the steps are about. Not in the push message.
    places: list[str]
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
    FILTER_CLEAN = (
        (
            "Schalte die Anlage am Schalter aus. Zieh die Filterkassette heraus und "
            "schüttle oder sauge den Filter aus. Nimm kein Wasser. Ist er kaputt, "
            "setz einen neuen ein. Schalte danach alles wieder ein."
        ),
        (
            "Turn the system off at its switch. Pull out the filter cassette and "
            "shake or vacuum the filter clean. Do not use water. If it is damaged, "
            "put in a new one. Then turn everything on again."
        ),
    )
    HEATING_ALLOWED = (
        (
            "Schau am Display, ob das Heizen eingeschaltet ist (Betriebsmodus, "
            "{operating_mode})."
        ),
        (
            "Look at the display whether heating is turned on (operating mode, "
            "{operating_mode})."
        ),
    )
    RESET_REMINDER = (
        (
            "Setz die Meldung danach am Display zurück. Sie kommt nach der "
            "eingestellten Zeit wieder, das ist normal."
        ),
        (
            "Then reset the message on the display. It comes back after the time "
            "that is set, which is normal."
        ),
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


_DISPLAY: _Text = (
    (
        "**Display:** an der Inneneinheit, meist hinter der Tür. Der Text zum Alarm "
        "steht bei „Info/Maßnahme“. Frühere Alarme findest du in "
        "{alarm_log}."
    ),
    (
        "**Display:** on the indoor unit, usually behind the door. The text of the "
        "alarm is under “info / action”. You find earlier alarms in "
        "{alarm_log}."
    ),
)
_CASSETTE: _Text = (
    (
        "**Luftfilter:** im Lüftungsgerät, meist als Kassette zum Herausziehen, oft "
        "hinter der vorderen Klappe."
    ),
    (
        "**Air filter:** in the ventilation unit, usually a cassette that you pull "
        "out, often behind the front flap."
    ),
)
# Where to find what a step is about
_PLACES: dict[_Step, _Text] = {
    _Step.READ: _DISPLAY,
    _Step.HEATING_ALLOWED: _DISPLAY,
    _Step.RESET: _DISPLAY,
    _Step.RESET_REMINDER: _DISPLAY,
    _Step.AIR_FILTER: _CASSETTE,
    _Step.FILTER_CLEAN: _CASSETTE,
    _Step.AIR: (
        (
            "**Gitter der Außeneinheit:** da, wo die Luft hineinströmt, meist auf der "
            "Rückseite."
        ),
        "**Grille of the outdoor unit:** where the air flows in, usually at the back.",
    ),
    _Step.FLOW: (
        (
            "**Heizkreise:** bei einer Fußbodenheizung im Verteilerkasten, meist in "
            "der Wand. Thermostate sitzen am Heizkörper oder an der Wand."
        ),
        (
            "**Heating circuits:** with underfloor heating in the manifold cabinet, "
            "usually in the wall. Thermostats are on the radiator or on the wall."
        ),
    ),
    _Step.PRESSURE: (
        (
            "**Druckanzeige (bar):** ein kleines rundes Instrument mit Zeiger, meist "
            "an der Inneneinheit oder an den Rohren der Heizung daneben. Findest du "
            "es nicht, lass es dir bei der nächsten Wartung zeigen."
        ),
        (
            "**Pressure gauge (bar):** a small round dial with a needle, usually on "
            "the indoor unit or on the heating pipes next to it. If you cannot find "
            "it, have it shown to you at the next service."
        ),
    ),
    _Step.DIRT_FILTER: (
        (
            "**Schmutzfilter:** in einem Rohr der Heizung nahe der Wärmepumpe, oft an "
            "einem Absperrhahn mit Kappe."
        ),
        (
            "**Dirt filter:** in a heating pipe near the heat pump, often at a "
            "shut-off valve with a cap."
        ),
    ),
    _Step.FUSES: (
        (
            "**Sicherungen und FI-Schalter:** im Sicherungskasten des Hauses. Such "
            "die Schalter für die Wärmepumpe."
        ),
        (
            "**Fuses and residual current breaker:** in the fuse box of the house. "
            "Look for the switches of the heat pump."
        ),
    ),
}
_SERIAL_NUMBER: _Text = (
    (
        "**Seriennummer (14 Stellen):** bei der VVM 320 und VVM S320 vorn unten "
        "rechts. Am Display steht sie unter „Info“, bei der S-Serie in der "
        "„Produktübersicht“. Genaue Bilder zu deinem Modell sind im Benutzerhandbuch "
        "von NIBE."
    ),
    (
        "**Serial number (14 digits):** on the VVM 320 and VVM S320 at the front, "
        "bottom right. On the display it is under “Info”, on the S series in the "
        "“Product overview”. The NIBE user manual has exact pictures for your model."
    ),
)


@dataclass(frozen=True, slots=True)
class _Alarm:
    """A kind of alarm."""

    name: _Text
    meaning: _Text
    steps: tuple[_Step, ...]
    # False if the additional heat cannot or need not take over
    aid_mode: bool = True
    # When to call the service, if the usual text does not fit
    service: _Text | None = None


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
    # Only the numbers that the alarm list names as a sensor that is not connected
    # or defective. 15 is the sensor BT15 of the outdoor unit (F2040).
    **dict.fromkeys(
        (1, 2, 3, 6, 7, 10, 11, 12, 15, 16, 20, 21, 22, 25, 26, 27, 28, 29, 31),
        _SENSOR,
    ),
    **dict.fromkeys(range(33, 40), _SENSOR),
    52: _Alarm(
        ("Überhitzungsschutz hat ausgelöst", "Overheating protection has tripped"),
        (
            (
                "Der Heizstab wurde zu heiß, und sein Schutz hat ihn ausgeschaltet. "
                "Den Schutz setzt der Service zurück, denn er sitzt hinter der "
                "verschraubten Front. Bis dahin bleibt der Heizstab aus."
            ),
            (
                "The additional heat got too hot, and its protection turned it off. "
                "The service has to reset the protection, because it is behind the "
                "screwed front. Until then, the additional heat stays off."
            ),
        ),
        (),
        aid_mode=False,
    ),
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
    180: _Alarm(
        ("Frostschutz", "Frost protection"),
        (
            (
                "Draußen ist es unter 3 °C, aber das Heizen ist nicht erlaubt. Zum "
                "Schutz vor Frost heizt die Wärmepumpe trotzdem."
            ),
            (
                "It is below 3 °C outside, but heating is not allowed. To protect "
                "against frost, the heat pump heats anyway."
            ),
        ),
        (_Step.HEATING_ALLOWED,),
        aid_mode=False,
    ),
    184: _Alarm(
        ("Luftfilter reinigen", "Clean the air filter"),
        (
            (
                "Der Luftfilter der Lüftung ist wieder dran. Das ist eine Erinnerung "
                "nach Zeit, kein Schaden."
            ),
            (
                "It is time for the air filter of the ventilation again. This is a "
                "reminder by time, nothing is broken."
            ),
        ),
        (_Step.FILTER_CLEAN, _Step.RESET_REMINDER),
        aid_mode=False,
        service=(
            (
                "Kommt die Meldung gleich nach dem Reinigen wieder oder läuft die "
                "Lüftung nicht mehr richtig, ruf den Service. Schraub nichts auf."
            ),
            (
                "If the message comes back right after cleaning, or the ventilation no "
                "longer works properly, call the service. Do not unscrew anything."
            ),
        ),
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
    **dict.fromkeys((227, 277, 278, 279, 280, 281, 404), _SENSOR),
    **dict.fromkeys((262, 263, 264, 265, 267, 268), _ELECTRONICS),
}

_SERVICE: _Text = (
    (
        "Bleibt der Alarm oder kommt er wieder, ruf den Service. Halte den Text am "
        "Display und die Seriennummer bereit. Schraub nichts auf. Bei Rauch, "
        "Brandgeruch oder sichtbaren Schäden halte Abstand und ruf sofort Hilfe."
    ),
    (
        "If the alarm stays or comes back, call the service. Have the text on the "
        "display and the serial number ready. Do not unscrew anything. If there is "
        "smoke, a smell of burning or visible damage, keep away and call for help at "
        "once."
    ),
)
_AID_MODE: _Text = (
    (
        " Wird es bis dahin zu kalt, kannst du am Display den „Hilfsbetrieb“ wählen. "
        "Dann heizt der Heizstab. Das kostet viel Strom und behebt den Fehler nicht."
    ),
    (
        " If it gets too cold until then, you can choose “aid mode” on the display. "
        "The additional heat then does the heating. This needs a lot of electricity "
        "and does not fix the fault."
    ),
)


def _say(text: _Text, t: Texts) -> str:
    """Return a text with the menus that fit the heat pump."""
    said = t(*text)
    for key in ("operating_mode", "alarm_log"):
        said = said.replace(f"{{{key}}}", t.menu(key))
    return said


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
    steps = [step for step in alarm.steps if outdoor_unit or step is not _Step.AIR]
    # Each place once, in the order of the steps
    places = dict.fromkeys(_PLACES[step] for step in steps if step in _PLACES)
    return {
        "title": name,
        "text": t(*alarm.meaning),
        "steps": [_say(step.value, t) for step in steps],
        "places": [_say(place, t) for place in (*places, _SERIAL_NUMBER)],
        "service": t(*(alarm.service or _SERVICE))
        + (t(*_AID_MODE) if alarm.aid_mode else ""),
    }


def as_message(help_: AlarmHelp, t: Texts) -> str:
    """Return the help as plain text for a push message."""
    steps = "\n".join(
        f"{number}. {step}" for number, step in enumerate(help_["steps"], start=1)
    )
    parts = [help_["text"]]
    if steps:
        parts.append(t("Das kannst du prüfen:", "You can check this:") + f"\n{steps}")
    parts.append(help_["service"])
    parts.append(
        t(
            "Wo du alles findest, steht auf der Übersicht.",
            "The overview says where to find everything.",
        )
    )
    return "\n\n".join(parts)
