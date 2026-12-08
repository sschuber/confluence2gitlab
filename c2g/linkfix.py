"""Prüft und repariert Links in einem GitLab-Wiki-Ordner (z.B. nach dem Verschieben von Seiten).

GitLab-Wiki-Regeln, nach denen geprüft wird (docs.gitlab.com/user/project/wiki/markdown):

* **Dateilinks** (Ziel mit Endung, z.B. ``../uploads/x/bild.png``) werden relativ zum
  *Ordner* der Seite aufgelöst, genau wie im Dateisystem. Darum funktionieren sie
  auch in VS Code & Co., gehen aber kaputt, wenn die Seite verschoben wird.
* **Seitenlinks** ohne Endung (``betrieb/Meine-Seite``) zeigen auf die Wiki-Wurzel.
  ``./x`` und ``../x`` sind relativ zur Seite, wobei die Seite selbst als Ordner zählt.
  ``/x`` zeigt ebenfalls auf die Wiki-Wurzel.

Reparatur: Ein Link, dessen Ziel nicht (mehr) existiert, wird gesucht und neu
berechnet, erst über die Wiki-Wurzel, dann über den Dateinamen. Ist das Ergebnis
nicht eindeutig, wird nichts geändert, sondern gemeldet. Groß-/Kleinschreibung wird
exakt geprüft: Windows verzeiht sie, GitLab nicht.
"""
from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote

MD_EXT = ".md"
SKIP_DIRS = {".git", ".svn", "node_modules", "__pycache__"}

# ](ziel "titel")  -  fängt Links und Bilder ab, auch verschachtelt [![a](b)](c)
_INLINE = re.compile(
    r"\]\(\s*(?P<dest><[^<>\n]*>|(?:[^\s()\\]|\\.|\((?:[^\s()\\]|\\.)*\))+)"
    r"(?P<rest>(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\))")
# [ref]: ziel
_REFDEF = re.compile(r"^(?P<pre> {0,3}\[[^\]\n]+\]:[ \t]*)(?P<dest><[^<>\n]*>|\S+)", re.M)
# <img src="…"> / <a href="…"> / <source src="…">
_HTML_ATTR = re.compile(r"(?P<pre><(?:img|a|video|audio|source)\b[^>]*?\b(?:src|href)\s*=\s*)"
                        r"(?P<q>[\"'])(?P<dest>[^\"'\n]*)(?P=q)", re.I)
_FENCE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_HAS_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")


@dataclass
class LinkIssue:
    file: str           # relativer Pfad der .md-Datei
    line: int
    target: str         # Link wie im Text
    status: str         # "fixed" | "broken" | "ambiguous"
    new_target: str = ""
    note: str = ""


@dataclass
class FixReport:
    files_scanned: int = 0
    links_checked: int = 0
    files_changed: list = field(default_factory=list)
    issues: list = field(default_factory=list)   # list[LinkIssue]

    @property
    def fixed(self):
        return [i for i in self.issues if i.status == "fixed"]

    @property
    def unresolved(self):
        return [i for i in self.issues if i.status != "fixed"]


class WikiIndex:
    """Alle Dateien des Wikis, mit exakter Schreibweise (für case-sensitive GitLab)."""

    def __init__(self, root: Path):
        self.root = root
        self.files: set = set()          # "uploads/x/bild.png"
        self.by_name: dict = {}          # "bild.png" -> [relpaths]
        self.by_name_ci: dict = {}       # "bild.png".lower() -> [relpaths]
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            for fn in filenames:
                rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
                self.files.add(rel)
                self.by_name.setdefault(fn, []).append(rel)
                self.by_name_ci.setdefault(fn.lower(), []).append(rel)
        self.files_ci = {f.lower(): f for f in self.files}

    def exact(self, rel: str) -> bool:
        return rel in self.files

    def case_variant(self, rel: str) -> Optional[str]:
        return self.files_ci.get(rel.lower())

    def candidates(self, rel: str) -> list:
        name = posixpath.basename(rel)
        return self.by_name.get(name) or self.by_name_ci.get(name.lower()) or []


