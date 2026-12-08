"""Schlanker Confluence-REST-Client (Cloud und Server/Data Center)."""
from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, unquote_plus, urlparse

import requests
import requests.auth

from .http import make_session

AUTH_CLOUD = "cloud"        # E-Mail + API-Token (Basic Auth)
AUTH_PAT = "pat"            # Server/Data Center Personal Access Token (Bearer)
AUTH_BASIC = "basic"        # Server/Data Center Benutzer + Passwort


class ConfluenceError(Exception):
    pass


@dataclass
class Attachment:
    title: str
    download_url: str
    media_type: str = ""
    size: int = 0


@dataclass
class Page:
    id: str
    title: str
    space_key: str
    version: int
    storage: str
    web_url: str
    attachments: list = field(default_factory=list)  # list[Attachment]


@dataclass
class PageRef:
    """Ergebnis von parse_page_input: entweder ID oder (Space, Titel)."""

    page_id: Optional[str] = None
    space_key: Optional[str] = None
    title: Optional[str] = None
    tiny: Optional[str] = None


def decode_tiny_link(code: str) -> Optional[str]:
    """Dekodiert Confluence-Kurzlinks (/x/AbCdE) in eine Seiten-ID."""
    try:
        s = code.replace("-", "/").replace("_", "+")
        s = s.ljust(11, "A") + "="
        raw = base64.b64decode(s)
        page_id = int.from_bytes(raw, "little")
        return str(page_id) if page_id > 0 else None
    except Exception:
        return None


def parse_page_input(text: str) -> PageRef:
    """Erkennt Seiten-ID aus allen gängigen Confluence-URL-Formen."""
    text = (text or "").strip()
    if not text:
        raise ConfluenceError("Bitte eine Confluence-URL oder Seiten-ID angeben.")
    if text.isdigit():
        return PageRef(page_id=text)

    u = urlparse(text)
    qs = parse_qs(u.query)
    if "pageId" in qs:
        return PageRef(page_id=qs["pageId"][0])
    # Cloud & DC 8+: /spaces/KEY/pages/12345/Titel  bzw. /pages/edit-v2/12345
    m = re.search(r"/pages/(?:edit-v2/|edit/)?(\d+)", u.path)
    if m:
        return PageRef(page_id=m.group(1))
    # Kurzlink: /x/AbCdE
    m = re.search(r"/x/([A-Za-z0-9_\-]+)", u.path)
    if m:
        return PageRef(page_id=decode_tiny_link(m.group(1)), tiny=text)
    # Server: /display/KEY/Seiten+Titel
    m = re.search(r"/display/([^/]+)/([^/?#]+)", u.path)
    if m:
        return PageRef(space_key=unquote_plus(m.group(1)), title=unquote_plus(m.group(2)))
    raise ConfluenceError(
        "Konnte keine Seite in der URL erkennen. Unterstützt werden u.a. "
        "…/pages/12345/…, …viewpage.action?pageId=12345, …/display/SPACE/Titel und /x/-Kurzlinks."
    )


def guess_base_url(page_url: str) -> Optional[str]:
    """Leitet die Basis-URL aus einer Seiten-URL ab (für die Ersteinrichtung)."""
    u = urlparse(page_url.strip())
    if not u.scheme or not u.netloc:
        return None
    root = f"{u.scheme}://{u.netloc}"
    if u.netloc.endswith(".atlassian.net"):
        return root + "/wiki"
    for marker in ("/spaces/", "/display/", "/pages/", "/x/"):
        idx = u.path.find(marker)
        if idx >= 0:
            return root + u.path[:idx]
    return root


class BearerAuth(requests.auth.AuthBase):
    """Personal Access Token als ``Authorization: Bearer <token>``.

    Bewusst als Auth-Objekt statt als fester Header: requests überschreibt einen
    festen Authorization-Header sonst stillschweigend mit Zugangsdaten aus einer
    ``_netrc``/``.netrc``-Datei im Benutzerprofil (z.B. von Git/curl angelegt).
    """

    def __init__(self, token: str):
        self.token = token

    def __call__(self, r):
        r.headers["Authorization"] = f"Bearer {self.token}"
        return r


AUTH_NAMES = {AUTH_CLOUD: "Basic Auth (E-Mail + API-Token)",
              AUTH_PAT: "Bearer-Token (Personal Access Token)",
              AUTH_BASIC: "Basic Auth (Benutzer + Passwort)"}


