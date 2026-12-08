"""Markdown -> HTML-Vorschau, möglichst nah am GitLab-Rendering.

Basis ist markdown-it-py (CommonMark, wie GitLab) plus GitLab-Erweiterungen:
Tabellen, Durchstreichen, Aufgabenlisten, Autolinks, Bild-Attribute
``{width=…}``, Alerts ``> [!note]``, ``[[_TOC_]]``, Überschriften-Anker nach
GitLab-Schema, Syntax-Highlighting und Mermaid (nur im Browser).

Das ist eine Vorschau, kein exakter Nachbau: GitLab-Referenzen (#123, @user),
PlantUML und Mathe werden nicht gerendert.
"""
from __future__ import annotations

import html as _html
import re
from typing import Optional

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.attrs import attrs_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

try:
    from pygments import highlight as _pyg_highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound
except Exception:  # pragma: no cover
    _pyg_highlight = None

ALERTS = {
    "note": ("ℹ", "Note", "#1f75cb", "#e9f3fc", "#1b3550"),
    "tip": ("💡", "Tip", "#108548", "#ecf4ee", "#173b26"),
    "important": ("❗", "Important", "#7b58cf", "#f4f0ff", "#2f2547"),
    "warning": ("⚠", "Warning", "#c17d10", "#fdf5e6", "#4a3510"),
    "caution": ("⛔", "Caution", "#dd2b0e", "#fdf0ee", "#4d1a12"),
}
_ALERT_RE = re.compile(r"^\[!(note|tip|important|warning|caution)\][ \t]*([^\n]*)(?:\n|$)", re.I)
TOC_MARK = "<!--C2G-TOC-->"


# ------------------------------------------------------------------ Anker
def gitlab_anchor(text: str) -> str:
    """Anker wie GitLab: klein, Satzzeichen raus, Leerzeichen -> '-'."""
    a = text.strip().lower()
    a = re.sub(r"[^\w\- ]", "", a, flags=re.UNICODE)
    a = a.replace(" ", "-")
    return re.sub(r"-{2,}", "-", a)


def _plain(inline_token) -> str:
    out = []
    for c in inline_token.children or []:
        if c.type in ("text", "code_inline"):
            out.append(c.content)
        elif c.type == "image":
            out.append(c.content)
    return "".join(out)


# ------------------------------------------------------------- Core-Regeln
def _alerts_rule(state):
    """> [!note] Titel  ->  <div class="alert alert-note"> (vor dem Inline-Parsing)."""
    toks = state.tokens
    i = 0
    while i < len(toks) - 2:
        t = toks[i]
        if t.type == "blockquote_open" and toks[i + 1].type == "paragraph_open" \
                and toks[i + 2].type == "inline":
            m = _ALERT_RE.match(toks[i + 2].content)
            if m:
                kind, title = m.group(1).lower(), m.group(2).strip()
                icon, label, *_ = ALERTS[kind]
                t.tag = "div"
                t.attrSet("class", f"alert alert-{kind}")
                # passendes blockquote_close finden
                depth = 0
                for j in range(i, len(toks)):
                    if toks[j].type == "blockquote_open":
                        depth += 1
                    elif toks[j].type == "blockquote_close":
                        depth -= 1
                        if depth == 0:
                            toks[j].tag = "div"
                            break
                rest = toks[i + 2].content[m.end():]
                head = Token("html_block", "", 0)
                head.content = (f'<p class="alert-title">{icon} '
                                f'{_html.escape(title or label)}</p>\n')
                if rest.strip():
                    toks[i + 2].content = rest
                    toks.insert(i + 1, head)
                else:  # nur Titelzeile im ersten Absatz
                    toks[i + 1:i + 4] = [head]
        i += 1


def _toc_rule(state):
    toks = state.tokens
    for i in range(len(toks) - 2):
        if toks[i].type == "paragraph_open" and toks[i + 1].type == "inline" \
                and toks[i + 1].content.strip() == "[[_TOC_]]":
            tok = Token("html_block", "", 0)
            tok.content = TOC_MARK + "\n"
            toks[i:i + 3] = [tok]
            return


def _anchors_rule(state, headings: list):
    seen: dict = {}
    toks = state.tokens
    for i, t in enumerate(toks):
        if t.type == "heading_open":
            text = _plain(toks[i + 1])
            base = gitlab_anchor(text) or "section"
            n = seen.get(base, 0)
            seen[base] = n + 1
            anchor = base if n == 0 else f"{base}-{n}"
            t.attrSet("id", anchor)
            headings.append((int(t.tag[1]), text, anchor))


