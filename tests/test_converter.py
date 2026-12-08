from pathlib import Path

from c2g.confluence import decode_tiny_link, guess_base_url, parse_page_input
from c2g.converter import ConvertContext, ConvertOptions, convert_storage

SAMPLE = (Path(__file__).parent / "sample_storage.xml").read_text(encoding="utf-8")


def conv(xhtml, **opt):
    return convert_storage(xhtml, ConvertContext(options=ConvertOptions(**opt)))


def test_basic_inline():
    md = conv("<p>a <strong>b</strong> <em>c</em> <code>d</code></p>").markdown
    assert md == "a **b** *c* `d`\n"


def test_code_macro_preserved_exactly():
    code = 'x = "a  b"\n\n\n    eingerückt\n```inner```'
    xhtml = ('<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">python'
             f'</ac:parameter><ac:plain-text-body><![CDATA[{code}]]></ac:plain-text-body></ac:structured-macro>')
    md = conv(xhtml).markdown
    assert md.startswith("````python\n")
    assert code in md


def test_code_in_list_is_indented():
    xhtml = ('<ul><li><p>a</p><ac:structured-macro ac:name="code"><ac:plain-text-body>'
             '<![CDATA[l1\n\nl2]]></ac:plain-text-body></ac:structured-macro></li></ul>')
    md = conv(xhtml).markdown
    assert "  ```\n  l1\n\n  l2\n  ```" in md


def test_alerts_and_fallback():
    x = '<ac:structured-macro ac:name="warning"><ac:rich-text-body><p>Vorsicht</p></ac:rich-text-body></ac:structured-macro>'
    assert conv(x).markdown == "> [!caution]\n> Vorsicht\n"
    assert conv(x, gitlab_alerts=False).markdown.startswith("> ⚠️ **Achtung**")


def test_complex_table_becomes_html():
    x = '<table><tr><td colspan="2"><ul><li>a</li></ul></td></tr></table>'
    md = conv(x).markdown
    assert '<td colspan="2">\n\n- a\n\n</td>' in md


def test_simple_table_pipe_escaped():
    x = "<table><tr><th>A</th><th>B</th></tr><tr><td>x|y</td><td>z</td></tr></table>"
    md = conv(x).markdown
    assert "| x\\|y | z |" in md


def test_unknown_macro_warns():
    r = conv('<ac:structured-macro ac:name="weird"/>')
    assert "weird" in r.markdown and r.warnings


def test_escaping():
    md = conv("<p># nein</p><p>- nein</p><p>a*b_c [x]</p>").markdown
    assert "\\# nein" in md and "\\- nein" in md and "a\\*b_c \\[x\\]" in md


def test_task_list_nesting():
    md = conv(SAMPLE).markdown
    assert "- [ ] Offen\n  - [ ] Sub" in md


def test_full_sample_no_placeholders():
    r = conv(SAMPLE)
    assert "\x00" not in r.markdown
    assert "[[_TOC_]]" in r.markdown
    assert any(a.filename == "logo.png" and a.page_title == "Logos" for a in r.attachments)


def test_url_parsing():
    assert parse_page_input("https://x.atlassian.net/wiki/spaces/DEV/pages/98765/Titel").page_id == "98765"
    assert parse_page_input("https://c.firma.de/pages/viewpage.action?pageId=4711").page_id == "4711"
    r = parse_page_input("https://c.firma.de/display/OPS/Mein+Runbook")
    assert (r.space_key, r.title) == ("OPS", "Mein Runbook")
    assert parse_page_input("12345").page_id == "12345"
    assert guess_base_url("https://c.firma.de/confluence/display/OPS/X") == "https://c.firma.de/confluence"
    assert guess_base_url("https://x.atlassian.net/wiki/spaces/A/pages/1") == "https://x.atlassian.net/wiki"


def test_tiny_link_roundtrip():
    import base64
    for pid in (1, 65538, 123456789, 2949121):
        enc = base64.b64encode(pid.to_bytes(8, "little")).decode().rstrip("=").rstrip("A")
        enc = enc.replace("/", "-").replace("+", "_")
        assert decode_tiny_link(enc) == str(pid)
