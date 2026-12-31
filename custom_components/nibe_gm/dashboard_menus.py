"""The menus of the heat pump and their options, on the page "Settings"."""

from __future__ import annotations

from .dashboard_cards import Card, _heading, _note, _topic
from .menus import Series, options_table
from .texts import Texts

_NAMES = {
    Series.CLASSIC: ("VVM, SMO und F-Serie", "VVM, SMO and F series"),
    Series.S: (
        "S-Serie (z. B. VVM S320, SMO S40, S1255)",
        "S series (e.g. VVM S320, SMO S40, S1255)",
    ),
}


def _menus(t: Texts, *, cooling: bool) -> Card | None:
    """Show where each setting is on the display, and what can be selected.

    With a known series only its menus, otherwise those of both series.
    """
    shown = [t.series] if t.series is not None else list(Series)
    tables: list[Card | None] = [
        {
            "type": "markdown",
            "content": (
                f"**{t(*_NAMES[series])}**\n\n"
                f"{options_table(series, t, cooling=cooling)}"
            ),
            "grid_options": {"columns": "full"},
        }
        for series in shown
    ]
    return _topic(
        _heading(
            t("Menüs an deiner Wärmepumpe", "Menus of your heat pump"),
            "mdi:tablet-dashboard",
            "title",
        ),
        tables,
        _note(
            t(
                "Die Integration ändert nur den Startwert des Verdichters. Alles "
                "andere stellst du selbst am Display ein. Die Angaben stammen aus "
                "NIBE-Handbüchern. Je nach Modell und Softwarestand können einzelne "
                "Punkte fehlen oder etwas anders heißen.",
                "The integration only changes the start value of the compressor. You "
                "set everything else on the display yourself. The details come from "
                "NIBE manuals. Depending on the model and the software version, "
                "single items can be missing or have a slightly different name.",
            )
        ),
        _note(
            t(
                "Welche Baureihe du hast, ließ sich nicht erkennen. Wähle sie unter "
                "Konfigurieren → Dashboard, Sprache und Richtwerte, dann stehen "
                "überall nur noch deine Menüs.",
                "Your series could not be recognized. Choose it under Configure → "
                "Dashboard, language and guide values. Then only your menus are shown "
                "everywhere.",
            )
        )
        if t.series is None
        else None,
    )
