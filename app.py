"""Confluence -> GitLab Wiki: GUI (CustomTkinter)."""
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import traceback
import tempfile
import webbrowser
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname
from tkinter import filedialog, messagebox

import customtkinter as ctk

from c2g import __version__
from c2g.confluence import AUTH_BASIC, AUTH_CLOUD, AUTH_PAT, guess_base_url
from c2g.exporter import Exporter, ExportJob, build_client
from c2g.batch import ICONS, BatchItem, BatchRunner, parse_list
from c2g.linkfix import LinkFixer, format_report
from c2g.preview import render_document
from c2g.settings import Settings, config_dir, get_secret, set_secret

ACCENT = ("#2563eb", "#3b82f6")
ACCENT_HOVER = ("#1d4ed8", "#2563eb")
CARD = ("#ffffff", "#1f2430")
BG = ("#f1f4f9", "#151922")
SIDEBAR = ("#1e293b", "#0f131a")
MUTED = ("#64748b", "#94a3b8")
OK = ("#16a34a", "#22c55e")
WARN = ("#d97706", "#f59e0b")
ERR = ("#dc2626", "#ef4444")

AUTH_LABELS = {AUTH_CLOUD: "Cloud", AUTH_PAT: "Server/DC · Token (Bearer)", AUTH_BASIC: "Server/DC · Passwort"}
URL_HINT = re.compile(r"(/pages/|/display/|pageId=|/x/[A-Za-z0-9_-]+)")


def resource(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, fg_color=CARD, corner_radius=14, **kw)


