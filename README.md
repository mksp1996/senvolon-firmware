# Senvolon Firmware für Home Assistant

**Version 0.1.2 – experimentelle Custom Integration für HACS und manuelle Installation.**
Unabhängiges Projekt; nicht vom Hersteller oder Home Assistant unterstützt.

Ergänzt den bereits per MQTT eingebundenen **SENVOLON Presence Sensor KL MZ (SEN185-KL-MZ)** um eine native Firmware-Update-Entität. Bestehende MQTT-Sensoren und Automatismen bleiben erhalten. Nicht für KL, KL LD, Basis-Präsenzmelder oder Füllstandssensoren verwenden.

## Funktionen

- Verknüpfung mit dem vorhandenen Gerät in der Home-Assistant-Geräteregistrierung
- Auslesen der Hauptfirmware aus der MQTT-Statusmeldung (bei `1.4.5 / 1.26.1` ist die erste Zahl relevant)
- Abruf der aktuellen veröffentlichten Version von Senvolon, ca. alle 6 Stunden
- Anzeige des Update-Hinweises unter Einstellungen → System → Updates
- Optional: Installation per Klick über die tatsächliche, aus den Webinterfaces von Firmware 1.4.3 und 1.4.5 ermittelte HTTP-Schnittstelle
- Erneute Verifizierung des Geräts und seiner MQTT-IP vor dem Update
- Gerätebestätigung der Zielversion nach dem Update (bis zu zehn Minuten nach dem Auslösen)
- Keine automatischen Updates, keine Downgrades, kein erzwungener Neustart, keine automatischen Upload-Wiederholungen

## Voraussetzung

- Home Assistant (Zielversion 2025.10 oder neuer; in dieser Umgebung nicht mit einer laufenden HA-Instanz getestet)
- MQTT-Integration mit bereits erkanntem KL MZ
- Lokale IPv4-Adresse des Sensors (am besten im Router per DHCP-Reservierung fest zuweisen)
- MQTT-Hauptthema aus dem Menü „Verbindungen“ des Sensors
- Home Assistant muss die IP des Sensors über HTTP und senvolon.de / den Hersteller-Shopify-CDN über HTTPS erreichen können.
- Das lokale Webinterface muss für den verwendeten Home-Assistant-Host erreichbar sein. Eine durch Anmeldemaske geschützte Update-Seite wird aktuell nicht unterstützt. Deaktiviere nicht unnötig die Geräteauthentifizierung; frage bei diesem Fall nach einer Authentifizierungs-Erweiterung.

## Installation – zunächst ohne GitHub

1. ZIP entpacken.
2. Den Ordner `custom_components/senvolon_firmware` in das Konfigurationsverzeichnis von Home Assistant kopieren, sodass `/config/custom_components/senvolon_firmware/manifest.json` existiert. Das geht z. B. via Samba Share oder Studio Code Server. Falls es `custom_components` noch nicht gibt, anlegen.
3. Home Assistant **neu starten**.
4. Einstellungen → Geräte & Dienste → Integration hinzufügen → **Senvolon Firmware**.
5. Das vorhandene MQTT-Gerät auswählen, deinen KL MZ.
6. Sensor-IP sowie das exakte MQTT-Hauptthema eingeben (nicht das vollständige MQTT-Topic).
7. Für den ersten Test „Firmware-Installation aktivieren“ deaktiviert lassen; dann in der Geräteansicht überprüfen, ob die Firmware-Version und der Herstellerstand stimmen.
8. Falls alles passt: Einstellungen → Geräte & Dienste → Senvolon Firmware → Konfigurieren, Installation aktivieren. Dann darf die Integration bei erkanntem Upload-Protokoll installieren.

Die Setup-Oberfläche und Optionen sind für Deutsch und Englisch vorhanden. Die Statusattribute verwenden eindeutige technische Werte.

## Installation über HACS (empfohlen)

