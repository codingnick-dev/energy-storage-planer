# Änderungen

Die Versionsnummer steht in `custom_components/energy_storage_planner/manifest.json`.

## 0.10.2 – 2026-12-15
- Neuer Sensor „Maximale Ladung“ (wie „Reserve“), im Dashboard steht dazu ein Hinweis.

## 0.10.1 – 2026-12-15
- Neue Einstellung „Maximale Ladung“ (Standard 100 %), das Gegenstück zur Reserve: Der Planer rechnet nicht mit mehr Füllung als diesem Wert. Der E3DC muss die Grenze selbst einhalten.

## 0.10.0 – 2026-12-15
- Der Planer entscheidet jetzt für jede halbe Stunde statt für jede Stunde. Preise werden aus den Viertelstundenpreisen je halbe Stunde gemittelt, Solar und Verbrauch werden gleichmäßig auf die zwei Hälften verteilt. Die Plan-Sensoren zeigen 48 Zeichen pro Tag; die Attribute `grid_charge_kwh_this_hour` und `target_soc_end_of_hour_pct` heißen jetzt `..._this_slot` und `..._end_of_slot_pct`.
- Das Journal für den Ersparnis-Vergleich arbeitet in halben Stunden. Alte Stundeneinträge zählen weiter.
- Wenn der beste Plan unter der Mindestersparnis liegt, steht jetzt in Worten, wie er aussehen würde. Der Satz des Planers steht auch im Dashboard.
- Neuer Vorher-Nachher-Vergleich auf echten Tagen: `npm run backtest`.

## 0.9.2 – 2026-12-15
- Die E3DC-ähnliche Zahl zieht zusätzlich die Einspeisevergütung für den erzeugten Solarstrom ab („Hausverbrauch × fester Preis − Netzkosten − Solarstrom × Einspeisevergütung“). Das passt an fünf Tagen auf wenige Cent zur E3DC-App.

## 0.9.1 – 2026-12-14
- Ersparnis-Vergleich: Der Planer führt einen eigenen „Schattenakku“ und reagiert nicht mehr auf das, was der E3DC getan hat. Der Vergleich beginnt mit diesem Update neu.
- Die E3DC-ähnliche Zahl ist jetzt „Hausverbrauch × fester Preis − Netzkosten“, voreingestellt 38 ct.

## 0.9.0 – 2026-12-12
- Neuer Binärsensor „SG Ready“: an beim Netzladen oder bei ungenutztem Solarüberschuss, mit einstellbarer Mindestlaufzeit. Es wird nichts geschaltet.
- Der erste Plan des Tages wird gespeichert („Modus laut Tagesplan“, „SG Ready laut Tagesplan“), zum Vergleich mit dem, was passiert ist.
- Ersparnis-Vergleich der gemessenen Tage: ohne Speicher, normaler Eigenverbrauch, Planer und E3DC wirklich.
- Neuberechnung zur vollen und zur halben Stunde.
- Die laufende Stunde rechnet nur mit der Leistung, die in der Restzeit möglich ist.

## 0.8.0 – 2026-12-10
- Temperaturschätzung schaut nur noch auf die Tage mit den ähnlichsten Temperaturen, statt eine Linie durch alle zu legen.
- Die Punkte und die Kurve stehen für ein Dashboard-Diagramm in den Attributen der Erklärung.

## 0.7.0 – 2026-12-10
- Neuer Sensor „Reserve“ (%): zeigt die eingestellte Reserve, damit Automationen denselben Wert benutzen.

## 0.6.0 – 2026-12-10
- Fehler behoben: Ist der Speicher an oder unter der Reserve, zeigt der Plan jetzt „Nur Solarladen“ statt „Normal“. Im Normalbetrieb würde der echte Speicher weiter entladen.

## 0.5.0 – 2026-12-10
- Verbrauchsprognose: Die Stundenwerte werden so skaliert, dass sie zum typischen Tagesverbrauch passen (ab 3 vollständigen Tagen).
- Optional: Außentemperatur-Sensor und Wettervorhersage, damit die Tagesmenge dem Wetter folgt (ab 5 Tagen mit genügend Temperaturunterschied).

## 0.4.0 – 2026-12-09
- „Halten“ heißt jetzt „Nur Solarladen“: Zustand `solar_only` statt `hold`, Kürzel `S` statt `H`.

## 0.3.0 – 2026-12-09
- Neue Sensoren „Erwarteter Verbrauch“ und „Erwartete Solarleistung“ (W), um die Prognose später mit der Realität zu vergleichen.
- Planner-Code in kleinere, lesbare Dateien aufgeteilt (Verhalten unverändert).

## 0.2.0 – 2026-12-09
- Neuer Sensor „Geplante Ladeleistung“ (W): wie schnell in der laufenden Stunde aus dem Netz geladen werden soll, sonst 0.

## 0.1.1 – 2026-12-09
- Neuberechnung zu Beginn jeder Stunde, damit „Current mode“ nicht hinterherhinkt.
- Stundenwerte im Plan enthalten zusätzlich `soc_end_pct`.

## 0.1.0 – 2026-12-09
- Erste Version: Planer (dynamische Programmierung), Verbrauchsprofil (Median je Wochentag/Stunde),
  Home-Assistant-Integration mit Oberfläche, Sensoren und Aktion `energy_storage_planner.recalculate`.
- Nur Showcase, steuert keine Geräte.
