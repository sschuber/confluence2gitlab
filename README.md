# Confluence → GitLab Wiki

Ein kleines Windows-Tool mit moderner Oberfläche (hell/dunkel). Es ruft eine Confluence-Seite per
REST-API ab, wandelt sie in **GitLab Flavored Markdown** um und speichert sie samt Bildern als
Dateien, die zum GitLab-Wiki passen. Einchecken machst du selbst mit Git. Viele Seiten auf einmal
gehen per **Stapelverarbeitung**. Dazu gibt es eine **Link-Reparatur** für den Fall, dass du Seiten
später in andere Ordner verschiebst.

![Screenshot](assets/screenshot.png)

## Schnellstart

| Schritt | |
|---|---|
| 1 | `build.bat` doppelklicken. Erzeugt `dist\Confluence2GitLab.exe` (braucht einmalig Python 3.10+ von python.org) |
| 2 | EXE starten → **Einstellungen**: Confluence-URL + Token eintragen → *Verbindung testen* → *Speichern* |
| 3 | Confluence-Seite im Browser öffnen, Link kopieren, ins Tool wechseln (der Link wird automatisch übernommen) |
| 4 | **Konvertieren** → Ergebnis im Editor oder in der **Vorschau** prüfen → **Speichern** |
| 5 | Im Wiki-Repo `git add` / `commit` / `push` |

Tastenkürzel: `Strg+Enter` konvertiert, `Strg+S` speichert, `Strg+P` öffnet die Vorschau.

### Zugang zu Confluence

| System | Anmeldung | Wo bekomme ich das? |
|---|---|---|
| Confluence Cloud (`*.atlassian.net`) | E-Mail + API-Token | id.atlassian.com → Sicherheit → API-Token erstellen |
| Confluence Server/Data Center ≥ 7.9 | Personal Access Token (Bearer) | Profilbild → Einstellungen → Persönliche Zugriffstoken |
| Ältere Server ohne PAT | Benutzer + Passwort | – |

Der Token liegt im **Windows-Anmeldeinformationsspeicher**, nicht in einer Datei.
Die übrigen Einstellungen stehen in `%APPDATA%\Confluence2GitLab\settings.json`.

## Dateien und Pfade im Wiki

Ein GitLab-Wiki ist ein Git-Repo (`https://gitlab.firma.de/gruppe/projekt.wiki.git`). Das Tool
schreibt in dessen Wurzel:

```
projekt.wiki/
├── betrieb/
│   └── Mein-Runbook.md          ← Seite (Unterordner = Einstellung „Wiki-Unterordner“)
└── uploads/
    └── Mein-Runbook/
        └── Screen Shot 1.png    ← Bilder und Anhänge der Seite
```

