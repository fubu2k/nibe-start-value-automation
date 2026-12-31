# Security policy

This integration changes a setting in a heat pump. That is why we take two kinds of problems seriously: weaknesses that
expose data or give someone access, and ways to make the integration write to the heat pump although it should not.

## Report a problem

Please report security problems **privately**, not in a public issue, discussion or pull request:

[Report a vulnerability](https://github.com/fubu2k/nibe-start-value-automation/security/advisories/new)
(*Security* tab → *Report a vulnerability*)

Only you and the maintainer can see the report. English or German is fine. This helps:

- the version of the integration and of Home Assistant,
- the model of your heat pump,
- what somebody needs for the attack and what they gain,
- the steps to reproduce it.

This is a hobby project. You get an answer as soon as possible, but without a guaranteed time. Please wait for a fixed
version before you publish details.

**Is the heat pump behaving strangely right now?** Turn off the switch *Automation* first and set the start value (menu
4.9.3, S series: 7.1.10.3) on the display. The heat pump keeps heating without the integration.

## Supported versions

Only the latest release gets fixes. Please update first and check whether the problem is still there.

## Keep private data out of public places

Do not post these in issues, discussions, pull requests or screenshots:

- passwords, tokens and your myUplink login,
- complete Home Assistant logs,
- serial numbers, addresses and host names.

The diagnostics file of this integration contains no passwords. Your notification actions and the name of your weather
entity are removed. It still shows
entity names, settings and readings of your system. Look through it before you share it.

If a password or token was published by mistake, change it right away.

## What belongs here

In scope:

- the integration in `custom_components/nibe_gm`, above all: writes that skip a safety check or the lock time, more writes
  than intended, values outside the allowed range, wrong handling of data from other automations or from the settings,
  private data in logs or diagnostics,
- the card that the integration loads in the browser (`custom_components/nibe_gm/frontend`): text from an entity or a
  setting that runs as code there, or anything it loads from outside,
- the workflows in `.github/workflows`.

Not in scope:

- the heat pump, its firmware, myUplink and the NIBE apps. Please contact NIBE,
- Home Assistant, the Marketplace and the myUplink integration. Please report to those projects,
- attacks by somebody who already has administrator rights in Home Assistant.

Ordinary bugs without a security effect belong in the
[issues](https://github.com/fubu2k/nibe-start-value-automation/issues).