1. In Home Assistant **HACS** öffnen.
2. Oben rechts über das Menü ⋮ **Benutzerdefinierte Repositorys** auswählen.
3. Repository-URL `https://github.com/mksp1996/senvolon-firmware` eingeben, Typ **Integration** auswählen und hinzufügen.
4. **Senvolon Firmware** in HACS suchen und herunterladen.
5. Home Assistant neu starten.
6. Einstellungen → Geräte & Dienste → Integration hinzufügen → **Senvolon Firmware**.
7. Vorhandenes MQTT-Gerät auswählen, lokale IP-Adresse und MQTT-Hauptthema eingeben. Die Firmware-Installation zunächst deaktiviert lassen, bis die Versionserkennung überprüft wurde.

Die Integration verwendet das HACS-Standardlayout. Eine vollständige HACS-Validierung und ein Test auf echter Hardware stehen noch aus.

## Firmware-Update

1. Auf dem Sensor unter System die Konfiguration (JSON) sichern und vertraulich aufbewahren. Automatische Backups sind nicht implementiert.
2. Herstellerhinweise / README im Update-Dialog lesen. Gegebenenfalls ZIP beim Hersteller laden, um die Installationshinweise zu prüfen.
3. Sichere Stromversorgung und stabiles WLAN sicherstellen. Präsenzabhängige Automationen können während des Neustarts kurz unterbrochen sein.
4. Einstellungen → System → Updates bzw. MQTT-Gerät → Firmware öffnen und bei einem **neueren** Release „Installieren“ wählen.
5. Abwarten, bis MQTT die neue Firmware bestätigt; keinesfalls den Sensor währenddessen vom Strom nehmen.
6. Bei unklarem Ergebnis nicht erneut installieren. Zuerst lokale Startseite sowie MQTT-Version prüfen.

Wenn die Herstellerseite eine ältere oder gleiche Version anbietet, wird kein Downgrade / erneutes Flashen angeboten.

## Technik

- MQTT: `tele/<Hauptthema>/STATE` (JSON: `ip`, `version`), `tele/<Hauptthema>/LWT`, Statusanforderung `cmnd/<Hauptthema>/UPDATE`. Letzteres ist nur eine Statusanforderung, **kein Firmware-Update-Befehl**.
- HTTPS: Produkt- und Downloadseite auswerten. Nur klar beschriftete KL-MZ-Links zu ZIP-Dateien im Hersteller-Shop werden akzeptiert. Nur der bekannte Shopify-Shop bzw. Hersteller-CDN ist freigegeben. Keine Weiterleitung zu unbekannten Hosts.
- ZIP: genau eine .fwz-Datei, Größenlimit, Prüfung sichtbarer Versionsangaben und CRC; kein Entpacken auf den Datenträger. Ein Hersteller-Hash oder eine öffentliche Firmware-Signaturschnittstelle ist nicht dokumentiert bzw. hier nicht verfügbar; deshalb keine Behauptung einer kryptografischen Firmwarevalidierung.
- Lokal: Update-Seite des konkreten Geräts prüfen (Titel, Felder, Upload-JavaScript, feste Endpunkte). Danach POST `/update_save` mit der originalen FWZ als Binärinhalt, `Content-Type: application/octet-stream` sowie `Content-Disposition: attachment; path="/"; filename="...fwz"`. Nur bei erfolgreichem Upload folgt genau ein GET `/update_fw`, analog zum Sensorbrowser. Erfolg wird erst anhand einer frischen MQTT-Version festgestellt.
- Lokale HTTP-Verbindungen und öffentliche HTTPS-Downloads benutzen getrennte Sessions. Kein Cloudzugang des Sensors erforderlich.
- Wenn eine ältere oder spätere Firmware das Protokoll ändert, wird nichts hochgeladen. Die Integration kennt nur den aus dem vorliegenden Quelltext belegten Ablauf, keinen beliebigen Update-Endpunkt.
- Lesende HTTP-Aufrufe werden bei temporären Fehlern bis zu dreimal auf einer neuen Verbindung versucht. Der Installationsbutton bleibt bei aktivierter Option verfügbar; der Klick prüft das Gerät aber erneut und bricht vor jedem Upload ab, wenn die Prüfung fehlschlägt. Das Attribut `upload_verification_error` zeigt den Grund.
- Die Entität meldet beim Installieren den HA-Standardstatus „in Bearbeitung“; keine erfundene prozentuale Fortschrittsanzeige.

