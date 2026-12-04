# Prompt für die Session `pfsm-video`: Screenshots für das Entwickler-Deck

Dieser Prompt ist für die Session gedacht, die das PFSM-Video aufnimmt (`pfsm-video`). Sie hat Zugriff auf eine laufende
PFSM-Installation und kann deshalb echte Bildschirmfotos machen. Die Beamer-Session auf dem Mac baut das Deck nur und hat
keine laufende Installation.

Das Deck: [PFSM_overview.pdf](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/presentations/beamer/PFSM_overview.pdf)
(Quelle: [PFSM_overview.tex](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/presentations/beamer/PFSM_overview.tex)).
Die Foliennummern unten sind die Seitennummern im PDF-Viewer (Titelfolie = 0).

---

## Prompt (zum Kopieren)

Du bist die Session `pfsm-video`. Ich brauche von dir **echte Screenshots** aus einer laufenden PFSM-Installation (Version 3.3.3 oder neuer
auf `dev`), um in dem Entwickler-Deck gezeichnete Nachbauten und ein altes Bild zu ersetzen. Das Deck steht hier:
https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/presentations/beamer/PFSM_overview.pdf

### Allgemeine Vorgaben für alle Bilder

- Format **PNG**, Auflösung mindestens **1600 Pixel Breite** (Retina-Screenshot ist ideal), dunkles Control-Center-Theme (das Deck ist dunkel).
- **Keine persönlichen Daten**: keine echten Ortskoordinaten, keine privaten IP-Adressen, keine Passwörter, keine Namen. Wenn nötig, schwärzen
  oder einen Testort (z. B. Linz-Mitte) einstellen.
- Browser-Rahmen, Lesezeichenleiste und Tab-Leiste **weglassen**, nur den Seiteninhalt aufnehmen.
- Datei **nicht** ins Repo committen, sondern in den Ordner legen, den Axel nennt, oder als Anhang liefern. Der Mac-Session wird der Pfad genannt.

### Bild 1: Kachel "INDI Mount Bridge" im Control Center (Folien 13, 18 und 25)

Ersetzt die in TikZ nachgezeichnete Kachel (`\PFSMcouplingpanel` in `PFSM_overview.tex`). Wichtig ist, dass man die echte Oberfläche sieht.

- Control Center öffnen: Seite **Status** (`gui_installer/status_page.html`), Port **8777**.
- Profil: **Simulator** (GSC-Himmelssimulation läuft), damit alle Bedienelemente aktiv sind.
- Die Kachel **"INDI Mount Bridge"** vollständig aufnehmen, **inklusive Himmelskarte oben in der Kachel** (die fehlt im Nachbau):
  - Quick Actions: "Sync positions (once)" in beide Richtungen, Push-To mit Send / Goto / Revert / Stop,
  - Coupling Visual / Coupling Goto mit der Anzeige "Following: PiFinder",
  - Threshold, Decouple, Multi-Point Alignment (zugeklappt ist in Ordnung), Settings (zugeklappt).
- Zwei Varianten: (a) Kopplung **Goto-Forward** aktiv, (b) Kopplung **Off**.
- Zusätzlich die **ganze Status-Seite** als Gesamtbild (Ersatz für den Gesamt-Screenshot auf Folie 11).

### Bild 2: Aktuelle Ansicht "PiFinder LX200" (Folie 17)

Das Bild auf Folie 17 ist vom **September** und zeigt eine alte Oberfläche. Ersetzen durch die aktuelle INDI-Ansicht des Treibers:

- Ansicht des Treibers **PiFinder LX200** (Control Panel in KStars/Ekos *oder* im Web Manager, was aktuell der übliche Weg ist).
- Sichtbar sein sollen: Verbindungsstatus, die gemeldete Position (RA/Dec), Poll-Intervall, TCP-Port 4030 und die Verbindungs-Registerkarte.
- Einmal mit **laufender Verbindung** aufnehmen (Position ändert sich), nicht im Fehlerzustand.

### Bild 3 (optional): App-Screens für Folie 25 "For the app: three widgets"

Folie 25 zeigt, was die StellarMate-SMOS-App von PFSM übernehmen könnte: Status-Karte, Coupling-Umschalter, Quick Actions. Falls
die Videosession ohnehin Bildschirmfotos der App hat, bitte die drei passenden Bildschirme liefern. Sonst weglassen: Axel entscheidet,
ob dort Skizzen genügen.

### Ablieferung

Pro Bild eine Zeile mit: Dateiname, Bildschirm, Version/Commit der Installation, Zeitpunkt, was zu sehen ist. Dann meldet sich die
Mac-Session, baut die Folien neu und legt sie Axel zur Abnahme vor.
