# PiFinder auf Stellarmate

*[English version](README.md)*

![PiFinder am Teleskop unter Sternenhimmel](docs/images/readme/PiFinder.jpg)

**Fragen und Diskussion: [PFSM-Discord](https://discord.gg/5c9CwdF4Bz).** GitHub ist für die Entwicklung und das Melden von Bugs und
Feature-Wünschen da, nicht für Hilfe. Hilfe steht in den Readmes und auf den Hilfeseiten des Control Centers.

> ### Release-Hinweis — v3.9.0
>
> * **Neu in 3.9.0:** Das Control Center hat ein Textfeld für PiFinders Namenssuche (Kachel PiFinder, sichtbar, solange PiFinder die Name Search zeigt), und PiFinders Webseite INDI Drivers zeigt das Control Center an und schaltet es ein und aus. Ein sehr kurzes GoTo in der GSC-Himmelssimulation wird nicht mehr für einen Sync gehalten. Im Control Center Update ausführen, auf jedem Gerät.
> * **Behoben in 3.8.2:** Hat sich der INDI-Server selbst beendet (zum Beispiel weil der PiFinder Client neu gestartet wurde), holt das Control Center Ekos und den entfernten PiFinder-Treiber zurück, und seine Prüfung auf einen hängenden Server füllt nicht mehr dessen Speicher.
> * **Behoben in 3.8.1:** Die rote Karte "Bridge stopped answering" erscheint nicht mehr nach einem Multi-Point Alignment, das die Mount Bridge selbst beendet hat, und auf einer Control Host startet das Control Center eine fehlende Mount Bridge wieder.
> * **Neu in 3.8.0:** Ein Standard-PiFinder (ohne PFSM-Patch) kann jetzt PiFinder Client einer Control Host sein: Position über seine eigene Schnittstelle, ein am PiFinder gewähltes Objekt kommt als Ziel an der Montierung an, ein Skript richtet den Treiber ein. Die Control Host zeigt und schaltet den Fake Mode des Clients (auch bei laufender GSC-Simulation), die Mount Bridge folgt einem Client im Fake Mode. Die Antwort `00:00:00` eines Standard-PiFinders wird nicht mehr als Position übernommen. Ein PFSM-PiFinder Host und ein PiFinder Client allein arbeiten wie bisher. Im Control Center Update ausführen, auf beiden Geräten.
> * **Unterstütztes StellarMate OS:** 2.5.0 und 2.4.0. Nicht auf ein neueres aktualisieren, bevor diese Seite es nennt.
> * **Noch nicht stabil:** bitte zuerst [Stand von 3.9.0](#stand-von-390-noch-nicht-stabil) lesen.
>
> Alle Änderungen: [CHANGELOG.md](CHANGELOG.md). Fehler melden: [CONTRIBUTING.md](CONTRIBUTING.md).

## Zusammenfassung

Dieses Projekt installiert, patcht und integriert das [PiFinder](https://www.pifinder.io/)-Plate-
Solving-Push-to-System in ein [StellarMate](https://www.stellarmate.com/)-Setup, sodass ein einzelner
Raspberry Pi PiFinders Plate-Solving und Objektsuche **neben** StellarMate für Astrofotografie, EAA
und vollständige Ausrüstungssteuerung betreibt. Das Setup-Skript automatisiert den gesamten Ablauf.

**Die Bausteine — und warum:**

- **Raspberry Pi** — die Plattform, die PiFinder und StellarMate ohnehin beide anvisieren.
- **PiFinder** — ein Python-basierter Push-to-Solver mit einer **Global-Shutter-Kamera** (saubere
  Plate-Solves auch während sich die Montierung bewegt). Open Source in Hard- *und* Software — genau
  das macht die Integration überhaupt machbar: Das Setup patcht ihn direkt an Ort und Stelle, statt
  ihn zu forken.
- **StellarMate** — ein gut gepflegtes Community-Projekt mit Open-Source-Kern und einem starken
  App-Ökosystem (StellarMate App, KStars/Ekos, INDI Web Manager) zum Steuern einer kompletten
  Imaging-Ausrüstung.
- **INDI** — der Kitt zwischen beiden. Beide Seiten sprechen es bereits: PiFinder stellt seine
  solvte Position als INDI-Teleskop bereit, und die optionale **Mount Bridge** koppelt das an jede
  INDI-unterstützte motorisierte Montierung — kein montierungsspezifisches Protokoll, kein
  Custom-Code pro Montierung.

**Grundprinzipien:**

- Die originale PiFinder-Software so unangetastet wie möglich lassen.
- Die einzelnen Komponenten entkoppeln, damit sie unabhängig voneinander nutzbar sind.
- Mit jeder INDI-kompatiblen Montierung funktionieren, statt das Projekt an einen bestimmten
  Hersteller zu binden.
- Die bestehenden Fähigkeiten von KStars, Ekos, INDI und SkySafari wiederverwenden.
- Die Integration schlank und fokussiert halten, statt Funktionalität zu duplizieren, die das
  INDI-Ökosystem bereits bietet.

(Die INDI-integrationsspezifische Ausarbeitung davon — Build-Entscheidungen, Treiber-Architektur —
lebt in [Readme_design_decisions_de.md](Readme_design_decisions_de.md).)

> ### **Haftungsausschluss**
>
> * Dies ist ein Community-Projekt und steht in keiner offiziellen Verbindung zu PiFinder oder Stellarmate.
> * Die Nutzung dieser Skripte erfolgt auf eigenes Risiko. Der Autor haftet nicht für Schäden an Hardware oder Software.
> * Dieser Ablauf wurde mit der in `version.txt` angegebenen PiFinder-Version getestet.

> ### **Aktuell gepinnte Versionen**
>
> * Gepinnt auf **PiFinder 2.6.4** auf **StellarMate OS 2.5.0 und 2.4.0** (Arch Linux) über `version.txt` /
>   `pifinder_stellarmate_setup.sh` — ein fester Release-Tag, nicht der bewegliche HEAD des upstream
>   `release`-Branches. PFSM 3.2.1 auf einem Pi 5 getestet, 3.4.0 auf x86 (QEMU/KVM-VM); Pi 4 steht aus —
>   [Versionskompatibilität](#versionskompatibilität) hat die Details.
> * **Pi 5 Tastatur** — ein Geekworm-X1203-UPS-Shield belegt GPIO 16 gemeinsam mit Tastatur-
>   Spalte 0 (Tasten 7/4/1/LEFT), die Spalte fällt aus. Hardware-Konflikt zwischen den zwei
>   Aufsteck-Boards, nur mit diesem Shield; eine [Numpad-Bridge](Readme_KeyboardBridge_de.md) umgeht
>   das.
> * **INDI-Integration** — eigenständiger LX200-Treiber + optionale Mount-Bridge-Kopplung,
>   Ende-zu-Ende verifiziert gegen eine echte Skywatcher-EQ5 / OnStepX-Montierung. Siehe
>   [Readme_PiFinder_LX200_de.md](Readme_PiFinder_LX200_de.md).
> * **Control Center** — Installationen/Updates, Hardware-Checkliste, Umschaltung Real / Full
>   Simulation / Fake Mode, die Mount Bridge und Reboot/Shutdown, in einer lokalen Webseite. Siehe
>   [Readme_ControlCenter_de.md](Readme_ControlCenter_de.md); ausgelieferte Änderungen in
>   [CHANGELOG.md](CHANGELOG.md).

---

## Stand von 3.9.0: noch nicht stabil

3.9.0 ist ein Release für alle, die beim Testen helfen möchten. Es lief **eine Nacht unter echtem Himmel** (siehe unten); weitere Nächte und andere Aufbauten fehlen noch.

| Bereich | Stand |
|---|---|
| Echter Himmel | Erste Nacht unter echtem Himmel (2026-12-05, etwa 19:00-00:00, PFSM 3.4.0 auf dem Raspberry Pi 5, SMOS 2.4.0): eine lange Aufnahme-Session auf M33 mit 80-mm-APO, Player One Ares-C Pro, Guiding mit ZWO ASI120MM Mini, OnStep-Montierung, Ekos-Profil "PFSM Pi5"; KStars/Ekos vom Laptop, StellarMate-App vom Tablet und SkySafari gleichzeitig. Die PiFinder-Kamera (IMX296, libcamera 0.7.x) hat die ganze Nacht am echten Himmel gelöst (etwa 1.100 Lösungen im Journal). Die Himmelshelligkeit (SQM) fand keine brauchbaren Sterne und schreibt bei jeder Lösung einen Fehler ins Log - harmlos, aber laut |
| Bisher getestet | Raspberry Pi 5 mit simuliertem Himmel ("Real Hardware + GSC Simulation") und den INDI-Simulatoren; ein echter OnStep-Controller drinnen mit simuliertem PiFinder-Himmel; automatischer Regressionslauf (`test_tools/run_regression.sh`) |
| Der Inhalt von 3.9.0 (`dev` d3837d7, 2026-12-31), simulierter Himmel und Telescope Simulator, keine echte Montierung | Alle Tests von `run_regression.sh driver` auf **stellarmate-lk** (x86_64, SMOS 2.5.0), in drei parallelen Gruppen: **107 bestanden, 0 fehlgeschlagen**. stellarmate-lk, ein Raspberry Pi 5, ein Raspberry Pi 4 und eine x86_64-VM wurden über das Control Center auf d3837d7 aktualisiert. Auf Pi 5, Pi 4 und VM, jeweils über das eigene Control Center und den eigenen PiFinder: Das Namensfeld tippte 6 von 6 Namen mit PiFinders Multi-Tap-Tasten (auf dem Pi 4 bis zu 19 s je Name), "Off" und "On" der neuen Karte stoppten und starteten das Control Center; "Off" ohne Anmeldung wurde abgewiesen. **Nicht getestet:** das Anklicken der neuen Felder im Browser an einem Gerät, T9 mit diesem Stand (vor dem Merge auf dem Pi 5 getestet), das kurze GoTo an einem Gerät, Live-Gruppe und Kameratest, echter Himmel oder echte Montierung |
| Der Inhalt von 3.8.2 (`dev` 35bdd45, 2026-12-31), simulierter Himmel und Telescope Simulator, keine echte Montierung | Alle Tests von `run_regression.sh driver` auf **stellarmate-lk** (x86_64, SMOS 2.5.0), in drei parallelen Gruppen: **103 bestanden, 0 fehlgeschlagen**. stellarmate-lk, ein Raspberry Pi 5 und ein Raspberry Pi 4 wurden über das Control Center auf 35bdd45 aktualisiert; Dienste, Profile und INDI-Geräte liefen an, kein hängender Server wurde gemeldet. **Nicht getestet:** die in PR #893 offen genannten Fälle der Selbstheilung, die neue Serverprüfung über Stunden, Live-Gruppe und Kameratest, echter Himmel oder echte Montierung |
| Der Inhalt von 3.8.1 (`dev` 9d5909a, 2026-12-29), simulierter Himmel und Telescope Simulator, keine echte Montierung | Alle Tests von `run_regression.sh driver` auf **stellarmate-lk** (x86_64, SMOS 2.5.0), in drei parallelen Gruppen: **103 bestanden, 0 fehlgeschlagen**. Am laufenden System (stellarmate-lk als Control Host ohne PiFinder-Hardware, ein Raspberry Pi 5 als PiFinder Client): ein Multi-Point Alignment mit ausgeschalteter Kopplung (3 von 3 Punkten), dessen Statusantworten durch die Seite wiedergegeben wurden: danach keine rote Karte; der Prozess der Mount Bridge wurde beendet: Das Control Center holte sie nach 142 s selbst zurück. Die Live-Gruppe und der Kameratest wurden **nicht** erneut ausgeführt; die Ergebnisse von 3.8.0 unten gelten weiter für alles, was diese Änderungen nicht berührt. **Nicht getestet:** die Seite im Browser, die anderen Geräte mit 3.8.1, echter Himmel oder echte Montierung mit 3.8.1 |
| Der Inhalt von 3.8.0 (`dev` 8336977, 2026-12-21), simulierter Himmel und INDI-Simulatoren, keine echte Montierung | `run_regression.sh driver` auf **stellarmate-lk** (x86_64, Arch Linux): **103 bestanden, 0 fehlgeschlagen**; die Offline-Gruppe auf der VM (stellarmate-vm, x86_64): **81 bestanden, 0 fehlgeschlagen**. Neu in 3.8.0: ein Standard-PiFinder v2.6.4 als PiFinder Client. Geprüft mit PiFinders eigenem, unverändertem Positionsserver (Test `stock_pos_server_test.py`), mit zwei echten Aufzeichnungen von `/api/status` eines Standard-PiFinders (Pi 5, Fake-Hardware) für die Mount Bridge, mit einem Stand-in des Webservers für das gewählte Objekt, und das Skript `bin/install_stock_pifinder_client.sh` auf einem Raspberry Pi 5 (Dienst läuft, Treiber verbunden, `remove` räumt auf). Ein echter Standard-PiFinder wurde 300 s lang abgefragt: nur echte Positionen und vor der ersten Lösung der ausgedachte Wert `+00*00'01`. Die Live-Gruppe und der Kameratest wurden **nicht** erneut ausgeführt. **Nicht getestet** (Issue [#879](https://github.com/apos/PiFinder_Stellarmate/issues/879)): ein echter Standard-PiFinder von SD-Karte, der echte Login am Standard-PiFinder (Benutzer `pifinder`), GoTo, Sync und Alignment über die Bridge mit einem Standard-Client, der Dienst des Skripts auf Debian, der Treiberbau gegen INDI 1.8.8, echter Himmel oder echte Montierung mit 3.8.0 |
| Der Inhalt von 3.7.2 (`dev` bf28595, 2026-12-17), simulierter Himmel und INDI-Simulatoren, keine echte Montierung | `run_regression.sh driver` auf **stellarmate-lk** (x86_64, SMOS 2.5.0): **97 bestanden, 0 fehlgeschlagen**; die Offline-Gruppe auf der VM (stellarmate-vm, x86_64): **80 bestanden, 0 fehlgeschlagen**. Neu in 3.7.2 und auf echten Geräten geprüft (stellarmate-lk als Control Host, Raspberry Pi 5 mit IMX296-Kamera als PiFinder Client): das Synchronisieren unter dem Horizont (PiFinder-Position 20 Grad unter dem Horizont eingespielt: ohne den Bestätigungsschalter lehnt die Mount Bridge ab, mit ihm wird der Sync gesendet und der Schalter ist verbraucht; der Pi 5 selbst lehnt die Anfrage ab) und die Statusantwort des Clients (Echtmodus: Port 8080; Pi 5 im Fake Mode: Port 8081, Fake-Standort, die Zeit- und Standortprüfung findet den PiFinder; Pi 5 danach wieder im Echtmodus). Der Telescope Simulator nahm den Sync nicht als schlichte Position (sein Alignment-Modell macht daraus einen Modellpunkt); ein echtes OnStep nimmt ihn als Position, das wurde nicht versucht. Die Live-Gruppe und der Kameratest wurden **nicht** erneut ausgeführt; die Ergebnisse von 3.7.0 unten gelten weiter für alles, was diese Änderungen nicht berührt. **Nicht getestet:** echter Himmel oder echte Montierung mit 3.7.2, ein Standard-PiFinder als PiFinder Client, die Seite (Bestätigungsdialog, Modus-Zeile) im Browser, ein PiFinder Host mit eigener Montierung mit 3.7.2 über die automatischen Tests hinaus |
| Der Inhalt von 3.7.1 (`dev` 71b51c7, 2026-12-17), simulierter Himmel und INDI-Simulatoren, keine echte Montierung | `run_regression.sh driver` auf **stellarmate-lk** (x86_64, SMOS 2.5.0): **93 bestanden, 0 fehlgeschlagen**; die Offline-Gruppe auf der VM (stellarmate-vm, x86_64): **77 bestanden, 0 fehlgeschlagen**. Neu in 3.7.1 und auf echten Geräten geprüft: der Schreibweg vom Control Host zum PiFinder Client (stellarmate-lk als Control Host, Raspberry Pi 5 als PiFinder Client: Ping, falsches Passwort abgewiesen, ein Raspberry Pi 4 ohne die Änderung wird als ältere Version gemeldet) und das Setzen des KStars-Standorts des Clients vom Control Host aus (der Standort des Pi 5 wurde geändert und zurückgesetzt). Der Stopp des Multi-Point-Alignments unter dem Horizont wurde gegen die echte Mount Bridge und den Telescope Simulator gemessen (ohne die Änderung galten alle drei Punkte als bestätigt, die niedrigste gemeldete Höhe war -31,5 Grad; mit ihr brach das Alignment auf dem Weg zum ersten Punkt bei -34 Grad ab). Die Live-Gruppe (`run_regression.sh live --move`) und der Kameratest wurden für 3.7.1 **nicht** erneut ausgeführt; die Ergebnisse von 3.7.0 unten gelten weiter für alles, was diese Änderungen nicht berührt. **Nicht getestet:** echter Himmel oder echte Montierung mit 3.7.1, ein Standard-PiFinder als PiFinder Client, die Schaltflächen des Control Hosts im Browser |
| Der Inhalt von 3.7.0 (`dev` 0c25b2b, 2026-12-15), simulierter Himmel und INDI-Simulatoren, keine echte Montierung | `run_regression.sh driver` (die Mount Bridge gegen Ersatzgeräte, der PiFinder-LX200-Treiber gegen einen PiFinder-Ersatz, der spät antwortet, alle Offline-Tests): **stellarmate-lk** (x86_64, 4 Kerne, 15 GB, SMOS 2.5.0) **92 bestanden, 0 fehlgeschlagen**; **Raspberry Pi 5** (4 Kerne, 8 GB, SMOS 2.5.0) **92 bestanden, 0 fehlgeschlagen**; **Raspberry Pi 4 Model B** (4 Kerne, 4 GB, SMOS 2.5.0) **92 bestanden, 0 fehlgeschlagen**. Auf dem Pi 4 zusätzlich die Live-Gruppe (`run_regression.sh live --move`: GoTo-Verfolgung und Nachjustieren, Multi-Point Alignment, dabei fährt der Telescope Simulator): **81 bestanden, 0 fehlgeschlagen**. Die Offline-Gruppe allein auf dem Pi 4: 76 bestanden, 0 fehlgeschlagen (ein erster Lauf hatte 74 bestanden und 2 fehlgeschlagen, weil gleichzeitig ein Update des Control Centers lief; beide Tests bestanden einzeln). Die Live-Gruppe auf dem Raspberry Pi 5 (2026-12-16): **81 bestanden, 0 fehlgeschlagen**. Ein Lauf am Abend davor war nicht verwertbar: Der indiserver des Pi 5 (libindi 2.2.6 aus dem KStars-Flatpak) hing, während stellarmate-lk als Remote-Client daran angeschlossen war ([#821](https://github.com/apos/PiFinder_Stellarmate/issues/821)); der Lauf oben lief ohne angeschlossenes stellarmate-lk. Die Korrektur für den Hänger ist in INDI gemergt ([indilib/indi#2583](https://github.com/indilib/indi/pull/2583)), steckt aber in keinem INDI-Release; derselbe Hänger trat nach etwa 90 Minuten auch auf stellarmate-lk auf und war nach dem Neustart des Profils weg. **Kamera** (IMX296, libcamera 0.8.0): Aufnahmen über PiFinders eigenen Kameracode auf Raspberry Pi 4 und Pi 5, drinnen, ohne Sterne. Seit 3.7.0 führt GitHub bei jedem Pull Request die Offline-Gruppe (76 Tests) aus. **Neuinstallation (Raspberry Pi 4, 2026-12-16):** simuliert mit `bin/simulate_fresh_install.sh --mode=fresh` (Dienste, der `[pi4]`-Abschnitt in `config.txt`, Swapfile, zusätzliche Paketquellen und das PiFinder-Verzeichnis entfernt), Neustart, dann das dokumentierte Setup (`pifinder_stellarmate_setup.sh`, zwei Läufe, weil der erste nach dem Anlegen der Python-Umgebung anhält): „No critical warnings", 4 min 1 s; nach einem Kaltstart sind `pifinder`, das Control Center und `ekoslive` aktiv, PiFinder löst wieder, Offline-Gruppe 76 bestanden, 0 fehlgeschlagen, Treibergruppe 92 bestanden, 0 fehlgeschlagen. Am Ende meldete das Setup `error: smos: key ... is unknown / keyring is not writable` (das Setup endete trotzdem sauber). Eine Neuinstallation auf einem Raspberry Pi 5 oder einem x86-Rechner wurde nicht getestet. **Nicht getestet:** ein echter Himmel oder eine echte Montierung mit 3.7.0, ein Standard-PiFinder als PiFinder Client |
| x86 (stellarmate-vm, QEMU/KVM, StellarMate OS 2.5.0) | SMOS-Update 2.4.0 → 2.5.0 über StellarMate Tools, Neustart (Booteintrag, Kernel und neues System vorher geprüft), Restore über das Control Center ("No critical warnings", alle Pakete aus `bin/package.list` wieder da). Danach der Inhalt von 3.6.0 (`dev` ca8421e): voller Regressionslauf (`run_regression.sh all --move`: Gruppen offline, driver und live) mit simuliertem Himmel und den INDI-Simulatoren, KStars lief: **74 bestanden, 1 fehlgeschlagen** - `live_goto_refine` scheiterte, weil eine Videoaufnahme gleichzeitig denselben Telescope Simulator und KStars steuerte (eine zweite Fahrt nach dem Stopp, die der Test nicht geschickt hatte); einzeln nach frischem Himmel wiederholt: alle 14 Prüfungen bestanden, der Stopp-Fall auch 3 von 3. `bridge_set_position_test`, `onstep_controller_test` und `live_alignment` bestanden. Objektbilder: Download mit Pause/Resume, Kopie aus der SMB-Freigabe "Pictures" (identisch mit der Quelle) und in einen Ordner, alle 16.047 Objekte mit Bild. Früher: 3.4.0 unter SMOS 2.4.0 68 bestanden, 0 fehlgeschlagen; eine Neuinstallation auf x86 nicht getestet |
| x86 (stellarmate-lk, Thin-Client, StellarMate OS 2.5.0) | der Inhalt von 3.6.0 (`dev` 4aa9882, dazu die SD-Karten-Korrektur gegen seine Mounts geprüft): Update RC 0, Offline-Regression **54 bestanden, 0 fehlgeschlagen**; Objektbilder: Download ohne WDS mit Pause/Resume (16.047 Objekte in etwa 10 min), Kopie in die SMB-Freigabe "Pictures" mit Pause/Resume und zurück (identisch). Dort erschien die eingebaute SD-Karte mit einem zweiten StellarMate OS als "USB drive" mit Eject (behoben). Früher: 3.4.0 voller Regressionslauf 67 bestanden, 1 fehlgeschlagen (bei Wiederholung bestanden). Die echte Montierung dieses Rechners wurde nicht benutzt |
| Raspberry Pi 5 (NVMe-Boot, StellarMate OS 2.4.0 → 2.5.0) | SMOS-Update über StellarMate Tools mit dem Inhalt von 3.6.0 (`dev` 00dfc57): die Karte „SMOS 2.5.0 is installed, not booted yet" erschien vor dem Neustart, Post-Update über die Karte, dann „Ready to reboot"; der Neustart über StellarMate Tools startete das neue System von NVMe (`smos-pre-reboot-fix` lief beim echten Herunterfahren, 0,7 s, nichts mehr zu korrigieren); die Seite auf Port 8777 bot den Restore an, Restore darüber: „No critical warnings", PiFinder, Control Center, die PFSM-INDI-Treiber, KStars und die Zusatzpakete (vim, tmux, uv, wireguard-tools) wieder da. Kamerabibliotheken: libcamera 0.8.0 unter SMOS 2.5.0, die Kamera wurde mit 0.7.x getestet - vor einer Nacht mit Test Hardware prüfen |
| Raspberry Pi 4 (StellarMate OS 2.5.0) | SMOS-Update 2.4.0 → 2.5.0 und Restore (dabei fiel der in 3.6.0 behobene Fehler „Restore vor dem Neustart" auf); Update auf `dev` 224d71f RC 0 |
| Raspberry Pi 4 / Pi 5 (StellarMate OS 2.4.0) | Update auf 3.4.1 über das Control Center: beide endeten mit "Ekos did not connect again" (behoben in 3.4.2). Offline-Regression mit 3.4.1 51 bestanden, 0 fehlgeschlagen auf beiden; mit der Korrektur von 3.4.2 52 bestanden, 0 fehlgeschlagen auf beiden und auf stellarmate-lk. Update mit der Korrektur auf dem Pi 5 (Profil mit Autostart): Profil lief nach 8 s von selbst, kein Startbefehl, Ekos verbunden, keine kritische Warnung. Eine Neuinstallation mit 3.x auf einem Pi 4 nicht getestet |
| Standard-PiFinder (eigene SD-Karte) als **PiFinder Client** | nicht getestet |
| Kombination **Control Host / Client** | grundsätzlich lauffähig, nicht ausführlich getestet |
| Echtes Mount | eine ganze Nacht mit einer echten OnStep-Montierung (siehe *Echter Himmel*); GoTo-Verfolgung, Nachjustieren und OnStep-Alignment der Mount Bridge wurden in dieser Nacht nicht eigens geprüft, nur mit simuliertem Himmel; eine physische Handsteuerung nicht gesondert probiert (sie sendet dieselben Netzwerk-Befehle) |
| OnStep über **USB/seriell** | ein GoTo vom Controller wird bis zum Endpunkt der Fahrt verfolgt (mit einem Ersatztreiber gesehen; die zugrunde liegenden Signale sind an einem echten OnStep gemessen). Das Multi-Point Alignment sendet nur Syncs |
| Kamera und Himmel | eine Nacht mit dem gepinnten PiFinder 2.6.4 unter SMOS 2.4.0 (libcamera 0.7.x, siehe *Echter Himmel*). Unter SMOS 2.5.0 (libcamera 0.8.0) lief PiFinder bis 3.6.1 mit seiner Debug-Kamera; mit 3.6.1 auf dem Pi 5: PiFinder öffnet die Kamera, Bild bei abgedecktem Scope (noch kein Himmel) |
| Simulierter Himmel | einzelne Sternfelder werden nicht oder falsch gelöst ([#697](https://github.com/apos/PiFinder_Stellarmate/issues/697)); eine unsichere Lösung benutzt die Mount Bridge nicht und bewegt nichts; *Das Teleskop zeigt auf …* mit dem Telescope Simulator: Sein Treiber macht aus einem Sync einen Punkt seines eigenen Alignment-Modells, der Punkt wird daher oft nicht übernommen; die Bridge meldet das und bewegt nichts (eine echte OnStep nimmt einen Sync als schlichte Position) |
| Unsichere Plate-Solves | die Grenze der Mount Bridge (Irrtumswahrscheinlichkeit 1e-8) stammt aus Simulationsdaten. Unter echtem Himmel mit wenigen Sternen kann sie eine richtige Lösung ablehnen: dann "Solve certainty" im INDI-Panel senken (0 nimmt jede Lösung) |
| **SMOS-Updates** | ein Update kann alles außerhalb von `/home` entfernen: danach den Post-Update-Schritt ausführen (Karte im Control Center oder `bin/restore_after_smos_update.sh`). Auf Geräten, die von NVMe/USB mit umbenannten Partitionen booten (damit eine SD-Notfallkarte parallel möglich ist), kann ein Update das Gerät unbootbar machen, wenn der Boot-Fix nicht vor dem Neustart läuft ([#561](https://github.com/apos/PiFinder_Stellarmate/issues/561); auf einem Pi 5 mit SMOS 2.4.0 → 2.5.0 funktionierend gesehen); Details unter [SMOS-Updates](#smos-updates) |
| Pi-5-Tastatur | eine Spalte fällt mit einem Geekworm-X1203-UPS aus (siehe oben) |
| Neuere PiFinder-Versionen | PiFinder 3.x (Beta) wird nicht unterstützt; PFSM installiert die gepinnte Version |
| Dokumentation | noch keine geschriebene HowTo-Anleitung; die HowTo-Videos sind noch nicht veröffentlicht (siehe [Anwendungsfälle und HowTo-Videos](#anwendungsfälle-und-howto-videos)) |

Alles weitere Offene: [Issues](https://github.com/apos/PiFinder_Stellarmate/issues) und das
[GitHub-Projekt](https://github.com/users/apos/projects/15).

---

## Inhaltsverzeichnis

1. [Stand von 3.9.0](#stand-von-390-noch-nicht-stabil)
2. [Schnellstart](#schnellstart)
3. [Hauptfunktionen & Änderungen](#hauptfunktionen--änderungen)
4. [Anwendungsfälle und HowTo-Videos](#anwendungsfälle-und-howto-videos)
5. [Hardware-Anforderungen](#hardware-anforderungen)
6. [Installation](#installation)
7. [Nach der Installation: PiFinders "PFSM"-Seite](#nach-der-installation-pifinders-pfsm-seite)
8. [Ports](#ports)
9. [Der INDI-Treiber](#der-indi-treiber)
10. [SMOS-Updates](#smos-updates)
11. [Versionskompatibilität](#versionskompatibilität)
12. [Roadmap](#roadmap)
13. [Deinstallation](#deinstallation)
14. [Siehe auch](#siehe-auch)

---

## Schnellstart

**1. Browser-Installation (empfohlen)**

```bash
git clone https://github.com/apos/PiFinder_Stellarmate.git
cd PiFinder_Stellarmate
bash gui_installer/launch_setup_gui.sh
```

Das Skript gibt jede Adresse aus, unter der die GUI erreichbar ist (eine Zeile pro
Netzwerkschnittstelle), und öffnet sie automatisch im Browser:

```
Starting setup GUI webserver...
Webserver started.
   Setup GUI reachable at:
     http://192.168.1.23:8777/
   Login: any username, password = your stellarmate system password
   (protects the page itself plus Reinstall/Update/Reboot; /state,
   /log and /shutdown stay reachable without login)
   To stop: gui_installer/launch_setup_gui.sh --shutdown-webserver
```

Auf einer frischen StellarMate-OS-Installation ist das Benutzername `stellarmate`, Passwort
`smate` — der StellarMate-OS-Standard, kein projektspezifisches Geheimnis (ändern, falls noch
nicht geschehen).

Öffne von jedem anderen Gerät im gleichen Netzwerk aus direkt eine dieser URLs (keine
Desktop-Sitzung auf dem Pi nötig). Details siehe
[Setup-GUI / Control Center](#setup-gui--control-center-empfohlen).

<table>
<tr>
<td align="center">
<a href="docs/images/readme/cc_full_page.png"><img src="docs/images/readme/cc_full_page.png" width="460"></a><br>
<sub>Das Control Center, von einem beliebigen Browser im Netzwerk geöffnet — keine Desktop-Sitzung auf dem Pi nötig (Real Hardware + GSC Simulation gezeigt)</sub>
</td>
</tr>
</table>

**Stable vs. Beta**: der Clone oben checkt standardmäßig `main` aus (**Stable**, das zuletzt
getaggte Release). Die eigene **Install or Update**-Kachel des Control Centers hat dafür einen
**PFSM Source Branch**-Dropdown, um auf `dev` (**Beta**, der laufende Entwicklungs-Branch)
umzuschalten — oder zurück auf `main` — für jede Installation/Reinstallation/jedes Update ab dann,
ganz ohne manuelles `git checkout`:

<table>
<tr>
<td align="center" width="50%">
<a href="docs/images/readme/cc_branch_stable.png"><img src="docs/images/readme/cc_branch_stable.png" width="380"></a><br>
<sub><b>main (stable)</b> ausgewählt</sub>
</td>
<td align="center" width="50%">
<a href="docs/images/readme/cc_branch_beta.png"><img src="docs/images/readme/cc_branch_beta.png" width="380"></a><br>
<sub><b>dev (beta)</b> ausgewählt</sub>
</td>
</tr>
</table>

**2. Terminal-Installation**

```bash
git clone https://github.com/apos/PiFinder_Stellarmate.git
cd PiFinder_Stellarmate
./pifinder_stellarmate_setup.sh
```

Hier gibt es kein Dropdown — Branch vor dem Skript-Aufruf direkt per git wechseln, z. B.
`git clone -b dev https://github.com/apos/PiFinder_Stellarmate.git` für **Beta**, oder
`git checkout main` / `git checkout dev` in einem bestehenden Checkout.

Alle Details: [Installation](#installation).

> **Nächster Schritt in jedem Fall: Equipment-Profil wählen — die PiFinder-Treiber trägt das Control Center ein.**
> Eine fertige Installation allein macht PiFinder noch nicht über INDI/KStars/SkySafari nutzbar: Es
> braucht ein eigenes Equipment-Profil (einmal in der StellarMate App oder im Web Manager anlegen,
> `http://<pi-adresse>:8624`; der schreibgeschützte "Simulators"-Standard zählt nicht). In der
> Kachel **INDI Mount Bridge** des Control Centers dieses Profil wählen und eine **Rollen**-Karte oder
> **One-Click Setup** anklicken — die PiFinder-Treiber werden dann für dich eingetragen, von Hand
> ist nichts anzuhaken.
> Siehe [Readme_ControlCenter_de.md — Als Nächstes: Equipment-Profil einrichten](Readme_ControlCenter_de.md#als-nächstes-equipment-profil-einrichten).

---

## Hauptfunktionen & Änderungen

Dieses Setup passt die Standard-PiFinder-Installation an, um sie besser mit Stellarmate zu integrieren:

*   **Automatisierte Installation:** Ein einziges Skript kümmert sich um das Herunterladen der richtigen PiFinder-Version, das Anlegen einer Python-Virtual-Environment, die Installation der Abhängigkeiten und das Anwenden aller notwendigen Patches.
*   **INDI-Integration für KStars/Ekos & SkySafari:** Ein eigenständiger `PiFinder LX200`-INDI-Treiber meldet PiFinders gesolvte Position und leitet GoTo-Anfragen als Push-to-Ziel an PiFinder weiter. Ein optionaler `PiFinder Mount Bridge`-Treiber kann diese Position an jeden echten INDI-Mount-Treiber koppeln (Verify/Alert, Auto-Correct bei Drift, oder vollständiges event-basiertes GoTo-Weiterreichen). Linkt direkt gegen System-`libindi` — kein INDI-Source-Checkout, kein kompletter INDI-Build nötig. Wird automatisch vom Haupt-Setup-Skript gebaut und installiert — siehe [Readme_PiFinder_LX200_de.md](Readme_PiFinder_LX200_de.md) für die technische Referenz und bebilderte Einrichtungsschritte (Web-Manager-Profil, INDI Control Panel, KStars/Ekos, SkySafari).
*   **Stellarmate-GPS-Integration:** PiFinder ist so konfiguriert, dass es Stellarmate/KStars als GPS-Quelle nutzt — ein separates GPS-Modul am PiFinder ist damit überflüssig.
*   **Netzwerkverwaltung deaktiviert:** Alle Netzwerk-Konfigurationsoptionen (WLAN-Modus, AP/Client-Umschaltung) wurden aus PiFinders OLED-Menü und Weboberfläche entfernt. Das verhindert Konflikte, da Stellarmate für die gesamte Netzwerkverwaltung zuständig ist.
*   **Robustes Patchen:** Änderungen werden über `diff`-Patches angewendet, was den Prozess zuverlässiger und wartbarer macht als manuelle Dateiänderungen.
*   **Kompatibilität:** Die Skripte sind für Raspberry Pi 4 und Pi 5 unter Stellarmate OS (Arch Linux) ausgelegt. Beide werden vollständig unterstützt — den aktuellen Stand pro Pi siehe Versions-Banner oben.
*   **Umfassende IP-Adress-Anzeige:** Die Weboberfläche und der OLED-Statusbildschirm des Geräts zeigen jetzt alle verfügbaren Nicht-Localhost-IP-Adressen an, was die Netzwerksichtbarkeit verbessert.
*   **Dynamischer Nutzer:** Die Authentifizierung der Weboberfläche wurde so gepatcht, dass sie den aktuellen Systemnutzer (z.B. `stellarmate`) statt eines fest hinterlegten Standardnutzers verwendet.
*   **Passwortgeschützte Setup-GUI:** Der Webserver von `gui_installer/` (destruktive Reinstall/Update/Reboot-Aktionen) verlangt jetzt dasselbe Systemnutzer-Passwort wie PiFinders eigener Remote-Login, geprüft via PAM — kein separates Passwort zu merken.

## Anwendungsfälle und HowTo-Videos

Was du mit PFSM tust, einmal durchnummeriert und dauerhaft gleich (U1, U2, ...). Zu jedem Anwendungsfall gibt es ein kurzes
HowTo-Video. Aufgenommen wird auf einer Testmaschine mit Simulatoren (Telescope Simulator, GSC-Himmelssimulation); die
Titelkarte jedes Videos nennt die Versionen der Aufnahme (PFSM, PiFinder, SMOS, KStars, INDI).

| Nr. | Anwendungsfall | Video |
|---|---|---|
| U1 | **GoTo aus der StellarMate App:** die Montierung fährt, landet etwas daneben, PiFinder löst den Himmel und die Mount Bridge korrigiert nach | aufgenommen, *noch nicht veröffentlicht* |
| U2 | **Irgendwo aufstellen, dann Sync mount from PiFinder:** das Sky-Panel zeigt, wohin PiFinder zeigt; ein Klick, und Montierung und PiFinder stimmen überein | aufgenommen, *noch nicht veröffentlicht* |
| U3 | **Multi-Point Alignment** mit zwei Sternen um das Ziel, danach ein neues Ziel | aufgenommen, *noch nicht veröffentlicht* |
| U4 | **GoTo aus KStars auf "PiFinder LX200":** das Ziel geht an PiFinder (Push-To), die Montierung folgt in der GoTo-Kopplung | geplant |
| U5 | **Mit den Richtungstasten nachstellen** nach der Ankunft: die neue Position bleibt | geplant |
| U6 | **Stopp während eines GoTo:** danach fährt nichts weiter | geplant |
| U7 | **Teleskop angestoßen:** eine Frage-Karte; neue Position übernehmen oder zurück zum Ziel | geplant |
| U8 | **Dobson ohne GoTo:** nur Push-To, mit der Wahl des Modus | geplant |
| U9 | **PiFinder Client und Control host:** PiFinder auf einem Gerät, die Montierung auf einem anderen | geplant |
| U10 | **Ekos-Profil und One-Click Setup:** die Setup-Checkliste wird Schritt für Schritt grün, mit Selbstheilung | geplant |
| U11 | **Kopplungsmodi im Vergleich:** Verify/Alert only, Auto-correct (Sync), GoTo | geplant |
| U12 | **Unter dem Horizont:** die Montierung verweigert Sync oder GoTo, eine Recovery-Karte erscheint | geplant |

## Hardware-Anforderungen

### Raspberry Pi 4 *(funktioniert für Basis-Aufgaben)*

| Komponente | Anforderung |
|---|---|
| RAM | ≥ 4 GB (absolutes Minimum — 2 GB nicht möglich) |
| Speicher | USB-3.0-NVMe-HAT (**zwingend** — SD-Karte reicht nicht aus) |
| Strom | Power-HAT ≥ 5 A (**zwingend** — USB-Strom reicht nicht aus) |

### Raspberry Pi 5 *(empfohlen)*

| Komponente | Anforderung |
|---|---|
| RAM | > 4 GB (≥ 8 GB empfohlen) |
| Speicher | NVMe-HAT mit PCIe (**zwingend** — SD-Karte reicht nicht aus) |
| Strom | Power-HAT ≥ 5 A (**zwingend** — USB-C PD 5 A kann funktionieren) |

> **Hinweis zur Kamera (Pi 5):** Der Pi 5 nutzt einen **15-poligen FFC-CSI-Anschluss**, während der Pi 4 22-polig ist. Für den Anschluss des PiFinder-Kameramoduls an einen Pi 5 wird ein Adapterkabel benötigt.

---

## Installation

Der Einrichtungsprozess ist bewusst einfach gehalten. Er führt dich durch eine Neuinstallation oder die Aktualisierung einer bestehenden.

### Voraussetzungen

*   Ein Raspberry Pi 4 oder Pi 5 mit PiFinder-Hardware (Hat, Display, Kamera usw.).
*   **Eine aktuelle StellarMate-OS-(SMOS-)Installation — die einzige unterstützte Basis.** Getestet mit
    StellarMate OS 2.5.0 und 2.4.0 (Arch Linux); das Setup-Skript warnt (fährt aber fort),
    falls deine SMOS-Version keine davon ist. **Die Installation auf einem
    Stock-PiFinder-OS-Image wird nicht unterstützt** — die gesamte Existenzberechtigung dieses
    Projekts ist die StellarMate-Integration (INDI, KStars/Ekos, der Web Manager, die App), die ein
    Stock-PiFinder-OS gar nicht bereitstellt — es gäbe also nichts, womit integriert werden könnte.
*   Grundlegende Vertrautheit mit der Linux-Kommandozeile.

### Einrichtungsschritte

1.  **Hardware-Schnittstellen aktivieren:**
    SPI und I2C werden vom Setup-Skript automatisch über `/boot/config.txt` aktiviert. Auf Stellarmate OS (Arch Linux) ist kein manueller Schritt nötig. `raspi-config` ist auf dieser Plattform nicht verfügbar.

2.  **Repository klonen:**
    Öffne ein Terminal auf deinem Stellarmate-Gerät und klone dieses Repository:
    ```bash
    git clone https://github.com/apos/PiFinder_Stellarmate.git
    cd PiFinder_Stellarmate
    ```

3.  **Setup-Skript ausführen:**
    Führe das Haupt-Setup-Skript aus. Es erkennt, ob bereits eine PiFinder-Installation existiert, und bietet dir entsprechende Optionen.
    ```bash
    ./pifinder_stellarmate_setup.sh
    ```

    *   **Falls kein PiFinder gefunden wird:** Das Skript klont das offizielle PiFinder-Repository und wendet alle nötigen Patches an.
    *   **Falls PiFinder gefunden wird:** Du wirst gefragt, ob du:
        *   **1. Von Grund auf neu installieren möchtest:** Löscht das bestehende PiFinder-Verzeichnis vollständig und führt eine Neuinstallation durch.
        *   **2. Aktualisieren möchtest:** Setzt dein lokales PiFinder auf den gepinnten Release-Tag dieses Projekts zurück (siehe `version.txt`) und wendet alle Patches erneut an.

4.  **Python-Virtual-Environment (nur beim ersten Durchlauf):**
    Beim ersten Ausführen des Skripts auf einem frischen System stoppt es, nachdem eine Python-Virtual-Environment (`.venv`) angelegt wurde. Du musst diese manuell aktivieren und das Skript erneut ausführen, um die Installation der Abhängigkeiten abzuschließen. Das Skript zeigt dir die genauen Befehle an, die etwa so aussehen:
    ```bash
    source /home/stellarmate/PiFinder/python/.venv/bin/activate
    ./pifinder_stellarmate_setup.sh
    ```
    Danach wird die Installation abgeschlossen, die PiFinder-Dienste werden gestartet, und die
    PiFinder-LX200- + Mount-Bridge-INDI-Treiber werden automatisch gebaut und installiert — siehe
    [Der INDI-Treiber](#der-indi-treiber) unten für das Web-Manager-Profil-Setup.

### Setup-GUI / Control Center (empfohlen)

Statt die rohe Terminal-Ausgabe zu beobachten: `gui_installer/` bietet eine kleine lokale Webseite —
das **PiFinder on Stellarmate Control Center** —, die dasselbe Setup-Skript mit einer Live-
Statusanzeige im Browser ausführt (Reinstall / Update / Reset / Uninstall als Buttons, jeweils mit
Bestätigung), und danach als laufendes Dashboard dient: die Hardware-Checkliste, Umschaltung
zwischen Real / Full Simulation / Fake Mode, die INDI-**Mount Bridge** (Coupling-Presets,
Einmal-Sync-Aktionen, geführtes Setup) und Reboot / Shutdown.

Die vollständige Dokumentation — Architektur, jede Kachel, die Mount-Bridge-Sync-Workflows, die
API-Oberfläche — steht in **[Readme_ControlCenter_de.md](Readme_ControlCenter_de.md)**
([English version](Readme_ControlCenter.md)).

```bash
bash gui_installer/launch_setup_gui.sh          # starten (idempotent; gibt die URLs aus)
bash gui_installer/launch_setup_gui.sh --shutdown-webserver   # stoppen
```

Ausschalten geht auch auf der Seite selbst (Service and power actions › Control Center › Turn off), Ein- und Ausschalten
auch in PiFinders eigenem Menü (Tools › Control Center › On / Off); es bleibt nach einem Neustart aus. Details:
[Control Center aus- und einschalten](Readme_ControlCenter_de.md#control-center-aus--und-einschalten).

Beim Starten gibt das Skript eine URL pro Netzwerkschnittstelle aus — öffne die, die von deinem
Gerät aus erreichbar ist:

```
Starting setup GUI webserver...
Webserver started.
   Setup GUI reachable at:
     http://192.168.1.23:8777/
   Login: any username, password = your stellarmate system password
   (protects the page itself plus Reinstall/Update/Reboot; /state,
   /log and /shutdown stay reachable without login)
   To stop: gui_installer/launch_setup_gui.sh --shutdown-webserver
```

Auf einer frischen StellarMate-OS-Installation ist das Benutzername `stellarmate`, Passwort
`smate` — der StellarMate-OS-Standard, kein projektspezifisches Geheimnis (ändern, falls noch
nicht geschehen).

Oder `PiFinder Setup.desktop` nach `~/Desktop/` kopieren/verlinken für ein klickbares Icon.

> **Entwicklung ohne Pi?** [Readme_UTM_dev_X86_de.md](Readme_UTM_dev_X86_de.md) macht aus einem x86-
> StellarMate-OS-Image (UTM-VM auf einem Mac) eine vollwertige Control-Host- + Simulator-
> Entwicklungsmaschine — das Control Center, die Setup-Skripte und die Mount-Bridge-Coupling-Logik
> laufen gegen den **PiFinder Simulator** und die **GSC Simulation**
> ([Readme_PiFinder_Simulator.md](Readme_PiFinder_Simulator.md)), ohne Hardware.

<table>
<tr>
<td align="center" width="50%">
<a href="docs/images/readme/cc_install_running.png"><img src="docs/images/readme/cc_install_running.png" width="380"></a><br>
<sub>Install or Update: eine 10-Schritt-Fortschrittsleiste, eine Phasen-Checkliste und die Live-Terminal-Ausgabe des Setup-Skripts in einer Kachel</sub>
</td>
<td align="center" width="50%">
<a href="docs/images/readme/cc_mode_tile.png"><img src="docs/images/readme/cc_mode_tile.png" width="380"></a><br>
<sub>Device, Data and Service (bis 3.4.2 &quot;Simulation, Test and Power&quot;; älterer Screenshot): Synthetic Solve, die direkt-gegen-Hardware-Checkliste und einklappbare Service-/Power-Aktionen</sub>
</td>
</tr>
<tr>
<td align="center" width="50%">
<a href="docs/images/readme/cc_mount_bridge_baseline.png"><img src="docs/images/readme/cc_mount_bridge_baseline.png" width="380"></a><br>
<sub>Die PiFinder-Kachel: OLED-Spiegel und Quick Keys, die Cam/Solve/IMU/GPS-Badges und das Mount-Bridge-Verbindungsdiagramm (Drift, Höhe, Coupling)</sub>
</td>
<td align="center" width="50%">
<a href="docs/images/readme/cc_mount_bridge_coupling.png"><img src="docs/images/readme/cc_mount_bridge_coupling.png" width="380"></a><br>
<sub>Die INDI-Mount-Bridge-Kachel: Quick Actions, die Coupling-Presets und die geführte Einrichtungs-Checkliste (eingeklappt)</sub>
</td>
</tr>
</table>

## Nach der Installation: PiFinders "PFSM"-Seite

Sobald PiFinder läuft, bekommt seine eigene Webseite (`/remote`, Standardpasswort `smate`) einen
neuen Menüpunkt **"PFSM"** (`/smos`). Er ist die On-Device-Begleitung zu den zwei manuellen
Schritten unten, sortiert danach, wie oft man sie tatsächlich braucht:

1. **PFSM-Control-Center-Status/-Steuerung** — zeigt, ob der Webserver von `gui_installer/` gerade
   läuft, mit einem Start-Button, falls nicht, damit du ihn (z.B. für ein späteres PiFinder-Update)
   ohne Terminal neu starten kannst. Erreichbarkeits-Links für das Control Center selbst werden
   ebenfalls aufgelistet.
2. **Web Manager einrichten (einmalig)** — standardmäßig eingeklappt (nur einmal pro Installation
   nötig); ausgeklappt zeigt sich derselbe Screenshot wie
   [Readme_PiFinder_LX200_de.md](Readme_PiFinder_LX200_de.md) plus direkte Links zum Web Manager
   für jede IP dieses Pi, damit du den Port (`8624`) nicht selbst heraussuchen musst.

Diese Seite braucht kein Login (dieselbe Begründung wie bei PiFinders eigener Startseite — sie muss
direkt nach einem frischen Boot funktionieren) und ist als erste Anlaufstelle nach einer
Neuinstallation, einem Update oder einem Reboot gedacht.

<p align="center">
<a href="docs/images/pfinder_lx200/webmanager_profile.png"><img src="docs/images/pfinder_lx200/webmanager_profile.png" width="380"></a><br>
<sub>Web-Manager-Einrichtungsschritt (ausgeklappt): StellarMate-Web-Manager-Profil mit laufenden PiFinder-LX200- und PiFinder-Mount-Bridge-Treibern</sub>
</p>

## Ports

| Port | Wer | Was |
|---|---|---|
| 80 | StellarMate (nginx) | leitet alles an EkosLive auf Port 3000 weiter |
| 8080 | PiFinder | Webseite und Schnittstelle; weicht auf 8080 aus, weil 80 belegt ist |
| 8624 | StellarMate | INDI Web Manager: Profil starten und stoppen |
| 7624 | StellarMate | indiserver mit allen Treibern |
| 4030 | PiFinder | Position und GoTo, auch für den LX200-Treiber dieses Projekts |
| 8777 | PFSM | Control Center |

- Ein PiFinder auf **seinem eigenen** Betriebssystem liefert seine Webseite auf Port 80. Die PFSM-Treiber fragen deshalb zuerst
  8080 und nehmen 80 nur, wenn auf 8080 niemand antwortet.
- Port **8765** gehört KStars/Ekos (MCP-Server). Das Control Center nutzte ihn bis v2.0.1.
- Profile mit gemischten Treiberquellen starten einen zweiten indiserver (beobachtet auf Port 20001) für die PFSM-Treiber.
- Ein **OnStep**-Controller im Netz bedient je Kommando-Port nur einen Teilnehmer: Der INDI-Treiber nutzt seinen eingestellten
  Port (meist 9999), die Mount Bridge liest über einen anderen (9998, 9997 oder 9996).

---

## Der INDI-Treiber

`pifinder_stellarmate_setup.sh` baut und installiert beide INDI-Treiber für dich (stoppt zuerst
eine ggf. laufende Instanz, startet danach den StellarMate Web Manager neu, damit die
neuen/aktualisierten Treiber in seinem Katalog auftauchen). Die Build-Skripte musst du nur dann
selbst aufrufen, wenn du **nur** die Treiber neu bauen willst, ohne das komplette Setup erneut
laufen zu lassen (z.B. nach dem Pullen einer reinen Treiber-Code-Änderung):

```bash
cd ~/PiFinder_Stellarmate
bash bin/build_indi_driver.sh     # PiFinder LX200
bash bin/build_indi_bridge.sh     # PiFinder Mount Bridge (optional, nur bei echter Montierung)
```

<a href="docs/images/pfinder_lx200/indi_control_panel_tabs_PiFinder_LX200_main.png"><img src="docs/images/pfinder_lx200/indi_control_panel_tabs_PiFinder_LX200_main.png" width="380"></a><br>
<sub>PiFinder LX200s eigener INDI-Control-Panel-Tab, verbunden und mit live gemeldeter, gelöster Position</sub>

Für die vollständige Einrichtungs-Anleitung (StellarMate-Web-Manager-Profil, INDI Control Panel, KStars/Ekos-Remote-Modus, SkySafari), die komplette LX200-Kommando-/Property-Referenz und eine Erklärung der Code- und Deployment-Strategie siehe **[Readme_PiFinder_LX200_de.md](Readme_PiFinder_LX200_de.md)**.

### GoTo starten: PiFinder, KStars oder StellarMate-App (SLEW und GO)

Mit der Mount Bridge in der Kopplung "GoTo" ist das Ziel überall dasselbe: **Das Teleskop steht am Ende auf dem Objekt.** Nach
der Fahrt wartet die Bridge auf einen Plate-Solve von PiFinder. Sieht PiFinder das Teleskop weiter als die Schwelle (Standard
5 Bogenminuten, im Control Center einstellbar) daneben, gleicht sie das Mount ab (Sync) und schickt das GoTo erneut (höchstens
3-mal). Beim Telescope Simulator, dessen INDI-Treiber ein eigenes Alignment-Modell führt, schickt sie
stattdessen ein um den gemessenen Versatz verschobenes GoTo und synct nicht, damit sich dieses Modell nicht mit widersprüchlichen
Punkten füllt (3.3.3, [#744](https://github.com/apos/PiFinder_Stellarmate/issues/744)). PiFinders Titelzeile zeigt
`MOUNT MOVING`, dann `ON TARGET`.

| Du startest mit | Bringt die Bridge das Teleskop aufs Objekt? |
|---|---|
| PiFinder: Objekt anwählen (Push-to) | ja |
| KStars: Objekt rechtsklicken → **PiFinder LX200** → Goto | ja |
| KStars / Ekos: Goto auf dem Mount, StellarMate-App **SLEW**, jeder andere INDI-Client | ja |
| StellarMate-App: **GO** | ja. Zusätzlich macht Ekos eine Aufnahme durch die **Teleskopkamera** und löst sie, s. unten "Alignment in Ekos" |
| OnStep-Handsteuerung, OnStep-App oder SkySafari direkt am OnStep-Controller | ja, wenn das Mount **über das Netzwerk** verbunden ist: Die Bridge liest das Ziel des Controllers über einen zweiten Netzwerk-Port, nur lesend ([#658](https://github.com/apos/PiFinder_Stellarmate/issues/658)). Über **USB/seriell** ebenfalls ja; der Treiber gibt das Ziel des Controllers nicht weiter, deshalb gilt die Stelle, an der die Fahrt endet, als Objekt |

**Wird das Objekt nach 3 Versuchen nicht erreicht,** hört die Bridge auf, zeigt `OFF TARGET` und bewegt bis zum nächsten GoTo
nichts mehr. Dann das Ausrichtungsmodell des Mounts prüfen.

**Von Hand** (Richtungstasten, Pfeile der Handsteuerung): Die neue Position wird übernommen und das Mount auf PiFinder
abgeglichen; die Bridge zieht nicht zurück. Hat sich das Mount selbst nicht bewegt (Klemmung offen, Teleskop angestoßen),
zeigt das Control Center eine gelbe Karte mit der Frage; bis zur Antwort bewegt sich nichts.

**Park und Home - Park ist Park**: Parkt das Mount oder fährt es in die Home-Position (Control Center, KStars, App oder
Handsteuerung), synct die Bridge es nicht, übernimmt die Position nicht und bewegt bis zum nächsten GoTo nichts.

**Mount mit eigenem Alignment** (an der Handsteuerung eingerichtet): im Control Center "Mount has its own alignment" ankreuzen.
Die Bridge synct dieses Mount dann nie von sich aus; verlangte GoTos werden weiter geprüft und nachjustiert, eine Abweichung
wird als Sync angeboten.

**Stopp**: Nach einem Abort in KStars/Ekos bewegt die Bridge das Mount erst wieder beim nächsten GoTo. "Stop movement" im
Control Center schaltet zusätzlich die Kopplung aus. Das Ausschalten der Kopplung stoppt eine Fahrt, die die Bridge selbst gestartet hat;
ein GoTo von anderer Stelle läuft weiter.

**Alignment in Ekos** (Plate-Solve, Polar Alignment, Mount-Modell; auch GO): Die Bridge pausiert, solange Ekos aufnimmt, löst
oder fährt. Danach bewegt sie bis zum nächsten GoTo nichts.

| Ekos-Aktion des Solvers | PiFinder | Mount Bridge |
|---|---|---|
| Sync / Slew to target, gelöst | wird auf die Mount-Position ausgerichtet | bewegt nichts bis zum nächsten GoTo |
| Nothing, gelöst | unverändert | bewegt nichts bis zum nächsten GoTo |
| Solve fehlgeschlagen, Mount weder gesynct noch gedreht | unverändert | führt ein laufendes GoTo zu Ende |

Auch ein Alignment auf dem OnStep-Controller (Handsteuerung oder App) pausiert die
Bridge: Sie bewegt und synct das Mount nicht (OnStep würde einen Sync als Alignment-Stern zählen). Über USB/seriell sieht die Bridge das Alignment über den INDI-OnStep-Treiber ("Align Process").

**Multi-Point-Alignment mit einem OnStep** (Control Center, Mount über das Netzwerk verbunden) ist ein echtes OnStep-Alignment:
Mount in die Home-Position stellen, Start drücken, die Sterne liefern PiFinders Plate-Solves; **Save to OnStep** speichert das
Modell.

## SMOS-Updates

Stellarmate OS nutzt BTRFS-Snapshot-Resets zur Anwendung von Updates. Das setzt die Root-Partition zurück, wodurch alle manuell installierten Pakete und Konfigurationen (Pacman-Repos, systemd-Dienste, Swap usw.) entfernt werden. Die `/home`-Partition bleibt dabei unversehrt.

Auf einem **Pi** installiert das Update das neue System neben dem laufenden und wechselt beim nächsten Neustart dorthin. Das
Control Center erkennt das (`/boot/cmdline.txt` nennt das neue System) und führt in drei Schritten:

1. **Vor dem Neustart: Post-Update** (Karte „SMOS X is installed, not booted yet", Knopf *Run post-update…*, oder
   `bash ~/PiFinder_Stellarmate/bin/smos-post-update.sh`). Es korrigiert die Boot-Konfiguration des neuen Systems und WireGuard.
   Danach wird die Karte blau („Ready to reboot"); eine rote Karte „Don't reboot" heißt: der nächste Start würde scheitern.
2. **Neustart über StellarMate Tools.**
3. **Nach dem Neustart: Restore.** Das neue System hat noch kein Control Center; die Seite auf Port 8777 bietet *Start restore…*
   an, oder:

```bash
bash ~/PiFinder_Stellarmate/bin/restore_after_smos_update.sh
```

Der Restore schreibt ins laufende System und gehört deshalb hinter den Neustart - davor erreicht er nur das alte System. Er stellt
alles wieder her, was PiFinder benötigt: Pacman-Repos, Systempakete (`bin/package.list` und deine eigene Liste, siehe
*Zusatzpakete*), Hardware-Gruppen, udev-Regeln, `/boot/config.txt`-Overlays, Swapfile und systemd-Dienste.

**Zusatzpakete** (vim, tmux, wireguard-tools … - alles, was du von Hand installierst, ist nach einem SMOS-Update weg): im Control
Center unter *Device, Data and Service › Extra packages* eine beliebige Datei auf dem Gerät wählen, ein Paketname pro Zeile. Sie
wird als `~/.config/pifinder_stellarmate/package.list.local` verlinkt, und der Restore installiert sie im neuen System. Das Setup
legt bei der ersten Auslieferung eine leere `~/.config/pifinder_stellarmate/my_packages.list` an und verlinkt sie.

Auf einem **Pi 4/Pi 5, der von NVMe/USB bootet** (Root-Label `SM_ROOT_NVM`/`SM_ROOT_NVE`, SD-Karte als Notfallsystem), kann ein SMOS-Update die Boot-Konfiguration auf `LABEL=SM_ROOT` zurücksetzen, das diese Platte nicht trägt - sie bootet dann nie wieder (gesehen bei 2.3.0 → 2.4.0, [#561](https://github.com/apos/PiFinder_Stellarmate/issues/561)). Das Setup installiert `smos-pre-reboot-fix.service`, das beim Reboot nach dem Update das bereitgestellte System korrigiert (auf einem Pi 5 beim echten Neustart 2.4.0 → 2.5.0 gesehen, 0,7 s); das Post-Update in Schritt 1 macht dasselbe früher und lässt die Karte „Ready to reboot" zeigen; `bin/smos-post-update.sh` ist das manuelle Gegenstück und - von der SD-Karte gebootet, mit angeschlossener Platte - das Reparaturwerkzeug (`--updatesd` aktualisiert die SD).

Auf einem **Nicht-Pi-System (x86-SMOS)** — z. B. ein Control Host oder die UTM-Dev-VM — werden die Pi-spezifischen Schritte übersprungen; derselbe Befehl führt stattdessen den nicht-interaktiven Update-Pfad des Setups aus (`--action=update`, `--mode=full` oder `indi_only`, je nachdem, wie die Maschine installiert wurde). Das installiert die INDI-Treiber, den Control-Center-Dienst, die Hardware-Gruppen und den GSC-Katalog neu und stellt `gh` wieder her.

### Synchronisation von basic-memory / Claude-Kontext mit Nextcloud

> **Das ist ein persönlicher Workflow des Maintainers, kein allgemeiner Setup-Schritt für
> PiFinder_Stellarmate.** Relevant nur, wenn man selbst [basic-memory](https://github.com/basicmachines-co/basic-memory)
> für Claude-Sitzungskontext nutzt und bereits einen eigenen Nextcloud-WebDAV-Remote eingerichtet
> hat — die meisten Nutzer haben beides nicht und können diesen Abschnitt einfach überspringen; er
> hat keinerlei Auswirkung auf PiFinder selbst.

Für alle, die das nutzen, kann das Post-Update-Skript zusätzlich diesen lokalen Claude-AI-Kontext mit Nextcloud synchronisieren:

```bash
bash ~/PiFinder_Stellarmate/bin/smos-post-update.sh --sync-memory
```

> **Hinweis:** `rclone` wird automatisch von `restore_after_smos_update.sh` installiert. Der Nextcloud-Remote muss vorher in `~/.config/rclone/rclone.conf` konfiguriert sein (Remote-Name: `nextcloud`, WebDAV).

## Versionskompatibilität

Die zentrale Quelle der Wahrheit dafür, welche PiFinder- / StellarMate-OS- / Raspberry-Pi-
Kombinationen dieses Projekt getestet hat. Andere Dokumente in diesem Repo verweisen hierher, statt
das zu wiederholen.

| PiFinder | SMOS | Pi 4 | Pi 5 | UTM x86 (Dev / Simulator) |
|---|---|---|---|---|
| 2.6.4 | 2.5.0 | PFSM 3.6.0 (dev): SMOS-Update 2.4.0 → 2.5.0 und Restore | PFSM 3.6.0: SMOS-Update 2.4.0 → 2.5.0 von NVMe, vom Control Center geführt (Post-Update, Neustart, Restore); libcamera 0.8.0: Kamera geht mit 3.6.1 (python-libcamera 0.8.0), noch kein Himmel | PFSM 3.5.0: SMOS-Update 2.4.0 → 2.5.0 und Restore, voller Regressionslauf, Objektbilder; auch auf einem Thin-Client (stellarmate-lk) |
| 2.6.4 | 2.4.0 | — (3.x noch nicht getestet) | PFSM 3.2.1 mit simuliertem Himmel und den INDI-Simulatoren, automatischer Regressionslauf, ein echter OnStep drinnen; kein Kamera- oder Himmelstest; Tastaturspalte mit UPS-Shield ausgefallen (siehe oben) | PFSM 3.3.0: Update über das Control Center und der volle Regressionslauf (Gruppen offline, driver und live) mit simuliertem Himmel und den INDI-Simulatoren |
| 2.6.3 | 2.4.0 | getestet — echtes Update 2.3.0 → 2.4.0, Restore, Reboot von NVMe (siehe NVMe-Hinweis unter "SMOS-Updates"); Kamera-Hardwaretest steht aus | unter 2.4.0 nicht verifiziert (seit dem Update nicht erreichbar) | getestet — echtes Update 2.3.0 → 2.4.0 und Restore, Control Center, Mount Bridge gegen den PiFinder Simulator |
| 2.6.3 | 2.3.0 | vollständig getestet | vollständig getestet | getestet — Installation, Control Center, Mount Bridge gegen den PiFinder Simulator (kein echtes Plate-Solving; siehe [Readme_UTM_dev_X86_de.md](Readme_UTM_dev_X86_de.md)) |
| 2.6.0 | 2.2.1 | vollständig getestet | GPS/Web-UI/OLED bestätigt, Tastatur mit angeschlossenem Geekworm-X1203-UPS teilweise unbrauchbar (GPIO-16-Konflikt, siehe Banner oben) — Kamera-Adapterkabel ausstehend | — |
| 2.6.0 | 2.1.1 | getestet | seit dem OLED-Fix nicht erneut verifiziert (hardwarebasiert, sollte also übertragbar sein — siehe Zeile 2.2.1) | — |
| 2.5.1 | 2.1.1 | getestet | — | — |

## Roadmap

Getrackte, priorisierte Arbeit — Issues, Testfälle, nächste Schritte — liegt im
**[GitHub-Projekt](https://github.com/users/apos/projects/15)**
([Roadmap-Ansicht](https://github.com/users/apos/projects/15/views/4)). Ausgelieferte Änderungen
stehen im **[CHANGELOG.md](CHANGELOG.md)**. Die Richtung:

**3.x — stabil machen**

- Test auf Raspberry Pi 4, auf x86 (UTM), auf einer Standard-PiFinder-SD-Karte als Client und in der Kombination Control Host / Client.
- Kamera- und Himmelstests; Läufe mit echtem Mount über eine ganze Nacht (erste Nacht: 2026-12-05, M33 auf einem Pi 5; weitere folgen).
- SMOS-Updates: den automatischen Boot-Fix und das Restore auf echter Hardware nachweisen ([#561](https://github.com/apos/PiFinder_Stellarmate/issues/561)).
- Eine grundlegende, geschriebene HowTo-Anleitung und die Veröffentlichung der HowTo-Videos ([Anwendungsfälle und HowTo-Videos](#anwendungsfälle-und-howto-videos)).

**3.9 — Mitte Januar 2027, das letzte Release vor 4.0** ([Meilenstein](https://github.com/apos/PiFinder_Stellarmate/milestone/7))

- Control Host und PiFinder Client funktionieren zusammen ([Issue #834](https://github.com/apos/PiFinder_Stellarmate/issues/834)).
- Der INDI-Server ist gepatcht ([Issue #829](https://github.com/apos/PiFinder_Stellarmate/issues/829), [indilib/indi#2583](https://github.com/indilib/indi/pull/2583)).

**4.0 und später — integrieren**

- Integration der INDI-Treiber in [indi-3rdparty](https://github.com/indilib/indi-3rdparty) (4.0, [Issue #464](https://github.com/apos/PiFinder_Stellarmate/issues/464)).
- Tiefere StellarMate-Integration, in Abstimmung mit dem SMOS-Projekt —
  [Issue #35](https://github.com/apos/PiFinder_Stellarmate/issues/35),
  [Issue #36](https://github.com/apos/PiFinder_Stellarmate/issues/36).
- Die wesentlichen Aktionen direkt in der PiFinder-App-Oberfläche —
  [`docs/concepts/mount_bridge_web_integration.md`](docs/concepts/mount_bridge_web_integration.md) §7
  ([Issue #43](https://github.com/apos/PiFinder_Stellarmate/issues/43)).
- Ein natives **Ekos-Modul** für PiFinder — [`docs/concepts/ekos_pifinder_module.md`](docs/concepts/ekos_pifinder_module.md)
  ([Issue #370](https://github.com/apos/PiFinder_Stellarmate/issues/370)).
- Ausgewählte Änderungen zurück zu [PiFinder](https://github.com/brickbots/PiFinder):
  [`docs/upstream_pr_templates.md`](docs/upstream_pr_templates.md),
  [`docs/upstream_patch_inventory.md`](docs/upstream_patch_inventory.md).

## Deinstallation

Ein Skript zum sicheren Entfernen der PiFinder-Installation und -Dienste steht bereit.

```bash
~/PiFinder_Stellarmate/bin/uninstall_pifinder_stellarmate.sh
```

Dies stoppt und deaktiviert jeden systemd-Unit, den dieses Projekt installiert (`pifinder`,
`pifinder_splash`, `pifinder-setup`, `pifinder-fake-mode-autostart`, `pifinder-control-center`,
`pifinder-numpad-bridge`), entfernt die PiFinder-LX200-/Mount-Bridge-INDI-Treiber (Binaries und
ihre `drivers.xml`-Katalog-Einträge), entfernt die `/dev/gpiomem*`-udev-Regel, demaskiert
WirePlumber/PipeWire (beim Setup maskiert, damit es sich nicht die Kamera greift), entfernt die
Pi-5-`lgpio`-Build-Artefakte und löscht das `~/PiFinder`-Verzeichnis. Das Verzeichnis
`~/PiFinder_data` sowie das `PiFinder_Stellarmate`-Repository selbst werden dabei nicht entfernt
(bei Bedarf manuell löschen — das Skript gibt den passenden Befehl aus). Bewusst unangetastet
bleiben außerdem ein paar echt geteilte Systemkonfigurationsteile (die SPI/I2C/Overlay-Zeilen in
`/boot/config.txt`, der `python-libcamera`-Pacman-Versions-Pin sowie die dem eigenen User
hinzugefügten Hardware-Gruppenmitgliedschaften) — das Skript zeigt am Ende, welche das genau sind
und warum, falls man auch diese von Hand entfernen möchte.

Der **Uninstall**-Button des Control Centers (siehe
[Setup GUI / Control Center](#setup-gui--control-center-empfohlen) oben) führt dasselbe Skript
stattdessen mit einem `--selfmove`-Flag aus, das zusätzlich diesen `~/PiFinder_Stellarmate`-Checkout
selbst löscht — der obige Terminal-Aufruf tut das bewusst nicht, damit er gefahrlos aus dem Repo
heraus ausgeführt werden kann, das er gerade deinstalliert.

## Siehe auch

*   **[PFSM-Discord](https://discord.gg/5c9CwdF4Bz)** — Fragen und Diskussion zu PiFinder StellarMate.
*   **[FAQ](docs/FAQ_de.md)** — kurze Antworten, zum Beispiel ob PFSM bei gesperrtem Handy-Display weiterläuft. ([English version](docs/FAQ.md))
*   **[Readme_ControlCenter_de.md](Readme_ControlCenter_de.md)** — vollständige Control-Center-Dokumentation: Architektur, Designprinzipien, Feature-Übersicht, Mount-Bridge- & Sync-Workflows, API-Referenz. ([English version](Readme_ControlCenter.md))
*   **[Readme_PiFinder_LX200_de.md](Readme_PiFinder_LX200_de.md)** — die INDI-Schicht: bebilderte Schritt-für-Schritt-Einrichtung (Equipment-Profil im Web Manager, INDI Control Panel, KStars/Ekos, SkySafari), LX200-Kommando-/Property-Referenz, Code- und Deployment-Strategie. ([English version](Readme_PiFinder_LX200.md))
*   **[Readme_KeyboardBridge_de.md](Readme_KeyboardBridge_de.md)** — die Numpad-als-Tastatur-Bridge: Architektur, Tastenbelegung, Selbstheilungs-Design. ([English version](Readme_KeyboardBridge.md))
*   **[Readme_UTM_dev_X86_de.md](Readme_UTM_dev_X86_de.md)** — ein x86-StellarMate-OS-VM (UTM auf einem Mac) als hardwarefreie Control-Host- + Simulator-Entwicklungsmaschine einrichten. ([English version](Readme_UTM_dev_X86.md))
*   **[Readme_PiFinder_Simulator.md](Readme_PiFinder_Simulator.md)** — der PiFinder Simulator, GSC Simulation und Synthetic Solve, zum Testen der Mount Bridge ohne echte Montierung oder klaren Himmel.
*   **[Readme_PiFinder_in_KStars_de.md](Readme_PiFinder_in_KStars_de.md)** — wie KStars die PiFinder-Geräte auf der Himmelskarte zeichnet und was die Rechtsklick-Operationen Goto/Sync/Abort je Gerät tatsächlich bewirken. ([English version](Readme_PiFinder_in_KStars.md))
*   **[Readme_design_decisions_de.md](Readme_design_decisions_de.md)** — Zusammenfassung der wichtigsten Design-Entscheidungen. ([English version](Readme_design_decisions.md))
*   **[CHANGELOG.md](CHANGELOG.md)** — Versionshistorie · **[GitHub-Projekt](https://github.com/users/apos/projects/15)** — getrackte Roadmap.
*   **[bin/README_compile_indi.md](bin/README_compile_indi.md)** — kurze Build-Referenz für den PiFinder-LX200-Treiber.
*   **[CONTRIBUTING.md](CONTRIBUTING.md)** — wohin mit Fragen (Discord), wie man ein Issue meldet (Konventionen), Entwickeln und Testen (Englisch).

---

<p align="center">
  <img src="docs/images/logo/PiFinder-Stellarmate_Wortmarke_Positiv_fuer-hellen-hg.png" alt="PiFinder StellarMate" width="300"><br>
  © github.com/apos 2026<br>
  <em>Unofficial community project, not affiliated with StellarMate or PiFinder.</em>
</p>
