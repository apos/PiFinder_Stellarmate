# Screenshots für PFSM_overview (Session pfsm-video, 2026-12-04 22:42 bis 22:55 CET)

Installation: PFSM v3.3.3-7-g9772e6b (Branch dev), stellarmate-vm, SMOS 2.4.0, PiFinder 2.6.4, KStars 3.8.5, Profil Simulator (GSC läuft). Nichts committet.
Standort: 49.478° N / 8.451° E ist der Standort der **Simulation**, kein privater Ort. Er ist auf den Bildern nicht zu sehen, weil die gelbe Zeit/Ort-Meldung vorher geschlossen wurde.

| Datei | Bildschirm | Was zu sehen ist |
|---|---|---|
| cc_mount_bridge_goto_forward.png (2352 x 2256) | Control Center, Kachel "INDI Mount Bridge" (rechts) | Quick Actions (Sync in beide Richtungen, Push-To: Send / Goto / Revert / Stop), Threshold 5 arcmin, Decouple, Multi-Point Alignment, Coupling Visual / Coupling Goto mit "GoTo" aktiv (grün) und "Following: MOUNT", Settings zugeklappt |
| cc_mount_bridge_off.png (2352 x 2298) | dieselbe Kachel, Kopplung Off (Decouple) | Push-To-Knöpfe ausgegraut bis auf Revert und Stop, Hinweis "Coupling is Off - pick a mode below to enable these actions.", kein Coupling-Knopf aktiv |
| cc_mount_bridge_status_sky_goto_forward.png (2259 x 1440) | Control Center, Abschnitt "Mount Bridge" in der linken Kachel PiFinder | Diagramm PiFinder - Bridge - Telescope Simulator, Drift 0.4', Alt 9°, **Himmelskarte** mit Marken PiFinder / Mount (tracking) / Push-To, Statuskarte "Holding Push-To" |
| cc_mount_bridge_status_sky_off.png (2259 x 1440) | derselbe Abschnitt, Kopplung Off | Pfeile gestrichelt, Statuskarte "Not coupled / Coupling off" |
| cc_status_full.png (4800 x 5349) | ganze Status-Seite, 1600 px CSS-Breite, 3-fach | PiFinder-Kachel mit OLED, Mount Bridge mit Himmel, INDI Mount Bridge, Simulation/Install bis "Advanced / troubleshooting" |
| pifinder_lx200_view.png (1280 x 754) | KStars, INDI Control Panel, Gerät "PiFinder LX200", Registerkarte Main Control | Connection grün, On Set: Track, Eq. Coordinates RA 13:31:06 / DEC 47:03:10 (M 51), Log darunter |
| pifinder_lx200_connection.png (1280 x 754) | dieselbe Ansicht, Registerkarte Connection | Treiber indi_pifinder_lx200, Modus Network, Adresse 127.0.0.1, Port 4030, TCP, LAN Search disabled |
| pifinder_lx200_options.png (1280 x 754) | dieselbe Ansicht, Registerkarte Options | Polling Period 1000 ms, Debug, Simulation disabled, Logging |

Abweichungen von der Bestellung:
- **Himmelskarte:** Sie sitzt im Control Center nicht in der Kachel "INDI Mount Bridge" (rechts), sondern im Abschnitt "Mount Bridge" der linken Kachel PiFinder. Deshalb zwei zusätzliche Bilder (status_sky).
- **"Following: PiFinder":** im Bild steht "Following: MOUNT". Die Zeit/Ort-Meldung musste vorher mit "Set mount from KStars" aufgeräumt werden, danach kam das Ziel von der Montierung. Beide Werte sind echte Zustände der Oberfläche.
- **PiFinder LX200:** die Auflösung ist 1280 Pixel (Bildschirm der VM, 1280 x 800), das Fenster ist auf Vollbild vergrößert. Weniger als 1600 Pixel. Die Position blieb in 14 s unverändert (Montierung hält M 51, Track), eine Bewegung ließe sich nur mit einem GoTo zeigen. Mauszeiger ist im Bild.
- **Bild 3 (App-Screens):** nicht geliefert, es gibt keine passenden SMOS-App-Aufnahmen im Bestand außer dem GIF aus U1.

Zustand der VM nach der Aufnahme: Kopplung wieder GoTo (MODE_GOTO_FORWARD), INDI Control Panel geschlossen, Simulator-Montierung aus KStars gesetzt (Zeit und Ort), gelbe Meldung geschlossen.
