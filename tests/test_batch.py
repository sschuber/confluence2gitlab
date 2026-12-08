"""Stapelverarbeitung gegen einen Fake-Confluence mit mehreren Seiten."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from c2g.batch import (DUPLICATE, ERROR, OK, SKIPPED, WARN, BatchItem, BatchRunner, parse_list)
from c2g.confluence import ConfluenceClient
from c2g.exporter import Exporter
from c2g.settings import Settings

PAGES = {
    "42": ("Runbook", "OPS", '<p>A <ac:image><ri:attachment ri:filename="a.png"/></ac:image></p>'),
    "43": ("Runbook", "DEV", "<p>gleicher Titel, anderer Bereich</p>"),
    "44": ("Zweite Seite", "OPS", '<ac:structured-macro ac:name="children"/><p>x</p>'),
}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = self.path
        for pid, (title, space, body) in PAGES.items():
            if p.startswith(f"/rest/api/content/{pid}?"):
                return self._json({"id": pid, "title": title, "space": {"key": space}, "version": {"number": 1},
                                   "body": {"storage": {"value": body}}, "_links": {"webui": f"/x/{pid}"}})
            if p.startswith(f"/rest/api/content/{pid}/child/attachment"):
                res = [{"title": "a.png", "_links": {"download": f"/download/{pid}/a.png"}}] if pid == "42" else []
                return self._json({"results": res, "size": len(res), "limit": 100, "_links": {}})
        if p.startswith("/download/"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            return self.wfile.write(b"PNG")
        self._json({"message": "not found"}, 404)


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def runner(base, out, **kw):
    st = Settings(confluence_url=base, auth_type="pat", wiki_prefix="import")
    ex = Exporter(st, ConfluenceClient(base, "pat", "", "t"), log=lambda m: None)
    return BatchRunner(ex, str(out), **kw)


def test_parse_list():
    text = "# Kommentar\n\nhttps://c/pages/42/X\n  43  44\nhttps://c/pages/42/X\n<https://c/x/Ab>\n"
    assert parse_list(text) == ["https://c/pages/42/X", "43", "44", "https://c/x/Ab"]


def test_batch_full_run(base, tmp_path):
    items = [BatchItem(x) for x in
             ["42", "43", f"{base}/pages/viewpage.action?pageId=42", "44", "999"]]
    updates = []
    summary = runner(base, tmp_path, on_update=lambda i, it: updates.append((i, it.status))).run(items)

    assert [i.status for i in items] == [OK, WARN, DUPLICATE, WARN, ERROR]
    assert any("mehrfach" in w for w in items[1].warnings)
    assert items[0].path == "import/Runbook.md"
    assert items[1].path == "import/Runbook-DEV.md"            # Namenskonflikt aufgelöst
    assert "Zeile 1" in items[2].message
    assert "404" in items[4].message
    assert (tmp_path / "import/Runbook.md").exists() and (tmp_path / "import/Runbook-DEV.md").exists()
    assert (tmp_path / "uploads/Runbook/a.png").read_bytes() == b"PNG"
    assert "](../uploads/Runbook/a.png)" in (tmp_path / "import/Runbook.md").read_text(encoding="utf-8")
    assert summary.text().startswith("3 exportiert")
    assert (0, "running") in updates and (4, "error") in updates


def test_skip_overwrite_and_collision_with_existing_files(base, tmp_path):
    runner(base, tmp_path).run([BatchItem("42")])
    # zweiter Lauf: vorhandene Datei wird übersprungen …
    items = [BatchItem("42")]
    runner(base, tmp_path).run(items)
    assert items[0].status == SKIPPED
    # … oder überschrieben
    items = [BatchItem("42")]
    runner(base, tmp_path, overwrite=True).run(items)
    assert items[0].status == OK
    # andere Seite mit gleichem Titel in einem späteren Lauf: darf Runbook.md nicht überschreiben
    items = [BatchItem("43")]
    runner(base, tmp_path, overwrite=True).run(items)
    assert items[0].path == "import/Runbook-DEV.md"
    assert "(ID 42," in (tmp_path / "import/Runbook.md").read_text(encoding="utf-8")


def test_cancel(base, tmp_path):
    ev = threading.Event()
    items = [BatchItem("42"), BatchItem("44")]
    r = runner(base, tmp_path, cancel=ev,
               on_update=lambda i, it: ev.set() if it.status == OK else None)
    r.run(items)
    assert items[0].status == OK and items[1].status == "cancelled"
