"""HTTP-Session mit Retries und Windows-Zertifikatsspeicher.

Firmen-Confluence/GitLab nutzen oft Zertifikate einer internen CA oder einen
TLS-inspizierenden Proxy. Python/requests kennt diese CA standardmäßig nicht
(eigenes certifi-Bundle). ``truststore`` lässt Python stattdessen den
Zertifikatsspeicher von Windows verwenden - genau wie Browser es tun.
Proxy-Einstellungen (HTTPS_PROXY / NO_PROXY) werden von requests übernommen.
"""
from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import __version__

try:  # pragma: no cover - abhängig von Plattform
    import truststore

    truststore.inject_into_ssl()
except Exception:  # noqa: BLE001
    pass


def make_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=5,
        connect=3,
        backoff_factor=1.0,                 # 1s, 2s, 4s, ...
        status_forcelist=(429, 502, 503, 504),
        respect_retry_after_header=True,    # Confluence Cloud Rate Limiting
        allowed_methods=frozenset({"GET", "HEAD", "PUT", "POST"}),
    )
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers["User-Agent"] = f"Confluence2GitLab/{__version__}"
    s.headers["Accept"] = "application/json"
    return s
