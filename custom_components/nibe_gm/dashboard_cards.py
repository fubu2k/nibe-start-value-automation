"""Building blocks of the dashboard: tiles, charts and how they are arranged."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import batched
from typing import Any

from homeassistant.components.sensor import ATTR_STATE_CLASS, SensorStateClass
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_DEFROST, DASHBOARD_THEME, HERO_CARD, READING_WORDS
from .texts import Texts

type Card = dict[str, Any]


# Many Android phones are 360 pixels wide, small iPhones 375, most others 390 or more.
NARROW_PHONE = 390
PHONE = 430
# From here on, the overview has two or three columns, and each one is as narrow as
# a small phone. Measured in Home Assistant 2026.12, with an open and with a closed
# sidebar. From the second width on, there is room again in every case.
COLUMNS_BEGIN, COLUMNS_ARE_WIDE = 720, 1490
# Letters that fit next to another tile where a column is narrow
SHORT_NAME = 12
# Letters of a heading that fit next to its badges on a narrow phone and on a phone
SHORT_HEADING, LONG_HEADING = 20, 30


def _from_width(pixels: int) -> Card:
    """Return the condition for screens that have at least this width."""
    return {"condition": "screen", "media_query": f"(min-width: {pixels}px)"}


def _narrow_columns(*, narrow: bool) -> Card:
    """Return the condition for screens with narrow columns, or for all others."""
    queries = (
        f"(max-width: {NARROW_PHONE - 0.02}px)",
        f"(min-width: {NARROW_PHONE}px) and (max-width: {COLUMNS_BEGIN - 0.02}px)",
        f"(min-width: {COLUMNS_BEGIN}px) and (max-width: {COLUMNS_ARE_WIDE - 0.02}px)",
        f"(min-width: {COLUMNS_ARE_WIDE}px)",
    )
    # They take turns: narrow phone, wide phone, narrow columns, wide columns.
    return {
        "condition": "screen",
        "media_query": ", ".join(queries[0 if narrow else 1 :: 2]),
    }


def _heading(
    text: str,
    icon: str,
    style: str = "subtitle",
    *badges: tuple[str | None, str],
) -> Card:
    """Build a heading. Badges show the current value of (entity, color).

    Next to a long heading they would cut off its end on a phone. Then only wider
    screens show them.
    """
    wide: Card = {}
    if len(text) > LONG_HEADING:
        wide = {"visibility": [_from_width(PHONE)]}
    elif len(text) > SHORT_HEADING:
        wide = {"visibility": [_from_width(NARROW_PHONE)]}
    shown = [
        {
            "type": "entity",
            "entity": entity,
            "color": color,
            "show_state": True,
            "show_icon": True,
            **wide,
        }
        for entity, color in badges
        if entity is not None
    ]
    return {
        "type": "heading",
        "heading": text,
        "heading_style": style,
        "icon": icon,
        **({"badges": shown} if shown else {}),
    }


def _main(chart: Card | None) -> Card | None:
    """Mark the key chart of a question. It also shows with "key charts" only."""
    return chart and {**chart, "main": True}


def _tile(
    entity: str | None, name: str, columns: int | str = 6, **extra: Any
) -> Card | None:
    """Build a tile or None if the entity does not exist."""
    if entity is None:
        return None
    return {
        "type": "tile",
        "entity": entity,
        "name": name,
        "grid_options": {"columns": columns},
        **extra,
    }


def _history(
    title: str,
    hours: int,
    *entities: tuple[str | None, str, str | None],
    tall: bool = False,
) -> Card | None:
    """Build a history graph from (entity, name, color)."""
    rows = [
        {"entity": entity, "name": name, **({"color": color} if color else {})}
        for entity, name, color in entities
        if entity is not None
    ]
    if not rows:
        return None
    return {
        "type": "history-graph",
        "title": title,
        "hours_to_show": hours,
        "entities": rows,
        "grid_options": {"columns": "full"},
        # Two units give two graphs in one card, which need more room.
        **({"tall": True} if tall and len(rows) > 1 else {}),
    }


MINUTES_PER_HOUR = 60


def _statistics_many(
    title: str,
    entities: tuple[tuple[str | None, str, str], ...],
    *,
    days: int,
    period: str,
    stat_types: list[str],
    chart_type: str = "line",
) -> Card | None:
    """Build a statistics graph for several entities with names."""
    rows = [
        {"entity": entity, "name": name, "color": color}
        for entity, name, color in entities
        if entity
    ]
    if not rows:
        return None
    return {
        "type": "statistics-graph",
        "title": title,
        "entities": rows,
        "stat_types": stat_types,
        "period": period,
        "chart_type": chart_type,
        "days_to_show": days,
        # One line or one kind of bar: the title already says what it is.
        "hide_legend": len(rows) == 1 and len(stat_types) == 1,
        "grid_options": {"columns": "full"},
    }


def _minutes(value: float, t: Texts) -> str:
    """Write minutes as hours where it reads better."""
    if value < MINUTES_PER_HOUR:
        return t(f"{value:.0f} Minuten", f"{value:.0f} minutes")
    if value == MINUTES_PER_HOUR:
        return t("1 Stunde", "1 hour")
    hours = value / MINUTES_PER_HOUR
    return t(
        f"{t.number(hours, 0 if hours.is_integer() else 1)} Stunden",
        f"{t.number(hours, 0 if hours.is_integer() else 1)} hours",
    )


def _section(*blocks: list[Card | None]) -> Card | None:
    """Build a section. Blocks without values are left out."""
    cards: list[Card] = []
    for block in blocks:
        present = [card for card in block if card is not None]
        # A heading with an explanation alone shows nothing worth seeing.
        if any(
            card["type"] != "heading" and not card.get("text_only") for card in present
        ):
            cards.extend(present)
    return {"type": "grid", "cards": cards} if cards else None


# A section across all columns of the page has 12 grid columns per page column.
PAGE_COLUMNS = 3


GRID_COLUMNS = 12


SMALL = 6
PAIR = 2


def _row(*cards: Card | None, per_row: int = SMALL) -> list[Card | None]:
    """Set the widths so that every row is filled to the edge.

    Small tiles sit six in a row on a computer and two in a row on a phone.
    If the number does not fit, the first ones get twice the width. Two full
    rows also fit a page with two columns, so they are preferred.
    """
    present = [card for card in cards if card is not None]
    total = PAGE_COLUMNS * GRID_COLUMNS
    size = total // per_row
    if len(present) == PAIR and per_row == SMALL:
        # Two halves of a wide page do not fit side by side on a page with two
        # columns. A grid divides whatever width there is.
        return [
            {
                "type": "grid",
                "columns": 2,
                "square": False,
                "cards": present,
                "grid_options": {"columns": "full"},
            }
        ]
    if len(present) == 1:
        widths: Sequence[int | str] = ["full"]
    else:
        missing = -len(present) % (2 * per_row if per_row == SMALL else per_row)
        if missing > len(present):
            missing = -len(present) % per_row
        if missing > len(present):
            widths = [total // len(present)] * len(present)
        else:
            rest = len(present) - missing
            if 2 * size > total // 2 and missing <= rest:
                # Only one wide card fits in a row, so a normal one follows it.
                widths = [2 * size, size] * missing + [size] * (rest - missing)
            else:
                widths = [2 * size] * missing + [size] * rest
    return [
        {**card, "grid_options": {**card.get("grid_options", {}), "columns": width}}
        for card, width in zip(present, widths, strict=True)
    ]


def _named(*tiles: Card | tuple[Card, Card] | None) -> list[Card]:
    """Place tiles with long names: three in a row, two on a tablet, one on a phone.

    Some tiles get twice the width, so that no row ends early on a computer or a
    tablet. Of a pair in a tuple only one shows at a time, in the same place.
    """
    present = [tile for tile in tiles if tile is not None]
    count, small = len(present), GRID_COLUMNS
    wide = 2 * small
    if count <= PAIR:
        widths: list[int | str] = ["full"] * count
    elif count == PAGE_COLUMNS:
        widths = [small] * count
    else:
        both: list[int | str] = [wide, small, small, wide]
        first: dict[int, list[int | str]] = {
            1: ["full"],
            2: both * 2,
            3: [*both, wide, small],
            4: both,
            5: [wide, small],
        }
        widths = list(first.get(count % (2 * PAGE_COLUMNS), []))
        widths += [small] * (count - len(widths))
    return [
        {**card, "grid_options": {"columns": width}}
        for tile, width in zip(present, widths, strict=True)
        for card in (tile if isinstance(tile, tuple) else (tile,))
    ]


def _if_known(tile: Card | None) -> Card | None:
    """Show a tile only while its entity has a value."""
    if tile is None:
        return None
    condition = {
        "condition": "state",
        "entity": tile["entity"],
        "state_not": [STATE_UNKNOWN, STATE_UNAVAILABLE],
    }
    return {**tile, "visibility": [condition]}


def _known_or(tile: Card | None, other: Card | None) -> Card | tuple[Card, Card] | None:
    """Show another tile as long as the first one has no value."""
    if tile is None or other is None:
        return tile
    missing = [STATE_UNKNOWN, STATE_UNAVAILABLE]
    condition = {"condition": "state", "entity": tile["entity"]}
    return (
        {**tile, "visibility": [{**condition, "state_not": missing}]},
        {**other, "visibility": [{**condition, "state": missing}]},
    )


def _pairs(*tiles: Card | None) -> list[Card]:
    """Put two small tiles in a row. An odd last one takes the whole row.

    If a name is too long for half of a narrow column, both tiles of the pair are
    there twice: side by side, and for narrow columns one below the other. Columns
    are narrow on small phones, on tablets and on many notebooks.
    """
    present = [tile for tile in tiles if tile is not None]
    cards: list[Card] = []
    for pair in batched(present, PAIR, strict=False):
        full = [{**tile, "grid_options": {"columns": GRID_COLUMNS}} for tile in pair]
        if len(pair) < PAIR:
            cards += full
        elif all(len(tile.get("name", "")) <= SHORT_NAME for tile in pair):
            cards += pair
        else:
            side_by_side = {"visibility": [_narrow_columns(narrow=False)]}
            below = {"visibility": [_narrow_columns(narrow=True)]}
            cards += [{**tile, **side_by_side} for tile in pair]
            cards += [{**tile, **below} for tile in full]
    return cards


def _topic(heading: Card, *parts: Card | Sequence[Card | None] | None) -> Card | None:
    """Build a section over the whole width of the page for one topic."""
    cards: list[Card | None] = [heading]
    for part in parts:
        cards.extend([part] if part is None or isinstance(part, dict) else part)
    section = _section(cards)
    return section and {**section, "column_span": PAGE_COLUMNS}


CHART_ROWS = 6
# A chart with two graphs, one above the other
TALL_CHART_ROWS = 9
# The page "History" has two columns, so that two charts sit side by side on a
# computer and a tablet, and one below the other on a phone.
HISTORY_COLUMNS = 2


def _charts(charts: Sequence[Card | None]) -> list[Card]:
    """Give charts the same height and fill every row to the edge.

    A key chart takes a whole row, the others share a row in pairs. If their
    number is odd, the first of them takes a whole row as well. Without a key
    chart, the first chart is the key chart.
    """
    present = [chart for chart in charts if chart is not None]
    if present and not any(chart.get("main") for chart in present):
        present[0] = {**present[0], "main": True}
    wide = [bool(chart.get("main")) for chart in present]
    if wide.count(False) % 2:
        wide[wide.index(False)] = True
    return [
        {
            **{key: item for key, item in chart.items() if key != "tall"},
            "grid_options": {
                "columns": "full" if full else GRID_COLUMNS,
                "rows": TALL_CHART_ROWS if chart.get("tall") else CHART_ROWS,
            },
        }
        for chart, full in zip(present, wide, strict=True)
    ]


def _question(
    heading: Card, periods: Sequence[tuple[Card, Sequence[Card | None]]], *notes: Card
) -> Card | None:
    """Build a topic that answers one question with charts for several time spans.

    Time spans without charts are left out together with their heading.
    """
    cards: list[Card | None] = []
    for period, charts in periods:
        if present := _charts(charts):
            cards += [period, *present]
    return _topic(heading, cards, notes)


def _shown_if(card: Card, entity: str, *, on: bool) -> Card:
    """Show a card or a section only while an entity is on, or only while it is not.

    "Not on" includes unknown and unavailable, so one of the two always shows.
    """
    wanted = {"state": STATE_ON} if on else {"state_not": STATE_ON}
    return {
        **card,
        "visibility": [{"condition": "state", "entity": entity, **wanted}],
    }


def _shown_with(card: Card, entity: str, attribute: str) -> Card:
    """Show a card only while an attribute is "on", on top of its other conditions.

    Do not use "show_empty: false" of the markdown card for this. Home Assistant
    takes such a card off the page while it is empty. It then no longer listens, and
    its text only comes back after the page was loaded again.

    The attribute is a word. The frontend compares texts, so true would never match.
    """
    condition = {
        "condition": "state",
        "entity": entity,
        "attribute": attribute,
        "state": STATE_ON,
    }
    return {**card, "visibility": [*card.get("visibility", ()), condition]}


def _has_mean(hass: HomeAssistant, registry: er.EntityRegistry, entity_id: str) -> bool:
    """Return if Home Assistant keeps long-term averages for an entity.

    Without a state class there are none, and the chart would stay empty. In
    myUplink this is the case for the water flow and the speed of the pump.
    """
    state = hass.states.get(entity_id)
    state_class = state.attributes.get(ATTR_STATE_CLASS) if state else None
    if state_class is None and (known := registry.async_get(entity_id)):
        # Right after a restart, the entity may not have a state yet.
        state_class = (known.capabilities or {}).get(ATTR_STATE_CLASS)
    return state_class == SensorStateClass.MEASUREMENT


def _view(
    title: str,
    path: str,
    *sections: Card | None,
    columns: int = PAGE_COLUMNS,
) -> Card:
    """Build a page of the dashboard. Every topic sits on its own panel."""
    return {
        "title": title,
        "path": path,
        "theme": DASHBOARD_THEME,
        "type": "sections",
        "max_columns": columns,
        "sections": [
            {
                "background": True,
                **section,
                **(
                    {"column_span": min(section["column_span"], columns)}
                    if "column_span" in section
                    else {}
                ),
            }
            for section in sections
            if section is not None
        ],
    }


# Icons of the headings of the time spans, in the order of the selection
SPAN_ICONS = (
    "mdi:calendar-today",
    "mdi:calendar-week",
    "mdi:calendar-month",
    "mdi:calendar-range",
)
SPAN_OPTIONS = ("day", "week", "month", "year")


def _one_span(
    section: Card | None, span: str | None, detail: str | None, empty: str
) -> Card | None:
    """Show only the charts of the selected time span, and only the wanted ones.

    Without the selections, everything stays below each other with its headings.
    A time span without a chart says so with the text "empty".
    """
    if section is None:
        return None
    cards: list[Card] = []
    option: str | None = None
    filled: set[str] = set()
    for item in section["cards"]:
        main = item.get("main", False)
        card = {key: value for key, value in item.items() if key != "main"}
        if card["type"] == "heading" and card.get("icon") in SPAN_ICONS:
            option = SPAN_OPTIONS[SPAN_ICONS.index(card["icon"])]
            if span is not None:
                continue
        if card["type"] == "markdown":
            option = None
        shown: list[dict[str, str]] = []
        if option is not None and span is not None:
            filled.add(option)
            shown.append({"condition": "state", "entity": span, "state": option})
        if (
            option is not None
            and detail is not None
            and not main
            and card["type"] != "heading"
        ):
            shown.append({"condition": "state", "entity": detail, "state": "all"})
        cards.append({**card, "visibility": shown} if shown else card)
    if span is not None:
        # Right below the question, where the charts would be
        cards[1:1] = [
            {
                **_note(empty),
                "visibility": [{"condition": "state", "entity": span, "state": option}],
            }
            for option in SPAN_OPTIONS
            if option not in filled
        ]
    return {**section, "cards": cards}


def _display_tile(entity: str | None, name: str) -> Card | None:
    """Build buttons for one selection of the display."""
    return _tile(
        entity,
        name,
        GRID_COLUMNS,
        hide_state=True,
        features_position="bottom",
        features=[{"type": "select-options", "style": "buttons"}],
    )


def _span_switch(
    span: str | None, detail: str | None, names: tuple[str, str]
) -> Card | None:
    """Build the buttons that choose what the page "History" shows."""
    tiles = [
        tile
        for tile in (_display_tile(span, names[0]), _display_tile(detail, names[1]))
        if tile is not None
    ]
    if not tiles:
        return None
    if len(tiles) == 1:
        tiles[0]["grid_options"] = {"columns": "full"}
    return {"type": "grid", "column_span": PAGE_COLUMNS, "cards": tiles}


# Only on the page during an alarm
ALARM_HELP = """\
{% set help = state_attr(entity, 'alarm_help') -%}
{% if help %}
**❗ {{ help.title }}**

