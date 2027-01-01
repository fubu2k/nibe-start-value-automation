"""Menus on the display of the heat pump, without Home Assistant.

NIBE has two menu trees: one for the VVM, SMO and F series, and one for the S
series (VVM S, SMO S and S1155 to S1256). This module only names menus. Nothing
here writes or switches anything.

Sources of the menu numbers and their options:
- VVM 225: user manual, pages 72 and 73
- VVM 310: user manual UHB DE 2235-1, installer manual VVM 310 EMK IHB DE 2235-1
- VVM 320: user manual UHB EN 2028-7, installer manual IHB EN 2028-11
- VVM 500: user manual UHB DE 2321-2, installer manual IHB DE 1705-6
- SMO 40: user manual UHB EN 1918-6, installer manual IHB EN 1918-6
- F1255: user manual, pages 63 and 64
- VVM S320: installer manuals IHB EN 2327-1, IHB DE 2327-1 and IHB EN 2235-3
- SMO S40: installer manual IHB EN 2515-3
- S1155: installer manual, pages 39 to 55
- Release of cooling: installer manual F2040, IHB EN 1848-8, page 46
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import Final


class Series(StrEnum):
    """The two menu trees of NIBE."""

    CLASSIC = "classic"
    S = "s"


@dataclass(frozen=True, slots=True)
class Menu:
    """The number of one menu in both trees.

    "models" names the devices the numbers were checked for. It is only set if
    the number is no menu or another one on other devices of the same series.
    """

    classic: str
    s: str
    models: tuple[str, str] | None = None


MENUS: Final[dict[str, Menu]] = {
    "degree_minutes": Menu("4.9.3", "7.1.10.3"),
    "auto_mode": Menu("4.9.2", "7.1.10.2"),
    "operating_mode": Menu("4.2", "4.1"),
    "alarm_log": Menu("3.4", "3.4"),
    "heating_curve": Menu("1.9.1.1", "1.30.1"),
    "max_supply": Menu("5.1.2", "1.30.6"),
    "climate_system": Menu("5.1.14", "7.1.6.2"),
    # 5.11.1.2 is the charge pump (GP12) on the VVM 310 and VVM 500. The SMO S40
    # has no menu 7.1.2.2.
    "pump_speed": Menu("5.11.1.2", "7.1.2.2", ("VVM 320", "VVM S320/S1155")),
    "hot_water_comfort": Menu("2.2", "2.2"),
    "hot_water_schedule": Menu("2.3", "6.2"),
    "periodic_increase": Menu("2.9.1", "2.4"),
    "cooling_curve": Menu("1.9.1.2", "1.30.2"),
    "own_cooling_curve": Menu("1.9.7.2", "1.30.7"),
    "min_supply_cooling": Menu("1.9.3.2", "1.30.5"),
    "start_active_cooling": Menu("1.9.5", "7.1.10.3"),
    "cooling_schedule": Menu("1.3.2", "6.2"),
    "cooling_release": Menu("5.11.1.1", "7.3.2.1", ("F2040", "F2040")),
}

# "VVM 320 E", "VVM S320", "SMO S40", "SMO_S40", "VVM225_VVM320_VVM325"
_INDOOR = re.compile(r"(?:VVM|SMO)[ _-]*(S?)\d", re.IGNORECASE)
# "F1255", "S1255 PC", "S735"
_COMPACT = re.compile(r"(?<![A-Z0-9])([FS])\d{3,4}(?!\d)", re.IGNORECASE)


def series_of_model(model: str | None) -> Series | None:
    """Return the menu tree of a model name, None if the name does not say it."""
    if not model:
        return None
    if (match := _INDOOR.search(model)) is None and (
        match := _COMPACT.search(model)
    ) is None:
        return None
    return Series.S if match[1].upper() == "S" else Series.CLASSIC


def describe_menu(key: str, series: Series | None, t: Callable[[str, str], str]) -> str:
    """Name a menu for one series, or for both if the series is not known."""
    menu = MENUS[key]
    word = t("Menü", "menu")
    classic, s = f"{word} {menu.classic}", f"{word} {menu.s}"
    first, second = menu.models or ("", "")
    if first:
        classic = f"{first}: {classic}"
    if second and (series is Series.S or second != first):
        s = f"{second}: {s}"
    if series is Series.CLASSIC or menu.classic == menu.s:
        return classic
    if series is Series.S:
        return s
    if second != first:
        return f"{classic}, {s}"
    return f"{classic}, {t('S-Serie', 'S series')}: {s}"


@dataclass(frozen=True, slots=True, kw_only=True)
class Option:
    """One option of a menu, as (German, English), with the range NIBE names."""

    menu: str
    name: tuple[str, str]
    values: tuple[str, str]
    # Only shown if cooling is evaluated
    cooling: bool = False


_WRITTEN = (
    " **Nur diesen Wert stellt die Integration ein.**",
    " **This is the only value the integration sets.**",
)
_RUNNING = (
    "Der laufende Zähler der Gradminuten, -3000 bis 3000. Lass ihn, wie er ist.",
    "The running count of the degree minutes, -3000 to 3000. Leave it as it is.",
)

OPTIONS: Final[dict[Series, tuple[Option, ...]]] = {
    Series.CLASSIC: (
        Option(
            menu="degree_minutes",
            name=("Start Verdichter", "start compressor"),
            values=(
                f"-1000 bis -30 GM, ab Werk -60.{_WRITTEN[0]}",
                f"-1000 to -30 DM, factory setting -60.{_WRITTEN[1]}",
            ),
        ),
        Option(
            menu="degree_minutes",
            name=("aktueller Wert", "current value"),
            values=_RUNNING,
        ),
        Option(
            menu="degree_minutes",
            name=("Startdifferenz Zusatzheizung", "start diff additional heat"),
            values=(
                "100 bis 1000 GM, SMO 40 bis 2000. Ab Werk 700, SMO 40 und F1255 400.",
                (
                    "100 to 1000 DM, SMO 40 up to 2000. Factory setting 700, SMO 40 "
                    "and F1255 400."
                ),
            ),
        ),
        Option(
            menu="degree_minutes",
            name=("Diff. zw. ZH-Stufen", "diff. between additional steps"),
            values=(
                "0 bis 1000 GM, ab Werk 100. SMO 40: 10 bis 1000, ab Werk 30.",
                (
                    "0 to 1000 DM, factory setting 100. SMO 40: 10 to 1000, factory "
                    "setting 30."
                ),
            ),
        ),
        Option(
            menu="auto_mode",
            name=("Heizungsstopp", "stop heating"),
            values=("-20 bis 40 °C", "-20 to 40 °C"),
        ),
        Option(
            menu="auto_mode",
            name=("ZH-Stopp", "stop additional heat"),
            values=("-25 bis 40 °C", "-25 to 40 °C"),
        ),
        Option(
            menu="auto_mode",
            name=("Filterzeit", "filtering time"),
            values=("0 bis 48 h, ab Werk 24 h", "0 to 48 h, factory setting 24 h"),
        ),
        Option(
            menu="heating_curve",
            name=("Heizkurve", "heating curve"),
            values=(
                "0 bis 15, ab Werk 9. 0 heißt: eigene Kurve.",
                "0 to 15, factory setting 9. 0 means your own curve.",
            ),
        ),
        Option(
            menu="max_supply",
            name=("max. Vorlauftemp.", "max flow line temperature"),
            values=(
                "5 bis 70 °C, manche Geräte bis 80. Ab Werk 60 °C.",
                "5 to 70 °C, some devices up to 80. Factory setting 60 °C.",
            ),
        ),
        Option(
            menu="climate_system",
            name=("Strömungseinst. Klimat.system", "flow set. climate system"),
            values=(
                (
                    "Heizkörper (ab Werk), Fußbodenheizung, Heizk. + Fußb.hzg., eigene "
                    "Einst."
                ),
                (
                    "radiator (factory setting), floor heat., rad. + floor heat., own "
                    "setting"
                ),
            ),
        ),
        Option(
            menu="operating_mode",
            name=("Betriebsmodus", "op. mode"),
            values=("auto, manuell, Nur Zusatzheiz.", "auto, manual, add. heat only"),
        ),
        Option(
            menu="hot_water_comfort",
            name=("Komfortmodus", "comfort mode"),
            values=(
                "Sparm., normal, Luxus, smart control",
                "economy, normal, luxury, smart control",
            ),
        ),
        Option(
            menu="auto_mode",
            name=("Kühlstart", "start cooling"),
            values=("-20 bis 40 °C, ab Werk 25", "-20 to 40 °C, factory setting 25"),
            cooling=True,
        ),
        Option(
            menu="cooling_curve",
            name=("Kühlkurve", "cooling curve"),
            values=(
                "0 bis 9, ab Werk 0. 0 heißt: eigene Kurve.",
                "0 to 9, factory setting 0. 0 means your own curve.",
            ),
            cooling=True,
        ),
        Option(
            menu="min_supply_cooling",
            name=("min. Vorl.temp. Kühlung", "min. flow line temp. cooling"),
            values=("7 bis 30 °C, ab Werk 18", "7 to 30 °C, factory setting 18"),
            cooling=True,
        ),
        Option(
            menu="start_active_cooling",
            name=("Start aktive Kühlung", "start active cooling"),
            values=("10 bis 300 GM", "10 to 300 DM"),
            cooling=True,
        ),
        Option(
            menu="cooling_schedule",
            name=("zeitliche Steuerung Kühlung", "scheduling cooling"),
            values=(
                "Zwei Zeitprogramme mit Tag und Zeitperiode",
                "Two schedules with day and time period",
            ),
            cooling=True,
        ),
    ),
    Series.S: (
        Option(
            menu="degree_minutes",
            name=("Verdichterstart", "Start compressor"),
            values=(
                f"-1000 bis -30 GM.{_WRITTEN[0]}",
                f"-1000 to -30 DM.{_WRITTEN[1]}",
            ),
        ),
        Option(
            menu="degree_minutes", name=("Istwert", "Current value"), values=_RUNNING
        ),
        Option(
            menu="degree_minutes",
            name=("Rel. GM Start Zusatzheizung", "Relative DM start additional heat"),
            values=("100 bis 2000 GM", "100 to 2000 DM"),
        ),
        Option(
            menu="degree_minutes",
            name=("Abstand der Stufen des Heizstabs", "Diff. between add heat steps"),
            values=("10 bis 1000 GM", "10 to 1000 DM"),
        ),
        Option(
            menu="auto_mode",
            name=("Heizstopp", "Stop heating"),
            values=("-20 bis 40 °C", "-20 to 40 °C"),
        ),
        Option(
            menu="auto_mode",
            name=("Stopp Zusatzheizung", "Stop additional heat"),
            values=("-25 bis 40 °C", "-25 to 40 °C"),
        ),
        Option(
            menu="auto_mode",
            name=("Filterzeit Heizung", "Filtering time"),
            values=("0 bis 48 h", "0 to 48 h"),
        ),
        Option(
            menu="heating_curve",
            name=("Kurve, Heizung", "Curve, heating"),
            values=(
                "0 bis 15. 0 heißt: eigene Kurve.",
                "0 to 15. 0 means your own curve.",
            ),
        ),
        Option(
            menu="max_supply",
            name=("Max. Vorlauf Heizung", "Highest supply heating"),
            values=("5 bis 80 °C", "5 to 80 °C"),
        ),
        Option(
            menu="climate_system",
            name=("Art des Heizsystems", "Flow setting, climate system"),
            values=(
                "Heizkörper, Fußbodenheizung, beides, eigene Einstellung",
                "Radiator, underfloor heating, both, own setting",
            ),
        ),
        Option(
            menu="operating_mode",
            name=("Betriebsmodus", "Operating mode"),
            values=("Auto, Manuell, Nur Zusatzheizung", "Auto, Manual, Add. heat only"),
        ),
        Option(
            menu="hot_water_comfort",
            name=("Brauchwasserbedarf", "Hot water demand"),
            values=(
                "Niedrig, Mittel, Hoch, Smart control",
                "Small, Medium, Large, Smart control",
            ),
        ),
        Option(
            menu="auto_mode",
            name=("Start Kühlung", "Start cooling"),
            values=("15 bis 40 °C", "15 to 40 °C"),
            cooling=True,
        ),
        Option(
            menu="cooling_curve",
            name=("Kurve, Kühlung", "Curve, cooling"),
            values=(
                "0 bis 9. 0 heißt: eigene Kurve.",
                "0 to 9. 0 means your own curve.",
            ),
            cooling=True,
        ),
        Option(
            menu="min_supply_cooling",
            name=("Min. Vorlauf Kühlung", "Lowest supply cooling"),
            values=("7 bis 30 °C", "7 to 30 °C"),
            cooling=True,
        ),
        Option(
            menu="start_active_cooling",
            name=("Start aktive Kühlung", "Start active cooling"),
            values=("10 bis 300 GM", "10 to 300 DM"),
            cooling=True,
        ),
        Option(
            menu="cooling_schedule",
            name=("Zeitprogramm", "Scheduling"),
            values=(
                "Modus anlegen und ihm Zeiten geben",
                "Create a mode and give it its times",
            ),
            cooling=True,
        ),
    ),
}


def options_table(
    series: Series, t: Callable[[str, str], str], *, cooling: bool
) -> str:
    """Return a table with the options of the menus of one series."""
    rows = [
        f"| {getattr(MENUS[item.menu], series)} | {t(*item.name)} | {t(*item.values)} |"
        for item in OPTIONS[series]
        if cooling or not item.cooling
    ]
    return "\n".join(
        [
            t(
                "| Menü | Einstellung | Möglich ist |",
                "| Menu | Setting | Possible values |",
            ),
            "|:--|:--|:--|",
            *rows,
        ]
    )
