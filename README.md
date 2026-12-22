# NIBE Wärmepumpe: Startwert automatisch an die Außentemperatur anpassen

> ⚠️ **Nutzung auf eigene Verantwortung.** Dieses Projekt ändert einen Wert in deiner Wärmepumpe. Die Standardwerte kommen von **einer** Anlage (VVM 320 E mit Außeneinheit F2040). Sie sind **nicht** für jedes Haus richtig. Es gibt **keine Garantie und keine Haftung** (siehe [LICENSE](LICENSE)). Dieses Projekt hat nichts mit NIBE zu tun.

Es gibt zwei Wege. Nimm **einen** davon, nie beide gleichzeitig:

| Weg | Für wen |
|---|---|
| **[Integration](#integration-empfohlen)** (empfohlen) | Alles über die Oberfläche, ohne YAML und ohne Hilfs-Entitäten. Das Dashboard ist dabei. |
| **[Blueprint](#blueprint)** | Du willst die Automation selbst sehen und umbauen. |

Beide rechnen mit derselben Formel und denselben Standardwerten.

---

# Kurz erklärt (ohne Fachwissen)

**Was macht das?** Eine Wärmepumpe springt nicht bei jedem kleinen Wärmebedarf an. Sie sammelt den Bedarf erst, ähnlich wie in einem Sparschwein. Ist genug zusammengekommen, startet sie. Diese Software stellt ein, wie viel sie sammelt: bei mildem Wetter mehr, bei Kälte weniger.

**Warum?** Jeder Start belastet die Wärmepumpe. Weniger und dafür längere Läufe schonen sie und sparen oft Strom.

**Was sehe ich?** Das Dashboard hat zwei Ansichten:

- **Übersicht** für alle im Haus: eine Ampel mit ein paar einfachen Sätzen, der Schalter für die Automatik, eine Pause und eine Tabelle „Wie gut läuft sie?“ mit Richtwerten von Fachleuten.
- **Details** für Fachleute: alle Messwerte, Regler und Auswertungen.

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

---

# Integration (empfohlen)

**Du brauchst:** Home Assistant ab 2026.10, die myUplink-Integration und myUplink Premium (ohne Premium kann niemand Werte schreiben).

## Installieren

**Mit HACS:** *HACS → drei Punkte → Benutzerdefinierte Repositories*, diese Repository-Adresse eintragen, Typ „Integration“. Danach herunterladen und Home Assistant neu starten.

**Von Hand:** Den Ordner `custom_components/nibe_gm` nach `/config/custom_components/nibe_gm` kopieren und Home Assistant neu starten.

## Einrichten

1. Schalte die Entitäten der Wärmepumpe in myUplink ein ([Liste](#3-schritt-1-entitäten-der-wärmepumpe-einschalten)).
2. *Einstellungen → Geräte & Dienste → Integration hinzufügen → NIBE Startwert-Automatik*.
3. Die Entitäten sind schon eingetragen. Die Integration erkennt sie an der myUplink-Parameternummer, deshalb sind Sprache und eigene Namen egal. Was noch deaktiviert ist, steht als Liste im Formular.
4. Prüfe Stufen und Schwellen. **Schreib dir deinen aktuellen Startwert auf**, er steht im Formular.
5. Nach der Einrichtung ist die Automatik **aus**. Sieh dir „Zielwert“ an und schalte erst dann **GM-Automatik** ein.

## Umstieg vom Blueprint

1. Schalte die alte Automation **aus**, bevor du die GM-Automatik einschaltest. Sonst schreiben beide. Läuft noch eine aktive Automation, die den Startwert verwendet, meldet das die Integration unter *Reparaturen*.
2. Die Einrichtung übernimmt die Werte deiner laufenden Automation (Blueprint oder die handgeschriebene Vorlage): Stufen, Schwellen, Puffer, Prüfzeiten, Sperrzeit, Wartezeit, die Grenzen für Außen- und Vorlauf-Prüfung und den Stand des Zählers für Schreibzugriffe. Im Formular steht, aus welcher Automation sie stammen. Was sich nicht sicher lesen lässt, bleibt beim Standardwert.
3. Die alte Sperrzeit wird nicht übernommen. Hat die alte Automation gerade erst geschrieben, warte 11 Stunden mit dem Einschalten.
4. Deine Benachrichtigung trägst du unter *Konfigurieren → Benachrichtigung* ein. Die Variablen `nachricht_titel` und `nachricht_text` gibt es weiterhin.
5. Läuft alles ein paar Tage gut, kannst du Automation, Hilfs-Paket und altes Dashboard löschen.

## Dashboard

Das Dashboard hat drei Ansichten:

- **Übersicht:** Ampel, einfache Sätze, Richtwerte. Für alle im Haus.
- **Details:** alle Kacheln, Regler, Abstand zum Heizstab, Auswertung je Startwert, Kalt- und Warmstarts, Abtauungen mit Dauer und Abstand, Warmwasser, Effizienz über Monate, Heizkurve, Änderungsprotokoll und Sicherheit.
- **Verlauf:** Heute (24 und 48 Stunden) und Langzeit (30 Tage und 12 Monate). Dazu gehören Vorlauf Ist und Soll mit Rücklauf übereinander, Verdichterfrequenz Ist und Soll, Ø und Maximum der Frequenz, Starts nach Art, Abtauungen, Laufzeit pro Kaltstart, Warmwasser, Strom und Außentemperatur.

![Dashboard mit simulierten Werten](docs/dashboard.png)

„NIBE Wärmepumpe“ erscheint von selbst in der Seitenleiste. Karten für Entitäten, die du nicht ausgewählt hast, fehlen einfach. Benennst du eine Entität um, stimmt das Dashboard trotzdem.

Es lässt sich nicht direkt bearbeiten. Willst du es anpassen, führe unter *Entwicklerwerkzeuge → Aktionen* die Aktion `nibe_gm.get_dashboard` aus und füge das Ergebnis in ein eigenes Dashboard ein. Ausblenden kannst du es unter *Konfigurieren → Dashboard*.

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

Regeln und Sicherheiten sind die des Blueprints ([Abschnitt 1](#1-was-macht-die-automation)). Dazu kommt:

- Die Sperrzeit wird **vor** dem Schreiben gespeichert. Auch ein Absturz führt nicht zu einem zweiten Schreibbefehl.
- Der 6-Stunden-Mittelwert braucht mindestens **3 Stunden echte Messwerte**. Nach einem längeren Ausfall wird nichts geschrieben.
- Geschrieben wird nur, was die Zahl-Entität der Wärmepumpe laut Minimum und Maximum erlaubt.
- „Jetzt prüfen“ durchläuft **alle** Prüfungen, anders als „Aktionen ausführen“ bei einer Automation.
- Nach zwei Fehlern in Folge schaltet sich die Automatik ab und meldet das zusätzlich unter *Reparaturen*.

Der Sensor **Status** zeigt, was ein Schreiben gerade verhindert, zum Beispiel „Wartet: Warmwasser“ oder „Sperrzeit läuft“.

**Gut zu wissen**

- Mittelwerte, Laufzeiten und Starts liest die Integration beim ersten Start aus dem Recorder. Die **Art** der Starts (kalt, nach Abtauung, Wechsel) zählt sie erst ab der Einrichtung.
- „Ø pro Tag“ und „Kaltstarts pro Jahr“ erscheinen, sobald Werte für mindestens einen Tag vorliegen.
- „Gradminuten Langzeit“ hebt die Gradminuten dauerhaft auf. Der Sensor von myUplink kann das nicht.

## Netzwerk und Sicherheit

Die Integration öffnet keine eigenen Verbindungen und kennt keine Zugangsdaten. Sie liest Zustände in Home Assistant, ruft `number.set_value` auf und schickt Push-Meldungen nur über die Aktionen, die du selbst einträgst. Mit der Cloud spricht nur myUplink. Zusätzliche Firewall-Regeln brauchst du nicht.

---

# Blueprint

[![Blueprint in Home Assistant importieren](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ffubu2k%2Fnibe-vvm320-startwert-automation%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fnibe_gm%2Fstartwert_verdichter.yaml)

> ⚠️ **Nutzung auf eigene Verantwortung.** Diese Automation ändert einen Wert in deiner Wärmepumpe. Die Standardwerte kommen von **einer** Anlage (VVM 320 E mit Außeneinheit F2040). Sie sind **nicht** für jedes Haus richtig. Es gibt **keine Garantie und keine Haftung**. Lies Abschnitt 0 und die Datei [LICENSE](LICENSE). Dieses Projekt hat nichts mit NIBE zu tun.

**Das ist im Repository:**

| Datei | Wofür |
|---|---|
| `blueprints/automation/nibe_gm/startwert_verdichter.yaml` | Die Automation (Blueprint) |
| `custom_components/nibe_gm/` | Die Integration (ersetzt die drei YAML-Dateien) |
| `packages/nibe_gm.yaml` | Die Hilfs-Entitäten, die die Automation braucht |
| `dashboard/nibe_waermepumpe_dashboard.yaml` | Ein Dashboard mit An/Aus-Schalter |
| `LICENSE` | Lizenz und Haftungsausschluss |

---

## 0. Bitte zuerst lesen

Die Automation **schreibt einen Wert in deine Wärmepumpe**. Es ist der Wert „Start Verdichter“ (Menü 4.9.3). Du machst das auf eigenes Risiko.

- Ich habe die Automation nur an **einer** Anlage getestet: NIBE VVM 320 E mit Außeneinheit F2040 und Fußbodenheizung.
- Die Standardwerte sind **kein Tipp für alle**. Prüfe, ob sie zu deinem Haus passen. Frag im Zweifel deinen Installateur.
- **Schreibe dir deinen aktuellen Startwert auf.** Dann kannst du ihn jederzeit von Hand zurückstellen.
- Schau in den ersten Tagen oft nach, was passiert.
- Ich hafte **nicht** für Schäden an der Anlage, für verlorene Garantie, für höhere Kosten oder für weniger Komfort (siehe [LICENSE](LICENSE)). Du bist selbst dafür verantwortlich, alles zu prüfen und im Blick zu behalten.
- Die Automation schreibt nur selten in die Wärmepumpe. Das ist eine Vorsichtsmaßnahme. NIBE sagt nicht öffentlich, wie oft man diesen Speicher beschreiben darf.
- Dieses Projekt ist **kein Produkt von NIBE**. NIBE hat es nicht geprüft.

## 1. Was macht die Automation?

**Das Problem:** Wenn es draußen mild ist, schaltet sich der Verdichter der Wärmepumpe oft an und aus. Das nennt man „Takten“. Das ist nicht gut.

**Die Idee:** Der Wert „Start Verdichter“ sagt, wie weit der Gradminuten-Wert fallen muss, bis der Verdichter startet. Ist es mild, darf der Wert weiter ins Minus gehen. So startet der Verdichter seltener.

Die Automation stellt diesen Wert **in 3 Stufen** ein. Sie schaut dafür auf die Außentemperatur der letzten 6 Stunden (Durchschnitt):

| Außentemperatur (6-Stunden-Durchschnitt) | Startwert (Standard) |
|---|---|
| über 5 °C | −300 |
| 2 bis 5 °C | −220 |
| unter 2 °C | −150 |

**Wann schaut sie nach?** Zweimal am Tag: um 00:00 und um 12:00 Uhr. Ging es zu diesen Zeiten nicht (zum Beispiel wegen Warmwasser), versucht sie es eine Stunde später noch einmal.

**Diese Sicherheiten sind eingebaut:**

- Sie läuft **nur in der Heizzeit**. Ist es wärmer als der „Heizungsstopp“ der Wärmepumpe, tut sie nichts.
- Sie hat einen kleinen **Puffer** an den Grenzen (Hysterese, 0,75 Grad). So springt der Wert nicht hin und her.
- Sie ändert den Wert **nur um eine Stufe** auf einmal.
- Sie schreibt **nur, wenn sich wirklich etwas ändern muss**. Zwischen zwei Schreibvorgängen vergehen mindestens 11 Stunden. Jeder Schreibvorgang wird gezählt.
- Sie schreibt **nie** bei Warmwasser, beim Abtauen oder wenn der Verdichter gerade startet.
- Sie schreibt **nichts**, wenn die Wärmepumpe nicht erreichbar ist oder die Messwerte komisch aussehen.
- Nach dem Schreiben wartet sie, bis die Wärmepumpe den neuen Wert bestätigt.
- Klappt das **zweimal hintereinander nicht**, schaltet sich die Automation selbst aus und meldet sich bei dir.
- Den laufenden Gradminuten-Wert fasst sie **nie** an.

> **Achtung beim ersten Start:** Passt dein aktueller Startwert zu keiner der drei Stufen, schreibt die Automation sofort die passende Stufe.

## 2. Was du brauchst

- Home Assistant **2024.10 oder neuer**
- Die NIBE-Wärmepumpe ist über die **myUplink-Integration** in Home Assistant eingebunden
- **myUplink Premium** (ohne Premium kannst du keine Werte schreiben)
- Eine Benachrichtigung auf dein Handy (empfohlen, damit du Änderungen und Fehler siehst)

## 3. Schritt 1: Entitäten der Wärmepumpe einschalten

Die myUplink-Integration legt sehr viele Entitäten an. **Die meisten sind aus.** Du musst diese einschalten:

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
| *Nur fürs Dashboard:* Gradminuten | `…degree_minutes` |
| *Nur fürs Dashboard:* Verdichterfrequenz jetzt | `…current_compressor_frequency_eb101` |
| *Nur fürs Dashboard:* Verdichterfrequenz gewünscht | `…requested_compressor_freq_eb101` |
| *Nur fürs Dashboard:* Anzahl Starts | `…number_of_starts` |

**So schaltest du eine Entität ein:**

1. Gehe zu *Einstellungen → Geräte & Dienste → myUplink → Entitäten*.
2. Schalte den Filter „Deaktivierte Entitäten anzeigen“ ein.
3. Öffne die Entität. Tippe auf das Zahnrad. Schalte **Aktiviert** ein.
4. Warte eine Minute. Die Integration lädt dann neu.

Die Namen können bei dir etwas anders sein (je nach Gerät und Sprache).

### Entitäten finden und prüfen

Öffne *Entwicklerwerkzeuge → Template* und füge diesen Text ein. Er zeigt dir alle Entitäten, die **schon eingeschaltet** sind:

```jinja
{% set suche = 'start_compressor|stop_heating|outdoor_temperature|average_outdoor_temp_bt1|konnektivitat|connectivity|_priority|status_compressor|defrosting_eb101_ep14|supply_line_bt2|calculated_supply_climate_system_1|degree_minutes|current_compressor_frequency_eb101|requested_compressor_freq_eb101|number_of_starts' %}
{% for e in states | map(attribute='entity_id') | select('search', suche) | sort %}
{{ e }}
{% endfor %}
```

Es sollten etwa **14 Zeilen** erscheinen. Die vier „nur fürs Dashboard“ brauchst du nur, wenn du das Dashboard willst. Fehlt eine Zeile, ist die Entität noch aus. Schalte sie dann ein.

Diese Namen brauchst du später im Blueprint. Siehst du mehrere ähnliche Namen (zum Beispiel mit und ohne Raumnamen), nimm den, dessen Wert zum Display deiner Wärmepumpe passt.

## 4. Schritt 2: Hilfs-Entitäten anlegen

Die Automation braucht vier Hilfs-Entitäten. Ein Blueprint kann sie nicht selbst anlegen. Du hast zwei Wege.

### Weg A: Fertige Datei (schnell)

1. Trage in der Datei `configuration.yaml` einmal diese Zeilen ein (falls noch nicht da):
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
2. Kopiere die Datei `packages/nibe_gm.yaml` aus diesem Repository nach `/config/packages/nibe_gm.yaml`.
3. Öffne die Datei und trage deinen **Außentemperatur-Sensor** bei `entity_id:` ein.
4. Willst du später das Dashboard (Abschnitt 10) nutzen, trage auch den Sensor „Anzahl Starts“ bei `source:` ein (zweimal). Ohne Dashboard kannst du den Block `utility_meter` löschen.
5. Gehe zu *Entwicklerwerkzeuge → YAML* und klicke auf **Konfiguration prüfen**. Starte dann Home Assistant neu.

Danach gibt es diese Entitäten:

- `input_datetime.nibe_gm_sperrzeit_start`
- `counter.nibe_gm_schreibfehler`
- `counter.nibe_gm_schreibzugriffe`
- `sensor.nibe_aussentemperatur_6h_mittel`
- `sensor.nibe_verdichterstarts_heute` und `sensor.nibe_verdichterstarts_woche` (nur fürs Dashboard)

### Weg B: Per Hand in der Oberfläche

Gehe zu *Einstellungen → Geräte & Dienste → Helfer → Helfer erstellen* und lege an:

| Typ | Einstellung |
|---|---|
| Datum und/oder Uhrzeit | Name „Nibe GM Sperrzeit Start“, **Datum und Uhrzeit** einschalten |
| Zähler | Name „Nibe GM Schreibfehler“, Startwert 0 |
| Zähler | Name „Nibe GM Schreibzugriffe“, Startwert 0 |
| Statistik | Quelle: dein Außentemperatur-Sensor, Merkmal **Durchschnitt (zeitgewichtet)**, Höchstalter **6 Stunden**, „Letzten Wert behalten“ **an**, Genauigkeit 2 |

## 5. Schritt 3: Blueprint einspielen

**Am einfachsten:** Klicke oben auf den Knopf „Blueprint in Home Assistant importieren“. Folge den Fragen.

**Oder von Hand:**

1. Kopiere die Datei `blueprints/automation/nibe_gm/startwert_verdichter.yaml` nach `/config/blueprints/automation/nibe_gm/startwert_verdichter.yaml`.
2. Gehe zu *Einstellungen → Automatisierungen & Szenen → Blueprints* (lade die Seite bei Bedarf neu).
3. Wähle beim Blueprint **Automatisierung erstellen**.

## 6. Schritt 4: Automation ausfüllen

> Das Ausfüllen geht nicht von allein. Jede Home-Assistant-Installation benennt die Entitäten anders. Mit dem Entitäten-Finder und den Tabellen unten bist du aber schnell fertig. Die Bereiche 3 und 4 haben schon gute Standardwerte.

### Bereich 1: Wärmepumpe (alle Felder müssen ausgefüllt sein)

| Feld im Blueprint | Wähle |
|---|---|
| Start Verdichter (Gradminuten-Startwert) | `number.…start_compressor` |
| Heizungsstopp (Außentemperatur) | `number.…stop_heating` |
| Außentemperatur (aktuell) | `sensor.…outdoor_temperature` |
| Außentemperatur Mittel (BT1, NIBE-intern) | `sensor.…average_outdoor_temp_bt1` |
| Verbindung der Wärmepumpe | `binary_sensor.…konnektivitat` (oder `…connectivity`) |
| Priorität (Betriebsart) | `sensor.…priority` |
| Status Verdichter | `sensor.…status_compressor_eb101` |
| Abtauung (0/1) | `sensor.…defrosting_eb101_ep14` |
| Vorlauftemperatur (BT2) | `sensor.…supply_line_bt2` |
| Berechnete Vorlauftemperatur (Heizkreis 1) | `sensor.…calculated_supply_climate_system_1` |

### Bereich 2: Hilfs-Entitäten (alle Felder müssen ausgefüllt sein)

Bei Weg A (fertige Datei) heißen sie so:

| Feld im Blueprint | Wähle |
|---|---|
| Außentemperatur 6-h-Mittel | `sensor.nibe_aussentemperatur_6h_mittel` |
| Zeitstempel letzte Änderung | `input_datetime.nibe_gm_sperrzeit_start` |
| Zähler Schreibfehler | `counter.nibe_gm_schreibfehler` |
| Zähler Schreibzugriffe | `counter.nibe_gm_schreibzugriffe` |

Bei Weg B nimmst du die Namen, die du selbst vergeben hast.

### Bereiche 3 und 4: Stufen und Zeiten (kannst du so lassen)

Standard: Startwerte −300 / −220 / −150, Grenzen bei 5 °C und 2 °C, Puffer 0,75 Grad, Prüfung um 00:00 und 12:00 Uhr mit Wiederholung eine Stunde später, mindestens 11 Stunden zwischen zwei Schreibvorgängen.

**Ändere das nur, wenn du genau weißt, was du tust.** Die drei Startwerte müssen von klein nach groß geordnet sein (zum Beispiel −300, −220, −150). Sonst läuft die Automation nie.

### Bereich 5: Benachrichtigung (empfohlen)

Füge die Aktion „Benachrichtigung senden“ an dein Handy hinzu. In der Nachricht kannst du zwei Platzhalter nutzen: `nachricht_titel` und `nachricht_text`. Im YAML-Modus sieht das so aus:

```yaml
- action: notify.mobile_app_MEIN_HANDY
  data:
    title: "{{ nachricht_titel }}"
    message: "{{ nachricht_text }}"
```

Den Namen deines Handys findest du unter *Entwicklerwerkzeuge → Aktionen*. Suche dort nach `notify.mobile_app`.

### Oder: alles als YAML einfügen

Gehe zu *Einstellungen → Automatisierungen → Neue Automatisierung → drei Punkte → In YAML bearbeiten*. Ersetze den Inhalt durch diesen Text. Passe die Namen mit den Ergebnissen des Finders an:

```yaml
alias: NIBE Startwert Verdichter nach Außentemperatur
use_blueprint:
  path: nibe_gm/startwert_verdichter.yaml
  input:
    start_value: number.DEIN_start_compressor
    heating_stop: number.DEIN_stop_heating
    outdoor_raw: sensor.DEIN_outdoor_temperature
    nibe_avg: sensor.DEIN_average_outdoor_temp_bt1
    connectivity: binary_sensor.DEIN_konnektivitat
    priority: sensor.DEIN_priority
    compressor_status: sensor.DEIN_status_compressor_eb101
    defrost: sensor.DEIN_defrosting_eb101_ep14
    supply_actual: sensor.DEIN_supply_line_bt2
    supply_calc: sensor.DEIN_calculated_supply_climate_system_1
    outdoor_mean: sensor.nibe_aussentemperatur_6h_mittel
    lock_helper: input_datetime.nibe_gm_sperrzeit_start
    error_counter: counter.nibe_gm_schreibfehler
    write_counter: counter.nibe_gm_schreibzugriffe
    notify_actions:
      - action: notify.mobile_app_MEIN_HANDY
        data:
          title: "{{ nachricht_titel }}"
          message: "{{ nachricht_text }}"
```

## 7. Schritt 5: Testen

- Schreibe dir vorher deinen Startwert auf.
- Schalte die Automation ein.
- **Vorsicht:** Im Menü der Automation gibt es „Aktionen ausführen“. Das startet die Automation **ohne** Prüfungen. Sie schreibt dann sofort. Nutze das nur, wenn du das wirklich willst.
- Besser: Warte bis zur nächsten Prüfzeit. Oder stelle die Prüfzeit kurz auf ein paar Minuten später.
- Unter **Verlauf (Ablaufverfolgung)** der Automation siehst du, welche Prüfung ein Schreiben gestoppt hat.
- Hat die Automation etwas geändert, bekommst du eine Meldung „Start Verdichter geändert“. Der Zähler „Schreibzugriffe“ geht um 1 hoch.

## 8. Wenn etwas nicht klappt

| Das siehst du | Mögliche Ursache |
|---|---|
| Die Automation läuft, schreibt aber nie | Eine Prüfung ist nicht erfüllt. Schau im Verlauf nach. Oft ist es zu warm (über dem Heizungsstopp), der Zielwert ist schon eingestellt oder die 11 Stunden sind noch nicht um. |
| Der Mittelwert-Sensor zeigt `unknown` oder `unavailable` | Die Quelle ist falsch oder der Sensor ist neu und hat noch keine Werte. |
| Meldung „NICHT bestätigt“ | Die myUplink-Cloud ist langsam oder die Wärmepumpe nimmt den Wert nicht an. Schau in myUplink oder am Display. |
| Die Automation hat sich ausgeschaltet | Zwei Fehler hintereinander. Finde die Ursache. Schalte sie dann von Hand wieder ein. |
| Die Entität „stop heating“ fehlt | Sie ist in myUplink noch aus. Schalte sie ein (Schritt 1). |
| Ein Lauf wurde wegen Warmwasser oder Abtauung übersprungen | Das ist Absicht. Der zweite Versuch eine Stunde später fängt das meistens auf. |

## 9. Zurückstellen

1. Schalte die Automation aus.
2. Stelle den Startwert (Menü 4.9.3) wieder auf den Wert, den du dir vorher aufgeschrieben hast. Das geht am Display oder in der Zahl-Entität.

## 10. Dashboard (optional, einfach)

Mit dem Dashboard siehst du auf einen Blick, was die Wärmepumpe und die Automation machen. Es hat einen **Schalter, mit dem du die GM-Automatik an und aus machst**.

**Was du siehst**

- **Startwert und Gradminuten:** Der eingestellte Startwert (rot) und die Gradminuten jetzt. Dazu eine Linie der letzten 12 Stunden.
- **Außentemperatur:** Wert jetzt, 6-Stunden-Durchschnitt und der Durchschnitt von NIBE.
- **GM-Automatik:** Der Schalter an/aus, wann zuletzt etwas geändert wurde, wie viele Fehler hintereinander es gab und wie oft die Automation geschrieben hat.
- **Verdichter:** Frequenz jetzt und gewünscht, dazu der Verlauf der letzten 24 Stunden.
- **Verdichterstarts:** Starts heute, diese Woche und gesamt. Dazu ein Balkenbild mit den Starts pro Tag.
- **Abtauung:** Ob die Wärmepumpe gerade abtaut.

**So baust du es auf**

1. Gehe zu *Einstellungen → Dashboards → Dashboard hinzufügen* und wähle „Neues Dashboard von Grund auf“. Gib einen Namen ein, zum Beispiel „Wärmepumpe“.
2. Öffne das neue Dashboard. Tippe oben rechts auf den **Stift**, dann auf die **drei Punkte** und auf **Rohkonfigurations-Editor**.
3. Lösche den ganzen Text dort.
4. Öffne die Datei `dashboard/nibe_waermepumpe_dashboard.yaml` aus diesem Repository, kopiere **alles** und füge es im Editor ein.
5. Ersetze jedes Wort mit `DEIN_` durch den echten Namen aus deinem Home Assistant (siehe Tabelle). Die Namen findest du mit dem **Entitäten-Finder** aus Schritt 1.
6. Tippe auf **Speichern**.

**Das musst du ersetzen**

| Im Text steht | Setze ein |
|---|---|
| `number.DEIN_start_compressor` | dein Startwert (endet auf `start_compressor`) |
| `sensor.DEIN_degree_minutes` | deine Gradminuten (endet auf `degree_minutes`) |
| `sensor.DEIN_outdoor_temperature` | deine Außentemperatur |
| `sensor.DEIN_average_outdoor_temp_bt1` | dein NIBE-Durchschnitt |
| `sensor.DEIN_current_compressor_frequency_eb101` | deine Verdichterfrequenz jetzt |
| `sensor.DEIN_requested_compressor_freq_eb101` | deine gewünschte Verdichterfrequenz |
| `sensor.DEIN_number_of_starts` | deine Anzahl Starts |
| `sensor.DEIN_defrosting_eb101_ep14` | deine Abtauung |
| `automation.DEINE_AUTOMATION` | deine Automation aus dem Blueprint |

**Tipp zum Ersetzen:** Kopiere den Text zuerst in einen einfachen Editor (zum Beispiel Notepad) und benutze dort „Suchen und Ersetzen“. Dann geht es schneller und du vergisst nichts.

**Namen aus dem Hilfs-Paket:** `sensor.nibe_aussentemperatur_6h_mittel`, `input_datetime.nibe_gm_sperrzeit_start`, `counter.nibe_gm_schreibfehler`, `counter.nibe_gm_schreibzugriffe`, `sensor.nibe_verdichterstarts_heute` und `sensor.nibe_verdichterstarts_woche` stehen schon richtig im Dashboard. Hast du die Hilfs-Entitäten selbst angelegt (Weg B) und anders benannt, ändere diese Namen auch.

**Wenn etwas nicht klappt**

| Problem | Lösung |
|---|---|
| Eine Kachel zeigt „Entität nicht gefunden“ | Der Name ist falsch geschrieben oder die Entität ist noch aus. Prüfe mit dem Entitäten-Finder. |
| Die Starts heute/Woche sind leer | Du hast den Sensor „Anzahl Starts“ im Hilfs-Paket nicht eingetragen oder Home Assistant nicht neu gestartet. |
| Der Schalter macht nichts | Es steht noch `automation.DEINE_AUTOMATION` drin. Setze den Namen deiner Automation ein. |

Mit dem Schalter machst du die Automation aus, ohne sie zu löschen. Hat sie sich nach zwei Fehlern selbst abgeschaltet, schaltest du sie hier wieder an.

**Zusätzlich:** Willst du nur eine kleine Kachel in einem anderen Dashboard, nimm diesen Text:

```yaml
type: vertical-stack
cards:
  - type: tile
    entity: automation.DEINE_AUTOMATION
    name: GM-Automatik (an / aus)
    features:
      - type: toggle
  - type: tile
    entity: counter.nibe_gm_schreibzugriffe
    name: Schreibzugriffe
    icon: mdi:memory
  - type: history-graph
    title: Gradminuten und Startwert (12 Stunden)
    hours_to_show: 12
    entities:
      - sensor.DEIN_degree_minutes
      - number.DEIN_start_compressor
```
