"""Stapelverarbeitung: viele Confluence-Seiten nacheinander in einen Wiki-Ordner exportieren.

Regeln, damit ein Stapel zuverlässig durchläuft:

* Ein Fehler bei einer Seite stoppt nicht den ganzen Stapel. Er wird an der Zeile gemeldet.
* Dieselbe Seite (gleiche ID, auch über verschiedene URL-Formen) wird nur einmal exportiert.
* Zwei *verschiedene* Seiten mit gleichem Titel würden dieselbe Datei belegen. Die zweite
  bekommt dann den Bereichsschlüssel (oder die Seiten-ID) als Zusatz im Namen. Das gilt auch
  gegenüber Dateien, die schon im Zielordner liegen (erkannt am Herkunftskommentar).
* Vorhandene Dateien werden je nach Einstellung übersprungen oder überschrieben.
* Abbrechen ist jederzeit möglich. Die laufende Seite wird noch fertig geschrieben.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .exporter import Exporter

PENDING, RUNNING, OK, WARN, SKIPPED, DUPLICATE, ERROR, CANCELLED = (
    "pending", "running", "ok", "warn", "skipped", "duplicate", "error", "cancelled")

ICONS = {PENDING: "·", RUNNING: "⏳", OK: "✔", WARN: "⚠", SKIPPED: "↷", DUPLICATE: "≡",
         ERROR: "✖", CANCELLED: "–"}

_SOURCE_ID = re.compile(r"<!-- Quelle: Confluence .*?\(ID (\d+),")


@dataclass
class BatchItem:
    input: str
    status: str = PENDING
    title: str = ""
    path: str = ""           # relativ zum Zielordner
    message: str = ""
    warnings: list = field(default_factory=list)
    page_id: str = ""


@dataclass
class BatchSummary:
    items: list

    def count(self, *states) -> int:
        return sum(1 for i in self.items if i.status in states)

    def text(self) -> str:
        parts = [f"{self.count(OK, WARN)} exportiert"]
        if self.count(WARN):
            parts.append(f"davon {self.count(WARN)} mit Hinweisen")
        for st, label in ((SKIPPED, "übersprungen"), (DUPLICATE, "doppelt"), (ERROR, "Fehler"),
                          (CANCELLED, "abgebrochen")):
            if self.count(st):
                parts.append(f"{self.count(st)} {label}")
        return ", ".join(parts)


def parse_list(text: str) -> list:
    """Ein Link/eine ID pro Zeile; Leerzeilen und #-Kommentare werden ignoriert.
    Mehrere Links in einer Zeile (durch Leerzeichen getrennt) sind auch ok."""
    out, seen = [], set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for tok in line.split():
            tok = tok.strip("<>\"'(),;")
            if tok and tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


def existing_page_id(path: Path) -> Optional[str]:
    """Liest die Confluence-ID aus dem Herkunftskommentar einer vorhandenen Datei."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            m = _SOURCE_ID.search(f.read(2000))
        return m.group(1) if m else None
    except OSError:
        return None


class BatchRunner:
    def __init__(self, exporter: Exporter, out_dir: str, overwrite: bool = False,
                 on_update: Callable[[int, BatchItem], None] = lambda i, it: None,
                 cancel: Optional[threading.Event] = None):
        self.ex = exporter
        self.out = Path(out_dir)
        self.overwrite = overwrite
        self.on_update = on_update
        self.cancel = cancel or threading.Event()

    def run(self, items: list) -> BatchSummary:
        self.out.mkdir(parents=True, exist_ok=True)
        seen_ids: dict = {}    # page_id -> Zeilennummer
        used_slugs: dict = {}  # slug -> page_id (in diesem Lauf)
        for idx, item in enumerate(items):
            if self.cancel.is_set():
                for rest in items[idx:]:
                    rest.status = CANCELLED
                    self.on_update(items.index(rest), rest)
                break
            item.status = RUNNING
            self.on_update(idx, item)
            try:
                self._one(idx, item, seen_ids, used_slugs)
            except Exception as e:  # noqa: BLE001 - eine Seite darf den Stapel nicht stoppen
                item.status = ERROR
                item.message = str(e).splitlines()[0] if str(e) else type(e).__name__
                self.ex.log(f"✖ {item.input}: {e}")
            self.on_update(idx, item)
        return BatchSummary(items)

    def _one(self, idx: int, item: BatchItem, seen_ids: dict, used_slugs: dict) -> None:
        page = self.ex.fetch(item.input)
        item.page_id, item.title = page.id, page.title
        if page.id in seen_ids:
            item.status = DUPLICATE
            item.message = f"gleiche Seite wie Zeile {seen_ids[page.id] + 1}"
            return
        seen_ids[page.id] = idx

        job = self.ex.convert(page)
        for suffix in (page.space_key, page.id):
            if not self._collides(job.slug, page.id, used_slugs):
                break
            self.ex.log(f"⚠ Name „{job.slug}“ ist schon belegt – Zusatz „{suffix}“ wird angehängt.")
            job = self.ex.convert(page, title_suffix=suffix)
            job.warnings.append(f"Titel kommt mehrfach vor – gespeichert als „{job.slug}“.")
        used_slugs[job.slug] = page.id
        item.path = job.md_relpath
        item.warnings = list(job.warnings)

        target = self.out / Path(*job.md_relpath.split("/"))
        if target.exists() and not self.overwrite:
            item.status = SKIPPED
            item.message = "Datei existiert schon"
            return
        self.ex.save_local(job, job.markdown, str(self.out))
        item.status = WARN if job.warnings else OK
        n = len(job.warnings)
        item.message = f"{n} Hinweis{'e' if n != 1 else ''}" if n else ""

    def _collides(self, slug: str, page_id: str, used_slugs: dict) -> bool:
        if used_slugs.get(slug, page_id) != page_id:
            return True
        existing = self.out / Path(*(slug + ".md").split("/"))
        if existing.exists():
            other = existing_page_id(existing)
            return other is not None and other != page_id
        return False
