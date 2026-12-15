# Energy Storage Planner für Home Assistant

Berechnet für die nächsten Stunden (bis ca. 36 h) einen **Lade- und Halteplan** für deinen Heimspeicher, passend zu dynamischen Tibber-Preisen, PV-Prognose und deinem typischen Verbrauch.

**Nur Showcase:** Die Erweiterung liest Daten und zeigt den Plan als Sensoren an. Sie steuert **nichts** – weder den E3DC noch sonst ein Gerät.

## Installation (Home Assistant Container)

1. Den Ordner `custom_components/energy_storage_planner` in dein HA-Konfigurationsverzeichnis kopieren, sodass dort liegt:
   `<config>/custom_components/energy_storage_planner/manifest.json`
   (`<config>` ist der Ordner, den du in den Docker-Container als `/config` eingebunden hast.)
2. Home Assistant neu starten.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → „Energy Storage Planner“.*
4. Auswahl im Dialog:
   - **Ladestand-Sensor (%)**: z. B. `sensor.lager_s10x_state_of_charge`
   - **Hausverbrauch**: ein Sensor mit Leistung (W/kW) **oder** Energiezähler (kWh), der den Gesamtverbrauch des Hauses abbildet. Er braucht eine `state_class` (sonst gibt es keine Langzeitstatistik). Leistungssensoren funktionieren ohne weitere Hilfssensoren, weil HA stündliche Mittelwerte speichert.
   - **PV-Prognose heute / morgen** (kWh): die Open-Meteo-Prognosesensoren. Liefert der Sensor das Attribut `wh_period`, werden echte Stundenwerte benutzt, sonst wird die Tagessumme als Sonnenglocke verteilt.
   - Speicherdaten (Standard: 11,2 kWh, 6 kW, 90 % Wirkungsgrad, 10 % Reserve, 100 % maximale Ladung), Verschleiß 2 ct/kWh, Einspeisevergütung 8 ct/kWh (**bitte auf deinen Tarif ändern**), Mindestersparnis 0,05 EUR.

Voraussetzung: Die **Tibber**-Integration ist eingerichtet (genutzt wird die Aktion `tibber.get_prices`, auch bei 15-Minuten-Preisen).

## Was du bekommst

| Sensor | Inhalt |
|---|---|
| Aktueller Modus | `normal` / `solar_only` / `grid_charge`; Das ist der Sensor für eine spätere Steuerlogik. Attribute: `mode_code` (N/S/C), `grid_charge_kwh_this_slot`, `target_soc_end_of_slot_pct`, `next_mode`, `next_change`, `plan_active` und `hours` mit dem ganzen Plan (Preis, PV, Verbrauch, Ladestand je halbe Stunde) |
| Plan heute / Plan morgen | 24 Zeichen, eines je Stunde: `N` Normal, `S` Solar only (Nur Solarladen), `C` Grid charge (Netzladen), `-` nicht im Plan |
| Erwartete Ersparnis | EUR gegenüber „immer Normalbetrieb“ |
| Erwarteter Verbrauch / Erwartete Solarleistung | Watt, mit denen der Planer für die laufende Stunde rechnet (zum Vergleich mit den echten Werten) |
| Reserve | Die eingestellte Reserve in %, z. B. als Grenze in einer Automation |
| Maximale Ladung | Die eingestellte obere Grenze in %, der Planer rechnet nur bis dahin. Das Ladeende selbst muss am E3DC eingestellt werden |
| SG Ready (Binärsensor) | Signal für die Wärmepumpe: an beim Netzladen oder bei Solarüberschuss, den der Speicher nicht aufnimmt. Mindestlaufzeit und Schwelle unter *Konfigurieren*. Es wird nichts geschaltet |
| Modus laut Tagesplan, SG Ready laut Tagesplan | Was der erste Plan des Tages für die laufende Stunde vorsah. Bleibt unverändert, auch wenn der Planer später umplant |
| Ersparnis Planer gegen ohne Speicher | Vergleich der letzten 30 Tage mit Messwerten: Planer (simuliert), normaler Eigenverbrauch (simuliert) und E3DC (gemessen), je gegen „ohne Speicher“. Braucht PV- und Netzleistung unter *Konfigurieren* |
| Geplante Ladeleistung | Watt, mit denen in der laufenden Stunde aus dem Netz geladen werden soll; 0, wenn nicht Netzladen |
| Geplantes Netzladen | kWh, die im Plan aus dem Netz geladen werden |
| Erklärung | Klartext, z. B. „Grid charge tomorrow 03:00-05:00: 11.8 kWh at avg 18.0 ct/kWh …“ (der Text ist englisch) oder warum *nicht* geladen wird |