Für Links gelten die Regeln des GitLab-Wikis
([Doku](https://docs.gitlab.com/user/project/wiki/markdown/)), und das Tool hält sich daran:

| Link-Art | Beispiel in `betrieb/Mein-Runbook.md` | wird aufgelöst … |
|---|---|---|
| Datei/Bild (mit Endung) | `![](../uploads/Mein-Runbook/bild.png)` | relativ zum **Ordner der Seite**, wie im Dateisystem |
| andere Seite (ohne Endung) | `[Text](betrieb/Andere-Seite)` | ab der **Wiki-Wurzel** |
| `./x`, `../x` ohne Endung | `[Text](../Andere-Seite)` | relativ zur Seite (die Seite zählt als Ordner) |

Bildpfade sind also relativ (`../uploads/…`). Das funktioniert in GitLab und genauso in VS Code
oder anderen Markdown-Editoren. Der Haken: Wird eine `.md`-Datei in einen anderen Ordner
verschoben, stimmen die Pfade nicht mehr. Dafür gibt es die Link-Reparatur.

## Stapelverarbeitung

![Stapelverarbeitung](assets/screenshot-batch.png)

Seite **Stapel** in der GUI: Links untereinander einfügen (oder eine `.txt`-Datei laden),
Zielordner wählen, **Stapel starten**. Alle Seiten landen im selben Ordner, jede Zeile zeigt ihren
Status live.

```text
# seiten.txt – ein Link oder eine Seiten-ID pro Zeile, # = Kommentar
https://confluence.firma.de/pages/viewpage.action?pageId=123456
https://confluence.firma.de/display/OPS/Runbook
https://firma.atlassian.net/wiki/spaces/OPS/pages/98765/Deployment
https://confluence.firma.de/x/AbCdE
777888
```

Was der Stapel macht:

| Fall | Verhalten |
|---|---|
| Fehler bei einer Seite (404, keine Rechte …) | wird an der Zeile gemeldet, der Rest läuft weiter |
| dieselbe Seite mehrfach in der Liste (auch über verschiedene URL-Formen) | nur einmal exportiert (`≡ doppelt`) |
| zwei verschiedene Seiten mit gleichem Titel | die zweite bekommt den Bereichsschlüssel als Zusatz (`Runbook-DEV.md`), notfalls die Seiten-ID. Das gilt auch gegenüber Dateien, die schon im Ordner liegen (erkannt am Herkunftskommentar) |
| Datei existiert schon | je nach Schalter **Überspringen** oder **Überschreiben** |
| Abbrechen | die laufende Seite wird fertig geschrieben, der Rest als abgebrochen markiert |

Weil alle Seiten nach demselben Namensschema benannt werden, funktionieren Links *zwischen* den
exportierten Seiten direkt. Mit **danach Links prüfen** läuft am Ende die Link-Prüfung über den
Zielordner (nur prüfen, nichts ändern).

Per Kommandozeile:

```bash
python cli.py --list seiten.txt --out C:\wiki\projekt.wiki --overwrite
```

## Links reparieren (nach dem Verschieben)

![Links reparieren](assets/screenshot-links.png)

In der GUI unter **Links reparieren**, oder per Skript:

```bash
python fix_links.py C:\wiki\projekt.wiki
```

```bash
python fix_links.py C:\wiki\projekt.wiki --apply
```

Ohne `--apply` wird nur geprüft. Das Werkzeug durchsucht alle `.md`-Dateien und prüft jeden Link
auf Bilder, Anhänge (auch `<img src>`, Referenz-Links) und andere Seiten. Für kaputte Links geht
es so vor:

1. Ziel ab der Wiki-Wurzel suchen, z.B. `uploads/…` aus einer Seite, die vorher in der Wurzel lag,
   und den Pfad **neu relativ zur Seite berechnen** (`../../uploads/…`).
2. Sonst nach dem **Dateinamen** suchen. Bei mehreren Treffern entscheidet das längste passende
   Pfadende. Bleibt es mehrdeutig, wird **nichts geändert**, sondern gemeldet.
3. **Groß-/Kleinschreibung** wird exakt geprüft und korrigiert. Windows verzeiht `Bild.PNG` statt
   `bild.png`, GitLab nicht.
4. Seitenlinks auf verschobene Seiten werden auf den neuen Pfad gesetzt.

Code-Blöcke, Inline-Code und HTML-Kommentare werden nicht angefasst. Zeilenenden (CRLF/LF) und ein
eventuelles BOM bleiben erhalten. Ein zweiter Lauf ändert nichts mehr. Exit-Code von
`fix_links.py`: 0 = alles in Ordnung, 1 = es bleiben ungelöste Links, 2 = Fehler.

Tipp: Vorher committen, dann zeigt `git diff` genau, was repariert wurde. Wer will, kann
`fix_links.py` auch als Git-Hook vor jedem Commit laufen lassen.

## Vorschau

Der Reiter **Vorschau** zeigt das Markdown gerendert, nah am GitLab-Wiki: Überschriften,
Tabellen (auch HTML-Tabellen mit Markdown-Inhalt), Hinweisboxen (`> [!note]`), `[[_TOC_]]` mit
klickbaren Einträgen, Aufgabenlisten, Bildbreiten (`{width=…}`) und Code mit Syntaxhervorhebung.
Bilder lädt das Tool nach dem Konvertieren im Hintergrund in einen Vorschau-Cache unter `%TEMP%`.
Was du im Editor änderst, ist beim Wechsel in die Vorschau sofort zu sehen.

**Im Browser öffnen** zeigt dieselbe Seite im Standardbrowser, dort zusätzlich mit
Mermaid-Diagrammen (Script vom CDN jsDelivr; ist das gesperrt, bleibt der Diagramm-Code
sichtbar) und farbigen Emojis.

Grenzen: Die Vorschau ist eine sehr nahe Annäherung, kein exakter Nachbau des GitLab-Renderers.
GitLab-Referenzen wie `#123` oder `@user`, PlantUML und Mathe-Formeln werden nicht gerendert, und
`<details>` ist in der eingebetteten Ansicht immer aufgeklappt.

## Wie wird das technisch zuverlässig?

Die üblichen Wege (Copy & Paste, „Export als Word/HTML“, HTML-Scraping) liefern
unvollständige oder unsaubere Ergebnisse. Dieses Tool setzt deshalb auf Folgendes:

1. **REST-API statt Browser-HTML.** Abgerufen wird das *Storage Format*
   (`/rest/api/content/{id}?expand=body.storage`). Darin stehen Makros noch mit ihrer Bedeutung:
   Ein Code-Makro enthält Sprache und den unveränderten Quelltext, ein Info-Makro seinen Typ.
   Auf Cloud gibt es zusätzlich einen automatischen Fallback auf die REST-API v2.
2. **Eigener, deterministischer Konverter** (`c2g/converter.py`) mit gezielter Behandlung
   von über 60 Confluence-Makros. Der Konverter läuft ohne Netzwerk und hat Unit-Tests.
3. **Nichts geht stillschweigend verloren.** Unbekannte oder dynamische Makros (`children`,
   Jira-Abfragen …) landen als `<!-- Kommentar -->` im Markdown *und* als Hinweis im
   Protokoll. Rich-Text-Inhalte unbekannter Makros werden trotzdem übernommen.
4. **Tabellen.** Markdown-Tabellen können keine Listen, keinen Code, keine Absätze und keine
   verbundenen Zellen enthalten. Solche Tabellen werden als HTML-Tabelle mit Markdown-Inhalt
   ausgegeben. Durch die Leerzeilen in den Zellen rendert GitLab den Inhalt trotzdem als Markdown.
5. **Code bleibt Byte für Byte erhalten.** Codeblöcke werden während der Nachbearbeitung
   durch Platzhalter geschützt, damit Leerzeilen und Einrückungen erhalten bleiben.
6. **Konsistente Slugs.** Seitenname, Dateiname und alle Links auf andere Confluence-Seiten
   folgen demselben Schema (`Mein Titel` → `Mein-Titel`), so wie GitLab Slugs bildet.
7. **Pfade nach GitLab-Regeln.** Bilder relativ zum Seitenordner, Seitenlinks ab Wiki-Wurzel
   (siehe oben). Die Link-Reparatur hält das nach dem Verschieben konsistent.
8. **Firmennetz.** `truststore` lässt Python den **Windows-Zertifikatsspeicher** nutzen, also
   die interne Firmen-CA und TLS-Inspection-Proxys, genau wie im Browser. `HTTPS_PROXY` und
   `NO_PROXY` werden beachtet. Retries mit Backoff und `Retry-After` fangen Rate-Limits ab
   (HTTP 429). SSO-Login-Seiten werden erkannt und klar gemeldet.
9. **Git-taugliche Dateien.** UTF-8 ohne BOM, LF-Zeilenenden, Unicode in NFC, keine unter
   Windows verbotenen Zeichen in Dateinamen. Downloads schreiben erst in eine `.part`-Datei,
   halbe Dateien landen also nie im Wiki.
10. **Nachvollziehbar.** Ein unsichtbarer Herkunftskommentar enthält Seiten-ID und Version,
    damit man später sieht, welcher Stand übernommen wurde.

### Was wird wie umgewandelt?

| Confluence | GitLab-Markdown |
|---|---|
| Überschriften, Fett, Kursiv, Durchgestrichen, Unterstrichen | `#`, `**`, `*`, `~~`, `<ins>` |
| Listen (verschachtelt, nummeriert mit Startwert), Aufgabenlisten | `-`, `1.`, `- [x]` |
| Code-Makro / noformat / `<pre>` | ```` ```sprache ```` (Sprachnamen gemappt) |
| Info / Tipp / Hinweis / Warnung / Panel | `> [!note]` … (GitLab ≥ 17.10) oder Zitat mit Symbol |
| Expand | `<details><summary>` |
| Inhaltsverzeichnis | `[[_TOC_]]` |
| Status-Lozenge | 🟢 **FERTIG** |
| Jira-Issue | Link auf `https://jira…/browse/KEY` |
| Bilder (inkl. Breite), Anhänge, Bilder anderer Seiten | `![](../uploads/…){width=…}` + Dateien |
| draw.io / Gliffy | PNG-Vorschau des Diagramms |
| PlantUML / Mermaid | ```` ```plantuml ```` / ```` ```mermaid ```` (rendert GitLab nativ) |
| Seiten-Links, Anker, Benutzer-Erwähnungen | Wiki-Links, `#anker`, Anzeigename |
| Layouts (Spalten), Section/Column | fortlaufender Text |
| Cloud-Panels, Entscheidungslisten | Alert, ✔️-Liste |
| children, pagetree, Jira-JQL, include … | Hinweis (dynamisch, nicht statisch abbildbar) |

## Fehlersuche: 401 / 403 bei Confluence

„Verbindung testen“ zeigt die Antwort des Servers samt Diagnose: welche Anmeldeart
gesendet wurde, als welcher Benutzer Confluence die Anfrage sieht (`X-AUSERNAME`),
den Login-Status (`X-Seraph-LoginReason`) und ob umgeleitet wurde.

| Diagnose | Ursache | Lösung |
|---|---|---|
| Benutzer `anonymous` bei „Token (Bearer)“ | Token ungültig, abgelaufen oder für Jira statt Confluence erstellt, oder ein SSO-/Reverse-Proxy entfernt den Header | neuen PAT in *Confluence* erzeugen, sonst IT fragen |
| `AUTHENTICATION_DENIED` / CAPTCHA | zu viele Fehlversuche mit Basic Auth | im Browser ab- und wieder anmelden, CAPTCHA lösen |
| PAT im Modus „Passwort“ oder „Cloud“ | PAT wurde als Basic Auth gesendet | Modus **„Server/DC · Token (Bearer)“** wählen |
| `*.atlassian.net` mit Bearer | Cloud kennt keine PATs | Modus **„Cloud“**: E-Mail + API-Token |
| Benutzer erkannt, trotzdem 403 | fehlende Berechtigung (Seite eingeschränkt oder „Confluence verwenden“ fehlt) | Berechtigung beantragen |
| „wurde umgeleitet“ | Basis-URL leitet auf anderen Host um, die Anmeldung geht dabei verloren | Ziel-URL als Basis-URL eintragen |

Gegenprobe ohne das Tool (Windows hat `curl.exe` eingebaut):

```bash
curl.exe -i -H "Authorization: Bearer DEIN_TOKEN" https://confluence.firma.de/rest/api/user/current
```

## Kommandozeile

```bash
python cli.py "https://confluence.firma.de/pages/viewpage.action?pageId=123" --out C:\wiki\projekt.wiki
```

Mehrere Seiten: einfach mehrere Links angeben oder `--list seiten.txt` (siehe Stapelverarbeitung).
`--overwrite` überschreibt vorhandene Dateien, sonst werden sie übersprungen.

Der Token kommt aus dem Anmeldeinformationsspeicher oder aus `C2G_CONFLUENCE_TOKEN`.
Exit-Code 1, wenn mindestens eine Seite fehlgeschlagen ist; mit `--strict` Exit-Code 2, sobald
es Konvertierungshinweise gibt.

## Entwicklung

```bash
pip install -r requirements.txt pytest
```

```bash
python -m pytest -q
```

```bash
python app.py
```

Aufbau: `c2g/converter.py` (Storage Format → Markdown), `c2g/confluence.py` (REST-Client,
URL-Erkennung inkl. `/x/`-Kurzlinks und `/display/SPACE/Titel`), `c2g/exporter.py` (Ablauf),
`c2g/preview.py` (Markdown → HTML-Vorschau), `c2g/linkfix.py` (Link-Prüfung/-Reparatur),
`app.py` (GUI), `cli.py`, `fix_links.py`.
