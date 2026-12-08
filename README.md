# Confluence → GitLab Wiki

Ein kleines Windows-Tool mit moderner Oberfläche (hell/dunkel), das eine Confluence-Seite
per REST-API abruft, in **GitLab Flavored Markdown** umwandelt und dann wahlweise

* als `.md` mit allen Bildern in einen Ordner speichert, z.B. einen lokalen Klon des Wiki-Repos, oder
* **direkt per API ins GitLab-Wiki** hochlädt: Bilder als Wiki-Anhänge, Seite anlegen oder aktualisieren.

![Screenshot](assets/screenshot.png)

## Schnellstart

| Schritt | |
|---|---|
| 1 | `build.bat` doppelklicken. Erzeugt `dist\Confluence2GitLab.exe` (braucht einmalig Python 3.10+ von python.org) |
| 2 | EXE starten → **Einstellungen**: Confluence-URL + Token eintragen → *Verbindung testen* → *Speichern* |
| 3 | Confluence-Seite im Browser öffnen, Link kopieren, ins Tool wechseln (der Link wird automatisch übernommen) |
| 4 | **Konvertieren** → Ergebnis im Editor prüfen → **Speichern** oder **Ins GitLab-Wiki** |

Tastenkürzel: `Strg+Enter` konvertiert, `Strg+S` speichert, `Strg+P` öffnet die Vorschau.

### Vorschau

![Vorschau](assets/screenshot-vorschau.png)

Der Reiter **Vorschau** zeigt das Markdown so, wie es im GitLab-Wiki aussehen wird: Überschriften,
Tabellen (auch HTML-Tabellen mit Markdown-Inhalt), Hinweisboxen (`> [!note]`), `[[_TOC_]]` mit
klickbaren Einträgen, Aufgabenlisten, Bildbreiten (`{width=…}`) und Code mit Syntaxhervorhebung.
Bilder lädt das Tool nach dem Konvertieren im Hintergrund in einen Vorschau-Cache unter `%TEMP%`.
Was du im Editor änderst, ist beim Wechsel in die Vorschau sofort zu sehen. Externe Links öffnen
im Browser.

**Im Browser öffnen** zeigt dieselbe Seite im Standardbrowser. Dort erscheinen zusätzlich
Mermaid-Diagramme (Script vom CDN jsDelivr; ist das gesperrt, bleibt der Diagramm-Code sichtbar)
und farbige Emojis.

**Lokal oder GitLab (exakt).** Über den Schalter im Vorschau-Reiter wählst du den Renderer:

* **Lokal** rendert offline mit markdown-it-py. Das geht schnell und braucht keinen GitLab-Zugang.
* **GitLab (exakt)** schickt das Markdown an die Markdown-API deines GitLab
  (`POST /api/v4/markdown`, im Kontext des eingestellten Projekts) und zeigt GitLabs eigenes HTML an.
  Dieselben Parser, Filter und dieselbe HTML-Bereinigung wie im Wiki: Was GitLab entfernt oder anders
  interpretiert, siehst du also genau so. `#123`, `@user` und `:emoji:` werden aufgelöst, und
  PlantUML/Kroki erscheinen, sofern auf der Instanz aktiviert. Bilder kommen weiter aus dem lokalen
  Cache, weil sie noch nicht in GitLab liegen. Dafür braucht der GitLab-Token den Scope `api` oder
  `read_api`. Schlägt der Aufruf fehl, zeigt die Vorschau die lokale Darstellung mit rotem Hinweis.

  Was nicht exakt ist: GitLab rendert über diese API im *Projekt*-Kontext, nicht im Wiki-Kontext.
  Ziele von Seitenlinks können deshalb abweichen. Die Gestaltung (Schrift, Farben) kommt vom Tool,
  weil GitLabs eigenes Stylesheet in der eingebetteten Ansicht nicht funktioniert. Der Inhalt
  stammt 1:1 von GitLab, das Aussehen ist nachempfunden.

Grenzen der lokalen Vorschau: Sie ist eine sehr nahe Annäherung, kein exakter Nachbau des GitLab-Renderers.
GitLab-Referenzen wie `#123` oder `@user`, PlantUML und Mathe-Formeln werden nicht gerendert, und
`<details>` ist in der eingebetteten Ansicht immer aufgeklappt.

### Tokens

| System | Anmeldung | Wo bekomme ich das? |
|---|---|---|
| Confluence Cloud (`*.atlassian.net`) | E-Mail + API-Token | id.atlassian.com → Sicherheit → API-Token erstellen |
| Confluence Server/Data Center ≥ 7.9 | Personal Access Token | Profilbild → Einstellungen → Persönliche Zugriffstoken |
| Ältere Server ohne PAT | Benutzer + Passwort | – |
| GitLab | Project- oder Personal Access Token, Scope `api`, Rolle ≥ Developer | Projekt → Einstellungen → Zugriffstoken |

Die Tokens liegen im **Windows-Anmeldeinformationsspeicher**, nicht in einer Datei.
Die übrigen Einstellungen stehen in `%APPDATA%\Confluence2GitLab\settings.json`.

## Wie wird das technisch zuverlässig?

