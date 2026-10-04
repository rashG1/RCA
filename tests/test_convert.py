from rca.connectors.confluence.convert import storage_to_markdown


def test_headings_paragraphs_and_inline_formatting() -> None:
    storage = "<h1>Title</h1><p>Some <strong>bold</strong> and <code>code</code> text.</p><h2>Next</h2>"
    assert storage_to_markdown(storage) == "# Title\n\nSome **bold** and `code` text.\n\n## Next\n"


def test_code_macro_keeps_its_language_and_blank_lines() -> None:
    storage = (
        '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">sql</ac:parameter>'
        "<ac:plain-text-body><![CDATA[SELECT *\n\nFROM claims;]]></ac:plain-text-body></ac:structured-macro>"
    )
    assert storage_to_markdown(storage) == "```sql\nSELECT *\n\nFROM claims;\n```\n"


def test_table_becomes_a_markdown_table() -> None:
    storage = (
        "<table><tbody><tr><th>ID</th><th>Value</th></tr><tr><td>BR-01</td><td><p>3 | max</p></td></tr></tbody></table>"
    )
    assert storage_to_markdown(storage) == "| ID | Value |\n| --- | --- |\n| BR-01 | 3 \\| max |\n"


def test_nested_lists() -> None:
    storage = "<ul><li>One<ul><li>Inner</li></ul></li><li>Two</li></ul><ol><li>First</li><li>Second</li></ol>"
    assert storage_to_markdown(storage) == "- One\n  - Inner\n- Two\n\n1. First\n2. Second\n"


def test_panel_becomes_a_labelled_quote() -> None:
    storage = (
        '<ac:structured-macro ac:name="warning"><ac:rich-text-body><p>Never paste secrets.</p>'
        "</ac:rich-text-body></ac:structured-macro>"
    )
    assert storage_to_markdown(storage) == "> **Warning:**\n>\n> Never paste secrets.\n"


def test_links_mentions_status_and_tasks() -> None:
    storage = (
        '<p>See <ac:link><ri:page ri:content-title="Business rules" /></ac:link> and '
        '<ac:link><ri:page ri:content-title="REST API" /><ac:plain-text-link-body><![CDATA[the API]]>'
        "</ac:plain-text-link-body></ac:link>, ask "
        '<ac:link><ri:user ri:account-id="42" /></ac:link>. '
        '<ac:structured-macro ac:name="status"><ac:parameter ac:name="title">LIVE</ac:parameter>'
        "</ac:structured-macro></p>"
        "<ac:task-list><ac:task><ac:task-status>complete</ac:task-status><ac:task-body>Done</ac:task-body></ac:task>"
        "<ac:task><ac:task-status>incomplete</ac:task-status><ac:task-body>Todo</ac:task-body></ac:task></ac:task-list>"
    )
    assert (
        storage_to_markdown(storage) == "See Business rules and the API, ask @user. [LIVE]\n\n- [x] Done\n- [ ] Todo\n"
    )


def test_navigation_macros_are_dropped_and_html_entities_decoded() -> None:
    storage = (
        '<ac:structured-macro ac:name="toc" /><p>Caf&eacute;&nbsp;menu &amp; more</p>'
        '<ac:structured-macro ac:name="children" />'
    )
    assert storage_to_markdown(storage) == "Café menu & more\n"


def test_unknown_macro_keeps_its_text() -> None:
    storage = (
        '<ac:structured-macro ac:name="fancy-box"><ac:rich-text-body><p>Inside</p></ac:rich-text-body>'
        "</ac:structured-macro>"
    )
    assert storage_to_markdown(storage) == "Inside\n"


def test_malformed_storage_keeps_the_words() -> None:
    assert storage_to_markdown("<p>Unclosed <b>tag</p>") == "Unclosed tag\n"
