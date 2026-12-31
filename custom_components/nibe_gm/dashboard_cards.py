"""Building blocks of the dashboard: tiles, charts and how they are arranged."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from homeassistant.components.sensor import ATTR_STATE_CLASS, SensorStateClass
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .texts import Texts

type Card = dict[str, Any]


def _heading(text: str, icon: str, style: str = "subtitle") -> Card:
    """Build a heading."""
    return {"type": "heading", "heading": text, "heading_style": style, "icon": icon}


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
    title: str, hours: int, *entities: tuple[str | None, str, str | None]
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


def _pairs(*tiles: Card | None) -> list[Card]:
    """Put two small tiles in a row. An odd last one takes the whole row."""
    present = [tile for tile in tiles if tile is not None]
    if len(present) % 2:
        present[-1] = {**present[-1], "grid_options": {"columns": GRID_COLUMNS}}
    return present


def _topic(heading: Card, *parts: Card | Sequence[Card | None] | None) -> Card | None:
    """Build a section over the whole width of the page for one topic."""
    cards: list[Card | None] = [heading]
    for part in parts:
        cards.extend([part] if part is None or isinstance(part, dict) else part)
    section = _section(cards)
    return section and {**section, "column_span": PAGE_COLUMNS}


CHART_ROWS = 5


# Widths of the first charts, by how many are left over after full rows of small ones.
# Every row is full on a page with three, two and one column: 24 and 12 share a row
# with three columns. With two, 24 takes a whole row and 12 shares one with 12.
FIRST_CHARTS: tuple[tuple[int | str, ...], ...] = (
    (),
    ("full",),
    ("full", "full"),
    ("full", "full", "full"),
    (24, 12, 12, 24),
    ("full", 24, 12, 12, 24),
)


def _charts(charts: Sequence[Card | None]) -> list[Card]:
    """Give charts the same height and fill every row to the edge."""
    present = [chart for chart in charts if chart is not None]
    first = FIRST_CHARTS[len(present) % SMALL]
    widths = [*first, *[GRID_COLUMNS] * (len(present) - len(first))]
    return [
        {**chart, "grid_options": {"columns": width, "rows": CHART_ROWS}}
        for chart, width in zip(present, widths, strict=True)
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


def _view(title: str, path: str, *sections: Card | None) -> Card:
    """Build a page of the dashboard."""
    return {
        "title": title,
        "path": path,
        "type": "sections",
        "max_columns": PAGE_COLUMNS,
        "sections": [section for section in sections if section is not None],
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
