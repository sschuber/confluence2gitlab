"""Ablaufsteuerung: Seite holen -> konvertieren -> lokal speichern / ins Wiki hochladen."""
from __future__ import annotations

import datetime as _dt
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from .confluence import ConfluenceClient, ConfluenceError, Page, parse_page_input
from .converter import AttachmentRef, ConvertContext, ConvertOptions, convert_storage
from .gitlab import GitLabWikiClient
from .settings import Settings

Log = Callable[[str], None]

_INVALID = r'[<>:"/\\|?*\x00-\x1f#%\[\]]'
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def clean_title(title: str, ascii_only: bool = False) -> str:
    """Seitentitel -> gültiger Wiki-Titel (ohne '/', das in GitLab Ordner erzeugt)."""
    t = unicodedata.normalize("NFC", title)
    if ascii_only:
        t = t.translate(_UMLAUTS)
        t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(_INVALID, "-", t)
    t = re.sub(r"\s*-[\s-]*", "-", t)       # "A: B" / "A - B" -> "A-B" (keine "--" im Slug)
    t = re.sub(r"\s+", " ", t).strip(" .-")
    return t or "Seite"


def slugify(title: str) -> str:
    """GitLab bildet den Slug aus dem Titel, indem Leerzeichen zu '-' werden."""
    return title.replace(" ", "-")


