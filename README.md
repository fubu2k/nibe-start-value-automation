# NIBE Startwert-Automatik für Home Assistant

[![Validate](https://github.com/fubu2k/nibe-vvm320-startwert-automation/actions/workflows/validate.yml/badge.svg)](https://github.com/fubu2k/nibe-vvm320-startwert-automation/actions/workflows/validate.yml)
[![Release](https://img.shields.io/github/v/release/fubu2k/nibe-vvm320-startwert-automation)](https://github.com/fubu2k/nibe-vvm320-startwert-automation/releases)
[![Lizenz: MIT](https://img.shields.io/badge/Lizenz-MIT-blue)](LICENSE)

Custom Integration für NIBE-Wärmepumpen mit myUplink. Sie passt den Wert „Start Verdichter“ (Gradminuten, Menü 4.9.3) an die Außentemperatur an und bringt ein fertiges Dashboard mit.

*English: Home Assistant custom integration for NIBE heat pumps connected through myUplink. It adjusts the compressor start value (degree minutes) to the outdoor temperature in three stages and includes a dashboard. The setup is available in English, the dashboard and this page are in German.*

[![Im Marketplace öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fubu2k&repository=nibe-vvm320-startwert-automation&category=integration)
[![Integration einrichten](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=nibe_gm)

> ⚠️ **Nutzung auf eigene Verantwortung.** Dieses Projekt ändert einen Wert in deiner Wärmepumpe. Die Standardwerte kommen von **einer** Anlage (VVM 320 E mit Außeneinheit F2040 und Fußbodenheizung). Sie sind **nicht** für jedes Haus richtig. Es gibt **keine Garantie und keine Haftung** (siehe [Haftungsausschluss](DISCLAIMER.md)). Dieses Projekt hat nichts mit NIBE oder myUplink zu tun.

![Übersicht mit simulierten Werten](docs/uebersicht.png)

## Kurz erklärt (ohne Fachwissen)

**Was macht das?** Eine Wärmepumpe springt nicht bei jedem kleinen Wärmebedarf an. Sie sammelt den Bedarf erst, ähnlich wie in einem Sparschwein. Ist genug zusammengekommen, startet sie. Diese Software stellt ein, wie viel sie sammelt: bei mildem Wetter mehr, bei Kälte weniger.

**Warum?** Jeder Start belastet die Wärmepumpe. Weniger und dafür längere Läufe schonen sie und sparen oft Strom.

**Was sehe ich?** Das Dashboard hat drei Ansichten:

- **Übersicht** für alle im Haus: eine Ampel mit ein paar einfachen Sätzen, der Schalter für die Automatik, eine Pause und eine Tabelle „Wie gut läuft sie?“ mit Richtwerten von Fachleuten.
- **Details** für Fachleute: alle Messwerte, Regler und Auswertungen.
- **Verlauf:** Grafiken für heute und die letzten Monate.

**Was muss ich tun?** Meistens nichts. Bei 🟡 oder 🔴 steht in der Übersicht, was los ist. Die Wärmepumpe heizt in jedem Fall weiter, auch wenn die Automatik aus ist.

### Richtwerte in der Übersicht

| Wert | Richtwert | Quelle |
|---|---|---|
| Kaltstarts pro Tag | bis 12 | Herstellerangaben |
| Kaltstarts pro Jahr (hochgerechnet) | unter 5.500 | Fraunhofer ISE: 9 von 10 Anlagen liegen darunter |
| Laufzeit pro Kaltstart | unter 10 Minuten immer ❗ (schadet nachweislich). Bei Kälte unter 1,5 Stunden ❗, ab 2 Stunden ✅. Bei mildem Wetter dazwischen nur ⚠️, weil kurze Läufe dann kaum vermeidbar sind | 10 Minuten: EA Technology, BWP. 1,5 und 2 Stunden: eigene Vorgabe, einstellbar |
| Abtauungen pro Tag | nur zur Information, hängt vom Wetter ab | |
| Längste Abtauung | unter 8 Minuten (die F2040 bricht nach 8:20 ab) | NIBE |
| Abtauungen über +7 °C | keine | |
| Raumtemperatur | etwa 20 °C, jedes Grad mehr kostet rund 6 % Heizenergie | Umweltbundesamt |
| Heizkurve | Raum im 7-Tage-Mittel ± 0,5 °C um deinen Wunschwert | |
| Arbeitszahl | nur Vergleich mit früheren Monaten **bei gleicher Außentemperatur**: bis −5 % ✅, bis −15 % ⚠️, darüber ❗ | eigene Vorgabe |
| Abstand zum Heizstab | knappster Wert des Tages mindestens 300 GM, unter 100 GM ❗ | NIBE: Heizstab startet 700 GM unter dem Startwert |
| Spreizung beim Heizen | 5 bis 7 K bei Fußbodenheizung | BWP, VdZ |
| Durchfluss beim Heizen | mindestens 6,7 l/min (400 l/h) | NIBE, Installateurhandbuch VVM 320 |
| Warmwasser oben (BT7) | mindestens 38 °C (einstellbar) | |
| Legionellenschutz | spätestens alle 14 Tage (einstellbar) | |
| Heizstab | 0 Stunden | |

Als Orientierung, nicht als Bewertung: Die Arbeitszahl liegt im Jahresmittel bei 3,4 (Luft/Wasser) und 4,3 (Erdwärme), beides Fraunhofer ISE, Feldtest 2025. Für Grundwasser nennt die Fachpresse 4,5 bis 5,0. Ein einzelner Wintertag liegt immer darunter, deshalb vergleicht die Integration einen Tag nicht mit dem Jahresmittel.

**Kaltstart und Warmstart:** Ein Kaltstart heißt, der Verdichter stand still und springt neu an. Ein Warmstart kommt direkt nach einer Abtauung oder beim Wechsel zwischen Warmwasser und Heizen. Die Wärmepumpe zählt beides als Start, aber nur der Kaltstart beginnt einen neuen Lauf. Deshalb rechnet die Laufzeit pro Start nur mit Kaltstarts, und die Statistiken zeigen Kalt- und Warmstarts sowie die Abtauungen getrennt. Die Art der Starts aus dem Recorder wird beim ersten Start nachträglich bestimmt.

Die Richtwerte für die Laufzeit stellst du unter *Konfigurieren → Dashboard und Richtwerte* ein.

Die Art deiner Wärmepumpe wählst du unter *Konfigurieren → Quellen, Auswertung und Wetterprognose*. Eine etwas wärmere Wohnung zeigt die Tabelle an, sie färbt die Ampel aber erst bei einer deutlichen Abweichung, denn das ist Geschmackssache.

Alle Richtwerte gelten für typische Häuser. Dein Haus kann davon abweichen, ohne dass etwas falsch ist.

## Installieren

**Du brauchst:** Home Assistant ab 2026.10, die myUplink-Integration und myUplink Premium (ohne Premium kann niemand Werte schreiben).

**Über den Marketplace (ab Home Assistant 2026.11)**

1. Klicke oben auf den Knopf zum Öffnen des Repositorys. Oder von Hand: *Einstellungen → Marketplace → Über Link hinzufügen*, diese Adresse eintragen und als Typ „Integration“ wählen:
   `https://github.com/fubu2k/nibe-vvm320-startwert-automation`
2. Für ein Repository per Link verlangt Home Assistant einmalig eine Verbindung zu GitHub.
3. „NIBE Startwert-Automatik“ installieren und Home Assistant neu starten.

Updates zeigt Home Assistant danach von selbst an.

**Mit HACS (Home Assistant 2026.10):** *HACS → drei Punkte → Benutzerdefinierte Repositories*, dieselbe Adresse, Typ „Integration“.

**Von Hand:** Den Ordner `custom_components/nibe_gm` nach `/config/custom_components/nibe_gm` kopieren und Home Assistant neu starten.

## Einrichten

1. Schalte die Entitäten der Wärmepumpe in myUplink ein ([Liste](#entitäten-in-myuplink-einschalten)).
2. *Einstellungen → Geräte & Dienste → Integration hinzufügen → NIBE Startwert-Automatik*.
3. Die Entitäten sind schon eingetragen. Die Integration erkennt sie an der myUplink-Parameternummer, deshalb sind Sprache und eigene Namen egal. Was noch deaktiviert ist, steht als Liste im Formular.
4. Prüfe Stufen und Schwellen. **Schreib dir deinen aktuellen Startwert auf**, er steht im Formular.
5. Nach der Einrichtung ist die Automatik **aus**. Sieh dir „Zielwert“ an und schalte erst dann **GM-Automatik** ein.

### Entitäten in myUplink einschalten

myUplink legt sehr viele Entitäten an, die meisten sind aus. Diese brauchst du:

| Wofür | Name (meistens so) |
|---|---|
| Startwert Verdichter (Zahl) | `…start_compressor` |
| Heizungsstopp (Zahl) | `…stop_heating` |
| Außentemperatur jetzt | `…outdoor_temperature` |
| Außentemperatur, NIBE-Durchschnitt (BT1) | `…average_outdoor_temp_bt1` |
| Verbindung | `…konnektivitat` (binary_sensor) |
| Priorität (was macht die Anlage gerade) | `…priority` |
| Status Verdichter | `…status_compressor_eb101` |
| Abtauung | `…defrosting_eb101_ep14` |
| Vorlauf (BT2) | `…supply_line_bt2` |
| Berechneter Vorlauf, Heizkreis 1 | `…calculated_supply_climate_system_1` |
| *Freiwillig, für Dashboard und Auswertung:* Gradminuten | `…degree_minutes` |
| *Freiwillig:* Verdichterfrequenz jetzt und gewünscht | `…current_compressor_frequency_eb101`, `…requested_compressor_freq_eb101` |
| *Freiwillig:* Anzahl Starts | `…number_of_starts` |

So geht es: *Einstellungen → Geräte & Dienste → myUplink → Entitäten*, Filter „Deaktivierte Entitäten anzeigen“ einschalten, Entität öffnen, Zahnrad, **Aktiviert** einschalten. Nach etwa einer Minute ist sie da. Die Namen können bei dir etwas anders sein.

## Umstieg von Automation oder Blueprint

Früher gab es hier einen Blueprint. Die Integration ersetzt ihn, er wird nicht mehr gepflegt. Eine vorhandene Automation läuft weiter, bis du sie ausschaltest. Die alten Dateien liegen noch im [Stand v.1.0.0](https://github.com/fubu2k/nibe-vvm320-startwert-automation/tree/v.1.0.0).


1. Schalte die alte Automation **aus**, bevor du die GM-Automatik einschaltest. Sonst schreiben beide. Läuft noch eine aktive Automation, die den Startwert verwendet, meldet das die Integration unter *Reparaturen*.
2. Die Einrichtung übernimmt die Werte deiner laufenden Automation (Blueprint oder die handgeschriebene Vorlage): Stufen, Schwellen, Puffer, Prüfzeiten, Sperrzeit, Wartezeit, die Grenzen für Außen- und Vorlauf-Prüfung und den Stand des Zählers für Schreibzugriffe. Im Formular steht, aus welcher Automation sie stammen. Was sich nicht sicher lesen lässt, bleibt beim Standardwert.
3. Eine gerade laufende Sperre wird nicht übernommen, nur ihre Länge. Hat die alte Automation gerade erst geschrieben, warte 11 Stunden mit dem Einschalten.
4. Deine Benachrichtigung trägst du unter *Konfigurieren → Benachrichtigung* ein. Die Variablen `nachricht_titel` und `nachricht_text` gibt es weiterhin.
5. Läuft alles ein paar Tage gut, kannst du Automation, Hilfs-Paket und altes Dashboard löschen.

## Dashboard

Das Dashboard hat drei Ansichten:

- **Übersicht:** Ampel, einfache Sätze, Richtwerte. Für alle im Haus.
- **Details:** alle Kacheln, Regler, Abstand zum Heizstab, Auswertung je Startwert, Kalt- und Warmstarts, Abtauungen mit Dauer und Abstand, Warmwasser, Effizienz über Monate, Heizkurve, Änderungsprotokoll und Sicherheit.
- **Verlauf:** Heute (24 und 48 Stunden) und Langzeit (30 Tage und 12 Monate). Dazu gehören Vorlauf Ist und Soll mit Rücklauf übereinander, Verdichterfrequenz Ist und Soll, Ø und Maximum der Frequenz, Starts nach Art, Abtauungen, Laufzeit pro Kaltstart, Warmwasser, Strom und Außentemperatur.

![Ansicht Details mit simulierten Werten](docs/dashboard.png)

„NIBE Wärmepumpe“ erscheint von selbst in der Seitenleiste. Karten für Entitäten, die du nicht ausgewählt hast, fehlen einfach. Benennst du eine Entität um, stimmt das Dashboard trotzdem.

Es lässt sich nicht direkt bearbeiten. Willst du es anpassen, führe unter *Entwicklerwerkzeuge → Aktionen* die Aktion `nibe_gm.get_dashboard` aus und füge das Ergebnis in ein eigenes Dashboard ein. Ausblenden kannst du es unter *Konfigurieren → Dashboard und Richtwerte*.

## Prüfzeiten und Sperrzeit im Dashboard

Die vier Prüfzeiten (2 Prüfungen, je eine Wiederholung) und die Sperrzeit stellst du in den Details unter „Prüfzeiten und Sperrzeit“ ein.

**Warum so selten schreiben?** Den Startwert speichert die Wärmepumpe dauerhaft in einem Speicherbaustein (EEPROM). Solche Bausteine halten nur eine begrenzte Zahl von Schreibvorgängen aus. NIBE nennt keine Zahl, bei üblichen Bausteinen sind es grob 100.000. Ist der Baustein verbraucht, muss meist die Steuerplatine getauscht werden. Die Sperrzeit begrenzt die Änderungen auf höchstens zwei am Tag, gut 700 im Jahr. Tippe auf eine Zeit, um sie zu ändern. Die neue Zeit gilt sofort, ohne Neustart.

Die Integration prüft genau wie die Automation: nur in der Heizzeit, nicht bei Warmwasser, Abtauung oder Verdichterstart, Vorlauf höchstens 5 K vom Soll, 6-h-Mittel höchstens 6 K vom NIBE-Mittel, höchstens eine Stufe pro Änderung und erst nach Ablauf der Sperrzeit. Bewährt sind Prüfungen um 00:00 und 12:00, je eine Stunde später wiederholt, und 11 Stunden Sperre. Die Sperrzeit sollte etwas kürzer sein als der Abstand der beiden Prüfungen, sonst entfällt jede zweite Änderung.

## Temperaturzonen per Schieberegler

Im Dashboard stellst du die drei Startwerte, die beiden Grenzen und den Puffer mit Schiebereglern ein. Die Kachel **Zielwert** zeigt sofort, was dabei herauskommt.

- Ein Regler schreibt **nie direkt** in die Wärmepumpe. Die Änderung wirkt bei der nächsten Prüfung oder über „Jetzt prüfen“, und auch dann nur nach Ablauf der Sperrzeit.
- Änderst du den Startwert der Zone, die gerade gilt, kostet das einen Schreibzugriff. Probiere also ruhig am Regler, aber nicht jeden Tag an der Wärmepumpe.
- Die Regler begrenzen sich gegenseitig. „Mild“ kann zum Beispiel nie über „Übergang“ liegen.
- Regler und Formular (*Konfigurieren → Stufen und Schwellen*) zeigen immer dieselben Werte.

## Auswertung je Startwert

Die Tabelle im Dashboard zeigt je Startwert: Starts pro Tag, Laufzeit pro Start, mittlere Außentemperatur und die ausgewerteten Tage. Beim ersten Start liest die Integration bis zu 10 Tage aus dem Recorder ein, soweit sie dort noch vorhanden sind.

- Gezählt werden nur **Kaltstarts im Heizbetrieb** und nur in der Heizzeit. Starts für Warmwasser, nach einer Abtauung oder bei einem Wechsel bleiben draußen, denn darauf hat der Startwert keinen Einfluss.
- **Vergleiche nur die untere Tabelle.** In der oberen läuft −150 immer bei Kälte und −300 immer bei Milde, der Unterschied kommt also auch vom Wetter. Unten stehen nur Startwerte, die im selben Temperaturbereich (3 Grad breit) je mindestens einen Tag gelaufen sind.
- Damit unten etwas erscheint, muss derselbe Bereich mit zwei Startwerten laufen. Verschiebe dafür zum Beispiel eine Grenze für ein bis zwei Wochen.
- „Auswertung zurücksetzen“ findest du auf der Geräteseite der Integration.

### Strom, Arbeitszahl, Raum und Heizstab (freiwillig)

Unter *Konfigurieren → Quellen, Auswertung und Wetterprognose* trägst du weitere Quellen ein. Die Integration schlägt passende Entitäten deiner Wärmepumpe vor.

| Quelle | Wofür | Beispiel |
|---|---|---|
| Stromverbrauch | kWh pro Tag je Startwert | ein Zähler in kWh (besser) oder die Leistung in kW |
| Heizleistung | Arbeitszahl (AZ) = Wärme durch Strom | „Heat capacity (EB101)“ |
| Zusatzheizung | Minuten und kWh des Heizstabs pro Tag | „Power internal add. heat“ |
| Raumtemperatur | Komfortkontrolle und Heizkurven-Hinweis | „Room temperature (BT50)“ oder ein eigener Fühler |
| Warmwasser laden und oben | Warmwasser-Auswertung und Warnung | „Hot water charging (BT6)“, „Hot water top (BT7)“ |
| Legionellenschutz | Temperatur der periodischen Erhöhung | „Stop temp. per. increase“ |
| Alarm, Anzahl Alarme | Schreibschutz, Anzeige und Push | „Alarm“, „Alarms“ |
| Sperrzeit des Netzbetreibers | Schreibschutz | eigene Entität |

Mit Gradminuten zeigt die Tabelle zusätzlich den tiefsten Wert je Startwert. Kommt eine Quelle dazu, rechnet die Integration die letzten 10 Tage aus dem Recorder neu durch.

**So liest du die Werte**

- Gut ist ein Startwert, der **weniger Strom** braucht, die **Arbeitszahl hält oder steigert**, die **Raumtemperatur hält** und den **Heizstab bei null** lässt. Weniger Starts allein reichen nicht.
- Die Arbeitszahl ist grob: Der Strom enthält Lüftung und Steuerung, die Heizleistung ist ein Schätzwert der Wärmepumpe. Zum Vergleichen der Startwerte untereinander taugt sie trotzdem.
- Der Strom enthält auch Warmwasser. Im fairen Vergleich gleicht sich das über mehrere Tage aus.

## Überwachung

### Schreibschutz

Die Automatik schreibt nichts, solange

- die Wärmepumpe einen **Alarm** meldet,
- seit über **30 Minuten** keine neuen Messwerte kommen, obwohl myUplink „verbunden“ meldet,
- der **Netzbetreiber sperrt** (nur mit eigener Sperr-Entität, siehe unten).

Der Zielwert bleibt dabei sichtbar. Die Ampel in der Übersicht zeigt den Grund.

### Push-Meldungen

Unter *Konfigurieren → Überwachung und Push-Meldungen* wählst du aus. Gesendet wird über die Aktionen unter *Benachrichtigung*, jede Meldung einmal pro Ereignis.

| Meldung | Wann |
|---|---|
| Alarm der Wärmepumpe | Alarm länger als 5 Minuten aktiv, dazu eine Meldung, wenn er endet |
| Keine neuen Messwerte | eine Stunde lang nichts Neues |
| Heizstab läuft | Heizstab 15 Minuten aktiv, aber nicht beim Warmwasser (Legionellenschutz) |
| Heizstab kurz vor dem Einsatz | Gradminuten 10 Minuten lang weniger als 100 GM über dem Einsatzpunkt |
| Warmwasser zu kalt | oben im Speicher (BT7) 2 Stunden unter dem Mindestwert |
| Auffällige Abtauung | Abtauung über +7 °C oder bis an die Zeitgrenze, höchstens alle 6 Stunden |

Hast du schon eine eigene Automation „Warmwasser zu kalt“, schalte eine der beiden ab, sonst kommt die Meldung doppelt.

### Abstand zum Heizstab

Der Heizstab springt ein, wenn die Gradminuten um die Startdifferenz (NIBE-Standard 700 GM, Menü 4.9.3) unter den Startwert des Verdichters fallen. Die Integration zeigt den Einsatzpunkt, den Abstand jetzt und den knappsten Abstand des Tages. Liegt der knappste Abstand unter 300 GM, solltest du den kalten Startwert nicht weiter absenken. Stell die Startdifferenz in den Optionen ein, wenn du sie an der Wärmepumpe geändert hast.

### Warmwasser

Mit den Fühlern BT6 (laden) und BT7 (oben) zeigt die Integration Ladungen, Laufzeit und Strom fürs Warmwasser pro Tag, den Anteil am Strom und wann der Speicher zuletzt die Legionellen-Temperatur erreicht hat. Die Temperatur liest sie aus „Stopptemperatur periodische Erhöhung“, sonst gilt der Wert aus den Optionen.

### Effizienz über Monate

- **Strom pro Heizgradtag:** Heizgradtage messen, wie kalt ein Monat war (20 °C innen, Heizgrenze 15 °C, VDI 3807). Teilt man den Strom dadurch, werden Monate mit anderem Wetter vergleichbar. Gezählt werden nur vollständige Tage.
- **Arbeitszahl je Monat** getrennt nach Heizen und Warmwasser, dazu eine Tabelle je Außentemperatur (3 Grad breit). Das ist eine **Schätzung, für Trends**: Der Strom enthält Lüftung und Steuerung, die Heizleistung ist ein Schätzwert der Wärmepumpe. Bewertet wird nur der laufende Monat gegen frühere Monate im selben Temperaturbereich.
- Beim ersten Start füllt die Integration die Tabellen mit den letzten 10 Tagen aus dem Recorder. Danach hebt sie Tage bis gut ein Jahr und Monate zwei Jahre lang auf.

### Heizkurve

Mit Raumtemperatur vergleicht die Integration das 7-Tage-Mittel mit deinem Wunschwert. Ist es ein halbes Grad oder mehr zu warm, steht dort „um 1 senken prüfen“, bei zu kalt „um 1 anheben prüfen“ (Menü 1.30.1). Die Integration ändert die Heizkurve nie selbst.

### Änderungsprotokoll

Die letzten 100 Schreibvorgänge mit Zeit, altem und neuem Startwert, Außentemperatur, ob die Prognose entschieden hat, und dem Ergebnis. In den Details stehen die letzten 30.

### Sperrzeit des Netzbetreibers

myUplink liefert Werte, die nach EVU-Sperre aussehen (zum Beispiel „Blocked compressors“), ihre Bedeutung ist aber nicht dokumentiert. Deshalb erkennt die Integration die Sperre **nicht von selbst**. Hast du ein Signal dafür, etwa einen Kontakt am Rundsteuerempfänger als `binary_sensor`, trag es unter *Quellen* als „Sperrzeit des Netzbetreibers“ ein.

### Bewusst weggelassen

Druck- und Kältekreiswerte als Rohzahlen, Smart Price Adaption und Geräuschmessung. Rohwerte ohne Bezug helfen beim Einstellen nicht, und die anderen beiden haben mit dem Startwert nichts zu tun.

## Pause

Wähle 1, 3, 7, 14 oder 30 Tage. Bis zum Ablaufdatum schreibt die Automatik nichts, danach läuft sie von selbst weiter. „Keine Pause“ beendet sie sofort. Die Pause übersteht einen Neustart.

## Wetterprognose (freiwillig)

1. *Konfigurieren → Quellen, Auswertung und Wetterprognose*: eine Wetter-Entität mit stündlicher Prognose auswählen, zum Beispiel vom DWD.
2. Im Dashboard **Prognose nutzen** einschalten. Nach der Auswahl ist der Schalter zuerst aus.

So rechnet sie: Aus der Prognose zählt nur die **angekündigte Änderung** der nächsten 12 Stunden (6 bis 24 einstellbar). Sie wird auf deinen eigenen Außenfühler übertragen. Misst die Wetterstation immer 1 Grad weniger als dein Fühler, stört das also nicht.

- Es entscheidet der kältere Wert: 6-Stunden-Mittel oder Prognose. Die Prognose kann eine kältere Zone nur vorziehen, nie hinauszögern.
- Höchstens eine Stufe pro Änderung, Sperrzeit und alle Prüfungen gelten weiter.
- Fehlt die Prognose oder ist sie älter als 3 Stunden, entscheidet das 6-Stunden-Mittel allein.
- „Es entscheidet“ zeigt, welcher Wert gerade gilt. In der Meldung steht es auch.

## So arbeitet die Integration

Sie schaut auf den Durchschnitt der Außentemperatur der letzten 6 Stunden:

| Außentemperatur (6-Stunden-Durchschnitt) | Startwert (Standard) |
|---|---|
| über 5 °C | −300 |
| 2 bis 5 °C | −220 |
| unter 2 °C | −150 |

**Diese Sicherheiten sind eingebaut:**

- Sie läuft **nur in der Heizzeit**. Ist es wärmer als der „Heizungsstopp“ der Wärmepumpe, tut sie nichts.
- Ein **Puffer** an den Grenzen (0,75 Grad) verhindert Hin und Her. Pro Änderung geht es höchstens **eine Stufe** weiter.
- Sie schreibt **nur, wenn sich etwas ändern muss**. Zwischen zwei Schreibvorgängen liegen mindestens 11 Stunden, jeder wird gezählt.
- Sie schreibt **nie** bei Warmwasser, beim Abtauen oder wenn der Verdichter gerade startet, und nicht, wenn die Wärmepumpe nicht erreichbar ist oder Messwerte unplausibel sind.
- Nach dem Schreiben wartet sie, bis die Wärmepumpe den neuen Wert bestätigt.
- Den laufenden Gradminuten-Wert fasst sie **nie** an.

> **Achtung beim ersten Start:** Passt dein aktueller Startwert zu keiner der drei Stufen, schreibt die Automatik bei der ersten Prüfung sofort die passende Stufe.

Außerdem:

- Die Sperrzeit wird **vor** dem Schreiben gespeichert. Auch ein Absturz führt nicht zu einem zweiten Schreibbefehl.
- Der 6-Stunden-Mittelwert braucht mindestens **3 Stunden echte Messwerte**. Nach einem längeren Ausfall wird nichts geschrieben.
- Geschrieben wird nur, was die Zahl-Entität der Wärmepumpe laut Minimum und Maximum erlaubt.
- „Jetzt prüfen“ durchläuft **alle** Prüfungen, anders als „Aktionen ausführen“ bei einer Automation.
- Nach zwei Fehlern in Folge schaltet sich die Automatik ab und meldet das zusätzlich unter *Reparaturen*.

Der Sensor **Status** zeigt, was ein Schreiben gerade verhindert, zum Beispiel „Macht gerade Warmwasser, versucht es später“ oder „Wartet bis zur nächsten erlaubten Änderung“.

**Gut zu wissen**

- Mittelwerte, Laufzeiten und Starts liest die Integration beim ersten Start aus dem Recorder. Auch die **Art** der Starts (kalt, nach Abtauung, Wechsel) bestimmt sie dabei nachträglich.
- „Ø pro Tag“ und „Kaltstarts pro Jahr“ erscheinen, sobald Werte für mindestens einen Tag vorliegen.
- „Gradminuten Langzeit“ hebt die Gradminuten dauerhaft auf. Der Sensor von myUplink kann das nicht.

## Netzwerk und Sicherheit

Die Integration öffnet keine eigenen Verbindungen und kennt keine Zugangsdaten. Sie liest Zustände in Home Assistant, ruft `number.set_value` auf und schickt Push-Meldungen nur über die Aktionen, die du selbst einträgst. Mit der Cloud spricht nur myUplink. Zusätzliche Firewall-Regeln brauchst du nicht.

## Zurückstellen und Entfernen

1. Schalte die **GM-Automatik** aus.
2. Stelle den Startwert (Menü 4.9.3) auf den Wert, den du dir vorher aufgeschrieben hast. Das geht am Display oder in der Zahl-Entität.
3. Zum Entfernen löschst du die Integration unter *Geräte & Dienste* und danach im Marketplace.

## Hilfe und Lizenz

Fehler und Wünsche bitte als [Issue](https://github.com/fubu2k/nibe-vvm320-startwert-automation/issues) melden. Die Diagnosedaten der Integration (*Geräte & Dienste → NIBE Startwert-Automatik → Diagnose herunterladen*) helfen dabei. Was sich geändert hat, steht im [CHANGELOG](CHANGELOG.md).

Der Code steht unter der [MIT-Lizenz](LICENSE). Bitte lies auch den [Haftungsausschluss](DISCLAIMER.md).