def _toc_html(headings: list) -> str:
    if not headings:
        return ""
    out, stack = ['<div class="toc">'], []
    for level, text, anchor in headings:
        while stack and stack[-1] > level:
            out.append("</ul>")
            stack.pop()
        if not stack or stack[-1] < level:
            out.append("<ul>")
            stack.append(level)
        out.append(f'<li><a href="#{anchor}">{_html.escape(text)}</a></li>')
    out += ["</ul>"] * len(stack)
    out.append("</div>")
    return "\n".join(out)


# ------------------------------------------------------------------ Render
def _highlighter(dark: bool):
    style = "monokai" if dark else "default"

    def hl(code: str, lang: str, _attrs) -> str:
        lang = (lang or "").strip().split()[0].lower() if lang else ""
        if lang == "mermaid":
            return f'<pre class="mermaid">{_html.escape(code)}</pre>'
        label = f'<div class="code-lang">{_html.escape(lang)}</div>' if lang else ""
        if _pyg_highlight and lang:
            try:
                lexer = get_lexer_by_name(lang)
                body = _pyg_highlight(code, lexer, HtmlFormatter(nowrap=True, noclasses=True, style=style))
                return f'<pre class="code">{label}<code>{body}</code></pre>'
            except ClassNotFound:
                pass
        return f'<pre class="code">{label}<code>{_html.escape(code)}</code></pre>'

    return hl


def build_markdown_it(dark: bool) -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "linkify": False, "typographer": False,
                                   "highlight": _highlighter(dark)})
    md.enable(["table", "strikethrough"])
    try:  # Autolinks für nackte URLs (wie GitLab), falls linkify-it-py vorhanden
        import linkify_it  # noqa: F401
        md.options["linkify"] = True
        md.enable("linkify")
    except Exception:
        pass
    md.use(tasklists_plugin, enabled=False)
    md.use(attrs_plugin)
    md.core.ruler.after("block", "c2g_toc", _toc_rule)
    md.core.ruler.after("c2g_toc", "c2g_alerts", _alerts_rule)
    return md


def render_body(markdown: str, dark: bool = False) -> str:
    md = build_markdown_it(dark)
    headings: list = []
    md.core.ruler.push("c2g_anchors", lambda st: _anchors_rule(st, headings))
    body = md.render(markdown)
    if TOC_MARK in body:
        body = body.replace(TOC_MARK, _toc_html(headings), 1)
    return body