Aktion `energy_storage_planner.recalculate` rechnet sofort neu und liefert Modus, Ersparnis und Erklärung zurück (Entwicklerwerkzeuge → Aktionen, nur Berechnung, es wird nichts gesteuert).

## Wie der Planer entscheidet

Für jede halbe Stunde wählt er zwischen **Normal** (Speicher deckt Hausverbrauch, nimmt PV-Überschuss auf), **Nur Solarladen** (Solarüberschuss darf den Speicher füllen, er wird aber nicht entladen, das Haus nimmt Netzstrom, sinnvoll wenn der Strom jetzt billig und später teuer ist) und **Netzladen**. Per dynamischer Programmierung wird die Kombination mit den **geringsten Gesamtkosten** gesucht (Netzbezug − Einspeiseerlös + Verschleiß, mit Wirkungsgrad, Reserve, maximaler Ladung und Leistungsgrenze). Das ist das globale Optimum, keine Kette von Wenn-Dann-Regeln. Ein Plan wird nur aktiv, wenn er mindestens die **Mindestersparnis** bringt, sonst steht dort „Normalbetrieb“ samt Begründung.

### Ein Beispiel

Jetzt ist Strom billig (20 ct), in drei Stunden teuer (40 ct). Eine kWh jetzt zu laden kostet 20 ct, durch Verluste (÷ 0,9) rund 22 ct, plus 2 ct Verschleiß = 24 ct. Später erspart sie dir den Kauf für 40 ct. Netzladen lohnt sich also. Bei 36 ct jetzt (36 ÷ 0,9 + 2 = 42 ct) würde es sich nicht lohnen.

### So rechnet er

Alle Kombinationen über 48 Stunden durchzuprobieren geht nicht. Deshalb rechnet er **von hinten nach vorne**:

1. Für die letzte Stunde notiert er zu jedem möglichen Ladestand, was am günstigsten ist.
2. In der Stunde davor probiert er wieder alles aus. Was danach kommt, steht ja schon auf dem Zettel.
3. So geht es zurück bis jetzt. Dann liest er vom echten Ladestand aus vorwärts ab, was in jeder Stunde zu tun ist.

### Wo steht was im Code?

Alles unter `custom_components/energy_storage_planner/core/`:

| Datei | Inhalt |
|---|---|
| `battery.py` | Was in einer Stunde mit Haus, Solar und Speicher passiert und was das kostet |
| `planner.py` | Die Suche nach dem günstigsten Plan |
| `explanation.py` | Macht aus dem Plan einen lesbaren Satz |
| `models.py` | Die Daten: Speicher-Einstellungen, Stunden, Plan |

Zum Einstieg am besten `battery.py` lesen.

**Tagesmenge:** Einzelne Stunden schwanken stark (eine Wärmepumpe läuft mal und mal nicht), ganze Tage viel weniger. Deshalb geben die Stundenwerte nur die **Form** des Tages vor und werden so skaliert, dass sie zusammen den erwarteten **Tagesverbrauch** ergeben. Das ist ab 3 vollständigen Tagen der Median der Tage. Sind unter *Konfigurieren* ein Außentemperatur-Sensor und eine Wettervorhersage eingetragen, folgt die Tagesmenge der Temperatur: Er schaut auf die je 3 nächstkälteren und -wärmeren Tage und legt nur durch diese eine Linie. Das greift, sobald 5 Tage mit mindestens 3 °C Unterschied vorliegen.

**Verbrauchsprofil:** Median je *Wochentag und Stunde* aus der HA-Statistik (Standard 56 Tage), also ohne Hilfssensoren. Bei zu wenig Daten wird schrittweise gröber gerechnet (Werktag/Wochenende → Stunde → Gesamtmedian). Der Median ist robust gegen Ausreißer. Das Profil wird alle 6 h neu berechnet.

