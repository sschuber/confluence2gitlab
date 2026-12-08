from c2g.preview import gitlab_anchor, render_body, render_document


def test_alert_with_title_and_body():
    html = render_body("> [!warning] Vorsicht\n> Text **fett**\n")
    assert '<div class="alert alert-warning">' in html
    assert "Vorsicht</p>" in html and "<strong>fett</strong>" in html
    assert "blockquote" not in html


def test_alert_title_only_line_and_plain_quote():
    assert 'alert-tip' in render_body("> [!tip]\n> nur Text\n")
    assert "<blockquote>" in render_body("> normales Zitat\n")


def test_toc_and_gitlab_anchors():
    html = render_body("[[_TOC_]]\n\n# Über uns!\n\n## A\n\n## A\n")
    assert '<div class="toc">' in html and 'href="#über-uns"' in html
    assert 'id="a"' in html and 'id="a-1"' in html
    assert gitlab_anchor("Was ist  neu? (v2)") == "was-ist-neu-v2"


def test_gfm_features():
    html = render_body("| a | b |\n|---|---|\n| 1 | 2 |\n\n~~weg~~\n\n- [x] fertig\n\n"
                       "![bild](uploads/x.png){width=300}\n")
    assert "<table>" in html and "<s>weg</s>" in html
    assert 'type="checkbox"' in html and 'checked' in html
    assert 'width="300"' in html and 'src="uploads/x.png"' in html


def test_code_highlight_and_mermaid():
    html = render_body("```python\nprint(1)\n```\n\n```mermaid\ngraph TD; A-->B\n```\n")
    assert '<pre class="code">' in html and "span style" in html
    assert '<pre class="mermaid">graph TD; A--&gt;B' in html


def test_html_table_with_markdown_inside():
    html = render_body("<table>\n<tr>\n<td>\n\n- x\n\n</td>\n</tr>\n</table>\n")
    assert "<li>x</li>" in html


def test_document_variants():
    md = "Status: 🟢 **OK**\n\n```mermaid\ngraph TD; A-->B\n```\n"
    inapp = render_document(md, dark=True)
    browser = render_document(md, for_browser=True)
    assert "🟢" not in inapp and "●" in inapp          # Tk-taugliche Ersatzdarstellung
    assert "🟢" in browser and "mermaid.esm.min.mjs" in browser
    assert "mermaid" not in render_document("text", for_browser=True).split("<body>")[1]