def css(dark: bool, for_browser: bool) -> str:
    if dark:
        c = dict(bg="#1f1f23", fg="#ececef", muted="#a4a3a8", border="#3a383f", code_bg="#28272d",
                 th_bg="#2b2a30", link="#63a6e9", q="#89888d", stripe="#242328")
    else:
        c = dict(bg="#ffffff", fg="#28272d", muted="#626168", border="#dcdcde", code_bg="#f6f7f8",
                 th_bg="#ececef", link="#1f75cb", q="#626168", stripe="#fbfafd")
    alert_css = []
    for kind, (_i, _l, col, bg_light, bg_dark) in ALERTS.items():
        alert_css.append(f".alert-{kind} {{ border-left: 4px solid {col}; background-color: "
                         f"{bg_dark if dark else bg_light}; }}\n.alert-{kind} .alert-title {{ color: {col}; }}")
    font = ('"Segoe UI", -apple-system, "Noto Sans", Ubuntu, Cantarell, "Helvetica Neue", sans-serif')
    mono = 'Consolas, "Cascadia Mono", "DejaVu Sans Mono", Menlo, monospace'
    width = "max-width: 1000px; margin: 0 auto;" if for_browser else ""
    return f"""
body {{ background-color: {c['bg']}; color: {c['fg']}; font-family: {font}; font-size: 15px;
       line-height: 1.55; padding: 18px 26px; {width} }}
a {{ color: {c['link']}; text-decoration: none; }}
h1, h2, h3, h4, h5, h6 {{ margin-top: 22px; margin-bottom: 10px; font-weight: bold; color: {c['fg']}; }}
h1 {{ font-size: 1.75em; border-bottom: 1px solid {c['border']}; padding-bottom: 6px; }}
h2 {{ font-size: 1.5em; border-bottom: 1px solid {c['border']}; padding-bottom: 5px; }}
h3 {{ font-size: 1.3em; }} h4 {{ font-size: 1.1em; }} h5, h6 {{ font-size: 1em; }}
p, ul, ol, table, pre, blockquote, details, .alert {{ margin-top: 0; margin-bottom: 14px; }}
ul, ol {{ padding-left: 28px; }}
li {{ margin-bottom: 3px; }}
li.task-list-item {{ list-style-type: none; }}
li.task-list-item input {{ margin-right: 6px; }}
code {{ font-family: {mono}; font-size: 0.9em; background-color: {c['code_bg']}; padding: 1px 4px; }}
pre {{ font-family: {mono}; font-size: 13px; background-color: {c['code_bg']};
      border: 1px solid {c['border']}; padding: 10px 14px; overflow: auto; line-height: 1.4; }}
pre code {{ background-color: transparent; padding: 0; font-size: 13px; }}
.code-lang {{ color: {c['muted']}; font-size: 11px; text-align: right; font-family: {font}; }}
pre.mermaid {{ color: {c['muted']}; }}
blockquote {{ color: {c['q']}; border-left: 4px solid {c['border']}; padding: 2px 14px; margin-left: 0; }}
.alert {{ padding: 8px 14px; }}
.alert-title {{ font-weight: bold; margin-bottom: 6px; }}
{chr(10).join(alert_css)}
table {{ border-collapse: collapse; }}
th, td {{ border: 1px solid {c['border']}; padding: 6px 10px; vertical-align: top; text-align: left; }}
th {{ background-color: {c['th_bg']}; font-weight: bold; }}
tr:nth-child(even) td {{ background-color: {c['stripe']}; }}
td p:last-child, th p:last-child {{ margin-bottom: 0; }}
img {{ max-width: 100%; }}
hr {{ border: 0; border-top: 1px solid {c['border']}; margin: 20px 0; }}
details {{ border: 1px solid {c['border']}; padding: 6px 12px; }}
summary {{ font-weight: bold; cursor: pointer; margin-bottom: 6px; }}
.toc {{ border: 1px solid {c['border']}; padding: 6px 12px 0 0; margin-bottom: 16px; display: inline-block; }}
.toc ul {{ margin-bottom: 6px; }}
kbd {{ font-family: {mono}; border: 1px solid {c['border']}; padding: 0 4px; }}
mark {{ background-color: #fff3a0; }}
.c2g-banner {{ padding: 8px 12px; margin-bottom: 16px; font-size: 13px; border: 1px solid #dd2b0e;
              color: #dd2b0e; background-color: {"#3a1d1a" if dark else "#fdf0ee"}; }}
"""


MERMAID_JS = """<script type="module">
try {
  const m = await import('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs');
  m.default.initialize({ startOnLoad: false, theme: '%s' });
  await m.default.run({ querySelector: 'pre.mermaid' });
} catch (e) { console.warn('Mermaid nicht geladen (offline?)', e); }
</script>"""


# Tk/Tkhtml kann Emojis außerhalb der Basis-Ebene (z.B. 🟢) nicht darstellen.
# Für die eingebettete Vorschau werden die Status-Punkte daher als farbiger ●
# gezeichnet; der Browser bekommt die Original-Emojis.
_TK_EMOJI = {"🟢": "#108548", "🔴": "#dd2b0e", "🟡": "#c17d10", "🔵": "#1f75cb",
             "⚪": "#89888d", "🟣": "#7b58cf"}


def _tk_safe(body: str) -> str:
    for emo, col in _TK_EMOJI.items():
        body = body.replace(emo, f'<span style="color: {col}">●</span>')
    return body


def wrap_document(body: str, title: str = "Vorschau", dark: bool = False, for_browser: bool = False,
                  base_href: Optional[str] = None, extra_css: str = "") -> str:
    if not for_browser:
        body = _tk_safe(body)
    base = f'<base href="{_html.escape(base_href)}">' if base_href else ""
    script = (MERMAID_JS % ("dark" if dark else "default")) if for_browser and 'class="mermaid"' in body else ""
    return (f'<!DOCTYPE html>\n<html lang="de"><head><meta charset="utf-8">{base}'
            f"<title>{_html.escape(title)}</title><style>{css(dark, for_browser)}{extra_css}</style></head>"
            f"<body>{body}{script}</body></html>")


def render_document(markdown: str, title: str = "Vorschau", dark: bool = False,
                    for_browser: bool = False, base_href: Optional[str] = None) -> str:
    """Lokale Vorschau (ohne Netzwerk)."""
    return wrap_document(render_body(markdown, dark), title, dark, for_browser, base_href)