**Wie oft neu rechnen?** Standard stündlich (Rechenzeit < 1 s). Wichtig ist das vor allem, weil die Preise für morgen erst am frühen Nachmittag erscheinen und sich der Ladestand ändert; alle 6 h würde den Plan oft zu spät aktualisieren. Einstellbar unter *Konfigurieren*.

**Ladezyklen vs. Ersparnis:** Mit „Verschleiß je geladener kWh“ und „Mindestersparnis“ bestimmst du, wie großzügig geladen wird. Höhere Werte = weniger Zyklen, nur bei großem Preisabstand.

## Entwickeln und testen

Einmalig installieren: [`uv`](https://docs.astral.sh/uv/) (Windows: `winget install astral-sh.uv`) und Node. Ein eigenes Python ist nicht nötig, `uv` lädt sich Python 3.13 selbst in einen eigenen Cache. Pakete landen nur in temporären, isolierten Umgebungen, nichts wird global installiert.

```bat
npm run test        :: alle Tests inkl. Integrationstest in echtem Home Assistant (erster Lauf lädt viel)
npm run test:core   :: nur die schnellen Planer-Tests
npm run simulate -- --soc 20 --wear 5   :: Planer mit Beispieldaten ansehen
npm run backtest    :: Planer auf echten Tagen laufen lassen (Vorher-Nachher-Vergleich, siehe unten)
npm run package     :: baut dist/energy_storage_planner.zip
```

Der Planer (`custom_components/energy_storage_planner/core/`) enthält keinen Home-Assistant-Code. Die Tests prüfen Verhalten (z. B. „Preistief bei leerem Speicher → Laden“), nicht Zahlen auf die Nachkommastelle. Damit bleiben sie stabil, wenn der Planer verbessert wird.

## Aktualisieren auf dem Home-Assistant-Server

- Per Git: Repo auf dem Server klonen, `custom_components/energy_storage_planner` in das HA-Config-Verzeichnis verlinken, später `git pull` und HA neu starten.
- Per HACS: Repo als „Benutzerdefiniertes Repository“ eintragen (öffentliches GitHub-Repo nötig).
- Per ZIP: `npm run package`, Ordner in `custom_components` überschreiben, HA neu starten.

## Vorher-Nachher-Vergleich (Backtest)

`npm run backtest` lässt den Planer mit echten, bereits gelebten Tagen (`tools/data/backtest_days.txt`: Preis, Verbrauch und PV je halbe Stunde) noch einmal laufen, mit Akku, und zählt die Kosten. Der Planer kennt die kommenden Werte dabei genau, es wird also die Logik gemessen, nicht die Prognose. Um eine Änderung zu bewerten: den alten Stand mit `git worktree add ../planner-alt <Commit>` auschecken und dort `npm run backtest -- --core ../planner-alt/custom_components/energy_storage_planner` laufen lassen, dann den neuen Stand. Wichtig ist die Zeile „Ersparnis gegenüber standard“.

## Erweitern

Neue Eingangsgrößen kommen in `coordinator.py` hinzu (dort werden die `Slot`-Werte je Stunde gebaut); die Kostenphysik steht in `core/planner.py` (`step_hour`). Typische Ausbaustufen: Wärmepumpe/Wallbox als steuerbare Last, Netzentgelt-Zeitfenster, Preis-Unsicherheit.

## Grenzen / ehrlicher Stand

- Getestet mit Home Assistant **2026.2.3** (neuere Version hier nicht installierbar). Bei deinem 2026.12 bitte nach dem Neustart in *Einstellungen → System → Protokolle* nach „energy_storage_planner“ schauen.
- PV-Prognose gibt es nur für heute und morgen; spätere Stunden im Horizont zählen mit 0 PV (vorsichtig).
- Der Planer kennt nur Hausverbrauch als Ganzes. Große Einzelverbraucher (Wallbox, Wärmepumpe) im Verbrauchssensor verzerren das Profil.
- Die Einspeisevergütung bewertet nur Überschuss; Rückspeisung aus dem Akku ist nicht vorgesehen.
