"""Anmeldung: Bearer-Header, .netrc-Falle und verständliche 401/403-Diagnose."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from c2g.confluence import ConfluenceClient, ConfluenceError

SEEN = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        SEEN.append(auth)
        if self.path.startswith("/captcha"):
            return self._send(403, {"message": "Forbidden"}, {"X-Seraph-LoginReason": "AUTHENTICATION_DENIED"})
        if self.path.startswith("/norights"):
            return self._send(403, {"message": "No permission"}, {"X-AUSERNAME": "max"})
        if auth == "Bearer good":
            return self._send(200, {"displayName": "Max Muster"}, {"X-AUSERNAME": "max"})
        return self._send(403, {"message": "Forbidden"}, {"X-AUSERNAME": "anonymous"})

    def _send(self, code, obj, headers):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_bearer_is_sent_even_with_netrc(base, tmp_path, monkeypatch):
    # .netrc mit Zugangsdaten für denselben Host: darf den Bearer-Token NICHT überschreiben
    netrc = tmp_path / ".netrc"
    netrc.write_text("machine 127.0.0.1 login git password falsch\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    c = ConfluenceClient(base, "pat", "", "  good \n")
    assert c.test() == "Max Muster"
    assert SEEN[-1] == "Bearer good"


def test_bad_token_gives_diagnosis(base):
    with pytest.raises(ConfluenceError) as e:
        ConfluenceClient(base, "pat", "", "bad").test()
    msg = str(e.value)
    assert "HTTP 403" in msg and "Bearer-Token" in msg and "anonymous" in msg
    assert "nicht als Benutzer erkannt" in msg


def test_captcha_detected(base):
    with pytest.raises(ConfluenceError) as e:
        ConfluenceClient(base, "basic", "max", "pw")._get("/captcha")
    assert "CAPTCHA" in str(e.value)
    assert "Server/DC · Token" in str(e.value)  # Hinweis: PAT nicht als Passwort


def test_logged_in_but_no_permission(base):
    with pytest.raises(ConfluenceError) as e:
        ConfluenceClient(base, "pat", "", "good")._get("/norights")
    assert "Berechtigung" in str(e.value) and "max" in str(e.value)


def test_missing_token_is_reported_early():
    with pytest.raises(ConfluenceError, match="Kein Token"):
        ConfluenceClient("http://x", "pat", "", "")