class App(ctk.CTk):
    def __init__(self):
        self.settings = Settings.load()
        if get_secret("gitlab_token"):   # Altlast aus v1.x (GitLab-Anbindung entfernt)
            set_secret("gitlab_token", "")
        ctk.set_appearance_mode(self.settings.appearance)
        ctk.set_default_color_theme("blue")
        super().__init__(fg_color=BG)
        self.title("Confluence → GitLab Wiki")
        self.geometry("1200x800")
        self.minsize(1000, 660)
        if sys.platform == "win32":
            try:
                self.iconbitmap(resource("assets/icon.ico"))
            except Exception:
                pass

        self.job: ExportJob | None = None
        self.busy = False
        self.q: queue.Queue = queue.Queue()
        self.font_mono = ctk.CTkFont(family="Consolas" if sys.platform == "win32" else "DejaVu Sans Mono", size=13)
        self.font_h1 = ctk.CTkFont(size=24, weight="bold")
        self.font_h2 = ctk.CTkFont(size=15, weight="bold")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self.pages = {
            "export": self._build_export(),
            "settings": self._build_settings(),
            "batch": self._build_batch(),
            "linkfix": self._build_linkfix(),
            "help": self._build_help(),
        }
        self.show("export" if self.settings.confluence_url else "settings")

        self.bind("<FocusIn>", self._on_focus)
        self.bind("<Control-s>", lambda e: self.on_save())
        self.bind("<Control-Return>", lambda e: self.on_convert())
        self.bind("<Control-p>", lambda e: self.show_preview())
        self.after(100, self._poll)

    # ================================================================ layout
    def _build_sidebar(self):
        sb = ctk.CTkFrame(self, width=230, corner_radius=0, fg_color=SIDEBAR)
        sb.grid(row=0, column=0, sticky="nsw")
        sb.grid_propagate(False)
        sb.grid_rowconfigure(7, weight=1)

        logo = ctk.CTkFrame(sb, fg_color="transparent")
        logo.grid(row=0, column=0, padx=22, pady=(28, 30), sticky="w")
        ctk.CTkLabel(logo, text="⇄", font=ctk.CTkFont(size=34, weight="bold"),
                     text_color="#60a5fa").grid(row=0, column=0, rowspan=2, padx=(0, 10))
        ctk.CTkLabel(logo, text="Confluence", font=ctk.CTkFont(size=17, weight="bold"),
                     text_color="#f8fafc").grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(logo, text="→ GitLab Wiki", font=ctk.CTkFont(size=13),
                     text_color="#94a3b8").grid(row=1, column=1, sticky="w")

        self.nav = {}
        for i, (key, label) in enumerate([("export", "⬇   Exportieren"),
                                          ("batch", "☰   Stapel"),
                                          ("linkfix", "🔧  Links reparieren"),
                                          ("settings", "⚙   Einstellungen"),
                                          ("help", "?   Hilfe")], start=1):
            b = ctk.CTkButton(sb, text=label, anchor="w", height=42, corner_radius=10,
                              font=ctk.CTkFont(size=14), fg_color="transparent",
                              text_color="#e2e8f0", hover_color="#334155",
                              command=lambda k=key: self.show(k))
            b.grid(row=i, column=0, padx=14, pady=3, sticky="ew")
            self.nav[key] = b

        ctk.CTkLabel(sb, text="Darstellung", text_color="#94a3b8").grid(row=8, column=0, padx=22, sticky="w")
        self.appearance = ctk.CTkOptionMenu(sb, values=["System", "Hell", "Dunkel"],
                                            command=self._set_appearance, width=180)
        self.appearance.set({"Light": "Hell", "Dark": "Dunkel"}.get(self.settings.appearance, "System"))
        self.appearance.grid(row=9, column=0, padx=22, pady=(4, 12), sticky="w")
        ctk.CTkLabel(sb, text=f"v{__version__}", text_color="#64748b").grid(row=10, column=0, padx=22, pady=(0, 18), sticky="w")

    def show(self, key: str):
        for k, frame in self.pages.items():
            frame.grid_remove()
            self.nav[k].configure(fg_color="transparent")
        self.pages[key].grid(row=0, column=1, sticky="nsew", padx=26, pady=22)
        self.nav[key].configure(fg_color="#2563eb")

    def _set_appearance(self, value):
        mode = {"Hell": "Light", "Dunkel": "Dark"}.get(value, "System")
        ctk.set_appearance_mode(mode)
        self.settings.appearance = mode
        self.settings.save()
        self.after(50, self._highlight)
        self.after(80, lambda: self._render_preview(force=True))

    # ---------------------------------------------------------------- export
    def _build_export(self):
        f = ctk.CTkFrame(self, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(f, text="Seite exportieren", font=self.font_h1).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(f, text="Confluence-Link einfügen, Ergebnis prüfen und als GitLab-Wiki-konforme Dateien speichern.",
                     text_color=MUTED).grid(row=1, column=0, sticky="w", pady=(0, 14))

        # --- Eingabe + Seiteninfo
        top = Card(f)
        top.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        top.grid_columnconfigure(0, weight=1)
        self.url = ctk.CTkEntry(top, height=42, corner_radius=10, font=ctk.CTkFont(size=14),
                                placeholder_text="https://confluence.firma.de/…/pages/123456/Seitentitel  oder Seiten-ID")
        self.url.grid(row=0, column=0, padx=(16, 8), pady=16, sticky="ew")
        self.url.bind("<Return>", lambda e: self.on_convert())
        ctk.CTkButton(top, text="Einfügen", width=90, height=42, corner_radius=10,
                      fg_color=("#e2e8f0", "#2b3240"), text_color=("#0f172a", "#e2e8f0"),
                      hover_color=("#cbd5e1", "#374151"),
                      command=self._paste).grid(row=0, column=1, padx=4)
        self.btn_convert = ctk.CTkButton(top, text="Konvertieren  ▶", width=160, height=42, corner_radius=10,
                                         font=ctk.CTkFont(size=14, weight="bold"), fg_color=ACCENT,
                                         hover_color=ACCENT_HOVER, command=self.on_convert)
        self.btn_convert.grid(row=0, column=2, padx=(4, 16))

        info = ctk.CTkFrame(top, fg_color="transparent")
        info.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 14))
        self.lbl_title = ctk.CTkLabel(info, text="Noch keine Seite geladen", font=self.font_h2)
        self.lbl_title.grid(row=0, column=0, sticky="w")
        self.chips = ctk.CTkFrame(info, fg_color="transparent")
        self.chips.grid(row=1, column=0, sticky="w", pady=(6, 0))

        # --- Editor / Protokoll
        self.tabs = ctk.CTkTabview(f, corner_radius=14, fg_color=CARD, segmented_button_selected_color=ACCENT,
                                   command=self._tab_changed)
        self.tabs.grid(row=3, column=0, sticky="nsew")
        t_md = self.tabs.add("Markdown")
        t_prev = self.tabs.add("Vorschau")
        t_log = self.tabs.add("Protokoll")
        for t in (t_md, t_log):
            t.grid_columnconfigure(0, weight=1)
            t.grid_rowconfigure(0, weight=1)
        self._build_preview(t_prev)
        self.editor = ctk.CTkTextbox(t_md, font=self.font_mono, wrap="none", corner_radius=10,
                                     undo=True, fg_color=("#f8fafc", "#151922"))
        self.editor.grid(row=0, column=0, sticky="nsew")
        self.editor.bind("<KeyRelease>", lambda e: self._schedule_highlight())
        self.logbox = ctk.CTkTextbox(t_log, font=self.font_mono, wrap="word", corner_radius=10,
                                     fg_color=("#f8fafc", "#151922"))
        self.logbox.grid(row=0, column=0, sticky="nsew")
        self.logbox.configure(state="disabled")

        # --- Aktionen
        act = Card(f)
        act.grid(row=4, column=0, sticky="ew", pady=(14, 0))
        act.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(act, text="Zielordner", text_color=MUTED).grid(row=0, column=0, padx=(16, 8), pady=(14, 4), sticky="w")
        self.out_dir = ctk.CTkEntry(act, height=36, corner_radius=8,
                                    placeholder_text="z.B. lokaler Klon des Wiki-Repos (…/projekt.wiki)")
        self.out_dir.grid(row=0, column=1, sticky="ew", pady=(14, 4))
        if self.settings.output_dir:
            self.out_dir.insert(0, self.settings.output_dir)
        ctk.CTkButton(act, text="…", width=40, height=36, corner_radius=8,
                      fg_color=("#e2e8f0", "#2b3240"), text_color=("#0f172a", "#e2e8f0"),
                      hover_color=("#cbd5e1", "#374151"), command=self._choose_dir).grid(row=0, column=2, padx=(6, 16), pady=(14, 4))
        self.lbl_target = ctk.CTkLabel(act, text="", text_color=MUTED, anchor="w")
        self.lbl_target.grid(row=1, column=1, sticky="ew")

        btns = ctk.CTkFrame(act, fg_color="transparent")
        btns.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(6, 14))
        btns.grid_columnconfigure(4, weight=1)
        mk = dict(height=40, corner_radius=10, font=ctk.CTkFont(size=13, weight="bold"))
        self.btn_save = ctk.CTkButton(btns, text="💾  Speichern", fg_color=OK, hover_color=("#15803d", "#16a34a"),
                                      command=self.on_save, **mk)
        self.btn_copy = ctk.CTkButton(btns, text="📋  Kopieren", fg_color=("#475569", "#334155"),
                                      hover_color=("#334155", "#475569"), command=self.on_copy, **mk)
        self.btn_open = ctk.CTkButton(btns, text="📂  Ordner öffnen", fg_color="transparent", border_width=1,
                                      text_color=("#0f172a", "#e2e8f0"), command=self.on_open_dir, **mk)
        for i, b in enumerate([self.btn_save, self.btn_copy, self.btn_open]):
            b.grid(row=0, column=i, padx=(0, 8))
        self.progress = ctk.CTkProgressBar(btns, mode="indeterminate", width=160, progress_color=ACCENT)
        self.progress.grid(row=0, column=5, padx=(8, 8))
        self.progress.grid_remove()
        self.status = ctk.CTkLabel(btns, text="Bereit", text_color=MUTED)
        self.status.grid(row=0, column=6, sticky="e")
        self._set_actions(False)
        return f

    # --------------------------------------------------------------- preview
    def _build_preview(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        bar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(bar, text="Gerenderte Vorschau, nah am GitLab-Wiki. Mermaid-Diagramme und farbige "
                     "Emojis zeigt nur der Browser.", text_color=MUTED, anchor="w").grid(row=0, column=0, sticky="w")
        ctk.CTkButton(bar, text="⟳  Aktualisieren", width=130, height=32, corner_radius=8,
                      fg_color=("#e2e8f0", "#2b3240"), text_color=("#0f172a", "#e2e8f0"),
                      hover_color=("#cbd5e1", "#374151"),
                      command=lambda: self._render_preview(force=True)).grid(row=0, column=1, padx=(8, 6))
        ctk.CTkButton(bar, text="🌐  Im Browser öffnen", width=170, height=32, corner_radius=8,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=self.on_preview_browser).grid(row=0, column=2)
        self._preview_key = None
        self._preview_html = ""
        self._preview_base = None
        try:
            from tkinterweb import HtmlFrame

            self.preview = HtmlFrame(tab, messages_enabled=False, on_link_click=self._preview_link,
                                     horizontal_scrollbar="auto", vertical_scrollbar="auto")
            self.preview.grid(row=1, column=0, sticky="nsew")
        except Exception as e:  # z.B. Tkhtml-Bibliothek fehlt -> Browser-Vorschau bleibt nutzbar
            self.preview = None
            ctk.CTkLabel(tab, text=f"Eingebettete Vorschau nicht verfügbar ({e}).\n"
                         "„Im Browser öffnen“ funktioniert trotzdem.", text_color=MUTED).grid(row=1, column=0)

    def show_preview(self):
        self.show("export")
        self.tabs.set("Vorschau")
        self._render_preview()

    def _tab_changed(self):
        if self.tabs.get() == "Vorschau":
            self._render_preview()

    def _preview_root(self) -> Path:
        root = (Exporter.preview_root(self.job) if self.job
                else Path(tempfile.gettempdir()) / "Confluence2GitLab" / "preview" / "_ohne_seite")
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _preview_page_dir(self) -> Path:
        """Ordner der Seite im Vorschau-Cache: relative Links (../uploads/…) lösen sich
        dort genauso auf wie später im Wiki-Repo."""
        root = self._preview_root()
        d = root / Path(*self.job.md_relpath.split("/")).parent if self.job else root
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _build_preview_html(self, md: str, dark: bool, for_browser: bool) -> str:
        title = self.job.page.title if self.job else "Vorschau"
        try:
            return render_document(md, title=title, dark=dark, for_browser=for_browser)
        except Exception as e:  # noqa: BLE001
            return f"<pre>Vorschau-Fehler: {e}</pre>"

    def _render_preview(self, force: bool = False):
        if self.preview is None or self.tabs.get() != "Vorschau":
            return
        md = self._current_md()
        dark = ctk.get_appearance_mode() == "Dark"
        key = (md, dark, id(self.job))
        if key == self._preview_key and not force:
            return
        self._preview_key = key
        self._show_preview_html(self._build_preview_html(md, dark, False))

    def _show_preview_html(self, html: str):
        self._preview_base = self._preview_page_dir().as_uri() + "/"
        self._preview_html = html
        try:
            pos = self.preview.yview()[0]
        except Exception:
            pos = 0.0
        self.preview.load_html(html, base_url=self._preview_base)
        self.after(150, lambda: self.preview.yview_moveto(pos))

    def _preview_link(self, url: str):
        u = urlparse(url)
        if u.scheme in ("http", "https", "mailto"):
            webbrowser.open(url)
            return
        base = self._preview_base or ""
        rel = unquote(url[len(base):]) if base and url.startswith(base) else unquote(url)
        if u.fragment and rel.startswith("#"):
            # Sprung innerhalb der Seite (Inhaltsverzeichnis, Anker)
            self.preview.load_html(self._preview_html, base_url=base, fragment=u.fragment)
            return
        if u.scheme == "file":
            path = Path(url2pathname(u.path))
            if path.is_file():  # Anhang (PDF, Bild …) mit Standardprogramm öffnen
                webbrowser.open(path.as_uri())
                return
        self.toast(f"Wiki-Link „{rel}“ – funktioniert im GitLab-Wiki.", ACCENT)

    def on_preview_browser(self):
        md = self._current_md()
        if not md.strip():
            self.toast("Noch kein Markdown vorhanden.", WARN)
            return
        dark = ctk.get_appearance_mode() == "Dark"
        path = self._preview_page_dir() / "_vorschau.html"
        path.write_text(self._build_preview_html(md, dark, True), encoding="utf-8")
        webbrowser.open(path.as_uri())

    def _prefetch_preview_assets(self, job: ExportJob):
        """Bilder im Hintergrund in den Vorschau-Cache laden (blockiert nichts)."""
        if not job.assets:
            return
        s, token = self.settings, self.w["confluence_token"].get().strip()

        def work():
            try:
                Exporter(s, build_client(s, token), log=lambda m: None).fetch_preview_assets(job)
                self.q.put(("preview_assets", job))
            except Exception as e:  # noqa: BLE001
                self.q.put(("log", f"Vorschau: Bilder konnten nicht geladen werden ({e})"))

        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------------------- settings
    def _build_settings(self):
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(outer, text="Einstellungen", font=self.font_h1).grid(row=0, column=0, sticky="w", pady=(0, 12))
        f = ctk.CTkScrollableFrame(outer, fg_color="transparent")
        f.grid(row=1, column=0, sticky="nsew")
        f.grid_columnconfigure(0, weight=1)
        s = self.settings
        self.w = {}

        def section(row, title, subtitle):
            c = Card(f)
            c.grid(row=row, column=0, sticky="ew", pady=(0, 14), padx=(0, 6))
            c.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(c, text=title, font=self.font_h2).grid(row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(16, 0))
            ctk.CTkLabel(c, text=subtitle, text_color=MUTED, justify="left", wraplength=760).grid(
                row=1, column=0, columnspan=3, sticky="w", padx=18, pady=(0, 10))
            return c

        def field(card, row, key, label, value="", secret=False, placeholder=""):
            lbl = ctk.CTkLabel(card, text=label, width=170, anchor="w")
            lbl.grid(row=row, column=0, sticky="w", padx=(18, 8), pady=5)
            e = ctk.CTkEntry(card, height=34, corner_radius=8, show="•" if secret else "",
                             placeholder_text=placeholder)
            e.grid(row=row, column=1, sticky="ew", padx=(0, 18), pady=5)
            if value:
                e.insert(0, value)
            self.w[key] = e
            return lbl, e

        # Confluence
        c = section(0, "Confluence", "Zugriff über die REST-API. Cloud: E-Mail + API-Token "
                    "(id.atlassian.com → Sicherheit → API-Token). Server/Data Center: Personal Access Token "
                    "(Profil → Persönliche Zugriffstoken). Tokens werden im Windows-Anmeldeinformationsspeicher abgelegt.")
        field(c, 2, "confluence_url", "Basis-URL", s.confluence_url,
              placeholder="https://confluence.firma.de  bzw.  https://firma.atlassian.net/wiki")
        ctk.CTkLabel(c, text="Anmeldung", width=170, anchor="w").grid(row=3, column=0, sticky="w", padx=(18, 8), pady=5)
        self.auth_seg = ctk.CTkSegmentedButton(c, values=list(AUTH_LABELS.values()), command=lambda v: self._auth_changed(),
                                               selected_color=ACCENT)
        self.auth_seg.set(AUTH_LABELS.get(s.auth_type, AUTH_LABELS[AUTH_PAT]))
        self.auth_seg.grid(row=3, column=1, sticky="w", pady=5)
        self.lbl_user, _ = field(c, 4, "confluence_user", "Benutzer", s.confluence_user)
        self.lbl_token, _ = field(c, 5, "confluence_token", "Token", get_secret("confluence_token"), secret=True)
        ctk.CTkButton(c, text="Verbindung testen", width=170, command=self.on_test_confluence,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER).grid(row=6, column=1, sticky="w", pady=(6, 16))
        self._auth_changed()

        # Konvertierung
        k = section(1, "Konvertierung", "Diese Optionen wirken beim nächsten „Konvertieren“.")
        field(k, 2, "wiki_prefix", "Wiki-Unterordner", s.wiki_prefix, placeholder="leer = Wiki-Wurzel, z.B. handbuch/betrieb")
        field(k, 3, "jira_url", "Jira-URL", s.jira_url, placeholder="https://jira.firma.de  (für Jira-Makros)")
        sw = ctk.CTkFrame(k, fg_color="transparent")
        sw.grid(row=4, column=0, columnspan=2, sticky="w", padx=18, pady=(8, 16))
        self.sw = {}
        for i, (key, label) in enumerate([
            ("gitlab_alerts", "Info/Warnung als GitLab-Alerts  > [!note]  (ab GitLab 17.10)"),
            ("keep_toc", "Inhaltsverzeichnis-Makro → [[_TOC_]]"),
            ("title_as_h1", "Seitentitel als # Überschrift einfügen"),
            ("source_note", "Herkunftshinweis (unsichtbarer Kommentar) einfügen"),
            ("ascii_filenames", "Umlaute in Datei-/Seitennamen ersetzen (ä → ae)"),
        ]):
            v = ctk.BooleanVar(value=getattr(s, key))
            ctk.CTkSwitch(sw, text=label, variable=v, progress_color=ACCENT).grid(row=i, column=0, sticky="w", pady=4)
            self.sw[key] = v

        ctk.CTkButton(f, text="Einstellungen speichern", height=42, width=240, corner_radius=10,
                      font=ctk.CTkFont(size=14, weight="bold"), fg_color=OK, hover_color=("#15803d", "#16a34a"),
                      command=self.on_save_settings).grid(row=3, column=0, sticky="w", pady=(4, 20))
        return outer

    def _auth_type(self) -> str:
        label = self.auth_seg.get()
        return next(k for k, v in AUTH_LABELS.items() if v == label)

    def _auth_changed(self):
        t = self._auth_type()
        self.lbl_user.configure(text={AUTH_CLOUD: "E-Mail", AUTH_PAT: "Benutzer (optional)",
                                      AUTH_BASIC: "Benutzername"}[t])
        self.lbl_token.configure(text={AUTH_CLOUD: "API-Token", AUTH_PAT: "Personal Access Token",
                                       AUTH_BASIC: "Passwort"}[t])

    def _collect_settings(self) -> Settings:
        s = self.settings
        for key in ("confluence_url", "confluence_user", "wiki_prefix", "jira_url"):
            setattr(s, key, self.w[key].get().strip())
        s.confluence_url = s.confluence_url.rstrip("/")
        s.auth_type = self._auth_type()
        for key, v in self.sw.items():
            setattr(s, key, bool(v.get()))
        s.output_dir = self.out_dir.get().strip()
        return s

    def on_save_settings(self):
        s = self._collect_settings()
        s.save()
        ok = set_secret("confluence_token", self.w["confluence_token"].get().strip())
        msg = "Einstellungen gespeichert."
        if not ok:
            msg += "\nHinweis: Tokens konnten nicht sicher gespeichert werden (kein Keyring verfügbar)."
        self.toast(msg, OK)

    def on_test_confluence(self):
        s = self._collect_settings()
        token = self.w["confluence_token"].get().strip()
        self.run(lambda: build_client(s, token).test(),
                 lambda name: self.toast(f"Confluence OK – angemeldet als {name}", OK), "Teste Confluence …")

    # ------------------------------------------------------------ batch
    def _build_batch(self):
        f = ctk.CTkFrame(self, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(2, weight=1)
        f.grid_rowconfigure(4, weight=2)
        ctk.CTkLabel(f, text="Stapelverarbeitung", font=self.font_h1).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(f, text="Viele Confluence-Links auf einmal exportieren – alles landet im selben Wiki-Ordner. "
                     "Ein Link oder eine Seiten-ID pro Zeile, # leitet Kommentare ein.",
                     text_color=MUTED).grid(row=1, column=0, sticky="w", pady=(0, 14))

        # --- Eingabe
        inp = Card(f)
        inp.grid(row=2, column=0, sticky="nsew", pady=(0, 14))
        inp.grid_columnconfigure(3, weight=1)
        inp.grid_rowconfigure(0, weight=1)
        self.b_text = ctk.CTkTextbox(inp, font=self.font_mono, wrap="none", corner_radius=10, height=110,
                                     fg_color=("#f8fafc", "#151922"))
        self.b_text.grid(row=0, column=0, columnspan=4, sticky="nsew", padx=12, pady=(12, 6))
        self.b_text.insert("1.0", "# Ein Link oder eine Seiten-ID pro Zeile, z.B.\n"
                                  "# https://confluence.firma.de/pages/viewpage.action?pageId=123456\n")
        self.b_text.bind("<KeyRelease>", lambda e: self._b_count())
        sec = dict(height=34, corner_radius=8, fg_color=("#e2e8f0", "#2b3240"), text_color=("#0f172a", "#e2e8f0"),
                   hover_color=("#cbd5e1", "#374151"))
        ctk.CTkButton(inp, text="📄  Aus Datei …", width=130, command=self._b_load, **sec).grid(
            row=1, column=0, sticky="w", padx=(12, 8), pady=(0, 12))
        ctk.CTkButton(inp, text="📋  Einfügen", width=110, command=self._b_paste, **sec).grid(
            row=1, column=1, padx=(0, 8), pady=(0, 12))
        ctk.CTkButton(inp, text="Leeren", width=80, command=lambda: (self.b_text.delete("1.0", "end"),
                                                                    self._b_count()), **sec).grid(
            row=1, column=2, padx=(0, 8), pady=(0, 12))
        self.b_count = ctk.CTkLabel(inp, text="0 Links", text_color=MUTED)
        self.b_count.grid(row=1, column=3, sticky="e", padx=12, pady=(0, 12))

        # --- Ziel + Start
        ctl = Card(f)
        ctl.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        ctl.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(ctl, text="Zielordner", text_color=MUTED).grid(row=0, column=0, padx=(16, 8), pady=(14, 6))
        self.b_dir = ctk.CTkEntry(ctl, height=36, corner_radius=8, placeholder_text="Wurzel des Wiki-Repos")
        self.b_dir.grid(row=0, column=1, sticky="ew", pady=(14, 6))
        if self.settings.output_dir:
            self.b_dir.insert(0, self.settings.output_dir)
        ctk.CTkButton(ctl, text="…", width=40, height=36, corner_radius=8, fg_color=("#e2e8f0", "#2b3240"),
                      text_color=("#0f172a", "#e2e8f0"), hover_color=("#cbd5e1", "#374151"),
                      command=self._b_choose).grid(row=0, column=2, padx=(6, 16), pady=(14, 6))
        row = ctk.CTkFrame(ctl, fg_color="transparent")
        row.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(6, 14))
        row.grid_columnconfigure(4, weight=1)
        ctk.CTkLabel(row, text="Vorhandene Seiten:", text_color=MUTED).grid(row=0, column=0, padx=(0, 8))
        self.b_mode = ctk.CTkSegmentedButton(row, values=["Überspringen", "Überschreiben"], selected_color=ACCENT)
        self.b_mode.set("Überspringen")
        self.b_mode.grid(row=0, column=1, padx=(0, 16))
        self.b_check = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(row, text="danach Links prüfen", variable=self.b_check,
                      progress_color=ACCENT).grid(row=0, column=2, padx=(0, 16))
        mk = dict(height=40, corner_radius=10, font=ctk.CTkFont(size=13, weight="bold"))
        self.b_start = ctk.CTkButton(row, text="▶  Stapel starten", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                     command=self.on_batch_start, width=170, **mk)
        self.b_start.grid(row=0, column=5, padx=(0, 8))
        self.b_stop = ctk.CTkButton(row, text="■  Abbrechen", fg_color=ERR, hover_color=("#b91c1c", "#dc2626"),
                                    command=self.on_batch_cancel, width=130, state="disabled", **mk)
        self.b_stop.grid(row=0, column=6)

        # --- Fortschritt + Ergebnis
        res = Card(f)
        res.grid(row=4, column=0, sticky="nsew")
        res.grid_columnconfigure(0, weight=1)
        res.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(res, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        top.grid_columnconfigure(0, weight=1)
        self.b_progress = ctk.CTkProgressBar(top, progress_color=ACCENT, height=10)
        self.b_progress.grid(row=0, column=0, sticky="ew", padx=(0, 12))
        self.b_progress.set(0)
        self.b_status = ctk.CTkLabel(top, text="Bereit", text_color=MUTED)
        self.b_status.grid(row=0, column=1)
        self.b_out = ctk.CTkTextbox(res, font=self.font_mono, wrap="none", corner_radius=10,
                                    fg_color=("#f8fafc", "#151922"))
        self.b_out.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.b_out.configure(state="disabled")
        self._b_cancel = None
        return f

    def _b_inputs(self) -> list:
        return parse_list(self.b_text.get("1.0", "end"))

    def _b_count(self):
        n = len(self._b_inputs())
        self.b_count.configure(text=f"{n} Link{'s' if n != 1 else ''}")

    def _b_load(self):
        p = filedialog.askopenfilename(title="Liste mit Confluence-Links",
                                       filetypes=[("Textdateien", "*.txt *.csv *.md"), ("Alle Dateien", "*.*")])
        if p:
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                self.b_text.insert("end", "\n" + fh.read())
            self._b_count()

    def _b_paste(self):
        try:
            self.b_text.insert("end", "\n" + self.clipboard_get())
        except Exception:
            return
        self._b_count()

    def _b_choose(self):
        d = filedialog.askdirectory(title="Zielordner (Wiki-Repository) wählen")
        if d:
            self.b_dir.delete(0, "end")
            self.b_dir.insert(0, d)

    def _b_line(self, idx: int, item: BatchItem, total: int):
        """Ersetzt Zeile idx im Ergebnis-Fenster (eine Zeile pro Link)."""
        width = len(str(total))
        name = item.title or item.input
        target = item.path or ""
        msg = f"  ({item.message})" if item.message else ""
        text = f"{idx + 1:>{width}}  {ICONS[item.status]}  {name}" + (f"  →  {target}" if target else "") + msg
        tag = {"ok": "ok", "warn": "warn", "error": "err", "running": "run"}.get(item.status, "muted")
        tb = self.b_out
        tb.configure(state="normal")
        tb.delete(f"{idx + 1}.0", f"{idx + 1}.end")
        tb.insert(f"{idx + 1}.0", text, tag)
        tb.configure(state="disabled")
        if item.status == "running":
            tb.see(f"{idx + 1}.0")

    def on_batch_start(self):
        if self.busy:
            self.toast("Es läuft bereits eine Aufgabe.", WARN)
            return
        inputs = self._b_inputs()
        out = self.b_dir.get().strip()
        if not inputs:
            self.toast("Bitte mindestens einen Link eintragen.", WARN)
            return
        if not out:
            self._b_choose()
            out = self.b_dir.get().strip()
            if not out:
                return
        s = self._collect_settings()
        if not s.confluence_url:
            guess = guess_base_url(next((x for x in inputs if x.startswith("http")), ""))
            if not guess:
                self.toast("Bitte die Confluence-Basis-URL in den Einstellungen eintragen.", WARN)
                return
            s.confluence_url = guess
            self.w["confluence_url"].insert(0, guess)
        try:
            client = build_client(s, self.w["confluence_token"].get().strip())
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Fehler", str(e))
            return

        items = [BatchItem(x) for x in inputs]
        total = len(items)
        dark = ctk.get_appearance_mode() == "Dark"
        tb = self.b_out
        tb.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("1.0", "\n" * total)
        for tag, light, darkc in (("ok", "#15803d", "#22c55e"), ("warn", "#b45309", "#f59e0b"),
                                  ("err", "#b91c1c", "#f87171"), ("run", "#1d4ed8", "#60a5fa"),
                                  ("muted", "#64748b", "#94a3b8"), ("head", "#0f172a", "#e2e8f0")):
            tb.tag_config(tag, foreground=darkc if dark else light)
        tb.configure(state="disabled")
        for i, it in enumerate(items):
            self._b_line(i, it, total)

        self.busy = True
        self._b_cancel = threading.Event()
        self.b_start.configure(state="disabled")
        self.b_stop.configure(state="normal")
        self.btn_convert.configure(state="disabled")
        self.b_progress.set(0)
        self.b_status.configure(text=f"0 / {total}", text_color=ACCENT)
        self.log(f"Stapel gestartet: {total} Links → {out}")
        ex = Exporter(s, client, log=lambda m: self.q.put(("log", m)))
        done_count = [0]

        def update(i, it):
            if it.status not in ("running", "pending"):
                done_count[0] += 1
            self.q.put(("call", self._b_update, i, BatchItem(**vars(it)), total, done_count[0]))

        overwrite = self.b_mode.get() == "Überschreiben"
        check = self.b_check.get()

        def work():
            try:
                summary = BatchRunner(ex, out, overwrite=overwrite, on_update=update,
                                      cancel=self._b_cancel).run(items)
                rep = LinkFixer(out).run(apply=False) if check else None
                self.q.put(("call", self._b_finished, summary, out, rep))
            except Exception as e:  # noqa: BLE001
                self.q.put(("call", self._b_failed, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _b_update(self, idx, item, total, done):
        self._b_line(idx, item, total)
        self.b_progress.set(done / total if total else 1)
        self.b_status.configure(text=f"{done} / {total}")

    def _b_end(self):
        self.busy = False
        self.b_start.configure(state="normal")
        self.b_stop.configure(state="disabled")
        self.btn_convert.configure(state="normal")

    def _b_failed(self, msg):
        self._b_end()
        self.b_status.configure(text="Fehler", text_color=ERR)
        messagebox.showerror("Stapel abgebrochen", msg)

    def _b_finished(self, summary, out, linkrep):
        self._b_end()
        self.b_progress.set(1)
        failed = summary.count("error")
        self.b_status.configure(text=summary.text(), text_color=ERR if failed else OK)
        tb = self.b_out
        tb.configure(state="normal")
        tb.insert("end", f"\n{summary.text()}\n", "head")
        with_warn = [i for i in summary.items if i.warnings and i.status == "warn"]
        if with_warn:
            tb.insert("end", "\nHinweise je Seite:\n", "head")
            for it in with_warn:
                tb.insert("end", f"  {it.path}\n", "warn")
                for w in it.warnings:
                    tb.insert("end", f"      {w}\n", "muted")
        if linkrep is not None:
            if linkrep.issues:
                tb.insert("end", f"\nLink-Prüfung im Zielordner: {len(linkrep.fixed)} reparierbar, "
                                 f"{len(linkrep.unresolved)} offen → Seite „Links reparieren“.\n", "warn")
                self.lf_dir.delete(0, "end")
                self.lf_dir.insert(0, out)
            else:
                tb.insert("end", "\nLink-Prüfung im Zielordner: ✔ alle Links in Ordnung.\n", "ok")
        tb.configure(state="disabled")
        tb.see("end")
        self.settings.output_dir = out
        self.settings.save()
        self.toast(f"Stapel fertig: {summary.text()}", ERR if failed else OK)

    def on_batch_cancel(self):
        if self._b_cancel is not None:
            self._b_cancel.set()
            self.b_stop.configure(state="disabled")
            self.b_status.configure(text="Breche nach der aktuellen Seite ab …", text_color=WARN)

    # ---------------------------------------------------------- linkfix
    def _build_linkfix(self):
        f = ctk.CTkFrame(self, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(3, weight=1)
        ctk.CTkLabel(f, text="Links reparieren", font=self.font_h1).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(f, text="Nach dem Verschieben von Seiten: prüft alle .md-Dateien im Wiki-Ordner und "
                     "berechnet kaputte Links auf Bilder, Anhänge und Seiten neu.",
                     text_color=MUTED).grid(row=1, column=0, sticky="w", pady=(0, 14))
        c = Card(f)
        c.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        c.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(c, text="Wiki-Ordner", text_color=MUTED).grid(row=0, column=0, padx=(16, 8), pady=(16, 6))
        self.lf_dir = ctk.CTkEntry(c, height=36, corner_radius=8,
                                   placeholder_text="Wurzel des Wiki-Repos (dort, wo uploads/ liegt)")
        self.lf_dir.grid(row=0, column=1, sticky="ew", pady=(16, 6))
        if self.settings.output_dir:
            self.lf_dir.insert(0, self.settings.output_dir)
        ctk.CTkButton(c, text="…", width=40, height=36, corner_radius=8, fg_color=("#e2e8f0", "#2b3240"),
                      text_color=("#0f172a", "#e2e8f0"), hover_color=("#cbd5e1", "#374151"),
                      command=self._lf_choose).grid(row=0, column=2, padx=(6, 16), pady=(16, 6))
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(6, 16))
        row.grid_columnconfigure(3, weight=1)
        self.lf_pages = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(row, text="auch Links auf andere Seiten prüfen", variable=self.lf_pages,
                      progress_color=ACCENT).grid(row=0, column=0, padx=(0, 18))
        mk = dict(height=40, corner_radius=10, font=ctk.CTkFont(size=13, weight="bold"))
        ctk.CTkButton(row, text="🔍  Prüfen", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=lambda: self.on_linkfix(False), **mk).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(row, text="🔧  Reparieren", fg_color=OK, hover_color=("#15803d", "#16a34a"),
                      command=lambda: self.on_linkfix(True), **mk).grid(row=0, column=2)
        self.lf_summary = ctk.CTkLabel(row, text="", text_color=MUTED)
        self.lf_summary.grid(row=0, column=3, sticky="e")
        out = Card(f)
        out.grid(row=3, column=0, sticky="nsew")
        out.grid_columnconfigure(0, weight=1)
        out.grid_rowconfigure(0, weight=1)
        self.lf_out = ctk.CTkTextbox(out, font=self.font_mono, wrap="none", corner_radius=10,
                                     fg_color=("#f8fafc", "#151922"))
        self.lf_out.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        self.lf_out.insert("end", "Tipp: Vorher committen – dann zeigt „git diff“ genau, was repariert wurde.\n")
        self.lf_out.configure(state="disabled")
        return f

    def _lf_choose(self):
        d = filedialog.askdirectory(title="Wurzel des Wiki-Repos wählen")
        if d:
            self.lf_dir.delete(0, "end")
            self.lf_dir.insert(0, d)

    def on_linkfix(self, apply: bool):
        d = self.lf_dir.get().strip()
        if not d or not os.path.isdir(d):
            self.toast("Bitte einen vorhandenen Wiki-Ordner wählen.", WARN)
            return
        if apply:
            # erst prüfen, dann mit konkreter Zahl nachfragen
            try:
                dry = LinkFixer(d, fix_pages=self.lf_pages.get()).run(apply=False)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Fehler", str(e))
                return
            if not dry.fixed:
                self._lf_show(dry, False)
                self.toast("Nichts zu reparieren.", OK)
                return
            if not messagebox.askyesno("Links reparieren",
                                       f"{len(dry.fixed)} Links in {len(dry.files_changed)} Dateien ändern?\n\n"
                                       "Tipp: Vorher committen, dann ist alles per Git nachvollziehbar."):
                return
        fix_pages = self.lf_pages.get()
        self.run(lambda: LinkFixer(d, fix_pages=fix_pages).run(apply=apply),
                 lambda rep: self._lf_show(rep, apply), "Prüfe Links …" if not apply else "Repariere Links …")

    def _lf_show(self, rep, applied: bool):
        self.lf_out.configure(state="normal")
        self.lf_out.delete("1.0", "end")
        self.lf_out.insert("end", format_report(rep, applied))
        dark = ctk.get_appearance_mode() == "Dark"
        self.lf_out.tag_config("ok", foreground="#22c55e" if dark else "#15803d")
        self.lf_out.tag_config("bad", foreground="#f87171" if dark else "#b91c1c")
        self.lf_out.tag_config("new", foreground="#60a5fa" if dark else "#1d4ed8")
        for i, line in enumerate(self.lf_out.get("1.0", "end-1c").split("\n"), start=1):
            if line.startswith(("Repariert", "Reparierbar", "✔")):
                self.lf_out.tag_add("ok", f"{i}.0", f"{i}.end")
            elif line.startswith("Nicht automatisch") or line.startswith("      ") and not line.startswith("   →"):
                if line.startswith("Nicht") or "gefunden" in line or "mehrdeutig" in line:
                    self.lf_out.tag_add("bad", f"{i}.0", f"{i}.end")
            if line.startswith("   →"):
                self.lf_out.tag_add("new", f"{i}.0", f"{i}.end")
        self.lf_out.configure(state="disabled")
        verb = "repariert" if applied else "reparierbar"
        self.lf_summary.configure(
            text=f"{rep.links_checked} Links · {len(rep.fixed)} {verb} · {len(rep.unresolved)} offen",
            text_color=ERR if rep.unresolved else OK)
        self.set_status("Links " + ("repariert" if applied else "geprüft"), OK)

    # ------------------------------------------------------------------ help
    def _build_help(self):
        f = ctk.CTkFrame(self, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(f, text="So funktioniert's", font=self.font_h1).grid(row=0, column=0, sticky="w", pady=(0, 12))
        c = Card(f)
        c.grid(row=1, column=0, sticky="nsew")
        c.grid_columnconfigure(0, weight=1)
        c.grid_rowconfigure(0, weight=1)
        t = ctk.CTkTextbox(c, wrap="word", font=ctk.CTkFont(size=14), fg_color="transparent")
        t.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)
        t.insert("end", HELP_TEXT.format(cfg=config_dir()))
        t.configure(state="disabled")
        return f

    # =============================================================== actions
    def _paste(self):
        try:
            text = self.clipboard_get().strip()
        except Exception:
            return
        self.url.delete(0, "end")
        self.url.insert(0, text)

    def _on_focus(self, _e=None):
        if self.url.get().strip():
            return
        try:
            text = self.clipboard_get().strip()
        except Exception:
            return
        if text.startswith("http") and URL_HINT.search(text) and len(text) < 2000:
            self.url.insert(0, text)
            self.set_status("Link aus der Zwischenablage übernommen", ACCENT)

    def _choose_dir(self):
        d = filedialog.askdirectory(title="Zielordner (z.B. Wiki-Repository) wählen")
        if d:
            self.out_dir.delete(0, "end")
            self.out_dir.insert(0, d)
            self.settings.output_dir = d
            self.settings.save()
            self._update_target()

    def _update_target(self):
        if self.job:
            d = self.out_dir.get().strip() or "<Zielordner>"
            self.lbl_target.configure(text=f"→ {d}/{self.job.md_relpath}   +   {d}/{self.job.asset_dir}/")

    def _exporter(self) -> Exporter:
        s = self.settings
        # immer den Wert aus dem Feld nehmen (beim Start aus dem Tresor befüllt) - sonst
        # würde ein geänderter, noch nicht gespeicherter Token ignoriert
        token = self.w["confluence_token"].get().strip()
        client = build_client(s, token)
        return Exporter(s, client, log=lambda m: self.q.put(("log", m)))

    def on_convert(self):
        if self.busy:
            return
        text = self.url.get().strip()
        if not text:
            self.toast("Bitte zuerst einen Confluence-Link einfügen.", WARN)
            return
        s = self._collect_settings()
        if not s.confluence_url:
            guess = guess_base_url(text)
            if guess:
                s.confluence_url = guess
                self.w["confluence_url"].insert(0, guess)
                self.log(f"Basis-URL automatisch erkannt: {guess}")
        self.run(lambda: self._exporter().prepare(text), self._job_ready, "Lade und konvertiere …")

    def _job_ready(self, job: ExportJob):
        self.job = job
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", job.markdown)
        self.editor.edit_reset()
        self._highlight()
        self.lbl_title.configure(text=job.page.title)
        for w in self.chips.winfo_children():
            w.destroy()
        chips = [(f"Bereich {job.page.space_key}", ("#e0e7ff", "#1e3a8a")),
                 (f"Version {job.page.version}", ("#e0e7ff", "#1e3a8a")),
                 (f"{len(job.assets)} Anhänge", ("#dcfce7", "#14532d")),
                 (f"Wiki: {job.slug}", ("#f1f5f9", "#334155"))]
        if job.warnings:
            chips.append((f"⚠ {len(job.warnings)} Hinweise", ("#fef3c7", "#78350f")))
        else:
            chips.append(("✔ keine Warnungen", ("#dcfce7", "#14532d")))
        for i, (txt, col) in enumerate(chips):
            ctk.CTkLabel(self.chips, text=f"  {txt}  ", fg_color=col, corner_radius=8, height=26,
                         text_color=("#0f172a", "#f8fafc")).grid(row=0, column=i, padx=(0, 6))
        self._set_actions(True)
        self._update_target()
        self._prefetch_preview_assets(job)
        self._render_preview(force=True)
        if job.warnings:
            self.tabs.set("Markdown")
            self.set_status(f"Fertig – {len(job.warnings)} Hinweise im Protokoll prüfen", WARN)
        else:
            self.set_status("Fertig – Markdown prüfen und speichern", OK)

    def _current_md(self) -> str:
        return self.editor.get("1.0", "end-1c").rstrip("\n") + "\n"

    def on_save(self):
        if self.busy or not self.job:
            return
        out = self.out_dir.get().strip()
        if not out:
            self._choose_dir()
            out = self.out_dir.get().strip()
            if not out:
                return
        self.settings.output_dir = out
        self.settings.save()
        target = Path(out) / Path(*self.job.md_relpath.split("/"))
        if target.exists() and not messagebox.askyesno("Überschreiben?", f"{target}\nexistiert bereits. Überschreiben?"):
            return
        md, job = self._current_md(), self.job
        self.run(lambda: self._exporter().save_local(job, md, out),
                 lambda p: self.toast(f"Gespeichert: {p.name}", OK), "Speichere und lade Anhänge …")

    def on_copy(self):
        if not self.job:
            return
        self.clipboard_clear()
        self.clipboard_append(self._current_md())
        self.toast("Markdown in die Zwischenablage kopiert.", OK)

    def on_open_dir(self):
        d = self.out_dir.get().strip()
        if not d or not os.path.isdir(d):
            return
        if self.job:
            sub = Path(d) / Path(*self.job.md_relpath.split("/")).parent
            d = str(sub) if sub.is_dir() else d
        if sys.platform == "win32":
            os.startfile(d)  # noqa
        else:
            subprocess.Popen(["xdg-open", d])

    # ============================================================ plumbing
    def run(self, fn, on_done, status: str):
        """Führt fn im Hintergrund aus, damit die Oberfläche nie einfriert."""
        if self.busy:
            return
        self.busy = True
        self._set_busy(True, status)

        def worker():
            try:
                self.q.put(("done", on_done, fn()))
            except Exception as e:  # noqa: BLE001
                self.q.put(("log", "".join(traceback.format_exception_only(type(e), e)).strip()))
                self.q.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    self.log(item[1])
                elif item[0] == "done":
                    self.busy = False
                    self._set_busy(False)
                    item[1](item[2])
                elif item[0] == "call":
                    item[1](*item[2:])
                elif item[0] == "preview_assets":
                    if item[1] is self.job:
                        self._render_preview(force=True)
                elif item[0] == "error":
                    self.busy = False
                    self._set_busy(False)
                    self.set_status("Fehler – siehe Protokoll", ERR)
                    messagebox.showerror("Fehler", item[1])
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def _set_busy(self, busy: bool, status: str = ""):
        self.btn_convert.configure(state="disabled" if busy else "normal")
        self._set_actions(not busy and self.job is not None)
        if busy:
            self.progress.grid()
            self.progress.start()
            self.set_status(status, ACCENT)
        else:
            self.progress.stop()
            self.progress.grid_remove()

    def _set_actions(self, enabled: bool):
        for b in (self.btn_save, self.btn_copy):
            b.configure(state="normal" if enabled else "disabled")

    def set_status(self, text: str, color=MUTED):
        self.status.configure(text=text, text_color=color)

    def toast(self, text: str, color=OK):
        """Kleine Einblendung unten rechts, verschwindet von selbst."""
        t = ctk.CTkFrame(self, fg_color=color, corner_radius=12)
        ctk.CTkLabel(t, text=text, text_color="white", font=ctk.CTkFont(size=13, weight="bold"),
                     wraplength=420, justify="left").pack(padx=18, pady=12)
        t.place(relx=1.0, rely=1.0, x=-24, y=-24, anchor="se")
        self.after(3800, t.destroy)
        self.log(text)

    def log(self, msg: str):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", msg + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    # ------------------------------------------------- Syntax-Hervorhebung
    _hl_after = None

    def _schedule_highlight(self):
        if self._hl_after:
            self.after_cancel(self._hl_after)
        self._hl_after = self.after(400, self._highlight)

    def _highlight(self):
        dark = ctk.get_appearance_mode() == "Dark"
        colors = {
            "h": "#60a5fa" if dark else "#1d4ed8",
            "code": "#a5d6a7" if dark else "#047857",
            "link": "#f0abfc" if dark else "#a21caf",
            "comment": "#64748b",
            "quote": "#fbbf24" if dark else "#b45309",
            "html": "#94a3b8" if dark else "#64748b",
        }
        tb = self.editor
        for tag, col in colors.items():
            tb.tag_remove(tag, "1.0", "end")
            tb.tag_config(tag, foreground=col)
        lines = tb.get("1.0", "end-1c").split("\n")
        in_code = False
        fence = ""
        for i, line in enumerate(lines, start=1):
            s = line.lstrip(" >")
            m = re.match(r"(`{3,}|~{3,})", s)
            if m and (not in_code or s.startswith(fence)):
                tb.tag_add("code", f"{i}.0", f"{i}.end")
                in_code, fence = (not in_code), m.group(1)
                continue
            if in_code:
                tb.tag_add("code", f"{i}.0", f"{i}.end")
            elif line.startswith("#"):
                tb.tag_add("h", f"{i}.0", f"{i}.end")
            elif line.startswith("<!--"):
                tb.tag_add("comment", f"{i}.0", f"{i}.end")
            elif line.startswith(">"):
                tb.tag_add("quote", f"{i}.0", f"{i}.end")
            elif re.match(r"</?(table|tr|td|th|details|summary)", line):
                tb.tag_add("html", f"{i}.0", f"{i}.end")
            else:
                for mm in re.finditer(r"!?\[[^\]]*\]\([^)]*\)", line):
                    tb.tag_add("link", f"{i}.{mm.start()}", f"{i}.{mm.end()}")
                for mm in re.finditer(r"(?<!`)`[^`]+`", line):
                    tb.tag_add("code", f"{i}.{mm.start()}", f"{i}.{mm.end()}")


HELP_TEXT = """1.  Einstellungen → Confluence-Basis-URL und Token eintragen, „Verbindung testen“, speichern.

2.  Im Browser die Confluence-Seite öffnen und den Link kopieren. Beim Zurückwechseln ins Tool wird er automatisch übernommen (oder „Einfügen“).

3.  „Konvertieren“ – das Tool holt die Seite im Confluence-Speicherformat über die REST-API und erzeugt GitLab-Markdown. Das Ergebnis kann im Editor noch angepasst werden. Hinweise (z.B. nicht übertragbare Makros) stehen im Protokoll und als Kommentar im Markdown.

Vorschau: Der Reiter „Vorschau“ (Strg+P) zeigt das Markdown gerendert – inklusive Bildern, Tabellen, Hinweisboxen und Inhaltsverzeichnis. „Im Browser öffnen“ zeigt zusätzlich Mermaid-Diagramme. Änderungen im Editor sind beim Wechsel in die Vorschau sofort sichtbar.

Stapel: Viele Links untereinander einfügen (oder eine .txt-Datei laden), Zielordner wählen, „Stapel starten“. Fehler bei einzelnen Seiten stoppen den Stapel nicht, doppelte Seiten werden nur einmal exportiert, gleiche Titel bekommen den Bereichsschlüssel als Zusatz. Vorhandene Dateien werden übersprungen oder überschrieben (Schalter).

Links reparieren: Werden .md-Dateien in andere Ordner verschoben, stimmen relative Bildpfade (../uploads/…) nicht mehr. Die Seite „Links reparieren“ (oder fix_links.py) prüft den ganzen Wiki-Ordner und berechnet die Links neu.

4.  „Speichern“ – schreibt <Seitenname>.md und die Bilder nach uploads/<Seitenname>/ in den Zielordner. Ideal: Zielordner = lokaler Klon des Wiki-Repos (git clone https://gitlab.firma.de/gruppe/projekt.wiki.git). Danach: git add, commit, push.

Was wird umgewandelt?
•  Überschriften, Absätze, Fett/Kursiv/Durchgestrichen, Links, Listen, Aufgabenlisten
•  Code-Makro → ```sprache …```, noformat/pre → Codeblock
•  Info/Tipp/Hinweis/Warnung → GitLab-Alerts oder Zitatblock mit Symbol
•  Expand → <details>, Inhaltsverzeichnis → [[_TOC_]], Status → 🟢 FERTIG, Jira → Link
•  Bilder & Dateianhänge (auch von anderen Seiten), draw.io-Diagramme (PNG-Vorschau)
•  Einfache Tabellen → Markdown-Tabelle; Tabellen mit verbundenen Zellen, Listen oder Code → HTML-Tabelle (rendert GitLab korrekt)
•  Links auf andere Confluence-Seiten → Wiki-Links nach gleichem Namensschema (Seiten-Titel → Slug)

Nicht statisch übertragbar (wird im Protokoll gemeldet): dynamische Makros wie „children“, „pagetree“, Jira-Abfragen, Include-Makros (werden verlinkt).

Tipps
•  Firmenzertifikate: Das Tool nutzt den Windows-Zertifikatsspeicher – funktioniert also überall dort, wo auch der Browser ohne Warnung funktioniert.
•  Proxy: Umgebungsvariablen HTTPS_PROXY / NO_PROXY werden berücksichtigt.
•  Einstellungen liegen in {cfg}, Tokens im Windows-Anmeldeinformationsspeicher.
"""


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
