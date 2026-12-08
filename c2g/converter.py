"""Konvertiert Confluence-"Storage Format" (XHTML) nach GitLab Flavored Markdown.

Warum Storage Format und nicht die gerenderte HTML-Ansicht?
Im Storage Format stehen Makros (Code, Info-Boxen, Jira, draw.io ...) noch
semantisch drin, z.B. ``<ac:structured-macro ac:name="code">`` mit Sprache
und unverändertem Quelltext in CDATA. Daraus lässt sich deterministisch
sauberes Markdown erzeugen - die gerenderte Ansicht ist dagegen voller
CSS-Klassen, Wrapper-DIVs und JavaScript-Platzhalter.

Grundsätze für zuverlässige Ergebnisse:
* Nichts wird stillschweigend verworfen: Unbekannte Makros erzeugen einen
  HTML-Kommentar im Markdown *und* eine Warnung im Protokoll.
* Tabellen, die sich nicht verlustfrei als GFM-Tabelle darstellen lassen
  (verbundene Zellen, Listen/Code/mehrere Absätze in Zellen), werden als
  HTML-Tabelle mit Markdown-Inhalt ausgegeben - das rendert GitLab korrekt.
* Code-Blöcke werden bis zum Schluss geschützt, damit keine Nachbearbeitung
  (Leerzeilen zusammenfassen, Einrückungen ...) ihren Inhalt verändert.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import quote

from bs4 import BeautifulSoup, CData, Comment, NavigableString, Tag

# --------------------------------------------------------------------------
# Datenstrukturen
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AttachmentRef:
    """Ein im Seiteninhalt referenzierter Anhang (Bild oder Datei)."""

    filename: str
    page_title: Optional[str] = None  # None = Anhang der aktuellen Seite
    space_key: Optional[str] = None


@dataclass
class ConvertOptions:
    gitlab_alerts: bool = True          # > [!note] Syntax (GitLab >= 17.10)
    keep_toc: bool = True               # Confluence-TOC -> [[_TOC_]]
    title_as_h1: bool = False           # Seitentitel als "# Titel" voranstellen
    jira_url: str = ""                  # z.B. https://jira.firma.de
    wiki_prefix: str = ""               # Unterordner im Wiki, z.B. "confluence"


@dataclass
class ConvertContext:
    """Callbacks, mit denen der Konverter Links auflöst (Dependency Injection,
    damit er ohne Netzwerk testbar bleibt)."""

    page_title: str = ""
    space_key: str = ""
    options: ConvertOptions = field(default_factory=ConvertOptions)
    # filename/AttachmentRef -> Link-Pfad im Wiki
    attachment_link: Callable[[AttachmentRef], str] = lambda ref: "uploads/" + quote(ref.filename)
    # (titel, space_key) -> Link-Ziel im Wiki
    page_link: Callable[[str, Optional[str]], str] = lambda title, space: quote(title.replace(" ", "-"))
    # (account_id | userkey | username) -> Anzeigename
    user_name: Callable[[dict], str] = lambda attrs: next(iter(attrs.values()), "Benutzer")
    # Dateinamen, die als Anhang an der Seite existieren (für draw.io & Co.)
    available_attachments: set = field(default_factory=set)
    # Fallback-URL für Dinge, die nur in Confluence existieren
    confluence_page_url: str = ""


@dataclass
class ConversionResult:
    markdown: str
    attachments: list  # list[AttachmentRef] in Reihenfolge des Auftretens
    warnings: list


# --------------------------------------------------------------------------
# Hilfstabellen
# --------------------------------------------------------------------------

CODE_LANG = {
    "actionscript3": "actionscript", "applescript": "applescript", "bash": "bash",
    "sh": "shell", "shell": "shell", "c#": "csharp", "csharp": "csharp",
    "cs": "csharp", "c": "c", "cpp": "cpp", "c++": "cpp", "css": "css",
    "coldfusion": "cfm", "delphi": "delphi", "pascal": "pascal", "diff": "diff",
    "patch": "diff", "erl": "erlang", "erlang": "erlang", "go": "go",
    "groovy": "groovy", "html": "html", "xml": "xml", "xhtml": "html",
    "java": "java", "javafx": "java", "js": "javascript",
    "javascript": "javascript", "ts": "typescript", "typescript": "typescript",
    "json": "json", "kotlin": "kotlin", "perl": "perl", "php": "php",
    "powershell": "powershell", "ps": "powershell", "py": "python",
    "python": "python", "ruby": "ruby", "rb": "ruby", "rust": "rust",
    "sass": "sass", "scss": "scss", "scala": "scala", "sql": "sql",
    "swift": "swift", "vb": "vbnet", "vbnet": "vbnet", "yaml": "yaml",
    "yml": "yaml", "dockerfile": "dockerfile", "docker": "dockerfile",
    "ini": "ini", "properties": "properties", "markdown": "markdown",
    "md": "markdown", "text": "", "none": "", "plain": "", "plaintext": "",
    "nginx": "nginx", "r": "r", "lua": "lua", "makefile": "makefile",
    "gherkin": "gherkin", "graphql": "graphql", "hcl": "hcl", "terraform": "hcl",
    "toml": "toml", "batch": "batch", "bat": "batch", "cmd": "batch",
}

# Confluence-Panel -> (GitLab-Alert-Typ, Emoji, Beschriftung)
PANELS = {
    "info": ("note", "ℹ️", "Info"),
    "tip": ("tip", "💡", "Tipp"),
    "note": ("warning", "📝", "Hinweis"),
    "warning": ("caution", "⚠️", "Achtung"),
    "error": ("caution", "⛔", "Fehler"),
    "success": ("tip", "✅", "Erfolg"),
}

EMOTICONS = {
    "smile": "🙂", "sad": "🙁", "cheeky": "😛", "laugh": "😀", "wink": "😉",
    "thumbs-up": "👍", "thumbs-down": "👎", "information": "ℹ️", "tick": "✅",
    "cross": "❌", "warning": "⚠️", "plus": "➕", "minus": "➖",
    "question": "❓", "light-on": "💡", "light-off": "💡", "yellow-star": "⭐",
    "red-star": "⭐", "green-star": "⭐", "blue-star": "⭐", "heart": "❤️",
    "broken-heart": "💔",
}

STATUS_COLOR = {
    "green": "🟢", "red": "🔴", "yellow": "🟡", "blue": "🔵", "grey": "⚪", "gray": "⚪",
    "purple": "🟣",
}

BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table",
    "pre", "blockquote", "hr", "ac:task-list", "ac:layout", "ac:layout-section",
    "ac:layout-cell", "ac:structured-macro", "ac:macro",
}

# Makros, deren Inhalt einfach durchgereicht wird (reine Layout-Container)
PASSTHROUGH_MACROS = {
    "section", "column", "details", "excerpt", "div", "span", "panelbox",
    "auibutton-group", "ui-tabs", "ui-tab", "localtabgroup", "localtab",
    "deck", "card", "center", "align", "multiexcerpt", "multiexcerpt-macro",
    "page-properties", "background-color", "table-filter", "table-chart",
    "pivot-table", "horizontal-nav-bar", "ui-steps", "ui-step", "html-wrap",
    "sp-macrooverride-richtext-body-block", "composition-setup",
}

# Makros, die dynamisch sind oder nichts Darstellbares liefern -> still ignoriert
SILENT_MACROS = {"anchor", "composition-setup", "space-attachments-hidden"}

_PLACEHOLDER_RE = re.compile(r"\x00CB([0-9a-f]{32})\x00")


# --------------------------------------------------------------------------
# Konverter
# --------------------------------------------------------------------------


class ConfluenceConverter:
    def __init__(self, ctx: ConvertContext):
        self.ctx = ctx
        self.opt = ctx.options
        self.warnings: list[str] = []
        self.attachments: list[AttachmentRef] = []
        self._protected: dict[str, str] = {}
        self._toc_emitted = False

    # ----------------------------------------------------------------- public
    def convert(self, storage_xhtml: str) -> ConversionResult:
        soup = BeautifulSoup(storage_xhtml or "", "html.parser")
        body = self._blocks(soup, State())
        md = self._finalize(body)
        if self.opt.title_as_h1 and self.ctx.page_title:
            md = f"# {self.ctx.page_title}\n\n{md}"
        return ConversionResult(md, self.attachments, self._dedupe(self.warnings))

    # --------------------------------------------------------------- helpers
    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    @staticmethod
    def _dedupe(items):
        seen, out = set(), []
        for it in items:
            if it not in seen:
                seen.add(it)
                out.append(it)
        return out

    def _protect(self, text: str) -> str:
        """Ersetzt einen Codeblock durch einen einzeiligen Platzhalter."""
        key = uuid.uuid4().hex
        self._protected[key] = text
        return f"\x00CB{key}\x00"

    def _finalize(self, md: str) -> str:
        md = md.replace("\r\n", "\n")
        md = re.sub(r"[ \t]+\n", "\n", md)          # Leerzeichen am Zeilenende
        md = re.sub(r"\n{3,}", "\n\n", md).strip("\n")

        # Platzhalter wiederherstellen; alles links vom Platzhalter (Einrückung
        # einer Liste, "> " eines Zitats) wird jeder Zeile des Blocks vorangestellt.
        def restore_line(line: str) -> str:
            m = _PLACEHOLDER_RE.search(line)
            if not m:
                return line
            prefix = line[: m.start()]
            block = self._protected[m.group(1)]
            # Listenmarker werden zu Leerzeichen, Zitat-">" bleibt erhalten
            cont_prefix = re.sub(r"[^>\s]", " ", prefix)
            lines = block.split("\n")
            out = [prefix + lines[0]]
            for ln in lines[1:]:
                out.append((cont_prefix + ln) if ln else cont_prefix.rstrip())
            return "\n".join(out) + line[m.end():]

        # mehrfach, falls Platzhalter in Platzhaltern stecken (Code in Tabellen-HTML)
        for _ in range(5):
            if not _PLACEHOLDER_RE.search(md):
                break
            md = "\n".join(restore_line(ln) for ln in md.split("\n"))
        return md + "\n"

    # ----------------------------------------------------------- dispatching
    def _blocks(self, node, st: "State") -> str:
        """Konvertiert alle Kinder eines Knotens; Inline-Folgen werden als
        Absatz gesammelt, Blockelemente durch Leerzeilen getrennt."""
        parts: list[str] = []
        inline_buf: list[str] = []

        def flush():
            text = "".join(inline_buf)
            inline_buf.clear()
            text = self._clean_inline(text, st)
            if text.strip():
                parts.append(self._escape_line_starts(text.strip()))

        for child in list(node.children):
            if isinstance(child, Tag) and self._is_block(child):
                flush()
                out = self._block(child, st)
                if out is not None and out.strip():
                    parts.append(out.strip("\n"))
            else:
                inline_buf.append(self._inline(child, st))
        flush()
        sep = "\n\n"
        return sep.join(parts)

    def _is_block(self, tag: Tag) -> bool:
        name = tag.name
        if name in ("ac:structured-macro", "ac:macro"):
            return self._macro_name(tag) not in ("status", "jira", "anchor", "emoticon")
        if name in ("ac:image",):
            return False
        if name in ("ac:adf-extension", "ac:adf-node"):
            return True
        return name in BLOCK_TAGS

    def _block(self, tag: Tag, st: "State") -> str:
        n = tag.name
        if n == "p":
            return self._blocks(tag, st)
        if n in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = self._clean_inline(self._inlines(tag, st), st).strip()
            text = re.sub(r"\s*(\\\n|<br>)\s*", " ", text)
            if not text:
                return ""
            level = int(n[1])
            if st.in_table_html:
                return f"**{text}**"
            return "#" * level + " " + text
        if n in ("ul", "ol"):
            return self._list(tag, st)
        if n == "li":  # verirrtes li ohne Liste
            return "- " + self._blocks(tag, st)
        if n == "table":
            return self._table(tag, st)
        if n == "pre":
            return self._code_block(tag.get_text(), "")
        if n == "blockquote":
            inner = self._blocks(tag, st)
            return self._quote(inner)
        if n == "hr":
            return "---"
        if n in ("ac:structured-macro", "ac:macro"):
            return self._macro(tag, st)
        if n == "ac:task-list":
            return self._task_list(tag, st)
        if n in ("ac:adf-extension", "ac:adf-node"):
            return self._adf(tag, st)
        # div, ac:layout* & Co: nur Container
        return self._blocks(tag, st)

    # -------------------------------------------------------------- inline
    def _inlines(self, node, st: "State") -> str:
        return "".join(self._inline(c, st) for c in node.children)

    def _inline(self, node, st: "State") -> str:
        if isinstance(node, Comment):
            return ""
        if isinstance(node, CData):
            return self._escape(str(node), st)
        if isinstance(node, NavigableString):
            return self._escape(str(node), st)
        if not isinstance(node, Tag):
            return ""
        n = node.name

        if n in ("strong", "b"):
            return self._wrap(self._inlines(node, st), "**")
        if n in ("em", "i", "cite", "dfn"):
            return self._wrap(self._inlines(node, st), "*")
        if n in ("s", "del", "strike"):
            return self._wrap(self._inlines(node, st), "~~")
        if n in ("u", "ins"):
            inner = self._inlines(node, st)
            return f"<ins>{inner}</ins>" if inner.strip() else inner
        if n in ("sup", "sub", "kbd", "mark"):
            inner = self._inlines(node, st)
            return f"<{n}>{inner}</{n}>" if inner.strip() else inner
        if n in ("code", "tt", "samp", "var"):
            return self._inline_code(node.get_text())
        if n == "br":
            return "<br>" if st.in_table_cell or st.in_heading else "\\\n"
        if n == "a":
            return self._anchor(node, st)
        if n == "img":
            src = node.get("src", "")
            alt = node.get("alt", "") or "Bild"
            return f"![{self._escape(alt, st)}]({self._url(src)})" if src else ""
        if n == "ac:image":
            return self._image(node, st)
        if n == "ac:link":
            return self._ac_link(node, st)
        if n == "ac:emoticon":
            return self._emoticon(node)
        if n in ("ac:structured-macro", "ac:macro"):
            return self._inline_macro(node, st)
        if n == "time":
            return self._escape(node.get("datetime", node.get_text()), st)
        if n in ("ac:placeholder", "ac:parameter", "ri:attachment", "ri:page", "ri:user", "ri:url",
                 "ac:task-id", "ac:task-uuid", "script", "style"):
            return ""
        if n in ("ac:plain-text-link-body",):
            return self._escape(node.get_text(), st)
        if self._is_block(node):
            # Blockelement im Inline-Kontext (z.B. <p> in <td>)
            inner = self._block(node, st)
            if st.in_table_cell:
                return inner.replace("\n", " ")
            return "\n\n" + inner + "\n\n"
        # span, ac:inline-comment-marker, font, ... -> Inhalt durchreichen
        return self._inlines(node, st)

    @staticmethod
    def _wrap(inner: str, mark: str) -> str:
        if not inner.strip():
            return inner
        lead = inner[: len(inner) - len(inner.lstrip())]
        trail = inner[len(inner.rstrip()):]
        core = inner.strip()
        # verschachtelte gleiche Marker vermeiden (**a **b** c**)
        if core.startswith(mark) and core.endswith(mark) and len(core) > 2 * len(mark):
            return inner
        return f"{lead}{mark}{core}{mark}{trail}"

    def _escape(self, text: str, st: "State") -> str:
        text = text.replace("\xa0", " ").replace("​", "")
        text = re.sub(r"\s+", " ", text)
        text = text.replace("\\", "\\\\")
        text = re.sub(r"([*`\[\]~])", r"\\\1", text)
        # Unterstrich nur an Wortgrenzen escapen (snake_case bleibt lesbar)
        text = re.sub(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])", r"\\_", text)
        # nur echte HTML-ähnliche Konstrukte escapen
        text = re.sub(r"&(?=#?\w+;)", r"&amp;", text)
        text = re.sub(r"<(?=[A-Za-z/!?])", r"&lt;", text)
        if st.in_table_cell:
            text = text.replace("|", "\\|")
        return text

    def _clean_inline(self, text: str, st: "State") -> str:
        # Mehrfach-Leerzeichen, die durch Tag-Grenzen entstehen
        text = re.sub(r"[ ]{2,}", " ", text)
        text = re.sub(r" *\\\n *", "\\\n", text)
        # harter Umbruch am Ende eines Absatzes ist sinnlos
        text = re.sub(r"(\\\n|<br>)+\s*$", "", text)
        text = re.sub(r"^\s*(\\\n|<br>)+", "", text)
        return text

    @staticmethod
    def _escape_line_starts(text: str) -> str:
        """Verhindert, dass normaler Text als Überschrift/Liste/Zitat gelesen wird."""
        def fix(line: str) -> str:
            if _PLACEHOLDER_RE.match(line):
                return line
            line2 = re.sub(r"^(\s*)(#{1,6}\s)", r"\1\\\2", line)
            line2 = re.sub(r"^(\s*)([>+-])(\s)", r"\1\\\2\3", line2)
            line2 = re.sub(r"^(\s*)(\d+)([.)])(\s)", r"\1\2\\\3\4", line2)
            line2 = re.sub(r"^(\s*)(={3,}|-{3,})\s*$", r"\1\\\2", line2)
            return line2
        return "\n".join(fix(l) for l in text.split("\n"))

    @staticmethod
    def _inline_code(text: str) -> str:
        text = text.replace("\xa0", " ").replace("\n", " ")
        if not text:
            return ""
        longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
        fence = "`" * (longest + 1)
        pad = " " if text.startswith("`") or text.endswith("`") or longest else ""
        return f"{fence}{pad}{text}{pad}{fence}"

    @staticmethod
    def _url(url: str) -> str:
        url = url.strip()
        if re.search(r"[\s()<>]", url):
            return "<" + url.replace("<", "%3C").replace(">", "%3E") + ">"
        return url

    def _link_text_or(self, inner: str, fallback: str, st) -> str:
        inner = inner.strip()
        return inner if inner else self._escape(fallback, st)

    def _anchor(self, node: Tag, st: "State") -> str:
        href = (node.get("href") or "").strip()
        text = self._inlines(node, st).strip()
        if not href:
            return text
        if not text:
            text = self._escape(href, st)
        if href.startswith("mailto:") and text.replace("\\", "") == href[7:]:
            return f"<{href[7:]}>"
        return f"[{text}]({self._url(href)})"

    # ------------------------------------------------------------- ac:link
    def _ac_link(self, node: Tag, st: "State") -> str:
        body_tag = node.find(["ac:link-body", "ac:plain-text-link-body"], recursive=False)
        body = ""
        if body_tag is not None:
            if body_tag.name == "ac:plain-text-link-body":
                body = self._escape(body_tag.get_text(), st)
            else:
                body = self._inlines(body_tag, st)
        anchor = node.get("ac:anchor", "")

        page = node.find("ri:page", recursive=False) or node.find("ri:blog-post", recursive=False)
        user = node.find("ri:user", recursive=False)
        att = node.find("ri:attachment", recursive=False)
        url = node.find("ri:url", recursive=False)
        space = node.find("ri:space", recursive=False)

        if user is not None:
            name = self._user(user)
            # bewusst ohne "@": GitLab würde sonst evtl. falsche Benutzer verlinken
            return body.strip() or self._escape(name, st)
        if att is not None:
            ref = self._att_ref(att)
            self._register(ref)
            text = self._link_text_or(body, ref.filename, st)
            return f"[{text}]({self._url(self.ctx.attachment_link(ref))})"
        if url is not None:
            href = url.get("ri:value", "")
            return f"[{self._link_text_or(body, href, st)}]({self._url(href)})"
        if page is not None:
            title = page.get("ri:content-title", "")
            space_key = page.get("ri:space-key")
            target = self.ctx.page_link(title, space_key)
            if anchor:
                target += "#" + self._slug_anchor(anchor)
            text = self._link_text_or(body, title, st)
            return f"[{text}]({self._url(target)})"
        if space is not None:
            key = space.get("ri:space-key", "")
            self.warn(f"Link auf Confluence-Bereich '{key}' kann nicht ins Wiki übertragen werden.")
            return self._link_text_or(body, key, st)
        if anchor:  # Anker auf derselben Seite
            return f"[{self._link_text_or(body, anchor, st)}](#{self._slug_anchor(anchor)})"
        # ri:content-entity, ri:shortcut, ...
        if body.strip():
            return body
        return ""

    @staticmethod
    def _slug_anchor(anchor: str) -> str:
        """GitLab-Überschriften-Anker: lowercase, Leerzeichen -> '-', Sonderzeichen weg."""
        a = anchor.strip().lower()
        a = re.sub(r"[^\w\- ]", "", a, flags=re.UNICODE)
        return re.sub(r" ", "-", a)

    def _user(self, user_tag: Tag) -> str:
        attrs = {k.replace("ri:", ""): v for k, v in user_tag.attrs.items()}
        try:
            return self.ctx.user_name(attrs)
        except Exception as e:  # Netzwerkfehler etc. -> nicht abbrechen
            self.warn(f"Benutzer konnte nicht aufgelöst werden ({e}).")
            return "Unbekannter Benutzer"

    # ------------------------------------------------------------- images
    @staticmethod
    def _att_ref(att: Tag) -> AttachmentRef:
        filename = att.get("ri:filename", "")
        page = att.find("ri:page")
        if page is not None:
            return AttachmentRef(filename, page.get("ri:content-title"), page.get("ri:space-key"))
        return AttachmentRef(filename)

    def _register(self, ref: AttachmentRef) -> None:
        if ref.filename and ref not in self.attachments:
            self.attachments.append(ref)

    def _image(self, node: Tag, st: "State") -> str:
        alt = node.get("ac:alt") or node.get("ac:title") or ""
        att = node.find("ri:attachment")
        url_tag = node.find("ri:url")
        if att is not None:
            ref = self._att_ref(att)
            self._register(ref)
            src = self.ctx.attachment_link(ref)
            alt = alt or re.sub(r"\.[A-Za-z0-9]+$", "", ref.filename)
        elif url_tag is not None:
            src = url_tag.get("ri:value", "")
        else:
            self.warn("Bild ohne erkennbare Quelle übersprungen.")
            return ""
        alt = self._escape(alt, st).replace("\\[", "").replace("\\]", "")
        md = f"![{alt}]({self._url(src)})"
        width = node.get("ac:width")
        if width and str(width).isdigit():
            md += f"{{width={width}}}"
        return md

    def _emoticon(self, node: Tag) -> str:
        fallback = node.get("ac:emoji-fallback")
        if fallback and not fallback.startswith(":"):
            return fallback
        name = node.get("ac:name", "")
        return EMOTICONS.get(name, fallback or f":{name}:")

    # -------------------------------------------------------------- lists
    def _list(self, tag: Tag, st: "State") -> str:
        ordered = tag.name == "ol"
        try:
            num = int(tag.get("start", 1))
        except ValueError:
            num = 1
        items = []
        for li in tag.find_all("li", recursive=False):
            marker = f"{num}. " if ordered else "- "
            num += 1
            content = self._li_content(li, st)
            items.append(self._indent_item(marker, content))
        # nicht-li-Kinder (kaputtes HTML, z.B. verschachteltes ul direkt in ul)
        for child in tag.find_all(["ul", "ol"], recursive=False):
            nested = self._list(child, st)
            if items:
                items[-1] += "\n" + self._indent(nested, 2 if not ordered else 3)
        return "\n".join(items)

    def _li_content(self, li: Tag, st: "State") -> str:
        ps = li.find_all("p", recursive=False)
        others = [c for c in li.children if isinstance(c, Tag) and c.name not in ("p", "ul", "ol")
                  and self._is_block(c)]
        if len(ps) <= 1 and not others and not any(self._has_block_desc(x) for x in ps):
            # einfacher Fall: Text (+ evtl. ein <p>) und verschachtelte Listen -> "tight"
            text_parts, nested = [], []
            for c in li.children:
                if isinstance(c, Tag) and c.name in ("ul", "ol"):
                    nested.append(self._list(c, st))
                elif isinstance(c, Tag) and c.name == "p":
                    text_parts.append(self._inlines(c, st))
                else:
                    text_parts.append(self._inline(c, st))
            text = self._escape_line_starts(self._clean_inline("".join(text_parts), st).strip())
            return "\n".join([text] + nested) if nested else text
        return self._blocks(li, st)

    def _has_block_desc(self, tag: Tag) -> bool:
        return any(self._is_block(d) for d in tag.find_all(True))

    @staticmethod
    def _indent(text: str, n: int) -> str:
        pad = " " * n
        return "\n".join((pad + l) if l else "" for l in text.split("\n"))

    def _indent_item(self, marker: str, content: str, pad_width: Optional[int] = None) -> str:
        content = content.strip("\n") or ""
        lines = content.split("\n")
        pad = " " * (len(marker) if pad_width is None else pad_width)
        out = [marker + lines[0]]
        out += [(pad + l) if l else "" for l in lines[1:]]
        return "\n".join(out).rstrip()

    def _task_list(self, tag: Tag, st: "State") -> str:
        items = []
        for task in tag.find_all("ac:task", recursive=False):
            status = task.find("ac:task-status")
            done = status is not None and status.get_text(strip=True) == "complete"
            body = task.find("ac:task-body")
            content = ""
            if body is not None:
                nested = [c for c in body.children if isinstance(c, Tag) and c.name == "ac:task-list"]
                text = "".join(self._inline(c, st) for c in body.children
                               if not any(c is x for x in nested))
                content = self._clean_inline(text, st).strip()
                for n in nested:
                    content += "\n" + self._task_list(n, st)
            # Fortsetzung relativ zu "- " einrücken (nicht zu "- [ ] "), sonst Codeblock
            items.append(self._indent_item(f"- [{'x' if done else ' '}] ", content, pad_width=2))
        return "\n".join(items)

    # -------------------------------------------------------------- code
    def _code_block(self, code: str, lang: str, title: str = "") -> str:
        code = code.replace("\r\n", "\n").replace("\xa0", " ").strip("\n")
        longest = max((len(m) for m in re.findall(r"^\s*(`{3,}|~{3,})", code, re.M)), default=0)
        fence = "`" * max(3, longest + 1)
        block = f"{fence}{lang}\n{code}\n{fence}"
        head = f"**{self._escape(title, State())}**\n\n" if title else ""
        return head + self._protect(block)

    # ------------------------------------------------------------- quotes
    @staticmethod
    def _quote(inner: str) -> str:
        return "\n".join(("> " + l) if l.strip() else ">" for l in inner.strip("\n").split("\n"))

    # ------------------------------------------------------------- macros
    @staticmethod
    def _macro_name(tag: Tag) -> str:
        return (tag.get("ac:name") or "").lower()

    @staticmethod
    def _params(tag: Tag) -> dict:
        out = {}
        for p in tag.find_all("ac:parameter", recursive=False):
            name = p.get("ac:name", "")
            att = p.find("ri:attachment")
            if att is not None:
                out[name] = att.get("ri:filename", "")
            elif p.find("ri:page") is not None:
                out[name] = p.find("ri:page").get("ri:content-title", "")
            else:
                out[name] = p.get_text()
        return out

    def _rich_body(self, tag: Tag, st: "State") -> str:
        body = tag.find("ac:rich-text-body", recursive=False)
        return self._blocks(body, st) if body is not None else ""

    def _plain_body(self, tag: Tag) -> str:
        body = tag.find("ac:plain-text-body", recursive=False)
        return body.get_text() if body is not None else ""

    def _inline_macro(self, tag: Tag, st: "State") -> str:
        name = self._macro_name(tag)
        p = self._params(tag)
        if name == "status":
            title = p.get("title", "") or p.get("colour", "")
            dot = STATUS_COLOR.get(p.get("colour", "grey").lower(), "⚪")
            return f"{dot} **{self._escape(title.upper(), st)}**" if title else dot
        if name == "jira":
            key = p.get("key", "")
            if not key:
                self.warn("Jira-Makro mit JQL/Filter kann nicht statisch übernommen werden.")
                return "*(Jira-Abfrage, siehe Confluence)*"
            if self.opt.jira_url:
                return f"[{key}]({self.opt.jira_url.rstrip('/')}/browse/{key})"
            return f"**{key}**"
        if name == "anchor":
            return ""
        if name == "emoticon":
            return self._emoticon(tag)
        # inline gesetzte Block-Makros
        return self._macro(tag, st)

    def _macro(self, tag: Tag, st: "State") -> str:
        name = self._macro_name(tag)
        p = self._params(tag)

        if name in ("code", "noformat", "code-block", "codeblock", "sourcecode"):
            lang_raw = (p.get("language") or p.get("lang") or "").strip().lower()
            lang = CODE_LANG.get(lang_raw, re.sub(r"[^a-z0-9+#-]", "", lang_raw))
            return self._code_block(self._plain_body(tag), lang, p.get("title", ""))

        if name in PANELS or name == "panel":
            return self._panel(name, p, self._rich_body(tag, st))

        if name == "expand":
            title = p.get("title") or "Details"
            inner = self._rich_body(tag, st)
            return (f"<details>\n<summary>{self._html_escape(title)}</summary>\n\n"
                    f"{inner}\n\n</details>")

        if name in ("toc", "toc-zone"):
            body = self._rich_body(tag, st) if name == "toc-zone" else ""
            if self.opt.keep_toc and not self._toc_emitted:
                self._toc_emitted = True
                return "[[_TOC_]]" + ("\n\n" + body if body else "")
            return body

        if name in ("status", "jira", "anchor", "emoticon"):
            return self._inline_macro(tag, st)

        if name in ("drawio", "inc-drawio", "drawio-sketch", "gliffy"):
            diagram = p.get("diagramName") or p.get("name") or ""
            for candidate in (f"{diagram}.png", f"{diagram}", f"{diagram}.svg"):
                if candidate and candidate in self.ctx.available_attachments and candidate.lower().endswith((".png", ".svg")):
                    ref = AttachmentRef(candidate)
                    self._register(ref)
                    return f"![{self._escape(diagram, st)}]({self._url(self.ctx.attachment_link(ref))})"
            self.warn(f"{name}-Diagramm '{diagram}': keine PNG-Vorschau als Anhang gefunden.")
            return f"<!-- {name}-Diagramm '{diagram}' nicht übernommen -->"

        if name in ("plantuml", "plantumlrender"):
            return self._code_block(self._plain_body(tag), "plantuml")
        if name in ("mermaid", "mermaid-macro", "mermaid-cloud", "mermaid-diagram"):
            return self._code_block(self._plain_body(tag), "mermaid")

        if name in ("view-file", "viewpdf", "viewdoc", "viewxls", "viewppt", "multimedia",
                    "widget-connector", "pdf-viewer", "office-word", "office-excel"):
            fname = p.get("name") or p.get("url") or ""
            if p.get("url"):
                return f"[{self._escape(fname, st)}]({self._url(p['url'])})"
            if fname:
                ref = AttachmentRef(fname)
                self._register(ref)
                return f"📎 [{self._escape(fname, st)}]({self._url(self.ctx.attachment_link(ref))})"
            return ""

        if name in ("attachments",):
            self.warn("Makro 'attachments' (Anhangsliste) wurde durch eine statische Liste ersetzt.")
            return "<!-- Confluence: Anhangsliste -->"

        if name in ("children", "pagetree", "recently-updated", "contentbylabel",
                    "content-report-table", "blog-posts", "livesearch", "pagetreesearch",
                    "search", "create-from-template", "space-details", "contributors",
                    "popular-labels", "task-report", "detailssummary", "listlabels",
                    "page-index", "recently-updated-dashboard", "user-list"):
            self.warn(f"Dynamisches Makro '{name}' kann nicht statisch übernommen werden.")
            return f"<!-- Confluence-Makro '{name}' (dynamisch) nicht übernommen -->"

        if name in ("include", "excerpt-include", "multiexcerpt-include",
                    "multiexcerpt-include-macro"):
            target = p.get("") or p.get("pageTitle") or p.get("page") or ""
            self.warn(f"Eingebundene Seite '{target}' wurde nur verlinkt (Makro '{name}').")
            if target:
                link = self.ctx.page_link(target, None)
                return f"> 🔗 Inhalt eingebunden aus: [{self._escape(target, st)}]({self._url(link)})"
            return ""

        if name == "html":
            self.warn("HTML-Makro übernommen - GitLab filtert evtl. Teile des HTML.")
            return self._plain_body(tag).strip()

        if name in SILENT_MACROS:
            return ""

        if name in PASSTHROUGH_MACROS:
            body = self._rich_body(tag, st)
            if not body and tag.find("ac:plain-text-body", recursive=False) is not None:
                return self._code_block(self._plain_body(tag), "")
            return body

        # Unbekannt: Inhalt retten, wenn vorhanden, und Bescheid geben
        rich = tag.find("ac:rich-text-body", recursive=False)
        plain = tag.find("ac:plain-text-body", recursive=False)
        self.warn(f"Unbekanntes Makro '{name}' - bitte Ergebnis prüfen.")
        if rich is not None:
            return f"<!-- Makro '{name}' -->\n\n" + self._blocks(rich, st)
        if plain is not None:
            return self._code_block(plain.get_text(), "")
        return f"<!-- Confluence-Makro '{name}' nicht übernommen -->"

    def _panel(self, kind: str, params: dict, inner: str) -> str:
        title = params.get("title", "").strip()
        if kind == "panel" or kind not in PANELS:
            head = f"**{self._escape(title, State())}**\n\n" if title else ""
            return self._quote(head + inner)
        alert, emoji, label = PANELS[kind]
        if self.opt.gitlab_alerts:
            first = f"[!{alert}]" + (f" {title}" if title else "")
            return self._quote(first + "\n" + inner) if inner else self._quote(first)
        head = f"{emoji} **{self._escape(title or label, State())}**"
        return self._quote(head + ("\n\n" + inner if inner else ""))

    def _adf(self, tag: Tag, st: "State") -> str:
        """Confluence-Cloud-Spezialelemente (neue Panels, Entscheidungslisten)."""
        node = tag if tag.name == "ac:adf-node" else tag.find("ac:adf-node")
        if node is not None and node.get("type") == "panel":
            ptype = "info"
            attr = node.find("ac:adf-attribute", attrs={"key": "panel-type"})
            if attr is not None:
                ptype = attr.get_text(strip=True)
            content = node.find("ac:adf-content")
            inner = self._blocks(content, st) if content is not None else ""
            return self._panel(ptype if ptype in PANELS else "info", {}, inner)
        if node is not None and node.get("type") == "decision-list":
            items = []
            for item in node.find_all("ac:adf-node", attrs={"type": "decision-item"}):
                content = item.find("ac:adf-content")
                text = self._clean_inline(self._inlines(content, st), st).strip() if content else ""
                items.append(f"- ✔️ {text}")
            return "\n".join(items)
        fallback = tag.find("ac:adf-fallback")
        if fallback is not None:
            return self._blocks(fallback, st)
        self.warn("Unbekanntes Cloud-Element (ADF) übersprungen.")
        return ""

    @staticmethod
    def _html_escape(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # ------------------------------------------------------------- tables
    def _rows(self, table: Tag):
        rows = []
        for child in table.children:
            if not isinstance(child, Tag):
                continue
            if child.name == "tr":
                rows.append(child)
            elif child.name in ("thead", "tbody", "tfoot"):
                rows.extend(child.find_all("tr", recursive=False))
        return rows

    def _table_is_simple(self, rows) -> bool:
        for tr in rows:
            for cell in tr.find_all(["td", "th"], recursive=False):
                if int(cell.get("colspan", 1) or 1) > 1 or int(cell.get("rowspan", 1) or 1) > 1:
                    return False
                if cell.find(["ul", "ol", "table", "pre", "blockquote", "h1", "h2", "h3",
                              "h4", "h5", "h6", "ac:task-list"]):
                    return False
                for m in cell.find_all("ac:structured-macro"):
                    if self._macro_name(m) not in ("status", "jira", "anchor", "emoticon"):
                        return False
                if len(cell.find_all("p")) > 1:
                    return False
        return True

    def _table(self, table: Tag, st: "State") -> str:
        rows = self._rows(table)
        if not rows:
            return ""
        if self._table_is_simple(rows):
            return self._gfm_table(rows, st)
        return self._html_table(rows, st)

    def _gfm_table(self, rows, st: "State") -> str:
        cst = st.child(in_table_cell=True)
        matrix = []
        for tr in rows:
            cells = []
            for cell in tr.find_all(["td", "th"], recursive=False):
                txt = self._clean_inline(self._inlines(cell, cst), cst).strip()
                txt = txt.replace("\\\n", "<br>").replace("\n", " ")
                cells.append(txt)
            matrix.append(cells)
        width = max(len(r) for r in matrix)
        if width == 0:
            return ""
        matrix = [r + [""] * (width - len(r)) for r in matrix]
        header, body = matrix[0], matrix[1:]
        first_is_header = all(c.name == "th" for c in rows[0].find_all(["td", "th"], recursive=False))
        if not first_is_header:
            # GFM braucht eine Kopfzeile: leere Kopfzeile statt Datenverlust
            header, body = [" "] * width, matrix
        lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * width) + "|"]
        lines += ["| " + " | ".join(r) + " |" for r in body]
        return "\n".join(lines)

    def _html_table(self, rows, st: "State") -> str:
        cst = st.child(in_table_cell=False, in_table_html=True)
        out = ["<table>"]
        for tr in rows:
            out.append("<tr>")
            for cell in tr.find_all(["td", "th"], recursive=False):
                tagname = cell.name
                attrs = ""
                for a in ("colspan", "rowspan"):
                    v = cell.get(a)
                    if v and str(v).isdigit() and int(v) > 1:
                        attrs += f' {a}="{v}"'
                inner = self._blocks(cell, cst).strip()
                if inner:
                    # Leerzeilen davor/danach: GitLab rendert den Inhalt dann als Markdown
                    out.append(f"<{tagname}{attrs}>\n\n{inner}\n\n</{tagname}>")
                else:
                    out.append(f"<{tagname}{attrs}></{tagname}>")
            out.append("</tr>")
        out.append("</table>")
        return "\n".join(out)


@dataclass
class State:
    in_table_cell: bool = False   # GFM-Tabellenzelle (einzeilig!)
    in_table_html: bool = False   # Zelle einer HTML-Tabelle
    in_heading: bool = False

    def child(self, **kw) -> "State":
        d = dict(self.__dict__)
        d.update(kw)
        return State(**d)


def convert_storage(storage_xhtml: str, ctx: Optional[ConvertContext] = None) -> ConversionResult:
    return ConfluenceConverter(ctx or ConvertContext()).convert(storage_xhtml)