## Fehlerbehebung

| Status / Symptom | Vorgehen |
|---|---|
| Entität nicht verfügbar, `waiting_for_mqtt` bzw. `check_mqtt_ip_and_topic` | MQTT-Broker, „Home Assistant“ in den Sensor-Verbindungen, Hauptthema sowie die aktuelle IP prüfen. Es wird eine frische, nicht-retained STATE-Meldung mit passender IP benötigt. |
| `manufacturer_unavailable` | Internetverbindung, Herstellerproduktseite und Downloadlinks prüfen. |
| `monitor_only` | Installation ist ausgeschaltet. Über „Konfigurieren“ bei Bedarf aktivieren. |
| `unsupported_update_page` | Fehlerdetails im Attribut `upload_verification_error` (Entwicklerwerkzeuge → Zustände) oder unter Einstellungen → System → Protokolle prüfen. Kein Flash-Versuch. |
| `installation_failed` oder `installation_not_confirmed` | Gerät und aktuelle Version manuell prüfen; nicht blind erneut auslösen. |
| Keine Update-Meldung bei 1.4.5 | Bei Erstellung wurde 1.4.5 auch als Herstellerstand gefunden. |

## Entwicklung und Test

```bash
python -m pip install aiohttp
python -m unittest discover -s tests -v
python -m compileall -q custom_components
```

Die Tests prüfen den Herstellerlink-Parser, numerische Versionen, Modellabgrenzung, ZIP-Sicherheitsprüfungen, die Erkennung des beobachteten Upload-Protokolls und die HTTP-Sequenz mit einem lokalen simulierten Sensor einschließlich Fehlerfällen. Die tatsächlichen KL-MZ-Update-Seiten für Firmware 1.4.3 und 1.4.5 wurden erfolgreich gegen die Protokollprüfung getestet. Der alte Titel „Multi Zonen Präsenzmelder“ (1.4.3) und der neue Titel „Präsenzmelder KL MZ“ (1.4.5) werden beide akzeptiert; die Upload-Protokollprüfung bleibt unverändert. Der mitgelieferte Test-HTML-Ausschnitt enthält keine persönlichen Geräteinformationen.

**Grenze des Teststands:** Nicht auf echter Home-Assistant-Instanz geladen und nicht mit einem realen Sensor geflasht. Die zweite Seite `/update_fw` wurde nicht auf realer Hardware ausgeführt. Ob diese Seite noch zusätzliche JavaScript-Aktionen benötigt, kann erst beim echten Update bzw. mit einer separaten Herstellerbestätigung festgestellt werden.

## Quellen

- [Offizielle Anleitung KL MZ](https://senvolon.de/pages/anleitung-kl-mz)
- [Produktseite mit Firmware](https://senvolon.de/products/senvolon-praesenzmelder-60-ghz-wlan-mehrzonen-erkennung-klima-sirene-fuer-smart-home-ha-mqtt)
- [Hersteller-Firmwareübersicht](https://senvolon.de/pages/downloads-firmware-updates)
- [Home Assistant Update-Entität](https://developers.home-assistant.io/docs/core/entity/update/)
- [HACS Repository-Anforderungen](https://hacs.dev/docs/publish/integration/)
- Beobachteter HTML-Quelltext der lokalen KL-MZ-Update-Seiten (Firmware 1.4.3 und 1.4.5).