{{ help.text }}

{% if help.steps -%}
**[[Das kannst du prüfen||You can check this]]**

{% for step in help.steps -%}
{{ loop.index }}. {{ step }}
{% endfor %}
{% endif %}
**[[Wo finde ich das?||Where do I find it?]]**

{% for place in help.places -%}
- {{ place }}
{% endfor %}
**[[Wann den Service rufen?||When to call the service?]]** {{ help.service }}
{%- endif %}"""


def _hero(
    summary: str | None,
    t: Texts,
    *,
    frequency: str | None,
    defrost: str | None,
    chips: Sequence[tuple[str | None, str, str]],
) -> Card | None:
    """Build the animated status at the top of the overview.

    It is the own card of the integration. Every text is handed over here, so
    the card itself knows no language. Chips are (entity, name, icon).
    """
    if summary is None:
        return None
    card = {
        "type": HERO_CARD,
        "entity": summary,
        "frequency": frequency,
        "defrost": defrost,
        # A local connection reports words instead of numbers.
        "defrost_words": sorted(
            word for word, value in READING_WORDS[CONF_DEFROST].items() if value > 0
        ),
        "chips": [
            {"entity": entity, "name": name, "icon": icon}
            for entity, name, icon in chips
            if entity is not None
        ],
        "labels": {
            "good": t("Alles gut", "All good"),
            "notice": t("Bitte mal ansehen", "Please have a look"),
            "problem": t("Bitte handeln", "Action needed"),
            "unknown": t("Noch keine Daten", "No data yet"),
            "waiting": t(
                "Die Werte erscheinen nach dem ersten Abruf.",
                "The values appear after the first update.",
            ),
            "aside_good": t("Nebenbei:", "By the way:"),
            "aside_off": t("Das weicht ab:", "This is off:"),
            "running": t("Der Verdichter läuft", "The compressor is running"),
            "idle": t("Der Verdichter macht Pause", "The compressor is resting"),
            "defrosting": t("Das Außengerät taut ab", "The outdoor unit is defrosting"),
        },
        "grid_options": {"columns": "full"},
    }
    cards = [card]
    if (help_card := _template(summary, ALARM_HELP, t)) is not None:
        cards.append(_shown_with(help_card, summary, "has_alarm_help"))
    # Across the whole page and without a panel: the card has its own color.
    return {
        "type": "grid",
        "column_span": PAGE_COLUMNS,
        "background": False,
        "cards": cards,
    }


def _note(text: str) -> Card:
    """Build a short explanation in plain words."""
    return {
        "type": "markdown",
        "content": text,
        "text_only": True,
        "grid_options": {"columns": "full"},
    }


def _sentences(*sentences: str | None) -> Card | None:
    """Build an explanation from the sentences whose tiles are really there."""
    text = " ".join(item for item in sentences if item)
    return _note(text) if text else None


def _with_macro(entity: str | None, template: str, t: Texts) -> Card | None:
    """Build a markdown card with the number format macro."""
    return _template(entity, _MACRO + template, t)


def _template(entity: str | None, template: str, t: Texts) -> Card | None:
    """Build a markdown card that reads one of the own sensors."""
    if entity is None:
        return None
    return {
        "type": "markdown",
        "content": t.template(f"{{% set entity = '{entity}' %}}\n{template}"),
        "grid_options": {"columns": "full"},
    }


_MACRO = """\
{%- macro show(value, digits=1) -%}
{%- if value is none -%}–
{%- elif digits == 0 -%}{{ value | round(0) | int }}
{%- else -%}{{ (value | round(digits) + 0) | string | replace('.', '[[,||.]]') }}
{%- endif -%}
{%- endmacro -%}
"""
