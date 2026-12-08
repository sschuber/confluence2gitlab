"""Link-Reparatur nach dem Verschieben von Wiki-Seiten."""
from pathlib import Path

from c2g.linkfix import LinkFixer

PNG = b"\x89PNG"


def make_wiki(tmp: Path) -> Path:
    w = tmp / "wiki"
    for rel in ["uploads/Seite-A/bild.png", "uploads/Seite-B/bild.png", "uploads/Seite-B/plan.pdf"]:
        (w / rel).parent.mkdir(parents=True, exist_ok=True)
        (w / rel).write_bytes(PNG)
    files = {
        # war in der Wurzel, wurde nach team/ verschoben
        "team/Seite-A.md": '![a](uploads/Seite-A/bild.png "Titel"){width=300}\n\n'
                           "[Plan](<uploads/Seite-B/plan.pdf>) und [C](betrieb/Seite-C)\n",
        # war in betrieb/, liegt jetzt in betrieb/alt/
        "betrieb/alt/Seite-C.md": "![b](../uploads/Seite-B/bild.png)\n\n[A](Seite-A)\n\n"
                                  "```\n![nicht anfassen](uploads/gibts/nicht.png)\n```\n\n"
                                  "`![auch nicht](x/y.png)`\n",
        "ok.md": "![ok](uploads/Seite-A/bild.png) [extern](https://x.de/a.png) [anker](#oben)\n"
                 "<img src=\"uploads/Seite-B/bild.png\"> [A](team/Seite-A)\n",
        "kaputt.md": "![weg](uploads/weg/fehlt.png)\n![zwei](bilder/bild.png)\n[nie](Gibt-Es-Nicht)\n"
                     "![case](uploads/seite-a/BILD.png)\n",
    }
    for rel, text in files.items():
        (w / rel).parent.mkdir(parents=True, exist_ok=True)
        (w / rel).write_text(text, encoding="utf-8", newline="\n")
    return w


def test_dry_run_changes_nothing(tmp_path):
    w = make_wiki(tmp_path)
    before = {p: p.read_bytes() for p in w.rglob("*.md")}
    rep = LinkFixer(str(w)).run(apply=False)
    assert rep.fixed and {p: p.read_bytes() for p in w.rglob("*.md")} == before


def test_fix_moved_pages(tmp_path):
    w = make_wiki(tmp_path)
    rep = LinkFixer(str(w)).run(apply=True)

    a = (w / "team/Seite-A.md").read_text(encoding="utf-8")
    assert '![a](../uploads/Seite-A/bild.png "Titel"){width=300}' in a
    assert "[Plan](<../uploads/Seite-B/plan.pdf>)" in a
    assert "[C](betrieb/alt/Seite-C)" in a                 # Seitenlink auf verschobene Seite

    c = (w / "betrieb/alt/Seite-C.md").read_text(encoding="utf-8")
    assert "![b](../../uploads/Seite-B/bild.png)" in c
    assert "[A](team/Seite-A)" in c
    assert "uploads/gibts/nicht.png" in c and "`![auch nicht](x/y.png)`" in c   # Code unangetastet

    assert (w / "ok.md").read_text(encoding="utf-8").startswith("![ok](uploads/Seite-A/bild.png)")
    assert "ok.md" not in rep.files_changed

    k = (w / "kaputt.md").read_text(encoding="utf-8")
    assert "![case](uploads/Seite-A/bild.png)" in k        # Schreibweise korrigiert (GitLab ist case-sensitive)
    unresolved = {(i.file, i.target, i.status) for i in rep.unresolved}
    assert ("kaputt.md", "uploads/weg/fehlt.png", "broken") in unresolved
    assert ("kaputt.md", "bilder/bild.png", "ambiguous") in unresolved
    assert ("kaputt.md", "Gibt-Es-Nicht", "broken") in unresolved
    assert "uploads/weg/fehlt.png" in k                     # Unlösbares bleibt, wie es ist


def test_second_run_is_clean_and_line_endings_kept(tmp_path):
    w = make_wiki(tmp_path)
    p = w / "team/Seite-A.md"
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes().replace(b"\n", b"\r\n"))
    LinkFixer(str(w)).run(apply=True)
    raw = p.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw and b"../uploads/Seite-A/bild.png" in raw
    rep2 = LinkFixer(str(w)).run(apply=False)
    assert not rep2.fixed                                    # idempotent


def test_exported_page_moved_then_fixed(tmp_path):
    """Export legt betrieb/X.md mit ../uploads an; Verschieben nach a/b/ wird repariert."""
    w = tmp_path / "w"
    (w / "uploads/X").mkdir(parents=True)
    (w / "uploads/X/Screen Shot.png").write_bytes(PNG)
    (w / "a/b").mkdir(parents=True)
    (w / "a/b/X.md").write_text("![s](../uploads/X/Screen%20Shot.png)\n", encoding="utf-8")
    LinkFixer(str(w)).run(apply=True)
    assert (w / "a/b/X.md").read_text(encoding="utf-8") == "![s](../../uploads/X/Screen%20Shot.png)\n"
