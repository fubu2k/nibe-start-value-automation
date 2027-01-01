"""Constants for the NIBE start value automation."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "nibe_gm"
MYUPLINK_DOMAIN: Final = "myuplink"
# The official integration for a local connection (Modbus TCP, NibeGW, MODBUS 40)
MODBUS_DOMAIN: Final = "nibe_heatpump"
# How Home Assistant names the two integrations
MYUPLINK_NAME: Final = "myUplink"
MODBUS_NAME: Final = "Nibe Heat Pump"

# --- Source entities (stored in entry.data) ---------------------------------
CONF_START_VALUE: Final = "start_value"
CONF_HEATING_STOP: Final = "heating_stop"
CONF_OUTDOOR: Final = "outdoor_raw"
CONF_NIBE_AVG: Final = "nibe_avg"
CONF_CONNECTIVITY: Final = "connectivity"
CONF_PRIORITY: Final = "priority"
CONF_COMPRESSOR_STATUS: Final = "compressor_status"
CONF_DEFROST: Final = "defrost"
CONF_SUPPLY: Final = "supply_actual"
CONF_SUPPLY_CALC: Final = "supply_calc"

CONF_DEGREE_MINUTES: Final = "degree_minutes"
CONF_FREQUENCY: Final = "frequency"
CONF_FREQUENCY_REQUESTED: Final = "frequency_requested"
CONF_NUMBER_OF_STARTS: Final = "number_of_starts"
CONF_FLOW: Final = "flow"
CONF_PUMP_SPEED: Final = "pump_speed"
CONF_RETURN: Final = "return_line"

# Config key -> entity domain
REQUIRED_ENTITIES: Final[dict[str, str]] = {
    CONF_START_VALUE: "number",
    CONF_HEATING_STOP: "number",
    CONF_OUTDOOR: "sensor",
    CONF_NIBE_AVG: "sensor",
    CONF_CONNECTIVITY: "binary_sensor",
    CONF_PRIORITY: "sensor",
    CONF_COMPRESSOR_STATUS: "sensor",
    CONF_DEFROST: "sensor",
    CONF_SUPPLY: "sensor",
    CONF_SUPPLY_CALC: "sensor",
}
OPTIONAL_ENTITIES: Final[dict[str, str]] = {
    CONF_DEGREE_MINUTES: "sensor",
    CONF_FREQUENCY: "sensor",
    CONF_FREQUENCY_REQUESTED: "sensor",
    CONF_NUMBER_OF_STARTS: "sensor",
    CONF_FLOW: "sensor",
    CONF_PUMP_SPEED: "sensor",
    CONF_RETURN: "sensor",
}

# myUplink builds unique IDs as "<device id>-<parameter id>". The parameter ID
# neither depends on the language nor on renamed entities.
PARAMETER_IDS: Final[dict[str, str]] = {
    CONF_START_VALUE: "47206",
    CONF_HEATING_STOP: "47375",
    CONF_OUTDOOR: "40004",
    CONF_NIBE_AVG: "40067",
    CONF_CONNECTIVITY: "connection_state",
    CONF_PRIORITY: "49994",
    CONF_COMPRESSOR_STATUS: "44064",
    CONF_DEFROST: "44703",
    CONF_SUPPLY: "40008",
    CONF_SUPPLY_CALC: "43009",
    CONF_DEGREE_MINUTES: "40941",
    CONF_FREQUENCY: "44701",
    CONF_FREQUENCY_REQUESTED: "40782",
    CONF_NUMBER_OF_STARTS: "44069",
    CONF_FLOW: "40072",
    CONF_PUMP_SPEED: "44396",
    CONF_RETURN: "40012",
}

# Parameters with the running degree minutes. They must never be written.
DEGREE_MINUTES_IDS: Final = ("40940", "40941")
# These move all the time, so they are no settings, although "nibe_heatpump" offers
# them as numbers: also the 16-bit degree minutes and those for cooling.
MOVING_IDS: Final = (*DEGREE_MINUTES_IDS, "40021", "43005", "44266")

# Registers of the start value in "nibe_heatpump": F series, VVM and SMO, and the
# S series. Every other register is refused, for example 40160, the start of the
# additional heat, whose range is below zero as well.
MODBUS_START_VALUES: Final = ("47206", "40098")
# Registers in "nibe_heatpump" as (address, name). The S series uses the numbers of
# the F series for other things: 40012 is the return there and the degree minutes
# here. So the name has to fit as well. The first one that is found counts.
MODBUS_REGISTERS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    CONF_START_VALUE: (("47206", "DM start heating"), ("40098", "DM start heating")),
    CONF_HEATING_STOP: (
        ("47375", "Stop Temperature Heating"),
        ("40185", "Auto mode, stop temperature for heating"),
    ),
    CONF_OUTDOOR: (
        ("40004", "BT1 Outdoor Temperature"),
        ("30002", "Current outdoor temperature (BT1)"),
    ),
    CONF_NIBE_AVG: (
        ("40067", "BT1 Average"),
        ("30038", "Average temperature (BT1)"),
    ),
    CONF_PRIORITY: (("43086", "Prio"), ("31029", "Priority")),
    CONF_COMPRESSOR_STATUS: (
        ("43427", "Compressor State EP14"),
        ("44457", "EB101-EP14 Compressor State"),
        ("31693", "Compressor status (EB100-EP14)"),
        ("31485", "Compressor status (EB101)"),
    ),
    CONF_DEFROST: (
        ("44703", "EB101-EP14 Defrosting Outdoor Unit"),
        ("40932", "Kind of defrost"),
        ("31806", "Defrosting (EB101)"),
    ),
    CONF_SUPPLY: (("40008", "BT2 Supply temp S1"), ("30006", "Supply line (BT2)")),
    CONF_SUPPLY_CALC: (
        ("43009", "Calc. Supply S1"),
        ("31018", "Calculated supply climate system 1"),
    ),
    CONF_DEGREE_MINUTES: (
        ("40940", "Degree Minutes (32 bit)"),
        ("40012", "Degree minutes (32 bit)"),
    ),
    CONF_FREQUENCY: (
        ("44701", "EB101-EP14 Actual Cpr Frequency Outdoor Unit"),
        ("43136", "Compressor Frequency, Actual"),
        ("31047", "Compressor frequency, current"),
    ),
    CONF_NUMBER_OF_STARTS: (
        ("43416", "Compressor starts EB100-EP14"),
        ("44069", "EB101-EP14 Compressor starts"),
        ("31490", "Compressor, number of starts (EB101-EP14)"),
        ("31535", "Compressor, number of starts (EB100-EP14)"),
    ),
    CONF_FLOW: (("40072", "BF1 EP14 Flow"), ("30041", "Flow sensor (BF1)")),
    CONF_RETURN: (
        ("40012", "EB100-EP14-BT3 Return temp"),
        ("30008", "Return line (BT3)"),
    ),
}
# The library allows writing the degree minutes, so "nibe_heatpump" makes them a
# number. They are only read here, and refused as the start value.
MODBUS_NUMBERS: Final = (CONF_DEGREE_MINUTES,)
# "nibe_heatpump" shows some registers as words. These are the numbers behind them.
# A word that is not listed counts as a missing reading, so nothing is written.
READING_WORDS: Final[dict[str, dict[str, float]]] = {
    CONF_PRIORITY: {
        "off": 10.0,
        "hot water": 20.0,
        "heat": 30.0,
        "pool": 40.0,
        "pool 2": 41.0,
        "transfer": 50.0,
        "cooling": 60.0,
    },
    CONF_COMPRESSOR_STATUS: {
        "stopped": 20.0,
        "starting": 40.0,
        "running": 60.0,
        "stopping": 100.0,
    },
    CONF_DEFROST: {
        "no": 0.0,
        "off": 0.0,
        "active": 1.0,
        "passive": 2.0,
        "no defrost": 0.0,
        "active defrost": 1.0,
        "passive defrost": 2.0,
    },
}

CONF_INITIAL_WRITES: Final = "initial_writes"

# --- Settings (stored in entry.options) -------------------------------------
CONF_STAGE_WARM: Final = "stage_warm"
CONF_STAGE_MILD: Final = "stage_mild"
CONF_STAGE_COLD: Final = "stage_cold"
CONF_T_HIGH: Final = "t_high"
CONF_T_LOW: Final = "t_low"
CONF_HYSTERESIS: Final = "hysteresis"
# Second start value for the guided comparison
CONF_COMPARE_VALUE: Final = "compare_value"

# Check times of versions before 1.18. Their entities are removed.
OLD_TIME_KEYS: Final = ("time_1", "time_1_retry", "time_2", "time_2_retry")
CONF_SETTLE_HOURS: Final = "settle_hours"
CONF_LOCK_HOURS: Final = "lock_hours"
CONF_MAX_ERRORS: Final = "max_errors"
CONF_CONFIRM_MINUTES: Final = "confirm_minutes"
CONF_MAX_DEVIATION: Final = "max_deviation"
CONF_SUPPLY_TOLERANCE: Final = "supply_tolerance"

CONF_NOTIFY_ACTIONS: Final = "notify_actions"
CONF_SHOW_DASHBOARD: Final = "show_dashboard"
CONF_RUNTIME_MIN: Final = "runtime_min"
CONF_RUNTIME_GOOD: Final = "runtime_good"
CONF_FLOW_MIN: Final = "flow_min"
CONF_DEFROST_FLOW_MIN: Final = "defrost_flow_min"
CONF_HIGH_OUTPUT_FROM: Final = "high_output_from"
CONF_MILD_DEFROST_LIMIT: Final = "mild_defrost_limit"
CONF_ADD_HEAT_DIFF: Final = "add_heat_diff"
CONF_ROOM_TARGET: Final = "room_target"
CONF_REFERENCE_ROOM_TARGET: Final = "reference_room_target"
CONF_HOT_WATER_MIN: Final = "hot_water_min"
CONF_LEGIONELLA_TEMP: Final = "legionella_temp"
CONF_LEGIONELLA_DAYS: Final = "legionella_days"
CONF_ALERTS: Final = "alerts"
CONF_LANGUAGE: Final = "language"
# Which menus of the heat pump the texts name
CONF_SERIES: Final = "series"
SERIES_AUTO: Final = "auto"
SERIES_CHOICES: Final = (SERIES_AUTO, "classic", "s")
LANGUAGE_AUTO: Final = "auto"
LANGUAGE_DE: Final = "de"
LANGUAGES: Final = (LANGUAGE_AUTO, LANGUAGE_DE, "en")
ALERTS: Final = (
    "alarm",
    "stale",
    "add_heat",
    "add_heat_margin",
    "hot_water_cold",
    "defrost",
    "dew_point",
    "many_starts",
)
# Added in 1.17 and 1.30. Off for setups that have no saved choice of messages.
ALERTS_OFF_BY_DEFAULT: Final = frozenset({"dew_point", "many_starts"})

# (minimum, maximum, step), shared by the forms and the sliders
STAGE_STEP: Final = 10
# Never closer to zero than the factory setting of NIBE (-60). It would only lead to
# more starts, and every start wears the compressor.
START_VALUE_MAX: Final = -60
STAGE_RANGE: Final = (-600, START_VALUE_MAX, STAGE_STEP)
T_HIGH_RANGE: Final = (-10.0, 20.0, 0.5)
T_LOW_RANGE: Final = (-15.0, 15.0, 0.5)
HYSTERESIS_RANGE: Final = (0.25, 3.0, 0.25)
# At least 12 hours between two own writes.
LOCK_RANGE: Final = (12, 24, 1)
# Never more writes than this within 24 hours. Changes from outside count as well,
# because they wear out the memory just the same.
WRITES_PER_DAY: Final = 2
WRITES_WINDOW: Final = timedelta(hours=24)
# So many writes of that time are remembered. The limit only needs the newest two
# (our own value).
WRITES_KEPT: Final = 100
# After a stop, NIBE keeps the compressor off for a while (user manual VVM 500: wait
# at least 30 minutes). Until then, the start value stays as it is.
START_LOCK: Final = timedelta(minutes=30)
# With a start value closer to zero, the additional heat starts earlier too. Nothing
# is written if the degree minutes are closer than this to the new point (our own
# value, the same as for the warning).
ADD_HEAT_RESERVE: Final = 100
# A new target has to stay the same for this long. Shorter times would lead to more
# writes than the two fixed checks a day of version 1.
SETTLE_RANGE: Final = (6, 24, 1)
# Without readings for longer than this, the wait starts again.
SETTLE_GAP: Final = timedelta(hours=1)
# If the lock time could not be saved, the next try follows after this time.
SAVE_RETRY: Final = timedelta(hours=1)
ROOM_TARGET_RANGE: Final = (16.0, 26.0, 0.5)
FLOW_MIN_RANGE: Final = (3.0, 40.0, 0.1)
HIGH_OUTPUT_RANGE: Final = (30, 100, 1)
MILD_DEFROST_LIMIT_RANGE: Final = (7.0, 20.0, 0.5)
# Readings outside mean that no room sensor is connected to the heat pump.
ROOM_PLAUSIBLE: Final = (5.0, 40.0)

# Same unit as "start compressor" in myUplink. History graphs only draw values
# with the same unit into one chart.
UNIT_DEGREE_MINUTES: Final = "DM"

CONF_EVALUATE_ZONES: Final = "evaluate_zones"
CONF_PUMP_TYPE: Final = "pump_type"
PUMP_TYPES: Final = ("air_water", "brine_water", "water_water")
# Optional sources for efficiency and comfort (stored in entry.options)
CONF_ENERGY: Final = "energy"
CONF_ROOM: Final = "room"
CONF_REFERENCE_ROOM: Final = "reference_room"
# The settings of the heat pump are in the change log by themselves. These are more
# entities that the user wants to see there.
CONF_LOG_ENTITIES: Final = "log_entities"
SETTING_DOMAINS: Final = ("number", "select", "switch")
LOG_DOMAINS: Final = (
    "fan",
    "input_boolean",
    "input_number",
    "input_select",
    "number",
    "select",
    "sensor",
    "switch",
)
# Who sent a command this shortly before is named as the one behind a change.
# myUplink needs up to a few minutes to report it (our own value).
CALL_RECENT: Final = timedelta(minutes=5)
# An electricity source that turns from a meter into a power sensor, or the other way
# round, has to stay so for this long before the integration reloads (our own value).
# A reload starts the wait of every push message again, so it is longer than those.
UNIT_SETTLE: Final = timedelta(hours=7)
CONF_ADD_HEAT: Final = "add_heat"
CONF_HEAT_OUTPUT: Final = "heat_output"
CONF_HOT_WATER_CHARGING: Final = "hot_water_charging"
CONF_HOT_WATER_TOP: Final = "hot_water_top"
CONF_ALARM: Final = "alarm"
CONF_BLOCK: Final = "block"
CONF_ALARM_COUNT: Final = "alarm_count"
CONF_LEGIONELLA: Final = "legionella"
EXTRA_ENTITIES: Final = (
    CONF_ENERGY,
    CONF_ROOM,
    CONF_REFERENCE_ROOM,
    CONF_ADD_HEAT,
    CONF_HEAT_OUTPUT,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_LEGIONELLA,
    CONF_BLOCK,
)
EXTRA_DOMAINS: Final[dict[str, list[str]]] = {
    CONF_ALARM: ["binary_sensor"],
    CONF_BLOCK: ["binary_sensor", "input_boolean", "switch"],
    CONF_LEGIONELLA: ["number", "sensor", "input_number"],
}
# myUplink parameter IDs used for suggestions
EXTRA_PARAMETER_IDS: Final[dict[str, str]] = {
    CONF_ENERGY: "32486",
    CONF_ROOM: "40033",
    CONF_ADD_HEAT: "43084",
    CONF_HEAT_OUTPUT: "50312",
    CONF_HOT_WATER_CHARGING: "40014",
    CONF_HOT_WATER_TOP: "40013",
    CONF_ALARM: "has_alarm",
    CONF_ALARM_COUNT: "45001",
    CONF_LEGIONELLA: "47046",
}
# --- Cooling (stored in entry.options) ---------------------------------------
# The integration only reads for cooling. None of these is ever written.
CONF_COOLING: Final = "cooling"
COOLING_AUTO: Final = "auto"
COOLING_ON: Final = "on"
COOLING_OFF: Final = "off"
COOLING_MODES: Final = (COOLING_AUTO, COOLING_ON, COOLING_OFF)
CONF_COOLING_START: Final = "cooling_start"
CONF_COOLING_SUPPLY_CALC: Final = "cooling_supply_calc"
CONF_COOLING_ACTIVE_START: Final = "cooling_active_start"
CONF_COOLING_ENERGY: Final = "cooling_energy"
CONF_COOLING_HOURS: Final = "cooling_hours"
CONF_COOLING_CURVE: Final = "cooling_curve"
CONF_COOLING_OFFSET: Final = "cooling_offset"
CONF_COOLING_SWITCH_TIME: Final = "cooling_switch_time"
# Settings of the heat pump that are not always a number entity
COOLING_SETTINGS: Final = (
    CONF_COOLING_START,
    CONF_COOLING_ACTIVE_START,
    CONF_COOLING_CURVE,
    CONF_COOLING_OFFSET,
    CONF_COOLING_SWITCH_TIME,
)
# Sources that are only shown. They may be a text, for example the name of a curve.
COOLING_SHOWN: Final = (
    CONF_COOLING_CURVE,
    CONF_COOLING_OFFSET,
    CONF_COOLING_SWITCH_TIME,
)
CONF_COOLING_SUPPLY_MIN: Final = "cooling_supply_min"
# Config key -> entity domains, the first one is the domain myUplink uses. This
# is a group of its own and must never be merged into EXTRA_ENTITIES: those are
# part of the fingerprint of the evaluation per start value, and a new source
# there would discard the days counted so far.
COOLING_ENTITIES: Final[dict[str, list[str]]] = {
    CONF_COOLING_START: ["number", "sensor", "input_number"],
    CONF_COOLING_SUPPLY_CALC: ["sensor"],
    CONF_COOLING_ACTIVE_START: ["number", "sensor", "input_number"],
    CONF_COOLING_ENERGY: ["sensor"],
    CONF_COOLING_HOURS: ["sensor"],
    CONF_COOLING_CURVE: ["sensor", "number"],
    CONF_COOLING_OFFSET: ["number", "sensor", "input_number"],
    CONF_COOLING_SWITCH_TIME: ["sensor", "number"],
}
# myUplink parameter IDs used for suggestions
COOLING_PARAMETER_IDS: Final[dict[str, str]] = {
    CONF_COOLING_START: "47374",
    CONF_COOLING_SUPPLY_CALC: "44270",
    CONF_COOLING_ACTIVE_START: "47343",
    CONF_COOLING_ENERGY: "44302",
    CONF_COOLING_HOURS: "40737",
    CONF_COOLING_CURVE: "48731",
    CONF_COOLING_OFFSET: "48739",
    CONF_COOLING_SWITCH_TIME: "47335",
}
# Start difference of the additional heat (menu 4.9.3, S series
# 7.1.10.3). If the entity is turned on
# in myUplink, its value counts instead of the setting. It is only read.
ADD_HEAT_DIFF_PARAMETER_ID: Final = "48072"
ADD_HEAT_DIFF_RANGE: Final = (100, 3000, 10)
# "Cooling permitted". It is unclear what it shows, so it is no source and no
# condition. It only appears in the diagnostics.
COOLING_PERMITTED_PARAMETER_ID: Final = "48241"
# Factory value of the VVM 310, VVM 320, VVM 500 and SMO 40 (menu 1.9.3.2, S series
# 1.30.5). myUplink does not report it.
DEFAULT_COOLING_SUPPLY_MIN: Final = 18.0
# Limits of the form only, our own values
COOLING_SUPPLY_MIN_RANGE: Final = (5.0, 30.0, 0.5)
# Our own targets, not manufacturer information. Both can be changed.
CONF_COOLING_RUNTIME_GOOD: Final = "cooling_runtime_good"
CONF_COOLING_STARTS_MAX: Final = "cooling_starts_max"
DEFAULT_COOLING_RUNTIME_GOOD: Final = 60
DEFAULT_COOLING_STARTS_MAX: Final = 10
COOLING_RUNTIME_GOOD_RANGE: Final = (5, 240, 5)
COOLING_STARTS_MAX_RANGE: Final = (1, 50, 1)
# For the suggested cooling schedule. The user enters it on the display.
CONF_PV_SURPLUS: Final = "pv_surplus"
CONF_COOLING_AT_NIGHT: Final = "cooling_at_night"
CONF_COOLING_HOURS_MAX: Final = "cooling_hours_max"
# Longer periods let the floor get too cold, and the runs get short. Our own
# value from one house, so it can be changed.
DEFAULT_COOLING_HOURS_MAX: Final = 4
COOLING_HOURS_MAX_RANGE: Final = (2, 6, 1)
# Minimum flow while cooling of the F2040-8: 0.15 l/s (NIBE installer manual
# F2040). More than while heating.
CONF_COOLING_FLOW_MIN: Final = "cooling_flow_min"
DEFAULT_COOLING_FLOW_MIN: Final = 9.0
# Optional sensors in a room, for the dew point. They are a group of their own
# for the same reason as COOLING_ENTITIES.
CONF_HUMIDITY: Final = "humidity"
CONF_DEW_ROOM: Final = "dew_room"
DEW_ENTITIES: Final = (CONF_HUMIDITY, CONF_DEW_ROOM)
# A cooling run that ends with the supply this close to the minimum supply
# temperature counts as a stop at the limit (our own value).
COOLING_ABORT_MARGIN: Final = 0.3
# Below this margin between the supply and the dew point, the floor can get
# damp. Our own value, trade sources name 1 to 2 K.
DEW_POINT_MARGIN: Final = 2.0
# Cooling degree days of Eurostat (data set nrg_chdd): the daily mean minus
# 21 °C, counted only on days with a mean of 24 °C or more.
COOLING_DEGREE_BASE: Final = 21.0
COOLING_DEGREE_FROM: Final = 24.0
# The figures over several days look at today and the six days before.
COOLING_DAYS: Final = 7

VIEW_AUTO: Final = "auto"
VIEW_HEATING: Final = "heating"
VIEW_COOLING: Final = "cooling"
VIEWS: Final = (VIEW_AUTO, VIEW_HEATING, VIEW_COOLING)

CONF_WEATHER: Final = "weather"
CONF_FORECAST_HOURS: Final = "forecast_hours"
CONF_USE_FORECAST: Final = "use_forecast"


# From this compressor frequency on, the output counts as high. This is our own
# value, NIBE does not name one.
DEFAULT_HIGH_OUTPUT_FROM: Final = 50.0
# Minimum flow while heating of the F2040-8: 0.12 l/s (NIBE, IHB 231846-8)
DEFAULT_FLOW_MIN: Final = 7.2
# Minimum flow during a defrost of the F2040-8: 0.19 l/s (NIBE installer manual F2040)
DEFAULT_DEFROST_FLOW_MIN: Final = 11.4
# Defrosts in mild weather. The outdoor unit is colder than the air, so in damp
# weather frost can form well above 0 °C. All of these are our own values.
MILD_DEFROST_FROM: Final = 7.0
DEFAULT_MILD_DEFROST_LIMIT: Final = 10.0
# Parameter 45001 is the number of the alarm, not how many there are. NIBE lists
# 183 as "defrosting in progress", which is an operating state and no alarm.
ALARM_CODE_DEFROST: Final = 183
# A defrost that was measured this long counts as long (our own value). NIBE ends
# a defrost of the F2040 after 8 min 20 s at the latest.
DEFROST_LONG_MINUTES: Final = 8

DEFAULT_OPTIONS: Final[dict[str, object]] = {
    CONF_STAGE_WARM: -300,
    CONF_STAGE_MILD: -220,
    CONF_STAGE_COLD: -150,
    CONF_T_HIGH: 5.0,
    CONF_T_LOW: 2.0,
    CONF_HYSTERESIS: 0.75,
    CONF_COMPARE_VALUE: -250,
    CONF_SETTLE_HOURS: 6,
    CONF_LOCK_HOURS: 12,
    CONF_MAX_ERRORS: 2,
    CONF_CONFIRM_MINUTES: 5,
    CONF_MAX_DEVIATION: 6,
    CONF_SUPPLY_TOLERANCE: 5,
    CONF_NOTIFY_ACTIONS: [],
    CONF_SHOW_DASHBOARD: True,
    CONF_RUNTIME_MIN: 45,
    CONF_RUNTIME_GOOD: 60,
    CONF_FLOW_MIN: DEFAULT_FLOW_MIN,
    CONF_DEFROST_FLOW_MIN: DEFAULT_DEFROST_FLOW_MIN,
    CONF_HIGH_OUTPUT_FROM: DEFAULT_HIGH_OUTPUT_FROM,
    CONF_MILD_DEFROST_LIMIT: DEFAULT_MILD_DEFROST_LIMIT,
    CONF_ADD_HEAT_DIFF: 700,
    CONF_ROOM_TARGET: 21.0,
    CONF_REFERENCE_ROOM_TARGET: 21.0,
    CONF_HOT_WATER_MIN: 38.0,
    CONF_LEGIONELLA_TEMP: 55.0,
    CONF_LEGIONELLA_DAYS: 14,
    CONF_ALERTS: list(ALERTS),
    CONF_LANGUAGE: LANGUAGE_AUTO,
    CONF_SERIES: SERIES_AUTO,
    CONF_EVALUATE_ZONES: True,
    CONF_PUMP_TYPE: "air_water",
    CONF_WEATHER: None,
    CONF_FORECAST_HOURS: 12,
    CONF_USE_FORECAST: False,
    CONF_COOLING: COOLING_AUTO,
    CONF_COOLING_SUPPLY_MIN: DEFAULT_COOLING_SUPPLY_MIN,
    CONF_COOLING_RUNTIME_GOOD: DEFAULT_COOLING_RUNTIME_GOOD,
    CONF_COOLING_STARTS_MAX: DEFAULT_COOLING_STARTS_MAX,
    CONF_COOLING_FLOW_MIN: DEFAULT_COOLING_FLOW_MIN,
    CONF_COOLING_HOURS_MAX: DEFAULT_COOLING_HOURS_MAX,
    CONF_COOLING_AT_NIGHT: False,
}

# --- Plausible readings -----------------------------------------------------
# Readings outside are treated as missing. The limits are our own and far wider
# than any real value: they only keep broken readings out of the sums and out of
# the storage, which cannot hold every number.
_TEMPERATURE_LIMITS: Final = (-100.0, 250.0)
_SMALL_LIMITS: Final = (-1_000.0, 1_000.0)
READING_LIMITS: Final[dict[str, tuple[float, float]]] = {
    CONF_START_VALUE: (-10_000.0, 10_000.0),
    CONF_HEATING_STOP: _TEMPERATURE_LIMITS,
    CONF_OUTDOOR: _TEMPERATURE_LIMITS,
    CONF_NIBE_AVG: _TEMPERATURE_LIMITS,
    CONF_PRIORITY: _SMALL_LIMITS,
    CONF_COMPRESSOR_STATUS: _SMALL_LIMITS,
    CONF_DEFROST: _SMALL_LIMITS,
    CONF_SUPPLY: _TEMPERATURE_LIMITS,
    CONF_SUPPLY_CALC: _TEMPERATURE_LIMITS,
    CONF_RETURN: _TEMPERATURE_LIMITS,
    CONF_DEGREE_MINUTES: (-100_000.0, 100_000.0),
    CONF_FREQUENCY: _SMALL_LIMITS,
    CONF_FREQUENCY_REQUESTED: _SMALL_LIMITS,
    CONF_PUMP_SPEED: _SMALL_LIMITS,
    CONF_FLOW: (-100_000.0, 100_000.0),
    CONF_ROOM: _TEMPERATURE_LIMITS,
    CONF_REFERENCE_ROOM: _TEMPERATURE_LIMITS,
    CONF_HOT_WATER_CHARGING: _TEMPERATURE_LIMITS,
    CONF_HOT_WATER_TOP: _TEMPERATURE_LIMITS,
    CONF_LEGIONELLA: _TEMPERATURE_LIMITS,
    CONF_COOLING_START: _TEMPERATURE_LIMITS,
    CONF_COOLING_SUPPLY_CALC: _TEMPERATURE_LIMITS,
    CONF_DEW_ROOM: _TEMPERATURE_LIMITS,
}
# Temperatures that are converted if Home Assistant reports them in °F. The room
# for the dew point is converted where it is read.
FAHRENHEIT_KEYS: Final = frozenset(
    key
    for key, limits in READING_LIMITS.items()
    if limits is _TEMPERATURE_LIMITS and key != CONF_DEW_ROOM
)
# For every other source, for example counters
DEFAULT_READING_LIMITS: Final = (-1e9, 1e9)
# Energy and power have many units, so these apply after the conversion.
ENERGY_LIMITS: Final = (-1e9, 1e9)
POWER_LIMITS: Final = (-1_000.0, 1_000.0)
CONVERTED_KEYS: Final = (CONF_ENERGY, CONF_ADD_HEAT, CONF_HEAT_OUTPUT)
# A sum in the storage above this comes from broken readings.
STORED_SUM_MAX: Final = 1e12
# Counted writes of an old automation above this are not taken over.
WRITES_MAX: Final = 10_000_000
# Combinations of start value and temperature band in the evaluation
BUCKETS_MAX: Final = 500
# Readings one history keeps at most, see "StepHistory"
SAMPLES_MAX: Final = 40_000
# So many starts and defrosts are kept, the newest ones (our own value). 15 days
# with a start every 5 minutes are about 4300.
EVENTS_MAX: Final = 5000

# --- Windows and limits -----------------------------------------------------
MEAN_WINDOW: Final = timedelta(hours=6)
# At least half of the window needs real readings, otherwise nothing is written.
MEAN_MIN_COVERAGE: Final = timedelta(hours=3)
FREQUENCY_WINDOW: Final = timedelta(hours=24)
# A local day lasts up to 25 hours when daylight saving time ends.
FREQUENCY_KEEP: Final = timedelta(hours=26)
# A whole day, so that a hot shower or an open window does not count much
REFERENCE_ROOM_WINDOW: Final = timedelta(hours=24)
REFERENCE_ROOM_COVERAGE: Final = timedelta(hours=12)
STARTS_WINDOW: Final = timedelta(days=14)
# Runtimes per start need the compressor frequency of the whole window.
RUNTIME_KEEP: Final = timedelta(days=15)
# Times in which Home Assistant was off that are remembered at most
DOWNTIMES_MAX: Final = 50
UPDATE_INTERVAL: Final = timedelta(minutes=1)
# Rarely used entities. New setups create them turned off. Existing ones keep
# theirs, and everybody can turn them on under "Devices & services".
OFF_BY_DEFAULT: Final = frozenset(
    {
        "add_heat_threshold",
        "after_defrost_per_day",
        "after_defrost_week",
        "cold_week",
        "data_age",
        "defrost_interval",
        "defrosts_week",
        "last_check",
        "share_low",
        "share_peak",
        "starts_14_days",
        "starts_per_day",
        "starts_week",
        "switch_per_day",
        "switch_week",
        "very_high_heating",
        "very_high_heating_today",
        "very_high_hot_water",
        "very_high_hot_water_today",
    }
)
# Seconds between two recalculations when many readings arrive at once
REFRESH_COOLDOWN: Final = 1.0

FREQUENCY_LOW: Final = 30.0
FREQUENCY_PEAK: Final = 50.0
FREQUENCY_VERY_HIGH: Final = 75.0

ZONES_BACKFILL: Final = timedelta(days=10)
# The electricity per month comes from the long-term statistics of Home Assistant.
METER_MONTHS: Final = 13
METER_REFRESH: Final = timedelta(hours=1)
ZONES_SAVE_INTERVAL: Final = timedelta(minutes=15)
# Everything the evaluation per start value needs
ZONE_KEYS: Final = (
    CONF_START_VALUE,
    CONF_HEATING_STOP,
    CONF_OUTDOOR,
    CONF_NIBE_AVG,
    CONF_PRIORITY,
    CONF_COMPRESSOR_STATUS,
    CONF_DEFROST,
    CONF_FREQUENCY,
    CONF_NUMBER_OF_STARTS,
)
# Optional sources it reads as well. The order is part of the stored fingerprint.
ZONE_OPTIONAL_KEYS: Final = (
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_ROOM,
    CONF_ADD_HEAT,
    CONF_HEAT_OUTPUT,
    CONF_ALARM_COUNT,
)

# Full days with readings of BT6 before the overview says that no heat-up against
# legionella was found (our own value)
LEGIONELLA_MIN_DAYS: Final = 14
# Readings older than this are treated as missing: nothing is written.
STALE_AFTER: Final = timedelta(minutes=30)
# An outdoor sensor of another integration that says nothing for this long counts as
# broken. Sensors with a battery report rarely (our own value).
OUTDOOR_STALE_AFTER: Final = timedelta(hours=3)
# Only longer gaps are left out of averages per day. In a shorter one, at most one
# start is missed, and that one still gets its kind (our own value).
UNSEEN_MIN: Final = timedelta(hours=3)
# myUplink can go on reporting while its values stand still. If none of the fast
# readings has changed for this long, nothing is written. On the reference system,
# the longest time without a change was 1:40 hours in ten days (our own value).
FROZEN_AFTER: Final = timedelta(hours=3)
# A write without a confirmation can still arrive this long afterwards. Later, the
# same value rather comes from somebody else (our own value).
LATE_AFTER: Final = timedelta(hours=6)
# So many reports of the start value are looked at per minute (our own value)
REPORTS_MAX: Final = 100
# So many changes of the start value from outside within this time look like a
# second program that writes (our own values).
FOREIGN_WINDOW: Final = timedelta(days=7)
FOREIGN_MAX: Final = 2
# myUplink is often gone for a minute or two. The traffic light only turns red
# after this time, but nothing is written from the first second on (our own value).
SHORT_OUTAGE: Final = timedelta(minutes=10)
# From then on, the overview says how to help yourself (our own value).
LONG_OUTAGE: Final = timedelta(days=1)
# Readings older than this mean that myUplink left out several reports. For a while
# after that, no defrost is concluded from the start counter (our own values).
GAP_AFTER: Final = timedelta(minutes=5)
GAP_RECENT: Final = timedelta(minutes=10)
# The age of the readings is shown in steps of this size. Every single minute
# would fill the database with changes that say nothing.
DATA_AGE_STEP: Final = 5
# Readings myUplink reports on every poll, used to judge the data age
FRESH_KEYS: Final = ("outdoor_raw", "supply_actual", "degree_minutes")
# Runs below this need more electricity and put strain on the compressor, also in
# mild weather. The 30 minutes are our own target.
RUNTIME_HARMFUL: Final = 30
MONITOR_DAYS: Final = 400
CHANGE_LOG_SIZE: Final = 100
# The result of a change of the start value that did not come from us
EXTERNAL: Final = "external"

FORECAST_REFRESH: Final = timedelta(minutes=30)
FORECAST_RETRY: Final = timedelta(minutes=5)
# *Check now* does not fetch the forecast more often than this (our own value).
FORECAST_AGAIN: Final = timedelta(seconds=10)
FORECAST_MAX_AGE: Final = timedelta(hours=3)
FORECAST_TIMEOUT: Final = 20

PAUSE_OFF: Final = "off"
PAUSE_DAYS: Final[dict[str, int]] = {
    "1_day": 1,
    "3_days": 3,
    "7_days": 7,
    "14_days": 14,
    "30_days": 30,
}

STORAGE_VERSION: Final = 1
STORAGE_KEY: Final = DOMAIN
STORAGE_SAVE_DELAY: Final = 30

DASHBOARD_URL_PATH: Final = "nibe-startwert"
DASHBOARD_TITLE: Final = ("NIBE Wärmepumpe", "NIBE heat pump")
DASHBOARD_ICON: Final = "mdi:heat-pump"
# The theme that the integration offers for its own pages, and its own card
DASHBOARD_THEME: Final = "NIBE dashboard"
DASHBOARD_CARDS_URL: Final = "/nibe_gm/nibe-gm-cards.js"
HERO_CARD: Final = "custom:nibe-gm-hero"

ISSUE_SELF_DISABLED: Final = "self_disabled"
ISSUE_CONFLICT: Final = "conflicting_automation"
ISSUE_FOREIGN: Final = "foreign_writes"
ISSUE_COOLING_SOURCE: Final = "cooling_source_missing"
ISSUE_DEW_SOURCE: Final = "dew_source_missing"
ISSUE_SOURCE: Final = "source_missing"

SERVICE_GET_DASHBOARD: Final = "get_dashboard"
