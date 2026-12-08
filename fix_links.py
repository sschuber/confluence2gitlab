"""Repariert Links in einem GitLab-Wiki-Ordner, z.B. nachdem .md-Dateien verschoben wurden.

  python fix_links.py C:\\wiki\\projekt.wiki            # nur prüfen, nichts ändern
  python fix_links.py C:\\wiki\\projekt.wiki --apply    # reparieren

Exit-Code: 0 = alles ok, 1 = es bleiben nicht lösbare Links, 2 = Fehler.
Tipp: vorher committen, dann zeigt "git diff" genau, was geändert wurde.
"""
import argparse
import sys

from c2g.linkfix import LinkFixer, format_report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Links in einem GitLab-Wiki-Ordner prüfen und reparieren")
    ap.add_argument("wiki_dir", help="Wurzel des Wiki-Repos (dort, wo uploads/ liegt)")
    ap.add_argument("--apply", action="store_true", help="Änderungen schreiben (sonst nur prüfen)")
    ap.add_argument("--no-pages", action="store_true", help="nur Datei-/Bildlinks, keine Seitenlinks")
    a = ap.parse_args(argv)
    try:
        rep = LinkFixer(a.wiki_dir, fix_pages=not a.no_pages).run(apply=a.apply)
    except Exception as e:  # noqa: BLE001
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    print(format_report(rep, a.apply))
    return 1 if rep.unresolved else 0


if __name__ == "__main__":
    sys.exit(main())
