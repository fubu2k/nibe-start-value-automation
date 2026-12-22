# Änderungen

## 1.7.0

- Die Einrichtung übernimmt die Werte der laufenden Automation (Blueprint oder handgeschriebene Vorlage): Stufen, Schwellen, Puffer, Prüfzeiten, Sperrzeit, Wartezeit, Grenzen der Plausibilitätsprüfungen und den Zähler der Schreibzugriffe.
- Prüfzeiten als Zeit-Entitäten und Sperrzeit als Schieberegler im Dashboard. Eine geänderte Zeit gilt sofort.
- Einfach erklärt, warum selten geschrieben wird: Der Startwert liegt in einem EEPROM mit begrenzter Zahl an Schreibvorgängen.
- Standard der unteren Grenze jetzt +2 °C statt −3 °C.
- Bereit für den Marketplace von Home Assistant (ab 2026.11): Kategorie, Lizenz und Anleitung.
- Der Haftungsausschluss steht jetzt in `DISCLAIMER.md`, die Lizenz ist reines MIT.
- **Entfernt:** Blueprint, Hilfs-Paket und das alte YAML-Dashboard. Die Integration ersetzt sie. Vorhandene Automationen laufen weiter, die Dateien liegen noch im Stand `v.1.0.0`.

## 1.6.0

**Neu**

- Schreibschutz: kein Schreiben bei Alarm der Wärmepumpe, bei Messwerten älter als 30 Minuten oder während einer Sperrzeit des Netzbetreibers (eigene Entität). Der Zielwert bleibt sichtbar.
- Push-Meldungen, einzeln abschaltbar: Alarm (und Ende), keine neuen Messwerte, Heizstab außerhalb des Legionellenschutzes, Heizstab kurz vor dem Einsatz, Warmwasser zu kalt, auffällige Abtauung.
- Abstand zum Heizstab: Einsatzpunkt (Startwert minus Startdifferenz, Standard 700 GM), Abstand jetzt und knappster Abstand des Tages, mit Bewertung.
- Spreizung und Durchfluss, nur gemessen, solange der Verdichter heizt. Richtwerte 5 bis 7 K und mindestens 6,7 l/min.
- Warmwasser: BT6, BT7, Ladungen, Laufzeit, Strom und Anteil pro Tag, letzter Legionellenschutz.
- Abtauungen genauer: Dauer, längste Abtauung, Abstand und eine Tabelle je Außentemperatur.
- Effizienz über Monate: Strom pro Heizgradtag, Arbeitszahl je Monat getrennt nach Heizen und Warmwasser und je Außentemperatur.
- Heizkurven-Hinweis aus dem 7-Tage-Mittel der Raumtemperatur.
- Änderungsprotokoll der letzten 100 Schreibvorgänge.
- Neue Optionsseite „Überwachung und Push-Meldungen“.

**Geändert**

- Laufzeit-Ampel nach Außentemperatur: unter 10 Minuten immer ❗, bei mildem Wetter sonst höchstens ⚠️.
- Die Arbeitszahl heißt jetzt „Schätzung“. Ein Tag wird nicht mehr gegen das Jahresmittel bewertet, nur noch der Monat gegen frühere Monate im selben Temperaturbereich.
- „Prognose: 50.000 Starts erreicht“ ersetzt durch „Kaltstarts pro Jahr (hochgerechnet)“ mit dem Richtwert 5.500 (Fraunhofer ISE). Die alte Entität wird entfernt, die Option „Startgrenze“ entfällt.
- Hinweis zum Anteil bis 30 Hz: Die F2040 hebt bei Frost ihre Mindestfrequenz an.

**Behoben (Code-Review)**

- Eine Abtauung, die während eines Neustarts lief, zählt nicht mehr mit der Ausfallzeit als Dauer und löst keine falsche Warnung aus. Abtauungen über 15 Minuten gelten als Messlücke und werden verworfen.
- Lieferte die Heizleistung in früheren Monaten 0, brach die Berechnung aller Werte ab (Division durch null). Ohne Wärme gibt es jetzt einfach keinen Vergleich.

## 1.5.0

- Laufzeit pro Kaltstart mit einstellbaren Richtwerten (1,5 und 2 Stunden).
- Kaltstarts, Warmstarts nach Abtauung, Starts durch Umschaltung und Abtauungen getrennt gezählt, auch rückwirkend aus dem Recorder.
- Ansicht „Verlauf“ mit Tages- und Langzeitgrafiken.

## 1.4.0

- Ansichten „Übersicht“ für alle und „Details“ für Fachleute, Richtwerte je Wärmepumpentyp.

## 1.3.0

- Strom, Arbeitszahl, Raumtemperatur und Zusatzheizung je Startwert.

## 1.2.0

- Auswertung je Startwert, Pause mit Ablaufdatum, Wetterprognose.

## 1.1.0

- Schieberegler für Startwerte, Grenzen und Puffer.

## 1.0.0

- Custom Integration mit Dashboard, abgeleitet vom Blueprint.
