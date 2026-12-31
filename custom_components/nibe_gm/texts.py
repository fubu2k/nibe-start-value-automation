"""German and English texts, side by side in the code.

Home Assistant translates names, states and forms from the translation files.
Sentences on the dashboard, ratings and push messages are put together here in
the integration. Each of them is written as ``t("Deutsch", "English")``, so a
text can never exist in one language only.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
import re
from typing import Any

from .const import CONF_LANGUAGE, LANGUAGE_AUTO, LANGUAGE_DE

# [[Deutsch||English]] inside of longer templates
_MARKER = re.compile(r"\[\[(.*?)\|\|(.*?)\]\]", re.DOTALL)
# <<with myUplink|with a local connection>> inside of a sentence
_SOURCE = re.compile(r"<<([^<>|]*)\|([^<>|]*)>>")


class Texts:
    """Picks the language and formats numbers and dates to match."""

    def __init__(self, *, german: bool, local: bool = False) -> None:
        """Initialize for one language and one kind of connection."""
        self.german = german
        self.local = local

    def __call__(self, german: str, english: str) -> str:
        """Return the text in the selected language, for the connection in use."""
        text = german if self.german else english
        return _SOURCE.sub(lambda match: match[2 if self.local else 1], text)

    def template(self, text: str) -> str:
        """Resolve all [[Deutsch||English]] markers of a template."""
        chosen = _MARKER.sub(lambda match: self(match[1], match[2]), text)
        return self(chosen, chosen)

    def number(self, value: float | None, digits: int = 1) -> str:
        """Format a number with the decimal separator of the language.

        A missing reading gives a dash. Texts are also put together while their
        value is unknown, for example while the heat pump is offline.
        """
        if value is None:
            return "–"
        # Adding zero turns "-0.0" into "0.0".
        text = f"{round(value, digits) + 0.0:.{digits}f}"
        return text.replace(".", ",") if self.german else text

    def thousands(self, value: float) -> str:
        """Format a large number with the thousands separator of the language."""
        text = f"{value:,.0f}"
        return text.replace(",", ".") if self.german else text

    def day(self, moment: date) -> str:
        """Format a date without the year."""
        return moment.strftime("%d.%m.") if self.german else moment.strftime("%d %b")


GERMAN = Texts(german=True)
ENGLISH = Texts(german=False)


LOCAL_GERMAN = Texts(german=True, local=True)
LOCAL_ENGLISH = Texts(german=False, local=True)


def select_texts(
    options: Mapping[str, Any], system_language: str, *, local: bool = False
) -> Texts:
    """Return the texts for the option, by default for the system language."""
    language = options.get(CONF_LANGUAGE, LANGUAGE_AUTO)
    if language == LANGUAGE_AUTO:
        language = system_language
    if language.split("-")[0] == LANGUAGE_DE:
        return LOCAL_GERMAN if local else GERMAN
    return LOCAL_ENGLISH if local else ENGLISH
