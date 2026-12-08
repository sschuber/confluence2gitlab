"""End-to-End gegen einen lokalen Fake-Confluence-Server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from c2g.confluence import ConfluenceClient
from c2g.exporter import Exporter
from c2g.settings import Settings

SAMPLE = (Path(__file__).parent / "sample_storage.xml").read_text(encoding="utf-8")
PNG = b"\x89PNG\r\n\x1a\nFAKE"
STATE = {"auth": []}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        STATE["auth"].append(self.headers.get("Authorization"))
        p = self.path
        if p.startswith("/rest/api/content/42?"):
            return self._json({"id": "42", "title": "Mein Runbook: Teil 1/2", "space": {"key": "OPS"},
                               "version": {"number": 7}, "body": {"storage": {"value": SAMPLE}},
                               "_links": {"base": "http://x", "webui": "/display/OPS/Mein"}})
        if p.startswith("/rest/api/content/42/child/attachment"):
            return self._json({"results": [
                {"title": "Screen Shot 1.png", "_links": {"download": "/download/attachments/42/Screen%20Shot%201.png"}},
                {"title": "Architektur.png", "_links": {"download": "/download/attachments/42/Architektur.png"}}],
                "size": 2, "limit": 100, "_links": {}})
        if p.startswith("/rest/api/content?"):
            return self._json({"results": [{"id": "99"}]})
        if p.startswith("/rest/api/content/99/child/attachment"):
            return self._json({"results": [{"title": "logo.png", "_links": {"download": "/download/attachments/99/logo.png"}}],
                               "size": 1, "limit": 100, "_links": {}})
        if p.startswith("/rest/api/user?"):
            return self._json({"displayName": "Erika Mustermann"})
        if p.startswith("/download/"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            return self.wfile.write(PNG)
        self._json({"msg": "nope " + p}, 404)


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def make(server, **kw):
    st = Settings(confluence_url=server, auth_type="pat", wiki_prefix="betrieb", **kw)
    return Exporter(st, ConfluenceClient(server, "pat", "", "secret"), log=lambda m: None)


def test_save_local(server, tmp_path):
    ex = make(server)
    job = ex.prepare(f"{server}/pages/viewpage.action?pageId=42")
    assert job.slug == "betrieb/Mein-Runbook-Teil-1-2"
    assert "Erika Mustermann" in job.markdown
    assert "(betrieb/Andere-Seite)" in job.markdown
    path = ex.save_local(job, job.markdown, str(tmp_path))
    assert path == tmp_path / "betrieb" / "Mein-Runbook-Teil-1-2.md"
    assets = tmp_path / "uploads" / "Mein-Runbook-Teil-1-2"
    assert sorted(p.name for p in assets.iterdir()) == ["Architektur.png", "Logos__logo.png", "Screen Shot 1.png"]
    assert (assets / "Logos__logo.png").read_bytes() == PNG
    text = path.read_bytes()
    assert b"\r\n" not in text and not text.startswith(b"\xef\xbb\xbf")
    # Seite liegt in betrieb/ -> Bildpfad relativ zum Seitenordner
    assert "](../uploads/Mein-Runbook-Teil-1-2/Screen%20Shot%201.png)" in job.markdown
    md_dir = path.parent
    import urllib.parse, re as _re
    for link in _re.findall(r"\]\((\.\./uploads/[^)]+)\)", job.markdown):
        assert (md_dir / urllib.parse.unquote(link)).resolve().exists(), link
    assert "Bearer secret" in STATE["auth"]
