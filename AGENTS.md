# AGENTS.md - binding rules for work on this repository

This file is the rule set for everybody who changes this repository, people and AI tools. Read it completely before the
first change. If a rule and the code disagree, find out which one is right and fix the other in the same pull request.
Do not add a `CLAUDE.md`: Claude Code would then no longer read this file by itself.

## 0. The rules that matter most

1. **Protect the heat pump.** The integration writes one value: the compressor start value (menu 4.9.3). The heat
   pump stores it in an EEPROM that only lasts for a limited number of writes. No change may lead to more writes,
   skip a safety check or write any other value (section 3).
2. **German and English, always together.** Every text a user can see exists in both languages in the same commit.
3. **Simple words.** People without technical knowledge must understand the dashboard, the messages and the README.
4. **Never commit to `main`.** It is protected. Everything goes through a pull request with green checks.
5. **Review and security scan before every pull request** (section 5). If one of them finds something, the owner
   decides what happens. Do not go on before that.
6. **Say what was not tested.** A failing, skipped or missing check is reported, never hidden.

## 1. Project

Home Assistant custom integration `nibe_gm` for NIBE heat pumps with myUplink. A local connection through the
Home Assistant integration `nibe_heatpump` works as well, but must never bring a disadvantage for myUplink. It adapts
the start value to the outdoor temperature in three stages and brings its own dashboard, statistics and alerts. It is installed through the
Home Assistant Marketplace (HACS before 2026.11).

- Python 3.14, Home Assistant 2026.12.2 or newer (`hacs.json`). `except A, B:` without parentheses is valid here.
- Validation uses `probatio` (`import probatio as vol`), which replaced voluptuous in Home Assistant. Do not import
  `voluptuous` or `httpx` directly.
- No runtime dependencies and no connections of its own. It reads states and calls `number.set_value` of myUplink.
- Reference system: VVM 320 E with F2040 and underfloor heating. Other systems differ, so limits stay adjustable.

| File in `custom_components/nibe_gm/` | Task |
|---|---|
| `coordinator_write.py` | Decides when the start value is written, runs the last checks, writes, waits for the confirmation and counts every write, also those of others. **The only place that writes.** |
| `coordinator.py` | Puts everything together: checks every minute, calculates the values, compares two start values, loads and saves the stored data. Writes nothing to the heat pump. |
| `coordinator_base.py` | Reads the sources, the weather forecast and the recorder history. Never writes. |
| `coordinator_cooling.py`, `coordinator_messages.py` | Evaluation of cooling, push messages. Never write. |
| `coordinator_data.py` | Values for the entities and helpers that read a state |
| `logic.py` | Decision and safety checks, no Home Assistant imports |
| `history.py`, `zones.py`, `monitor.py` | Evaluation of readings, per start value and per month, no Home Assistant imports |
| `compare.py` | Guided comparison of two start values, no Home Assistant imports. Decides whose turn it is, never writes. |
| `activity.py` | Change log: what was changed, when and by whom, no Home Assistant imports. Only watches, never writes. |
| `callers.py` | Remembers who sent a command in Home Assistant, for the change log. Only listens. |
| `cooling.py` | Detects cooling, the cooling season, cooling runs and the dew point, no Home Assistant imports. Cooling is only read, never written. |
| `cooling_schedule.py` | Suggests times for the cooling schedule, no Home Assistant imports. Only shown, never written. |
| `cooling_hints.py` | Hints for cooling with menu numbers, no Home Assistant imports. Only shown, never written. |
| `alarm_help.py` | What the user can check during an alarm, no Home Assistant imports. Only shown, never resets or writes. Meanings and steps come from NIBE manuals. Advice of our own is named as such in the file and in `docs/guide.md`. |
| `ratings.py` | Traffic light, sentences and guide values, no Home Assistant imports |
| `menus.py` | Menu numbers and options of both NIBE series with their sources, no Home Assistant imports |
| `texts.py` | German and English side by side, names a menu with `t.menu(...)` |
| `dashboard_config.py`, `dashboard.py` | Puts the pages together and shows the dashboard in the sidebar. `dashboard.py` also offers the own card and the theme. |
| `dashboard_overview.py`, `dashboard_details.py`, `dashboard_settings.py` | One page each. On the pages Details and Settings, each larger topic has its own function. |
| `dashboard_sources.py` | Looks up entities, settings and texts for the pages (`DashboardSources`) |
| `frontend/nibe-gm-cards.js` | The own cards of the dashboard, plain JavaScript without dependencies. Only shows, never writes. |
| `dashboard_history.py`, `dashboard_cooling.py`, `dashboard_menus.py` | The History page, cooling on the other three pages, and the table with the menus |
| `dashboard_cards.py`, `dashboard_texts.py` | Building blocks for cards, longer texts and tables |
| `config_flow.py`, `migration.py` | Setup, options, import from an old automation |
| `const.py` | Keys, defaults and ranges. No magic numbers elsewhere. |
| `sensor.py`, `number.py`, `switch.py`, ... | Entities, thin, without logic |
| `translations/de.json`, `translations/en.json` | Texts of forms and entity names. Every form field has a `data_description`. |
| `quality_scale.yaml` | Our own check against the Home Assistant quality scale. Update it when a rule changes. |

