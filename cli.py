"""Kommandozeile, z.B. für Skripte.

Eine Seite:
  python cli.py "https://confluence.firma.de/pages/viewpage.action?pageId=123" --out C:\\wiki\\projekt.wiki

Stapel (Links als Argumente und/oder aus einer Textdatei, ein Link pro Zeile, # = Kommentar):
  python cli.py --list seiten.txt --out C:\\wiki\\projekt.wiki --overwrite

Der Token kommt aus dem Windows-Anmeldeinformationsspeicher (wie in der GUI)
oder aus der Umgebungsvariable C2G_CONFLUENCE_TOKEN. Alle übrigen Einstellungen
aus settings.json lassen sich per Option überschreiben.

Exit-Code: 0 = ok, 1 = mindestens eine Seite fehlgeschlagen, 2 = Hinweise (nur mit --strict).
"""
import argparse
import sys

from c2g.batch import ERROR, ICONS, WARN, BatchItem, BatchRunner, parse_list
from c2g.exporter import Exporter, build_client
from c2g.settings import Settings, get_secret


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Confluence-Seiten -> GitLab-Wiki-Markdown")
    ap.add_argument("pages", nargs="*", help="Confluence-URLs oder Seiten-IDs")
    ap.add_argument("--list", metavar="DATEI", help="Textdatei mit einem Link pro Zeile")
    ap.add_argument("--out", required=True, help="Zielordner (Wurzel des Wiki-Repos)")
    ap.add_argument("--overwrite", action="store_true", help="vorhandene Seiten überschreiben")
    ap.add_argument("--confluence-url")
    ap.add_argument("--auth-type", choices=["cloud", "pat", "basic"])
    ap.add_argument("--user")
    ap.add_argument("--wiki-prefix", help="Unterordner im Wiki, z.B. handbuch/betrieb")
    ap.add_argument("--strict", action="store_true", help="Exit-Code 2, wenn Hinweise auftreten")
    ap.add_argument("-q", "--quiet", action="store_true", help="nur die Ergebniszeilen ausgeben")
    a = ap.parse_args(argv)

    text = "\n".join(a.pages)
    if a.list:
        with open(a.list, encoding="utf-8-sig") as f:
            text += "\n" + f.read()
    inputs = parse_list(text)
    if not inputs:
        ap.error("keine Seiten angegeben (Argumente oder --list)")

    st = Settings.load()
    for opt, attr in [("confluence_url", "confluence_url"), ("auth_type", "auth_type"),
                      ("user", "confluence_user"), ("wiki_prefix", "wiki_prefix")]:
        if getattr(a, opt) is not None:
            setattr(st, attr, getattr(a, opt))

    log = (lambda m: None) if a.quiet else (lambda m: print("   " + m, file=sys.stderr))
    ex = Exporter(st, build_client(st, get_secret("confluence_token")), log=log)
    items = [BatchItem(x) for x in inputs]
    n = len(items)

    def show(i, it):
        if it.status != "running":
            target = it.path or it.input
            extra = f"  ({it.message})" if it.message else ""
            print(f"[{i + 1}/{n}] {ICONS[it.status]} {it.title or it.input} → {target}{extra}", flush=True)

    try:
        summary = BatchRunner(ex, a.out, overwrite=a.overwrite, on_update=show).run(items)
    except KeyboardInterrupt:
        print("Abgebrochen.", file=sys.stderr)
        return 1
    print(f"\n{summary.text()}")
    if summary.count(ERROR):
        return 1
    return 2 if (a.strict and summary.count(WARN)) else 0


if __name__ == "__main__":
    sys.exit(main())