class ConfluenceClient:
    def __init__(self, base_url: str, auth_type: str, user: str = "", token: str = "",
                 timeout: int = 30):
        if not base_url:
            raise ConfluenceError("Confluence-Basis-URL fehlt (Einstellungen).")
        self.base = base_url.rstrip("/")
        self.auth_type = auth_type
        self.timeout = timeout
        self.s = make_session()
        token = (token or "").strip()
        if not token:
            raise ConfluenceError("Kein Token/Passwort hinterlegt (Einstellungen).")
        if auth_type in (AUTH_CLOUD, AUTH_BASIC):
            if not user:
                raise ConfluenceError("Für diese Anmeldeart wird ein Benutzer bzw. eine E-Mail benötigt.")
            self.s.auth = (user.strip(), token)
        elif auth_type == AUTH_PAT:
            self.s.auth = BearerAuth(token)
        else:
            raise ConfluenceError(f"Unbekannte Anmeldeart: {auth_type}")
        self.is_cloud = auth_type == AUTH_CLOUD or ".atlassian.net" in self.base
        self._user_cache: dict = {}
        self._space_cache: dict = {}

    # ------------------------------------------------------------ low level
    def _get(self, path: str, **params) -> dict:
        url = path if path.startswith("http") else self.base + path
        try:
            r = self.s.get(url, params=params or None, timeout=self.timeout)
        except requests.exceptions.SSLError as e:
            raise ConfluenceError(
                "TLS/Zertifikatsfehler. Ist das Firmen-Root-Zertifikat im Windows-Zertifikatsspeicher? "
                f"Details: {e}") from e
        except requests.exceptions.ConnectionError as e:
            raise ConfluenceError(f"Keine Verbindung zu {self.base} (VPN/Proxy?): {e}") from e
        if r.status_code in (401, 403):
            raise ConfluenceError(self._explain_auth_error(r))
        if r.status_code == 404:
            raise ConfluenceError(f"404 - Nicht gefunden: {url}")
        if r.status_code >= 400:
            raise ConfluenceError(f"HTTP {r.status_code}: {r.text[:300]}")
        ctype = r.headers.get("Content-Type", "")
        if "json" not in ctype:
            # Typisch bei SSO-Weiterleitung auf eine Login-Seite
            raise ConfluenceError(
                "Antwort ist kein JSON (evtl. SSO-Login-Seite). Für die REST-API bitte "
                "API-Token bzw. Personal Access Token verwenden.")
        return r.json()

    def _explain_auth_error(self, r: requests.Response) -> str:
        """Macht aus 401/403 eine konkrete Diagnose (Confluence liefert die Gründe
        in Headern und im Body mit - die sind Gold wert)."""
        h = r.headers
        seraph = h.get("X-Seraph-LoginReason", "")
        ausername = h.get("X-AUSERNAME", "")
        body = (r.text or "")[:2000]
        server_msg = ""
        try:
            server_msg = (r.json() or {}).get("message", "")
        except Exception:
            m = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
            server_msg = m.group(1).strip() if m else body[:200].strip()

        lines = [f"HTTP {r.status_code} von {r.url}",
                 f"Gesendete Anmeldung: {AUTH_NAMES.get(self.auth_type, self.auth_type)}"]
        if r.history:
            first = r.history[0]
            lines.append(f"Achtung: Anfrage wurde umgeleitet ({first.status_code} von {first.url}). "
                         "Bei Umleitung auf einen anderen Host wird die Anmeldung NICHT mitgeschickt – "
                         "bitte die Ziel-URL als Basis-URL eintragen.")
        if server_msg:
            lines.append(f"Server meldet: {server_msg}")
        if seraph:
            lines.append(f"X-Seraph-LoginReason: {seraph}")
        if ausername:
            lines.append(f"Confluence sieht Benutzer: {ausername}")

        hints = []
        low = (body + " " + server_msg).lower()
        if "authentication_denied" in seraph.lower() or "captcha" in low:
            hints.append("Confluence verlangt ein CAPTCHA (zu viele Fehlversuche). Einmal im Browser ab- und "
                         "wieder anmelden, CAPTCHA lösen, danach erneut testen.")
        if "connect session auth token" in low or (".atlassian.net" in r.url and self.auth_type != AUTH_CLOUD):
            hints.append("Das ist Confluence Cloud: dort gibt es keine PATs/Bearer – Anmeldeart „Cloud“ "
                         "mit E-Mail + API-Token wählen.")
        if self.auth_type == AUTH_PAT and ".atlassian.net" not in r.url and ausername in ("", "anonymous"):
            hints.append("Der Bearer-Token wurde nicht als Benutzer erkannt: Token abgelaufen/widerrufen, "
                         "für ein anderes System erstellt (z.B. Jira statt Confluence), oder ein SSO-/Reverse-"
                         "Proxy vor Confluence entfernt den Authorization-Header (dann IT/Admin fragen).")
        if self.auth_type in (AUTH_BASIC, AUTH_CLOUD) and ".atlassian.net" not in r.url:
            hints.append("Wenn Sie einen Personal Access Token verwenden: Anmeldeart „Server/DC · Token“ wählen "
                         "(Bearer). Als Passwort per Basic Auth wird ein PAT abgelehnt.")
        if ausername and ausername != "anonymous" and r.status_code == 403:
            hints.append(f"Anmeldung als {ausername} hat funktioniert – es fehlt die Berechtigung "
                         "(Seite eingeschränkt oder globale Berechtigung „Confluence verwenden“ fehlt).")
        if hints:
            lines.append("")
            lines += ["→ " + x for x in hints]
        return "\n".join(lines)

    def download(self, url: str, dest_path: str) -> None:
        url = url if url.startswith("http") else self.base + url
        with self.s.get(url, stream=True, timeout=self.timeout * 4) as r:
            if r.status_code >= 400:
                raise ConfluenceError(f"Download fehlgeschlagen ({r.status_code}): {url}")
            tmp = dest_path + ".part"
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(65536):
                    f.write(chunk)
        os.replace(tmp, dest_path)  # atomar: nie halbe Dateien im Wiki

    # ------------------------------------------------------------ high level
    def test(self) -> str:
        if self.is_cloud:
            me = self._get("/rest/api/user/current")
            return me.get("displayName") or me.get("publicName") or "OK"
        me = self._get("/rest/api/user/current")
        return me.get("displayName") or me.get("username") or "OK"

    def resolve(self, ref: PageRef) -> str:
        if ref.page_id:
            return ref.page_id
        if ref.space_key and ref.title:
            return self.find_page_id(ref.title, ref.space_key)
        if ref.tiny:  # Fallback: Weiterleitung des Kurzlinks folgen
            r = self.s.get(ref.tiny, timeout=self.timeout, allow_redirects=True)
            ref2 = parse_page_input(r.url)
            if ref2.page_id:
                return ref2.page_id
        raise ConfluenceError("Seite konnte nicht ermittelt werden.")

    def find_page_id(self, title: str, space_key: Optional[str]) -> str:
        params = {"title": title, "type": "page", "limit": 1}
        if space_key:
            params["spaceKey"] = space_key
        data = self._get("/rest/api/content", **params)
        results = data.get("results") or []
        if not results:
            raise ConfluenceError(f"Seite '{title}' im Bereich '{space_key}' nicht gefunden.")
        return results[0]["id"]

    def get_page(self, page_id: str) -> Page:
        try:
            data = self._get(f"/rest/api/content/{page_id}",
                             expand="body.storage,version,space")
        except ConfluenceError as e:
            if self.is_cloud and ("404" in str(e) or "410" in str(e)):
                return self._get_page_v2(page_id, e)
            raise
        storage = data["body"]["storage"]["value"]
        links = data.get("_links", {})
        web = (links.get("base") or self.base) + links.get("webui", "")
        page = Page(
            id=str(data["id"]),
            title=data["title"],
            space_key=(data.get("space") or {}).get("key", ""),
            version=(data.get("version") or {}).get("number", 0),
            storage=storage,
            web_url=web,
        )
        page.attachments = self.list_attachments(page.id)
        return page

    def _get_page_v2(self, page_id: str, original: Exception) -> Page:
        """Fallback auf die Cloud-REST-API v2, falls v1 abgeschaltet ist."""
        try:
            data = self._get(f"/api/v2/pages/{page_id}", **{"body-format": "storage"})
        except ConfluenceError:
            raise original
        space_key = ""
        if data.get("spaceId"):
            sp = self._get(f"/api/v2/spaces/{data['spaceId']}")
            space_key = sp.get("key", "")
        links = data.get("_links", {})
        page = Page(
            id=str(data["id"]), title=data["title"], space_key=space_key,
            version=(data.get("version") or {}).get("number", 0),
            storage=data["body"]["storage"]["value"],
            web_url=(links.get("base") or self.base) + links.get("webui", ""),
        )
        out, url = [], f"/api/v2/pages/{page_id}/attachments?limit=100"
        while url:
            d = self._get(url if url.startswith("/api") else url.replace("/wiki", "", 1))
            for a in d.get("results", []):
                out.append(Attachment(a["title"], a.get("downloadLink", ""),
                                      a.get("mediaType", ""), a.get("fileSize", 0)))
            url = (d.get("_links") or {}).get("next")
        page.attachments = out
        return page

    def list_attachments(self, page_id: str) -> list:
        out, start = [], 0
        while True:
            data = self._get(f"/rest/api/content/{page_id}/child/attachment",
                             start=start, limit=100, expand="version")
            for a in data.get("results", []):
                out.append(Attachment(
                    title=a["title"],
                    download_url=a["_links"]["download"],
                    media_type=(a.get("metadata") or {}).get("mediaType", ""),
                    size=(a.get("extensions") or {}).get("fileSize", 0),
                ))
            size = data.get("size", 0)
            if size < data.get("limit", 100) or not data.get("_links", {}).get("next"):
                break
            start += size
        return out

    def attachments_of(self, title: Optional[str], space_key: Optional[str],
                       current: Page) -> list:
        if not title:
            return current.attachments
        pid = self.find_page_id(title, space_key or current.space_key)
        return self.list_attachments(pid)

    def user_name(self, attrs: dict) -> str:
        key = tuple(sorted(attrs.items()))
        if key in self._user_cache:
            return self._user_cache[key]
        if "account-id" in attrs:
            data = self._get("/rest/api/user", accountId=attrs["account-id"])
        elif "userkey" in attrs:
            data = self._get("/rest/api/user", key=attrs["userkey"])
        elif "username" in attrs:
            data = self._get("/rest/api/user", username=attrs["username"])
        else:
            return "Benutzer"
        name = data.get("displayName") or data.get("publicName") or data.get("username") or "Benutzer"
        self._user_cache[key] = name
        return name