## 2. Before any work

1. `git fetch origin`, then branch from the current `origin/main`: `feature/...`, `fix/...` or `docs/...`.
2. Change as little as possible. No refactoring on the side, no new dependency without a need.
3. Look up the current Home Assistant developer documentation before you use an API. Do not answer from memory.

## 3. Safety rules (not negotiable)

A change to one of these points needs a test that fails without it, and a sentence in the pull request.

- **Writes:** at most one write per check. Never write a value that is already set. The lock time (at least 12
  hours) is saved **before** the write, so that a crash cannot cause a second one. Every write is counted. **Never
  more than two writes within 24 hours, changes from outside included.** A new target
  has to stay the same for at least 6 hours, except with *Check now*. Shorter times mean more writes.
- **Never write** during hot water, during a defrost, while the compressor starts or within 30 minutes after it stopped,
  if the additional heat could start because of the new value, while an alarm is active, while
  the grid operator blocks, when the heat pump is offline, when readings are missing, old or implausible, or above
  the heating stop.
- At most **one stage** per change, and only values that the number entity allows. Exception: a current value that is
  not one of the stages goes straight to the matching one.
- After writing, wait for the confirmation. After repeated errors, the automation turns itself off and reports it.
- **Never** write the running degree minutes, and never a start value closer to zero than -60.
- *Check now* goes through all checks. There is no way around them, also not for tests or debugging.
- After the setup, the automation is **off**. The user turns it on.
- Only one automation may write the start value. The warning about a second one under *Repairs* stays.

Code and data:

- No `eval`, `exec`, `pickle` or `shell=True`. Never switch off certificate checks.
- No passwords, tokens, addresses or serial numbers in code, tests, logs or screenshots. Diagnostics must never contain them.
- Validate everything from forms, other automations and stored data. If in doubt, use the default or do nothing.
- **Everything from outside has a limit.** Any source can flicker every few seconds, report nonsense or drop out again and
  again, and everybody with a login can send commands, without being an administrator. So:
  - Every list that grows with readings, commands or changes gets a maximum number of entries (in `const.py` or next to
    the list), also when it is loaded from the storage. A maximum age alone is not enough. A list that is only used for
    a moment, for example starts that wait to be sorted, needs one as well.
  - A text from another integration (name, unit, name of an automation) goes through `shortened` **before** it is stored
    and through `plain` before it is shown. `plain` also makes sure that no address turns into a link.
  - The evaluation runs in the event loop, up to once a second. Its work may grow with the number of readings, never
    with readings times starts, gaps or runs. So no search through a whole history inside a loop: go through both
    together or use `bisect`. Do not sort, copy or filter a whole list for every single event either.
  - The same applies to everything that is filled from the recorder during the setup. There can be hundreds of thousands
    of readings, so the evaluation also runs with `async_add_executor_job`.
  - A command (switch, selection, slider, button) that changes nothing returns at once. Everything else ends with
    `_save_now.async_schedule_call()` and `_refresh.async_schedule_call()`, never with `async_save` or
    `async_refresh_data`. So many commands cause one save and one calculation per second. The only exception is the lock
    before a write.
  - A reading may only trigger something expensive, for example a reload, once it has stayed the same for a while.
  - No setting and no source may push the entries of others out of a log, or hold back the message about an alarm, also
    not through a reload. Limits count per sender **and** over all settings together, for the stored list and for the
    rows that are shown.
  - The change log says who did it, so nobody may be able to hide behind somebody else. Everything with an effect gets an
    entry, also choosing the same value again. The event of a command has its data as it was sent: read it the way Home
    Assistant does (several entities in one text, capital letters, `all`, `true` as 1). The context of a state is no proof
    that an automation ran, because turning it on or off leaves the same one.
  - A new list, evaluation or command gets a test with a source that changes all the time, or with a user who sends it
    again and again.
  - If a finding is about one place, look for the same pattern in all others before you call it fixed.
- Never block the event loop. Catch specific exceptions and log them with `_LOGGER`. `except Exception` only
  where foreign code runs (user actions, services), with a comment.
- Security problems go through the private report described in `SECURITY.md`, never into a public issue. If a change
  affects what that file promises (scope, diagnostics, contact), update it in the same pull request.
- GitHub Actions are pinned to a commit hash and only get `contents: read`.

## 4. Texts and dashboard

- In Python: `t("Deutsch", "English")`. In templates: `[[Deutsch||English]]`. Forms and entity names: both files in
  `translations/`, with the same keys. German uses "du", "GM" and a decimal comma, English "DM" and a point.
- Short sentences, everyday words, no marketing. Explain a technical term where it appears for the first time.
- With a local connection, no text mentions myUplink. Write both versions as `<<with myUplink|with a local connection>>`
  inside `t(...)`. A test checks this.
- Never write a menu number into a text. Add it to `menus.py` with its source and use `t.menu(...)`, so that every
  user sees the menus of the own heat pump. Name a model in a text only for a value that comes from its manual.
- Every warning says what is wrong **and** what to do.
- Every guide value names its source. If there is none, say "our own target" and make it adjustable. Never invent a
  number from the manufacturer. Exception: an own value may stay fixed if it only affects the display or a push message
  that can be turned off, does not depend on the heat pump, is named as our own in `docs/guide.md` and the owner agreed
  to it.
- Entity keys and `unique_id`s never change. Otherwise users lose their history. Renaming only changes the text.
- A changed default only applies to new setups. Saved options stay. Say so in the changelog.

Dashboard:

- Four pages: **Overview** for everyone, **Details** the full table and every reading, **History** charts with short explanations,
  **Settings** everything that can be changed. Keep it that way.
- Cards that Home Assistant brings along, plus the own cards in `frontend/nibe-gm-cards.js`. No downloads, no card from
  another project and no library. An own card gets every text from the dashboard configuration (so both languages stay
  in Python), sets it as plain text (never `innerHTML`), loads nothing, writes nothing and respects
  `prefers-reduced-motion`. Use an own card only where the cards of Home Assistant cannot do it. Tables and charts stay
  with Home Assistant.
- The look comes from the theme in `dashboard.py`. A card of Home Assistant only gets the named color that marks its
  reading (`color` of a tile, a badge or a line), no styles of its own.
