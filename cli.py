"""Kommandozeile, z.B. für Skripte.

Beispiel:
  python cli.py "https://confluence.firma.de/pages/viewpage.action?pageId=123" --out ./projekt.wiki

Der Token kommt aus dem Windows-Anmeldeinformationsspeicher (wie in der GUI)
oder aus der Umgebungsvariable C2G_CONFLUENCE_TOKEN. Alle übrigen Einstellungen
aus settings.json lassen sich per Option überschreiben.
"""
import argparse
import sys

from c2g.exporter import Exporter, build_client
from c2g.settings import Settings, get_secret


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Confluence-Seite -> GitLab-Wiki-Markdown")
    ap.add_argument("page", help="Confluence-URL oder Seiten-ID")
    ap.add_argument("--out", required=True, help="Zielordner (Wurzel des Wiki-Repos)")
    ap.add_argument("--confluence-url")
    ap.add_argument("--auth-type", choices=["cloud", "pat", "basic"])
    ap.add_argument("--user")
    ap.add_argument("--wiki-prefix", help="Unterordner im Wiki, z.B. handbuch/betrieb")
    ap.add_argument("--strict", action="store_true", help="Exit-Code 2, wenn Warnungen auftreten")
    a = ap.parse_args(argv)

    st = Settings.load()
    for opt, attr in [("confluence_url", "confluence_url"), ("auth_type", "auth_type"),
                      ("user", "confluence_user"), ("wiki_prefix", "wiki_prefix")]:
        if getattr(a, opt) is not None:
            setattr(st, attr, getattr(a, opt))

    ex = Exporter(st, build_client(st, get_secret("confluence_token")),
                  log=lambda m: print(m, file=sys.stderr))
    job = ex.prepare(a.page)
    print(ex.save_local(job, job.markdown, a.out))
    return 2 if (a.strict and job.warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