def _norm(p: str) -> Optional[str]:
    """Normalisiert einen Wiki-relativen Pfad; None, wenn er die Wurzel verlässt."""
    n = posixpath.normpath(p)
    if n.startswith("../") or n == ".." or n.startswith("/"):
        return None
    return "" if n == "." else n


def _suffix_score(a: str, b: str) -> int:
    pa, pb = a.lower().split("/"), b.lower().split("/")
    n = 0
    while n < min(len(pa), len(pb)) and pa[-1 - n] == pb[-1 - n]:
        n += 1
    return n


def _protected_spans(text: str) -> list:
    """Code-Blöcke und Inline-Code: dort wird nichts angefasst."""
    spans, pos, fence = [], 0, None
    start = 0
    for line in text.splitlines(keepends=True):
        m = _FENCE.match(line)
        if fence is None and m:
            fence, start = m.group(1), pos
        elif fence is not None and m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
            spans.append((start, pos + len(line)))
            fence = None
        pos += len(line)
    if fence is not None:
        spans.append((start, len(text)))
    # Inline-Code (nicht über Absatzgrenzen hinweg) und HTML-Kommentare
    for m in re.finditer(r"(`+)(?!`)((?:(?!\n\s*\n).)+?)(?<!`)\1(?!`)", text, re.S):
        spans.append(m.span())
    for m in re.finditer(r"<!--.*?-->", text, re.S):
        spans.append(m.span())
    return spans


