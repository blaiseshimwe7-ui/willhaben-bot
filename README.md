# Willhaben-Bot für Wiederverkaufsangebote

Der bestehende GitHub-Auftrag sucht in Graz nach Angeboten aus dem gesamten Marktplatz und wechselt zusätzlich zwischen gezielten Suchen. Kaufangebote für Möbel werden ausgeschlossen. Der Bot vergleicht ausgewählte Modelle mit Angeboten in Österreich. Er prüft pro Lauf die jüngsten Suchergebnisse und eine begrenzte Anzahl an Vergleichsgruppen. Er erfasst damit einen Ausschnitt des Markts.

## Auswahl

Die Preis- und Gewinnregeln stehen in deals.json. Die alten Suchbegriffe und Gratisfilter aus config.json werden ignoriert. Diese Datei dient nur noch der vorhandenen Telegram-Verbindung. Neue Installationen können stattdessen WH_TG_TOKEN und WH_TG_CHAT als Umgebungsvariablen setzen. Keine Zugangsdaten einchecken.

- Es werden nur aktive private Angebote berücksichtigt. Kategorie, Modell, Ausführung und Zustand müssen vergleichbar sein. Erkennbare Ersatzteile, Schäden und Zubehör werden ausgesondert.
- Der Verkaufswert orientiert sich am 35. Perzentil der Vergleichspreise mit einem Abschlag. Er ist eine Schätzung auf Basis von Inseraten. Der Bot kennt keine tatsächlich gezahlten Verkaufspreise.
- Mindestens drei unterschiedliche Vergleichsangebote sind erforderlich. Bei einem Einkauf ab 300 Euro werden mindestens fünf verlangt.
- Der Gewinn berücksichtigt Einkauf, Fahrt, Puffer, hinterlegte Gebühren sowie gegebenenfalls Aufbereitung und Arbeitszeit. Es handelt sich um eine Schätzung vor Steuern. Angegebene Preise, Lieferumfang, Originalität und Verfügbarkeit vor dem Kauf selbst prüfen.
- Der Bot sendet nur qualifizierte Angebote in den bestehenden privaten Telegram-Chat. Er kauft nichts, kontaktiert keine Verkäufer und sendet keine Beispielangebote. Erfolgreich zugestellte Inserate werden für 45 Tage übersprungen.

## Betrieb

Der Zeitplan und die Ruhezeiten des vorhandenen Cloud-Auftrags bleiben bestehen. Die Ausführungszeit kann sich durch GitHub Actions verschieben. Zwischen den Abrufen gibt es Pausen. Bei einer Zugriffssperre wird der Lauf gestoppt. Abrufe nur mit erforderlicher Erlaubnis durchführen.

Lokale Tests ohne Netzwerk mit python -B -m unittest -q. Ein freigegebener Probelauf mit python -B willhaben_bot.py --dry-run --once liest aktuelle Suchergebnisse, ohne Telegram zu kontaktieren oder den Zustand zu speichern. Ohne --dry-run ist der Benachrichtigungsversand aktiv.

Der Zustand enthält nur Zeitstempel, einen Zähler und gekürzte Prüfsummen. Die Konsole zeigt im regulären Betrieb aggregierte Ergebnisse ohne Inserattexte und Empfängerdaten.