- The History page answers questions, not a list of readings. Build each one with `_question`: the charts for 24 hours,
  7 days, 30 days and 12 months, then a few simple sentences about what is normal. The page shows one time span at a time and,
  by default, only the key chart of each question. Mark that chart with `_main`. Without a mark, the first chart is
  the key chart. It bundles what belongs together. Two charts are only marked if they have different units, because a
  statistics graph has one unit only.
  `_question` makes the charts for 7 days from those for 24 hours, so only pass what comes on top as `week`.
  Never show an average of the compressor frequency over time: it counts the breaks as 0. Show the runtime or the maximum.
  Do not show more at once: too much on one page helps nobody.
- Charts for 30 days and 12 months need a sensor with a `state_class`. myUplink gives none for the water flow and the
  pump speed. Use an own sensor, or look the source up with `averaged`, which leaves out sensors without one.
- No empty spaces: build topics with `_topic`, tiles with `_named` (long names, one in a row on
  a phone) or `_row`, and charts with `_charts`. They fill every row
  on a computer, a tablet and a phone. The small tiles of the overview use `_pairs`.
- Cards without a source are left out, also if a sensor needs two sources and one is missing. The dashboard must also
  work with the required entities alone.
- A card that is only there sometimes gets a condition: `_shown_if`, or `_shown_with` for an attribute that is "on" or
  "off". Never use `show_empty: false`: Home Assistant takes an empty card off the page, and it does not come back
  before the page is loaded again.
- Look at the result on a computer, a tablet **and** a phone, in German **and** English, light **and** dark.

## 5. Checks before every pull request

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
ruff check . && ruff format --check .
mypy
pytest -n auto --cov=custom_components/nibe_gm
```

`requirements_test.txt` holds the newest Home Assistant version the tests run against, `requirements_test_oldest.txt` the
oldest supported one. It has to match `hacs.json`. Tests use the official `pytest-homeassistant` package.

1. All of the above is green. Fix the cause of a warning, do not add exceptions to `pyproject.toml`.
2. New behavior has a test, a fixed bug has a test that failed before. It goes into the file for its topic, not into a
   new one for the review that found it. New helpers for several files go into `tests/helpers.py`.
3. Code review with the plugin `code-review` (`/code-review`).
4. Scan with the plugin `claude-security`. If it is not available in the session, say so in the pull request and ask
   the owner whether to go on.
5. Findings go to the owner first. After the decision, continue.

`main` requires the checks `tests`, `hassfest` and `hacs`. `tests-oldest` runs the tests with the oldest supported
Home Assistant version. Once a week, `next-home-assistant.yml` runs the tests with the newest one, betas included. It
is not required, but look at it when it fails. Never remove or bypass a required check to get a change in. Do not add
`ignore` to the HACS check, the Marketplace catalog does not allow it.

## 6. Pull request, version and release

- One topic per pull request. The text says what changed, why, how it was tested, what was not tested and what it
  means for the heat pump.
- Every change that users notice gets a new version in `manifest.json` and a section at the top of `CHANGELOG.md`
  (English, simple words) in the same pull request. Bug fix: `x.y.Z`. New feature: `x.Y.0`. Breaking change: `X.0.0`.
- Update `README.md` in the same pull request. It is in English only, short, in simple words, with a picture for every
  function. Technical details belong in `docs/guide.md`. All pictures (`docs/`) show simulated values, never a real home.
- Merge only when all checks are green and the owner wants it.
- Release only when the owner asks for it: tag `vX.Y.Z` on `main`, the same version as in `manifest.json`, notes from
  the changelog, not a pre-release. A tag alone is not enough for the Marketplace.
- Do not rename the repository or the domain `nibe_gm`. Installations and the catalog entry depend on them. The
  repository was called `nibe-vvm320-startwert-automation` until 1.8.0. Never create a new one with that name, it would
  break the redirect of the old links.

## 7. Working on a real Home Assistant

- Reading is fine. Changing, restarting or deleting something needs the clear request of the owner.
- Never write to the heat pump to try something out. Test with simulated values.
- Before deleting: check what still uses it, and make a backup. If no backup is possible, say so and ask.
- This repository is public. No names, places, addresses, entity lists or logs from a private home in code, commits,
  issues or pull requests.