class LinkFixer:
    def __init__(self, root: str, fix_pages: bool = True):
        self.root = Path(root)
        if not self.root.is_dir():
            raise FileNotFoundError(f"Ordner nicht gefunden: {root}")
        self.fix_pages = fix_pages
        self.index = WikiIndex(self.root)

    # ---------------------------------------------------------------- API
    def run(self, apply: bool = False) -> FixReport:
        rep = FixReport()
        for rel in sorted(f for f in self.index.files if f.lower().endswith(MD_EXT)):
            rep.files_scanned += 1
            path = self.root / rel
            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
            except UnicodeDecodeError:
                rep.issues.append(LinkIssue(rel, 0, "", "broken", note="Datei ist kein UTF-8 – übersprungen"))
                continue
            new_text = self._process(rel, text, rep)
            if new_text != text:
                rep.files_changed.append(rel)
                if apply:
                    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
                    tmp = path.with_name(path.name + ".tmp")
                    tmp.write_bytes(bom + new_text.encode("utf-8"))
                    os.replace(tmp, path)
        return rep

    # ------------------------------------------------------------- intern
    def _process(self, md_rel: str, text: str, rep: FixReport) -> str:
        spans = _protected_spans(text)

        def protected(pos: int) -> bool:
            return any(a <= pos < b for a, b in spans)

        edits = []  # (start, end, replacement)
        for rx in (_INLINE, _REFDEF, _HTML_ATTR):
            for m in rx.finditer(text):
                if protected(m.start("dest")):
                    continue
                dest = m.group("dest")
                angle = dest.startswith("<") and dest.endswith(">")
                raw_target = dest[1:-1] if angle else dest
                rep.links_checked += 1
                line = text.count("\n", 0, m.start("dest")) + 1
                new = self._check(md_rel, raw_target, line, rep, html=(rx is _HTML_ATTR))
                if new is not None and new != raw_target:
                    if angle:
                        repl = f"<{unquote(new)}>"
                    else:
                        repl = new
                    edits.append((m.start("dest"), m.end("dest"), repl))
        for start, end, repl in sorted(edits, reverse=True):
            text = text[:start] + repl + text[end:]
        return text

    def _check(self, md_rel: str, target: str, line: int, rep: FixReport, html: bool) -> Optional[str]:
        """Liefert den reparierten Link oder None (= unverändert lassen)."""
        t = target.strip()
        if not t or t.startswith("#") or _SCHEME.match(t) or t.startswith("//"):
            return None
        path_part, sep, frag = t.partition("#")
        path_part, qsep, query = path_part.partition("?")
        suffix = (qsep + query if qsep else "") + (sep + frag if sep else "")
        path = unquote(path_part.replace("\\(", "(").replace("\\)", ")"))
        if not path:
            return None
        md_dir = posixpath.dirname(md_rel)

        if _HAS_EXT.search(path):
            found, note = self._resolve_file(md_dir, path)
            kind = "file"
        else:
            if not self.fix_pages:
                return None
            found, note = self._resolve_page(md_rel, path)
            kind = "page"

        if found == "ok":
            return None
        if found is None:
            rep.issues.append(LinkIssue(md_rel, line, target, "ambiguous" if note.startswith("mehrdeutig") else "broken",
                                        note=note))
            return None
        if kind == "file":
            new_path = posixpath.relpath(found, md_dir or ".")
        else:
            new_path = found[: -len(MD_EXT)] if found.endswith(MD_EXT) and not path.endswith(MD_EXT) else found
        new = quote(new_path, safe="/-._~") + suffix
        rep.issues.append(LinkIssue(md_rel, line, target, "fixed", new, note))
        return new

    def _pick(self, original: str) -> tuple:
        cands = self.index.candidates(original)
        if not cands:
            return None, "Ziel nirgends im Wiki gefunden"
        if len(cands) == 1:
            return cands[0], "per Dateiname gefunden"
        scored = sorted(((_suffix_score(original, c), c) for c in cands), reverse=True)
        if scored[0][0] > scored[1][0] and scored[0][0] >= 2:
            return scored[0][1], "per Pfadende gefunden"
        return None, "mehrdeutig: " + ", ".join(cands[:5])

    def _resolve_file(self, md_dir: str, path: str) -> tuple:
        if path.startswith("/"):                      # Wurzel-Link
            rel = _norm(path.lstrip("/"))
            if rel is not None and self.index.exact(rel):
                return "ok", ""
        else:
            rel = _norm(posixpath.join(md_dir, path))
            if rel is not None and self.index.exact(rel):
                return "ok", ""
            if rel is not None and self.index.case_variant(rel):
                return self.index.case_variant(rel), "Groß-/Kleinschreibung korrigiert"
        # 1) relativ zur Wiki-Wurzel (alte "uploads/…"-Links, verschobene Seite mit ../)
        stripped = re.sub(r"^(?:\.\.?/)+", "", path.lstrip("/"))
        rel = _norm(stripped)
        if rel is not None:
            if self.index.exact(rel):
                return rel, "Pfad neu relativ zur Seite berechnet"
            if self.index.case_variant(rel):
                return self.index.case_variant(rel), "Pfad neu berechnet, Schreibweise korrigiert"
        # 2) über den Dateinamen suchen
        return self._pick(stripped)

    def _resolve_page(self, md_rel: str, path: str) -> tuple:
        page = md_rel[: -len(MD_EXT)]  # "betrieb/Seite"
        if path.startswith("./") or path.startswith("../"):
            rel = _norm(posixpath.join(page, path))       # Seite zählt als Ordner
        else:
            rel = _norm(path.lstrip("/"))
        if rel is not None and self.index.exact(rel + MD_EXT):
            return "ok", ""
        if rel is not None and (self.index.exact(rel) or any(f.startswith(rel + "/") for f in self.index.files)):
            return "ok", ""                               # Ordner/Unterseiten
        found, note = self._pick(re.sub(r"^(?:\.\.?/)+", "", path.lstrip("/")) + MD_EXT)
        if found and not found.lower().endswith(MD_EXT):
            return None, "Ziel nirgends im Wiki gefunden"
        return found, note


def format_report(rep: FixReport, applied: bool) -> str:
    out = [f"{rep.files_scanned} Seiten, {rep.links_checked} Links geprüft."]
    if rep.fixed:
        out.append(f"\n{'Repariert' if applied else 'Reparierbar'}: {len(rep.fixed)} Links "
                   f"in {len(rep.files_changed)} Dateien")
        for i in rep.fixed:
            out.append(f"  {i.file}:{i.line}\n      {i.target}\n   →  {i.new_target}   ({i.note})")
    if rep.unresolved:
        out.append(f"\nNicht automatisch lösbar: {len(rep.unresolved)}")
        for i in rep.unresolved:
            out.append(f"  {i.file}:{i.line}  {i.target}\n      {i.note}")
    if not rep.issues:
        out.append("✔ Alle Links in Ordnung.")
    elif not applied and rep.fixed:
        out.append("\n(Prüflauf – noch nichts geändert.)")
    return "\n".join(out)
