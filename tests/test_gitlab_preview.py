"""GitLab-Vorschau: HTML der Markdown-API eigenständig anzeigbar machen.

Das Beispiel-HTML ist dem Ausgabeformat von GitLab (Lazy-Images, copy-code,
user-content-Anker, Mermaid-Hook) nachgebaut.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from c2g.gitlab import GitLabWikiClient
from c2g.preview import postprocess_gitlab_html, render_gitlab_document

SAMPLE = (Path(__file__).parent / "gitlab_markdown_sample.html").read_text(encoding="utf-8")
MARKER = "uploads/Mein-Runbook-Teil-1-2/"


def test_images_point_to_local_cache():
    out = postprocess_gitlab_html(SAMPLE, "https://gitlab.firma.de", MARKER)
    assert 'src="uploads/Mein-Runbook-Teil-1-2/Screen%20Shot%201.png"' in out
    assert "data:image/gif" not in out and "data-src" not in out and "lazy" not in out


def test_gitlab_paths_absolute_and_cleanup():
    out = postprocess_gitlab_html(SAMPLE, "https://gitlab.firma.de/", MARKER)
    assert 'href="https://gitlab.firma.de/grp/prj/-/issues/123"' in out
    assert 'href="betrieb/Andere-Seite"' in out          # relative Links bleiben
    assert "<copy-code" not in out and "gl-emoji" not in out
    assert 'id="einleitung"' in out and "user-content-" not in out


def test_mermaid_handed_to_mermaid_js():
    doc = render_gitlab_document(SAMPLE, "https://g", for_browser=True, local_marker=MARKER)
    assert '<pre class="mermaid">graph TD; A--&gt;B</pre>' in doc
    assert "mermaid.esm.min.mjs" in doc
    assert ".markdown-alert-note" in doc and ".highlight .nf" in doc
    inapp = render_gitlab_document(SAMPLE, "https://g", local_marker=MARKER)
    assert "🟢" not in inapp and "mermaid.esm" not in inapp


class H(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        H.calls.append((self.path, self.headers.get("PRIVATE-TOKEN"), body))
        if body.get("project") == "gibts/nicht":
            out, code = json.dumps({"message": "400 Bad request - project not found"}).encode(), 400
        else:
            out, code = json.dumps({"html": "<p>" + body["text"] + "</p>"}).encode(), 201
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def test_render_markdown_api_call_and_fallback():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert GitLabWikiClient(base, "grp/prj", "tok").render_markdown("hi") == "<p>hi</p>"
        path, token, body = H.calls[-1]
        assert path == "/api/v4/markdown" and token == "tok"
        assert body == {"text": "hi", "gfm": True, "project": "grp/prj"}
        # unbekanntes Projekt -> nochmal ohne Projektkontext
        assert GitLabWikiClient(base, "gibts/nicht", "tok").render_markdown("x") == "<p>x</p>"
        assert "project" not in H.calls[-1][2]
    finally:
        srv.shutdown()