# ------------------------------------------------------- GitLab-Rendering
# Die Markdown-API liefert exakt das HTML, das GitLab erzeugt (gleicher Parser,
# gleiche Filter, gleiche HTML-Bereinigung). Es ist aber für GitLabs eigene
# Oberfläche gedacht: Bilder werden per JavaScript nachgeladen ("lazy"), Pfade
# sind relativ zum GitLab-Server, Anker haben ein "user-content-"-Präfix.
# postprocess_gitlab_html() macht daraus eine eigenständige Seite, ohne den
# Inhalt zu verändern.

def gitlab_css(dark: bool) -> str:
    """Stile für GitLabs CSS-Klassen (Alerts, TOC, Rouge-Syntaxhervorhebung)."""
    parts = []
    for kind, (_i, label, col, bg_light, bg_dark) in ALERTS.items():
        parts.append(f".markdown-alert-{kind} {{ border-left: 4px solid {col}; background-color: "
                     f"{bg_dark if dark else bg_light}; padding: 8px 14px; margin-bottom: 14px; }}\n"
                     f".markdown-alert-{kind} .markdown-alert-title {{ color: {col}; font-weight: bold; }}")
    parts.append(".section-nav { border: 1px solid #8884; padding: 6px 12px 6px 0; margin-bottom: 16px; }")
    parts.append("a.anchor { display: none; } .gl-hidden, .sr-only { display: none; }")
    if _pyg_highlight:
        try:
            parts.append(HtmlFormatter(style="monokai" if dark else "default").get_style_defs(".highlight"))
            parts.append(".highlight { background-color: transparent; }" if not dark else "")
        except Exception:
            pass
    return "\n".join(parts)


def postprocess_gitlab_html(html: str, gitlab_base: str, local_marker: str = "",
                            for_browser: bool = False) -> str:
    """Macht GitLabs HTML ohne GitLab-Frontend anzeigbar.

    local_marker: z.B. "uploads/Meine-Seite/" - Bilder/Links, die darauf zeigen,
    werden auf den lokalen Vorschau-Cache umgebogen (die Dateien sind ja noch
    nicht in GitLab).
    """
    from urllib.parse import unquote

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    base = gitlab_base.rstrip("/")
    marker = unquote(local_marker)

    def localize(*candidates):
        for c in candidates:
            if not c:
                continue
            u = unquote(c)
            if marker and marker in u:
                return quote_path(u[u.index(marker):])
        return None

    def absolute(url):
        if url and url.startswith("/") and not url.startswith("//"):
            return base + url
        return url

    for tag in soup.find_all(["copy-code", "button", "script", "gl-copy-button"]):
        tag.decompose()
    for img in soup.find_all("img"):
        real = img.get("data-src") or img.get("src", "")
        local = localize(img.get("data-canonical-src"), real)
        img["src"] = local or absolute(real)
        for a in ("data-src", "data-canonical-src", "loading", "decoding"):
            img.attrs.pop(a, None)
        if "lazy" in (img.get("class") or []):
            img["class"] = [c for c in img["class"] if c != "lazy"]
    for a in soup.find_all("a"):
        href = a.get("href")
        if not href:
            continue
        a["href"] = localize(a.get("data-canonical-src"), href) or absolute(href)
    for el in soup.find_all(id=True):
        if el["id"].startswith("user-content-"):
            el["id"] = el["id"][len("user-content-"):]
    # Mermaid: GitLab liefert Code + JS-Hook; wir geben mermaid.js den Quelltext
    for pre in soup.find_all("pre"):
        if pre.get("lang") == "mermaid" or "language-mermaid" in (pre.get("class") or []):
            new = soup.new_tag("pre")
            new["class"] = ["mermaid"]
            new.string = pre.get_text()
            pre.replace_with(new)
    # Tkhtml mag keine Custom Elements; gl-emoji -> span
    for emo in soup.find_all("gl-emoji"):
        emo.name = "span"
    return str(soup)


def quote_path(p: str) -> str:
    from urllib.parse import quote
    return quote(p, safe="/#")


def render_gitlab_document(gitlab_html: str, gitlab_base: str, title: str = "Vorschau",
                           dark: bool = False, for_browser: bool = False,
                           local_marker: str = "", banner: str = "") -> str:
    body = postprocess_gitlab_html(gitlab_html, gitlab_base, local_marker, for_browser)
    if banner:
        body = banner + body
    return wrap_document(body, title, dark, for_browser, extra_css=gitlab_css(dark))


def banner_html(text: str, ok: bool = True) -> str:
    cls = "c2g-banner-ok" if ok else "c2g-banner-err"
    return f'<div class="c2g-banner {cls}">{_html.escape(text)}</div>'