Die üblichen Wege (Copy & Paste, „Export als Word/HTML“, HTML-Scraping) liefern
unvollständige oder unsaubere Ergebnisse. Dieses Tool setzt deshalb auf Folgendes:

1. **REST-API statt Browser-HTML.** Abgerufen wird das *Storage Format*
   (`/rest/api/content/{id}?expand=body.storage`). Darin stehen Makros noch mit ihrer Bedeutung:
   Ein Code-Makro enthält Sprache und den unveränderten Quelltext, ein Info-Makro seinen Typ.
   Die gerenderte Ansicht besteht dagegen aus CSS-Klassen und Wrapper-DIVs. Auf Cloud gibt es
   zusätzlich einen automatischen Fallback auf die REST-API v2.
2. **Eigener, deterministischer Konverter** (`c2g/converter.py`) mit gezielter Behandlung
   von über 60 Confluence-Makros. Der Konverter läuft ohne Netzwerk und hat Unit-Tests.
3. **Nichts geht stillschweigend verloren.** Unbekannte oder dynamische Makros (`children`,
   Jira-Abfragen …) landen als `<!-- Kommentar -->` im Markdown *und* als Hinweis im
   Protokoll. Rich-Text-Inhalte unbekannter Makros werden trotzdem übernommen.
4. **Tabellen.** Markdown-Tabellen können keine Listen, keinen Code, keine Absätze und keine
   verbundenen Zellen enthalten. Solche Tabellen werden als HTML-Tabelle mit Markdown-Inhalt
   ausgegeben. Durch die Leerzeilen in den Zellen rendert GitLab den Inhalt trotzdem als Markdown.
5. **Code bleibt Byte für Byte erhalten.** Codeblöcke werden während der Nachbearbeitung
   durch Platzhalter geschützt, damit Leerzeilen und Einrückungen erhalten bleiben. Der Fence
   wird automatisch länger als vorhandene ``` im Code.
6. **Konsistente Slugs.** Seitenname, Dateiname und alle Links auf andere Confluence-Seiten
   folgen demselben Schema (`Mein Titel` → `Mein-Titel`), so wie GitLab Slugs bildet.
   Wer mehrere Seiten migriert, bekommt dadurch funktionierende Querverweise.
7. **Bilder wie bei GitLab selbst.** Bilder werden unter `uploads/<Seite>/…` abgelegt und
   relativ referenziert. Das entspricht dem Schema, das GitLab beim Hochladen über die
   Oberfläche nutzt. Im API-Modus werden die von GitLab gelieferten Pfade eingesetzt.
8. **Firmennetz.** `truststore` lässt Python den **Windows-Zertifikatsspeicher** nutzen, also
   die interne Firmen-CA und TLS-Inspection-Proxys, genau wie im Browser. `HTTPS_PROXY` und
   `NO_PROXY` werden beachtet. Retries mit Backoff und `Retry-After` fangen Rate-Limits ab
   (HTTP 429). SSO-Login-Seiten werden erkannt und klar gemeldet.
9. **Git-taugliche Dateien.** UTF-8 ohne BOM, LF-Zeilenenden, Unicode in NFC, keine unter
   Windows verbotenen Zeichen in Dateinamen. Downloads schreiben erst in eine `.part`-Datei,
   halbe Dateien landen also nie im Wiki.
10. **Idempotent.** Ein erneuter Export derselben Seite aktualisiert die Wiki-Seite (PUT),
    statt ein Duplikat anzulegen. Die GitLab-Wiki-Historie bleibt erhalten. Ein
    unsichtbarer Herkunftskommentar enthält Seiten-ID und Version, damit man später sieht,
    welcher Stand übernommen wurde.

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
| Bilder (inkl. Breite), Anhänge, Bilder anderer Seiten | `![](uploads/…){width=…}` + Dateien |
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

## Arbeitsweise mit dem Wiki-Repo (empfohlen für viele Seiten)

```bash
git clone https://gitlab.firma.de/gruppe/projekt.wiki.git
```

Im Tool diesen Ordner als *Zielordner* wählen, Seiten exportieren, dann:

```bash
git add -A && git commit -m "Import aus Confluence" && git push
```

## Kommandozeile / CI

```bash
python cli.py "https://confluence.firma.de/pages/viewpage.action?pageId=123" --out ./projekt.wiki
```

```bash
python cli.py 123 --upload --strict
```

Tokens kommen dabei aus dem Anmeldeinformationsspeicher oder aus `C2G_CONFLUENCE_TOKEN` /
`C2G_GITLAB_TOKEN`. In GitLab CI also als *masked variables* hinterlegen. `--strict` liefert
Exit-Code 2, sobald es Konvertierungshinweise gibt.
`.gitlab-ci.yml` enthält einen Testjob und optional einen Job, der die EXE auf einem
Windows-Runner baut.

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
URL-Erkennung inkl. `/x/`-Kurzlinks und `/display/SPACE/Titel`), `c2g/gitlab.py` (Wiki-API),
`c2g/exporter.py` (Ablauf), `c2g/preview.py` (Markdown → HTML-Vorschau), `app.py` (GUI), `cli.py`.