def safe_filename(name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "datei"


def join_prefix(prefix: str, slug: str) -> str:
    prefix = prefix.strip().strip("/")
    return f"{prefix}/{slug}" if prefix else slug


@dataclass
class ExportJob:
    page: Page
    title: str              # Wiki-Titel inkl. Präfix, z.B. "confluence/Meine Seite"
    slug: str               # Wiki-Slug inkl. Präfix, z.B. "confluence/Meine-Seite"
    markdown: str
    warnings: list
    asset_dir: str          # relativ zur Wiki-Wurzel, z.B. "uploads/Meine-Seite"
    # Link im Markdown -> (AttachmentRef, lokaler Dateiname)
    assets: dict = field(default_factory=dict)

    @property
    def md_relpath(self) -> str:
        return self.slug + ".md"


class Exporter:
    def __init__(self, settings: Settings, client: ConfluenceClient, log: Log = print):
        self.st = settings
        self.c = client
        self.log = log

    # ------------------------------------------------------------- prepare
    def prepare(self, page_input: str) -> ExportJob:
        ref = parse_page_input(page_input)
        page_id = self.c.resolve(ref)
        self.log(f"Lade Seite {page_id} …")
        page = self.c.get_page(page_id)
        self.log(f"„{page.title}“ (Bereich {page.space_key}, Version {page.version}, "
                 f"{len(page.attachments)} Anhänge)")

        title = clean_title(page.title, self.st.ascii_filenames)
        page_slug = slugify(title)
        slug = join_prefix(self.st.wiki_prefix, page_slug)
        asset_dir = f"uploads/{page_slug}"
        assets: dict = {}

        def attachment_link(r: AttachmentRef) -> str:
            local = safe_filename(r.filename)
            if r.page_title:  # Anhang einer anderen Seite -> Präfix gegen Namenskollision
                local = slugify(clean_title(r.page_title, self.st.ascii_filenames)) + "__" + local
            link = quote(f"{asset_dir}/{local}", safe="/")
            assets[link] = (r, local)
            return link

        def page_link(t: str, space: Optional[str]) -> str:
            return quote(join_prefix(self.st.wiki_prefix,
                                     slugify(clean_title(t, self.st.ascii_filenames))), safe="/")

        ctx = ConvertContext(
            page_title=page.title,
            space_key=page.space_key,
            options=ConvertOptions(
                gitlab_alerts=self.st.gitlab_alerts,
                keep_toc=self.st.keep_toc,
                title_as_h1=self.st.title_as_h1,
                jira_url=self.st.jira_url,
                wiki_prefix=self.st.wiki_prefix,
            ),
            attachment_link=attachment_link,
            page_link=page_link,
            user_name=self.c.user_name,
            available_attachments={a.title for a in page.attachments},
            confluence_page_url=page.web_url,
        )
        result = convert_storage(page.storage, ctx)
        warnings = list(result.warnings)

        own = {a.title for a in page.attachments}
        for link, (r, _local) in assets.items():
            if r.page_title is None and r.filename not in own:
                warnings.append(f"Anhang „{r.filename}“ existiert nicht (mehr) an der Seite.")

        md = result.markdown
        if self.st.source_note:
            stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            safe = lambda s: s.replace("--", "- -")  # noqa: E731  ("--" ist in HTML-Kommentaren verboten)
            md = (f"<!-- Quelle: Confluence „{safe(page.title)}“ (ID {page.id}, Version {page.version}) "
                  f"{safe(page.web_url)} | exportiert {stamp} -->\n\n" + md)

        for w in warnings:
            self.log("⚠ " + w)
        self.log(f"Konvertiert: {len(md.splitlines())} Zeilen, {len(assets)} Anhänge referenziert.")
        return ExportJob(page, join_prefix(self.st.wiki_prefix, title), slug, md, warnings,
                         asset_dir, assets)

    # ------------------------------------------------------------ download
    def _download_assets(self, job: ExportJob, target_dir: Path, skip_existing: bool = False) -> dict:
        """Lädt alle referenzierten Anhänge; liefert {link: lokaler Pfad}."""
        target_dir.mkdir(parents=True, exist_ok=True)
        cache: dict = {}
        out = {}
        for link, (ref, local) in job.assets.items():
            key = (ref.page_title, ref.space_key)
            if key not in cache:
                try:
                    cache[key] = {a.title: a for a in self.c.attachments_of(ref.page_title, ref.space_key, job.page)}
                except ConfluenceError as e:
                    self.log(f"⚠ Anhänge von „{ref.page_title}“ nicht abrufbar: {e}")
                    cache[key] = {}
            att = cache[key].get(ref.filename)
            if att is None:
                self.log(f"⚠ Anhang „{ref.filename}“ nicht gefunden – übersprungen.")
                continue
            dest = target_dir / local
            if skip_existing and dest.exists() and dest.stat().st_size > 0:
                out[link] = dest
                continue
            self.log(f"↓ {ref.filename}")
            self.c.download(att.download_url, str(dest))
            out[link] = dest
        return out

    # ------------------------------------------------------------- preview
    @staticmethod
    def preview_root(job: ExportJob) -> Path:
        """Cache-Ordner, der die Wiki-Struktur (uploads/…) nachbildet: relative
        Bildpfade im Markdown funktionieren dort ohne Umschreiben."""
        return Path(tempfile.gettempdir()) / "Confluence2GitLab" / "preview" / job.page.id

    def fetch_preview_assets(self, job: ExportJob) -> Path:
        root = self.preview_root(job)
        self._download_assets(job, root / Path(*job.asset_dir.split("/")), skip_existing=True)
        return root

    # --------------------------------------------------------------- local
    def save_local(self, job: ExportJob, markdown: str, out_dir: str) -> Path:
        root = Path(out_dir)
        md_path = root / Path(*job.md_relpath.split("/"))
        md_path.parent.mkdir(parents=True, exist_ok=True)
        self._download_assets(job, root / Path(*job.asset_dir.split("/")))
        # UTF-8 ohne BOM, LF-Zeilenenden: so erwartet es Git/GitLab
        with open(md_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(markdown)
        self.log(f"✔ Gespeichert: {md_path}")
        return md_path

    # -------------------------------------------------------------- gitlab
    def upload(self, job: ExportJob, markdown: str, gl: GitLabWikiClient) -> str:
        with tempfile.TemporaryDirectory(prefix="c2g_") as tmp:
            files = self._download_assets(job, Path(tmp))
            for link, path in files.items():
                self.log(f"↑ {path.name}")
                new_link = gl.upload_attachment(str(path))
                markdown = markdown.replace(f"]({link})", f"]({new_link})")
        self.log(f"Speichere Wiki-Seite „{job.title}“ …")
        gl.save_page(job.title, markdown, job.slug)
        url = gl.page_web_url(job.slug)
        self.log(f"✔ Im Wiki: {url}")
        return url


def build_client(st: Settings, token: str) -> ConfluenceClient:
    return ConfluenceClient(st.confluence_url, st.auth_type, st.confluence_user, token)


def ensure_dir(p: str) -> str:
    os.makedirs(p, exist_ok=True)
    return p
