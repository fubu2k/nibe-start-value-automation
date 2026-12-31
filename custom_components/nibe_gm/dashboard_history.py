"""The History page of the dashboard."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .const import (
    CONF_COOLING_ACTIVE_START,
    CONF_COOLING_SUPPLY_CALC,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_FREQUENCY_REQUESTED,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PUMP_SPEED,
    CONF_REFERENCE_ROOM,
    CONF_RETURN,
    CONF_ROOM,
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
)
from .dashboard_cards import (
    Card,
    _heading,
    _history,
    _main,
    _note,
    _one_span,
    _question as _question_with,
    _shown_if,
    _span_switch,
    _statistics_many,
)
from .texts import Texts


@dataclass(frozen=True, slots=True, kw_only=True)
class _HistorySources:
    """Look up entities for the history page. All return None if there is none."""

    source: Callable[[str], str | None]
    sensor: Callable[[str], str | None]
    # A source entity, but only if Home Assistant keeps long-term averages for it
    averaged: Callable[[str], str | None]
    # A source for cooling, but only if it is turned on in myUplink
    cooling: Callable[[str], str | None]

    def sensor_if(self, key: str, *needed: str) -> str | None:
        """Return an own sensor if all sources that its value needs are there.

        Home Assistant creates the sensor for one source already. Without the
        others it never has a value, and its chart would stay empty.
        """
        if any(self.source(item) is None for item in needed):
            return None
        return self.sensor(key)


# One bar per hour over one day
PER_HOUR = (1, "hour")
WEEK_DAYS = 7


def _day_heading(t: Texts) -> Card:
    """Build the heading of the last 24 hours."""
    return _heading(t("Letzte 24 Stunden", "Last 24 hours"), "mdi:calendar-today")


def _long_spans(t: Texts) -> tuple[tuple[Card, int, str], ...]:
    """Return heading, days and length of a step of the long-term statistics."""
    return (
        (
            _heading(
                t("Letzte 30 Tage (pro Tag)", "Last 30 days (per day)"),
                "mdi:calendar-month",
            ),
            30,
            "day",
        ),
        (
            _heading(
                t("Letzte 12 Monate (pro Monat)", "Last 12 months (per month)"),
                "mdi:calendar-range",
            ),
            365,
            "month",
        ),
    )


def _bars(
    title: str, days: int, period: str, *entities: tuple[str | None, str, str]
) -> Card | None:
    """Build bars that show how much a counter grew in each step."""
    return _statistics_many(
        title,
        entities,
        days=days,
        period=period,
        stat_types=["change"],
        chart_type="bar",
    )


def _lines(
    title: str,
    days: int,
    period: str,
    *entities: tuple[str | None, str, str],
    extra: Sequence[str] = (),
) -> Card | None:
    """Build lines with the average of each step."""
    return _statistics_many(
        title,
        entities,
        days=days,
        period=period,
        stat_types=["mean", *extra],
    )


def _averages(
    title: str, days: int, period: str, entity: tuple[str | None, str, str]
) -> Card | None:
    """Build the average of each step of one of our own sensors.

    Our sensors only know the time since the setup. A line needs two points, so in
    the first month the chart would look empty. Bars show it from the beginning.
    """
    return _statistics_many(
        title,
        (entity,),
        days=days,
        period=period,
        stat_types=["mean"],
        chart_type="bar" if period == "month" else "line",
    )


def _week(
    charts: Sequence[Card | None], t: Texts, without: str | None
) -> list[Card | None]:
    """Turn the charts of 24 hours into those of 7 days.

    Lines show the real course as well, not an average. Bars per hour become bars per
    day. Values that start again every night would only show a sawtooth. "without" is
    a line that would only cover another one.
    """
    hourly, today = t(" (pro Stunde)", " (per hour)"), t("heute", "today")
    result: list[Card | None] = []
    for chart in charts:
        if chart is None or today in chart["title"]:
            continue
        if chart["type"] == "history-graph":
            entities = [
                entity for entity in chart["entities"] if entity["entity"] != without
            ]
            result.append(
                {**chart, "entities": entities, "hours_to_show": 24 * WEEK_DAYS}
            )
        else:
            title = chart["title"].removesuffix(hourly)
            result.append(
                {**chart, "title": title, "period": "day", "days_to_show": WEEK_DAYS}
            )
    return result


def _with_step(charts: Sequence[Card | None], t: Texts) -> list[Card | None]:
    """Say in the title whether a bar is the total of one day or one month."""
    steps = {
        "day": t(" (pro Tag)", " (per day)"),
        "month": t(" (pro Monat)", " (per month)"),
    }
    return [
        {**chart, "title": chart["title"] + steps[chart["period"]]}
        if chart is not None
        and chart.get("stat_types") == ["change"]
        and chart["period"] in steps
        else chart
        for chart in charts
    ]


def _question(
    t: Texts,
    heading: Card,
    periods: Sequence[tuple[Card, Sequence[Card | None]]],
    *notes: Card,
    week: Sequence[Card | None] = (),
    week_without: str | None = None,
) -> Card | None:
    """Build a question.

    The charts of 7 days come from those of 24 hours. "week" adds more of them.
    """
    day, *longer = periods
    return _question_with(
        heading,
        [
            day,
            (
                _heading(t("Letzte 7 Tage", "Last 7 days"), "mdi:calendar-week"),
                _with_step([*_week(day[1], t, week_without), *week], t),
            ),
            *((title, _with_step(charts, t)) for title, charts in longer),
        ],
        *notes,
    )


def _covering_line(own: _HistorySources) -> str | None:
    """Return the requested frequency if it would cover the actual one."""
    return own.source(CONF_FREQUENCY_REQUESTED) if own.source(CONF_FREQUENCY) else None


def _warm_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the temperatures indoors and outdoors."""
    room_name = t("Raum", "Room")
    reference_name = t("Referenzraum", "Reference room")
    outdoor_name = t("Außen", "Outdoor")
    if own.source(CONF_ROOM) or own.source(CONF_REFERENCE_ROOM):
        warm_note = t(
            "Normal ist: Drinnen bleibt die Linie fast gerade, auch wenn es draußen "
            "kälter wird. Kurze Spitzen durch Sonne, Kochen oder Duschen sind "
            "harmlos.",
            "This is normal: indoors the line stays almost flat, even when it gets "
            "colder outside. Short peaks from sun, cooking or a shower are harmless.",
        )
    else:
        warm_note = t(
            "Hier siehst du, wie kalt es draußen ist. Wähle in den "
            "Einstellungen der Integration einen Raumsensor, dann siehst du auch, "
            "ob es drinnen gleichmäßig warm bleibt.",
            "Here you see how cold it is outside. Choose a room sensor in the "
            "settings of the integration, then you also see whether it stays evenly "
            "warm indoors.",
        )
    return _question(
        t,
        _heading(
            t("Ist es warm genug?", "Is it warm enough?"),
            "mdi:home-thermometer",
            "title",
            (own.source(CONF_ROOM), "deep-orange"),
            (own.source(CONF_OUTDOOR), "teal"),
        ),
        [
            (
                _day_heading(t),
                [
                    _main(
                        _history(
                            t("Temperaturen", "Temperatures"),
                            24,
                            (own.source(CONF_ROOM), room_name, "deep-orange"),
                            (
                                own.source(CONF_REFERENCE_ROOM),
                                reference_name,
                                "deep-purple",
                            ),
                            (own.source(CONF_OUTDOOR), outdoor_name, "teal"),
                        )
                    ),
                    _history(
                        t("Warmwasser", "Hot water"),
                        24,
                        (
                            own.source(CONF_HOT_WATER_TOP),
                            t("Oben (BT7)", "Top (BT7)"),
                            "red",
                        ),
                        (
                            own.source(CONF_HOT_WATER_CHARGING),
                            t("Laden (BT6)", "Charging (BT6)"),
                            "orange",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _main(
                            _lines(
                                t("Temperaturen (Ø)", "Temperatures (Ø)"),
                                days,
                                period,
                                (own.averaged(CONF_ROOM), room_name, "deep-orange"),
                                (
                                    own.averaged(CONF_REFERENCE_ROOM),
                                    reference_name,
                                    "deep-purple",
                                ),
                                (own.averaged(CONF_OUTDOOR), outdoor_name, "teal"),
                            )
                        ),
                        _statistics_many(
                            t(
                                "Warmwasser oben (tiefster und höchster Wert)",
                                "Hot water at the top (lowest and highest value)",
                            ),
                            (
                                (
                                    own.averaged(CONF_HOT_WATER_TOP),
                                    t("Oben (BT7)", "Top (BT7)"),
                                    "red",
                                ),
                            ),
                            days=days,
                            period=period,
                            stat_types=["min", "max"],
                        ),
                        _lines(
                            t("Raumtemperatur (Ø)", "Room temperature (Ø)"),
                            days,
                            period,
                            (own.averaged(CONF_ROOM), room_name, "deep-orange"),
                            (
                                own.averaged(CONF_REFERENCE_ROOM),
                                reference_name,
                                "deep-purple",
                            ),
                        ),
                        _lines(
                            t("Außentemperatur", "Outdoor temperature"),
                            days,
                            period,
                            (own.averaged(CONF_OUTDOOR), outdoor_name, "teal"),
                            extra=("min", "max"),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(warm_note),
    )


def _calm_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show how the compressor runs, starts and defrosts."""
    kinds = (
        (own.sensor("cold_today"), t("Kalt", "Cold"), "blue"),
        (
            own.sensor("after_defrost_today"),
            t("Nach Abtauung", "After defrost"),
            "orange",
        ),
        (own.sensor("switch_today"), t("Umschaltung", "Switching"), "grey"),
    )
    melted = (own.sensor("defrosts_today"), t("Abtauungen", "Defrosts"), "light-blue")
    defrost_note = t(
        "Abtauungen bei feuchtem, kaltem Wetter sind normal.",
        "Defrosts in damp, cold weather are normal.",
    )
    runtime_title = t("Laufzeit des Verdichters", "Runtime of the compressor")
    runtime = (own.sensor("runtime_today"), t("Laufzeit", "Runtime"), "green")
    return _question(
        t,
        _heading(
            t("Läuft sie ruhig?", "Does it run calmly?"),
            "mdi:sine-wave",
            "title",
            (own.source(CONF_FREQUENCY), "green"),
            (own.sensor("cold_today"), "blue"),
        ),
        [
            (
                _day_heading(t),
                [
                    _main(
                        _history(
                            t(
                                "Verdichter und Außentemperatur",
                                "Compressor and outdoor temperature",
                            )
                            if own.source(CONF_FREQUENCY)
                            or own.source(CONF_FREQUENCY_REQUESTED)
                            else t("Außentemperatur", "Outdoor temperature"),
                            24,
                            (own.source(CONF_FREQUENCY), t("Ist", "Actual"), "green"),
                            (
                                own.source(CONF_FREQUENCY_REQUESTED),
                                t("Soll", "Requested"),
                                "amber",
                            ),
                            (own.source(CONF_OUTDOOR), t("Außen", "Outdoor"), "teal"),
                            tall=True,
                        )
                    ),
                    _history(
                        t(
                            "Gradminuten und Startwert",
                            "Degree minutes and start value",
                        )
                        if own.sensor("degree_minutes")
                        else t("Startwert", "Start value"),
                        24,
                        (
                            own.sensor("degree_minutes"),
                            t("Gradminuten", "Degree minutes"),
                            "blue",
                        ),
                        (
                            own.source(CONF_START_VALUE),
                            t("Startwert", "Start value"),
                            "red",
                        ),
                    ),
                    _bars(
                        t("Starts nach Art (pro Stunde)", "Starts by type (per hour)"),
                        *PER_HOUR,
                        *kinds,
                    ),
                    _history(
                        t(
                            "Laufzeit pro Kaltstart (heute)",
                            "Runtime per cold start (today)",
                        ),
                        24,
                        (
                            own.sensor_if(
                                "runtime_per_start_today", CONF_NUMBER_OF_STARTS
                            ),
                            t("Laufzeit", "Runtime"),
                            "green",
                        ),
                    ),
                    _bars(
                        t("Abtauungen (pro Stunde)", "Defrosts (per hour)"),
                        *PER_HOUR,
                        melted,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        # No average of the frequency: it would count the breaks as 0.
                        _main(_bars(runtime_title, days, period, runtime)),
                        _main(
                            _lines(
                                t(
                                    "Außentemperatur zum Vergleich (Ø)",
                                    "Outdoor temperature to compare (Ø)",
                                ),
                                days,
                                period,
                                (
                                    own.averaged(CONF_OUTDOOR),
                                    t("Außen", "Outdoor"),
                                    "teal",
                                ),
                            )
                        )
                        if own.sensor("runtime_today")
                        else None,
                        _statistics_many(
                            t(
                                "Höchste Verdichterfrequenz",
                                "Highest compressor frequency",
                            ),
                            (
                                (
                                    own.averaged(CONF_FREQUENCY),
                                    t("Frequenz", "Frequency"),
                                    "green",
                                ),
                            ),
                            days=days,
                            period=period,
                            stat_types=["max"],
                            chart_type="bar",
                        ),
                        _bars(
                            t("Starts nach Art", "Starts by type"), days, period, *kinds
                        ),
                        _averages(
                            t("Laufzeit pro Kaltstart", "Runtime per cold start"),
                            days,
                            period,
                            (
                                own.sensor_if(
                                    "runtime_per_start", CONF_NUMBER_OF_STARTS
                                ),
                                t("Laufzeit", "Runtime"),
                                "green",
                            ),
                        ),
                        _bars(t("Abtauungen", "Defrosts"), days, period, melted),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Bei 24 Stunden und 7 Tagen sind wenige breite Blöcke gut, viele "
                "schmale nicht. "
                "Je kälter es draußen ist, desto länger läuft der Verdichter. ",
                "For 24 hours and 7 days, a few wide blocks are good, many narrow ones "
                "are not. The colder it is outside, the longer the compressor runs. ",
            )
            + defrost_note
            if own.source(CONF_FREQUENCY)
            else defrost_note
        ),
        week=[_bars(runtime_title, WEEK_DAYS, "day", runtime)],
        week_without=_covering_line(own),
    )


def _electricity_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the electricity and what it is used for."""
    power = (
        (own.sensor("energy_today"), t("Gesamt", "Total"), "amber"),
        (
            own.sensor("hot_water_energy_today"),
            t("Davon Warmwasser", "Of this, hot water"),
            "red",
        ),
        # The meter of the user may or may not include it, so no "of this"
        (
            own.sensor("add_heat_energy_today"),
            t("Heizstab", "Additional heat"),
            "purple",
        ),
    )
    normal = (
        t(
            "Normal ist: An kalten Tagen braucht die Wärmepumpe mehr Strom, und "
            "die Arbeitszahl (so viel Wärme wird aus 1 kWh Strom) sinkt. Im "
            "Sommer ist sie auch niedrig, weil dann fast nur Warmwasser gemacht "
            "wird.",
            "This is normal: on cold days the heat pump needs more electricity, "
            "and the performance factor (how much heat you get from 1 kWh of "
            "electricity) drops. In summer it is low too, because the heat pump "
            "then makes almost only hot water.",
        )
        if own.sensor_if("cop_today", CONF_ENERGY)
        else t(
            "An kalten Tagen braucht die Wärmepumpe mehr Strom, das ist normal.",
            "On cold days the heat pump needs more electricity, which is normal.",
        )
    )
    return _question(
        t,
        _heading(
            t("Wie viel Strom braucht sie?", "How much electricity does it need?"),
            "mdi:lightning-bolt",
            "title",
            (own.sensor("energy_today"), "amber"),
        ),
        [
            (
                _day_heading(t),
                [
                    _main(
                        _bars(
                            t("Strom (pro Stunde)", "Electricity (per hour)"),
                            *PER_HOUR,
                            *power,
                        )
                    ),
                    _history(
                        t(
                            "Arbeitszahl (heute, Schätzung)",
                            "Performance factor (today, estimate)",
                        ),
                        24,
                        (
                            own.sensor_if("cop_today", CONF_ENERGY),
                            t("Arbeitszahl", "Performance factor"),
                            "green",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _main(_bars(t("Strom", "Electricity"), days, period, *power)),
                        _averages(
                            t(
                                "Arbeitszahl (Ø, Schätzung)",
                                "Performance factor (Ø, estimate)",
                            ),
                            days,
                            period,
                            (
                                own.sensor_if("cop_today", CONF_ENERGY),
                                t("Arbeitszahl", "Performance factor"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            normal
            + (
                t(
                    " Der Heizstab ist eine elektrische Zusatzheizung. Er sollte fast "
                    "immer bei 0 liegen.",
                    " The additional heat is an electric heater. It should be at 0 "
                    "almost all the time.",
                )
                if own.sensor("add_heat_energy_today")
                else ""
            )
        ),
    )


def _heat_flow_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the heating water."""
    supply_name = t("Vorlauf Ist", "Supply now")
    target_name = t("Vorlauf Soll", "Supply target")
    return_name = t("Rücklauf", "Return")
    spread = (
        own.sensor_if("spread_today", CONF_FREQUENCY),
        t("Spreizung", "Supply − return"),
        "purple",
    )
    return _question(
        t,
        _heading(
            t("Fließt die Wärme gut?", "Does the heat flow well?"),
            "mdi:waves-arrow-right",
            "title",
            (own.source(CONF_SUPPLY), "red"),
            (own.source(CONF_RETURN), "blue"),
        ),
        [
            (
                _day_heading(t),
                [
                    _main(
                        _history(
                            t("Vorlauf und Rücklauf", "Supply and return"),
                            24,
                            (own.source(CONF_SUPPLY), supply_name, "red"),
                            (own.source(CONF_SUPPLY_CALC), target_name, "orange"),
                            (own.source(CONF_RETURN), return_name, "blue"),
                        )
                    ),
                    _history(
                        t("Spreizung (Ø heute)", "Supply minus return (Ø today)"),
                        24,
                        spread,
                    ),
                    _history(
                        t("Durchfluss", "Flow"),
                        24,
                        (
                            own.source(CONF_FLOW),
                            t("Durchfluss BF1", "Flow BF1"),
                            "cyan",
                        ),
                    ),
                    _history(
                        t("Heizungspumpe", "Heating pump"),
                        24,
                        (
                            own.source(CONF_PUMP_SPEED),
                            t("Pumpe GP1", "Pump GP1"),
                            "grey",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _main(
                            _lines(
                                t("Vorlauf und Rücklauf (Ø)", "Supply and return (Ø)"),
                                days,
                                period,
                                (own.averaged(CONF_SUPPLY), supply_name, "red"),
                                (own.averaged(CONF_SUPPLY_CALC), target_name, "orange"),
                                (own.averaged(CONF_RETURN), return_name, "blue"),
                            )
                        ),
                        _averages(
                            t("Spreizung (Ø)", "Supply minus return (Ø)"),
                            days,
                            period,
                            spread,
                        ),
                        _averages(
                            t(
                                "Durchfluss beim Heizen (Ø)",
                                "Flow while heating (Ø)",
                            ),
                            days,
                            period,
                            (
                                own.sensor_if("flow_today", CONF_FREQUENCY),
                                t("Durchfluss", "Flow"),
                                "cyan",
                            ),
                        ),
                        _lines(
                            t("Heizungspumpe (Ø)", "Heating pump (Ø)"),
                            days,
                            period,
                            (
                                own.averaged(CONF_PUMP_SPEED),
                                t("Pumpe GP1", "Pump GP1"),
                                "grey",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Bei mildem Wetter ist der Vorlauf oft wärmer als sein Sollwert. Die "
                "Wärmepumpe kann ihre Leistung nicht beliebig klein stellen. Sie heizt "
                "dann kurz etwas wärmer und macht danach Pause. Kurze Spitzen direkt "
                "nach dem Warmwasser sind normal.",
                "In mild weather, the supply is often warmer than its target. The heat "
                "pump can only turn down its output so far. It then heats a little "
                "warmer for a short time and takes a break afterwards. Short peaks "
                "right after hot water are normal.",
            )
        ),
    )


def _cool_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the temperatures indoors and outdoors in the cooling season."""
    room_name = t("Raum", "Room")
    reference_name = t("Referenzraum", "Reference room")
    degree_days = (
        own.sensor("cooling_degree_days"),
        t("Kühlgradtage", "Cooling degree days"),
        "amber",
    )
    return _question(
        t,
        _heading(
            t("Ist es kühl genug?", "Is it cool enough?"),
            "mdi:home-thermometer",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Temperaturen", "Temperatures"),
                        24,
                        (own.source(CONF_ROOM), room_name, "deep-orange"),
                        (
                            own.source(CONF_REFERENCE_ROOM),
                            reference_name,
                            "deep-purple",
                        ),
                        (own.source(CONF_OUTDOOR), t("Außen", "Outdoor"), "teal"),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t("Raumtemperatur (Ø)", "Room temperature (Ø)"),
                            days,
                            period,
                            (own.averaged(CONF_ROOM), room_name, "deep-orange"),
                            (
                                own.averaged(CONF_REFERENCE_ROOM),
                                reference_name,
                                "deep-purple",
                            ),
                        ),
                        _statistics_many(
                            t(
                                "Kühlgradtage (Ø pro Tag)",
                                "Cooling degree days (Ø per day)",
                            ),
                            (degree_days,),
                            days=days,
                            period=period,
                            stat_types=["mean"],
                            chart_type="bar",
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Kühlgradtage sagen, wie viel Kühlung ein Tag gebraucht hat: je "
                "heißer der Tag, desto mehr. Tage unter 24 °C im Schnitt zählen 0. In "
                "der Grafik für 30 Tage zeigt jeder Balken den Tag davor. Der Fußboden "
                "kühlt langsam. Bis du es im Raum merkst, vergehen einige Stunden.",
                "Cooling degree days say how much cooling a day needed: the hotter the "
                "day, the more. Days with an average below 24 °C count as 0. In the "
                "chart for 30 days, each bar shows the day before. The floor cools "
                "slowly. It takes a few hours until you notice it in the room.",
            )
        ),
    )


def _calm_cooling_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show how the compressor runs while cooling, its starts and stops."""
    starts = (
        (own.sensor("cooling_starts_today"), t("Kühlstarts", "Cooling starts"), "blue"),
        (
            own.sensor("cooling_aborts_today"),
            t("Abbrüche an der Grenze", "Stops at the limit"),
            "red",
        ),
    )
    degree_minutes = own.sensor("degree_minutes")
    active_start = own.cooling(CONF_COOLING_ACTIVE_START)
    return _question(
        t,
        _heading(
            t("Läuft sie ruhig?", "Does it run calmly?"), "mdi:sine-wave", "title"
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Verdichterfrequenz", "Compressor frequency"),
                        24,
                        (own.source(CONF_FREQUENCY), t("Ist", "Actual"), "green"),
                        (
                            own.source(CONF_FREQUENCY_REQUESTED),
                            t("Soll", "Requested"),
                            "amber",
                        ),
                    ),
                    _history(
                        t("Gradminuten", "Degree minutes"),
                        24,
                        (degree_minutes, t("Gradminuten", "Degree minutes"), "blue"),
                        (
                            active_start,
                            t("Start aktive Kühlung", "Start active cooling"),
                            "red",
                        ),
                    )
                    if degree_minutes
                    else None,
                    _bars(
                        t(
                            "Kühlstarts und Abbrüche (pro Stunde)",
                            "Cooling starts and stops at the limit (per hour)",
                        ),
                        *PER_HOUR,
                        *starts,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _bars(
                            t(
                                "Kühlstarts und Abbrüche",
                                "Cooling starts and stops at the limit",
                            ),
                            days,
                            period,
                            *starts,
                        ),
                        _averages(
                            t("Laufzeit pro Kühlstart", "Runtime per cooling start"),
                            days,
                            period,
                            (
                                own.sensor("cooling_runtime_per_start"),
                                t("Laufzeit", "Runtime"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Wenige lange Läufe sind gut. Ein Abbruch an der Grenze heißt: Das "
                "Wasser zum Fußboden wurde zu kalt, und die Wärmepumpe hat "
                "abgeschaltet. Das kommt vor, wenn der Fußboden schon kalt ist. In "
                "einer Pause nimmt er wieder Wärme auf.",
                "A few long runs are good. A stop at the limit means: the water to the "
                "floor got too cold and the heat pump switched off. This happens when "
                "the floor is already cold. During a pause, the floor takes up heat "
                "again.",
            )
            + (
                t(
                    " Die Gradminuten sagen der Wärmepumpe, wann sie anspringen soll. "
                    "Wir erwarten, dass sie zum Kühlen an der Linie „Start aktive "
                    "Kühlung“ startet. Geprüft ist das noch nicht.",
                    " The degree minutes tell the heat pump when to start. We "
                    "expect it to start cooling at the line “Start active cooling”. "
                    "This has not been checked yet.",
                )
                if degree_minutes and active_start
                else ""
            )
        ),
        week_without=_covering_line(own),
    )


def _cooling_electricity_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the electricity for cooling and the cold it gives."""
    electricity = (
        own.sensor("cooling_electricity_today"),
        t("Strom", "Electricity"),
        "amber",
    )
    cold = (own.sensor("cooling_cold_today"), t("Kälte", "Cooling energy"), "blue")
    title = (
        t("Kälte und Strom", "Cooling energy and electricity")
        if cold[0] and electricity[0]
        else t("Kälte", "Cooling energy")
        if cold[0]
        else t("Strom fürs Kühlen", "Electricity for cooling")
    )
    performance = own.sensor("cooling_performance")
    return _question(
        t,
        _heading(
            t("Wie viel Strom braucht sie?", "How much electricity does it need?"),
            "mdi:lightning-bolt",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _bars(
                        t(
                            "Strom fürs Kühlen (pro Stunde)",
                            "Electricity for cooling (per hour)",
                        ),
                        *PER_HOUR,
                        electricity,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _bars(title, days, period, cold, electricity),
                        _averages(
                            t(
                                "Arbeitszahl Kühlen (Ø, Schätzung)",
                                "Cooling performance factor (Ø, estimate)",
                            ),
                            days,
                            period,
                            (
                                performance,
                                t("Arbeitszahl", "Performance factor"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "An heißen Tagen braucht die Wärmepumpe mehr Strom, das ist normal.",
                "On hot days the heat pump needs more electricity, which is normal.",
            )
            + (
                t(
                    " Die Arbeitszahl sagt, wie viel Kälte aus 1 kWh Strom wird. "
                    "Höher ist besser. Sie ist eine Schätzung aus den letzten 7 Tagen.",
                    " The performance factor says how much cooling you get from 1 kWh "
                    "of electricity. Higher is better. It is an estimate from the last "
                    "7 days.",
                )
                if performance
                else ""
            )
        ),
    )


def _cold_flow_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the water to the floor while cooling and its limits."""
    dew_point = own.sensor("dew_point")
    return _question(
        t,
        _heading(
            t("Fließt die Kälte gut ab?", "Does the cold flow well?"),
            "mdi:waves-arrow-right",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Vorlauf und Rücklauf", "Supply and return"),
                        24,
                        (
                            own.source(CONF_SUPPLY),
                            t("Vorlauf Ist", "Supply now"),
                            "red",
                        ),
                        (
                            own.cooling(CONF_COOLING_SUPPLY_CALC),
                            t("Vorlauf Soll Kühlen", "Supply target for cooling"),
                            "orange",
                        ),
                        (own.source(CONF_RETURN), t("Rücklauf", "Return"), "blue"),
                        (
                            own.sensor("cooling_supply_min"),
                            t("Mindestvorlauf", "Minimum supply"),
                            "purple",
                        ),
                        (dew_point, t("Taupunkt", "Dew point"), "teal"),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _averages(
                            t(
                                "Spreizung beim Kühlen (Ø)",
                                "Return minus supply while cooling (Ø)",
                            ),
                            days,
                            period,
                            (
                                own.sensor("cooling_spread_today"),
                                t("Spreizung", "Return − supply"),
                                "purple",
                            ),
                        ),
                        _averages(
                            t("Durchfluss beim Kühlen (Ø)", "Flow while cooling (Ø)"),
                            days,
                            period,
                            (
                                own.sensor("cooling_flow_today"),
                                t("Durchfluss", "Flow"),
                                "cyan",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Vorlauf heißt das Wasser zum Fußboden, Rücklauf das Wasser zurück. "
                "Beim Kühlen ist der Rücklauf wärmer. Der Vorlauf soll über der Linie "
                "„Mindestvorlauf“ bleiben. Erreicht er sie, schaltet die Wärmepumpe "
                "ab.",
                "Supply is the water to the floor, return is the water that comes "
                "back. While cooling, the return is warmer. The supply should stay "
                "above the line “Minimum supply”. If it gets there, the heat pump "
                "switches off.",
            )
            + (
                t(
                    " Am Taupunkt setzt sich Wasser aus der Luft ab. Kommt der Vorlauf "
                    "ihm zu nah, kann der Boden feucht werden.",
                    " At the dew point, water from the air settles on cold surfaces. "
                    "If the supply gets too close to it, the floor can get damp.",
                )
                if dew_point
                else ""
            )
            + (
                t(
                    " Spreizung ist Rücklauf minus Vorlauf: So viel wärmer kommt das "
                    "Wasser zurück.",
                    " Return minus supply says how much warmer the water comes back.",
                )
                if own.sensor("cooling_spread_today")
                else ""
            )
        ),
    )


def _history_view(
    own: _HistorySources,
    cooling_view: str | None,
    schedule: Card | None,
    t: Texts,
    *,
    span: str | None = None,
    detail: str | None = None,
) -> list[Card | None]:
    """Build the history page, one topic per question.

    While cooling is evaluated, the page has both versions of the questions, and
    "Cooling view active" decides which ones show. Without it there is no
    condition at all.
    """
    empty = t(
        "Für diesen Zeitraum gibt es hier keine Grafik.",
        "There is no chart here for this time span.",
    )
    switch = _span_switch(
        span, detail, (t("Zeitraum", "Time span"), t("Umfang", "How much"))
    )
    heating = [
        _one_span(question, span, detail, empty)
        for question in (
            _warm_question(own, t),
            _calm_question(own, t),
            _electricity_question(own, t),
            _heat_flow_question(own, t),
        )
    ]
    if cooling_view is None:
        return [switch, *heating]
    cooling = [
        *(
            _one_span(question, span, detail, empty)
            for question in (
                _cool_question(own, t),
                _calm_cooling_question(own, t),
                _cooling_electricity_question(own, t),
                _cold_flow_question(own, t),
            )
        ),
        schedule,
    ]
    return [
        switch,
        *(
            section and _shown_if(section, cooling_view, on=on)
            for sections, on in ((heating, False), (cooling, True))
            for section in sections
        ),
    ]
