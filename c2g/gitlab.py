"""GitLab-Wiki-API: Seiten anlegen/aktualisieren und Anhänge hochladen.

Dokumentation: https://docs.gitlab.com/api/wikis/
"""
from __future__ import annotations

import os
from typing import Optional
from urllib.parse import quote

import requests

from .http import make_session


class GitLabError(Exception):
    pass


class GitLabWikiClient:
    def __init__(self, base_url: str, project: str, token: str, timeout: int = 60):
        if not (base_url and project and token):
            raise GitLabError("GitLab-URL, Projekt und Token müssen in den Einstellungen gesetzt sein.")
        self.base = base_url.rstrip("/")
        # Projekt als ID ("1234") oder Pfad ("gruppe/projekt") - Pfad muss URL-kodiert werden
        self.project_raw = project.strip().strip("/")
        self.project = quote(self.project_raw, safe="")
        self.timeout = timeout
        self.s = make_session()
        self.s.headers["PRIVATE-TOKEN"] = token

    def _url(self, path: str) -> str:
        return f"{self.base}/api/v4/projects/{self.project}{path}"

    def _check(self, r: requests.Response) -> dict:
        if r.status_code == 401:
            raise GitLabError("401 - GitLab-Token ungültig (Scope 'api' nötig).")
        if r.status_code == 403:
            raise GitLabError("403 - Keine Berechtigung (mind. Rolle 'Developer' für das Wiki).")
        if r.status_code >= 400:
            raise GitLabError(f"GitLab HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def test(self) -> str:
        r = self.s.get(f"{self.base}/api/v4/projects/{self.project}", timeout=self.timeout)
        data = self._check(r)
        if not data.get("wiki_enabled", True):
            raise GitLabError("Das Wiki ist in diesem Projekt deaktiviert.")
        return data.get("path_with_namespace", "OK")

    def get_page(self, slug: str) -> Optional[dict]:
        r = self.s.get(self._url(f"/wikis/{quote(slug, safe='')}"), timeout=self.timeout)
        if r.status_code == 404:
            return None
        return self._check(r)

    def upload_attachment(self, path: str) -> str:
        """Lädt eine Datei ins Wiki-Repository hoch; liefert den Markdown-Pfad."""
        with open(path, "rb") as f:
            r = self.s.post(self._url("/wikis/attachments"),
                            files={"file": (os.path.basename(path), f)},
                            timeout=self.timeout * 2)
        data = self._check(r)
        link = data.get("link") or {}
        return link.get("url") or data["file_path"]

    def save_page(self, title: str, content: str, slug: str) -> dict:
        """Legt die Seite an oder aktualisiert sie (idempotent)."""
        payload = {"title": title, "content": content, "format": "markdown"}
        if self.get_page(slug) is None:
            r = self.s.post(self._url("/wikis"), data=payload, timeout=self.timeout)
        else:
            r = self.s.put(self._url(f"/wikis/{quote(slug, safe='')}"), data=payload,
                           timeout=self.timeout)
        return self._check(r)

    def render_markdown(self, text: str) -> str:
        """Rendert Markdown mit GitLabs eigenem Renderer (wie im Wiki).

        Doku: https://docs.gitlab.com/api/markdown/ - ``project`` sorgt dafür,
        dass Referenzen (#123, @user, Labels) im Kontext dieses Projekts
        aufgelöst werden.
        """
        r = self.s.post(f"{self.base}/api/v4/markdown",
                        json={"text": text, "gfm": True, "project": self.project_raw},
                        timeout=self.timeout)
        if r.status_code == 400 and "project" in r.text.lower():
            # Projekt unbekannt/kein Zugriff: ohne Projektkontext rendern
            r = self.s.post(f"{self.base}/api/v4/markdown", json={"text": text, "gfm": True},
                            timeout=self.timeout)
        if r.status_code in (401, 403):
            raise GitLabError(f"{r.status_code} – Markdown-API abgelehnt. Token braucht Scope "
                              "'api' oder 'read_api' und Lesezugriff auf das Projekt.")
        data = self._check(r)
        if "html" not in data:
            raise GitLabError("Unerwartete Antwort der Markdown-API (kein 'html').")
        return data["html"]

    def page_web_url(self, slug: str) -> str:
        r = self.s.get(f"{self.base}/api/v4/projects/{self.project}", timeout=self.timeout)
        web = self._check(r).get("web_url", "")
        return f"{web}/-/wikis/{quote(slug, safe='/')}"
