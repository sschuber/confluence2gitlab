"""Einstellungen (JSON in %APPDATA%) + Geheimnisse im Windows-Anmeldeinformationsspeicher."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_NAME = "Confluence2GitLab"
KEYRING_SERVICE = "Confluence2GitLab"


def config_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.join(Path.home(), ".config")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Settings:
    # Confluence
    confluence_url: str = ""
    auth_type: str = "pat"            # cloud | pat | basic
    confluence_user: str = ""
    # GitLab
    gitlab_url: str = "https://gitlab.com"
    gitlab_project: str = ""
    # Export
    output_dir: str = ""
    wiki_prefix: str = ""             # Unterordner im Wiki
    gitlab_alerts: bool = True
    keep_toc: bool = True
    title_as_h1: bool = False
    source_note: bool = True
    ascii_filenames: bool = False
    jira_url: str = ""
    appearance: str = "System"        # System | Dark | Light
    preview_mode: str = "local"       # local | gitlab

    @classmethod
    def load(cls) -> "Settings":
        p = config_dir() / "settings.json"
        if not p.exists():
            return cls()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        p = config_dir() / "settings.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


# ---------------------------------------------------------------- Secrets
_keyring = None


def _kr():
    """Keyring explizit auf Windows-Tresor setzen (robust in PyInstaller-EXE)."""
    global _keyring
    if _keyring is None:
        try:
            import keyring

            if sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring

                keyring.set_keyring(WinVaultKeyring())
            _keyring = keyring
        except Exception:
            _keyring = False
    return _keyring or None


def get_secret(name: str) -> str:
    env = os.environ.get(f"C2G_{name.upper()}")  # für CLI/CI
    if env:
        return env
    kr = _kr()
    if not kr:
        return ""
    try:
        return kr.get_password(KEYRING_SERVICE, name) or ""
    except Exception:
        return ""


def set_secret(name: str, value: str) -> bool:
    kr = _kr()
    if not kr:
        return False
    try:
        if value:
            kr.set_password(KEYRING_SERVICE, name, value)
        else:
            try:
                kr.delete_password(KEYRING_SERVICE, name)
            except Exception:
                pass
        return True
    except Exception:
        return False
