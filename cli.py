"""Kommandozeile (z.B. für Skripte oder einen GitLab-CI-Job).

Beispiele:
  python cli.py "https://confluence.firma.de/pages/viewpage.action?pageId=123" --out ./projekt.wiki
  python cli.py 123 --upload

Tokens kommen aus dem Windows-Anmeldeinformationsspeicher (wie in der GUI)
oder aus den Umgebungsvariablen C2G_CONFLUENCE_TOKEN / C2G_GITLAB_TOKEN.
Alle übrigen Einstellungen aus settings.json können per Option überschrieben werden.
"""
import argparse
import sys

from c2g.exporter import Exporter, build_client
from c2g.gitlab import GitLabWikiClient
from c2g.settings import Settings, get_secret


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Confluence-Seite -> GitLab-Wiki-Markdown")
    ap.add_argument("page", help="Confluence-URL oder Seiten-ID")
    ap.add_argument("--out", help="Zielordner (z.B. Klon des Wiki-Repos)")
    ap.add_argument("--upload", action="store_true", help="direkt per API ins GitLab-Wiki laden")
    ap.add_argument("--confluence-url")
    ap.add_argument("--auth-type", choices=["cloud", "pat", "basic"])
    ap.add_argument("--user")
    ap.add_argument("--gitlab-url")
    ap.add_argument("--gitlab-project")
    ap.add_argument("--wiki-prefix")
    ap.add_argument("--strict", action="store_true", help="Exit-Code 2, wenn Warnungen auftreten")
    a = ap.parse_args(argv)

    st = Settings.load()
    for opt, attr in [("confluence_url", "confluence_url"), ("auth_type", "auth_type"),
                      ("user", "confluence_user"), ("gitlab_url", "gitlab_url"),
                      ("gitlab_project", "gitlab_project"), ("wiki_prefix", "wiki_prefix")]:
        if getattr(a, opt) is not None:
            setattr(st, attr, getattr(a, opt))
    if not (a.out or a.upload):
        ap.error("--out und/oder --upload angeben")

    ex = Exporter(st, build_client(st, get_secret("confluence_token")),
                  log=lambda m: print(m, file=sys.stderr))
    job = ex.prepare(a.page)
    if a.out:
        print(ex.save_local(job, job.markdown, a.out))
    if a.upload:
        gl = GitLabWikiClient(st.gitlab_url, st.gitlab_project, get_secret("gitlab_token"))
        print(ex.upload(job, job.markdown, gl))
    return 2 if (a.strict and job.warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
