from rca.index.chunking import MAX_TOKENS, chunk_markdown


def test_sections_start_at_headings_and_carry_a_breadcrumb() -> None:
    markdown = "Intro text.\n\n## Rules\n\nRule one.\n\n### Limits\n\nThree a day.\n\n## History\n\nFirst version."
    chunks = chunk_markdown(markdown, "Business rules", ("FreebyZone", "Product"))
    assert [c.heading for c in chunks] == ["Business rules", "Rules", "Rules › Limits", "History"]
    assert chunks[2].text == "FreebyZone › Product › Business rules › Rules › Limits\n\nThree a day."
    assert [c.ordinal for c in chunks] == [0, 1, 2, 3]


def test_a_heading_without_text_makes_no_chunk() -> None:
    chunks = chunk_markdown("## Empty\n\n## Full\n\nText.", "Page")
    assert [c.heading for c in chunks] == ["Full"]


def test_same_text_gives_the_same_hash() -> None:
    first, again, changed = (chunk_markdown(f"## A\n\n{body}", "Page")[0] for body in ("Same.", "Same.", "Changed."))
    assert first.content_hash == again.content_hash != changed.content_hash


def test_long_sections_are_split_under_the_limit() -> None:
    markdown = "## Long\n\n" + "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(40))
    chunks = chunk_markdown(markdown, "Page")
    assert len(chunks) > 1
    assert all(c.tokens <= MAX_TOKENS and c.heading == "Long" for c in chunks)


def test_a_big_table_is_split_with_its_header_repeated() -> None:
    rows = "\n".join(f"| BR-{i:02} | rule text {'x' * 80} |" for i in range(60))
    chunks = chunk_markdown(f"## Rules\n\n| ID | Rule |\n| --- | --- |\n{rows}", "Page")
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.split("\n\n", 1)[1].startswith("| ID | Rule |\n| --- | --- |\n| BR-")
        assert chunk.tokens <= MAX_TOKENS


def test_a_code_block_with_blank_lines_stays_whole() -> None:
    chunks = chunk_markdown("## SQL\n\n```sql\nSELECT 1;\n\nSELECT 2;\n```", "Page")
    assert len(chunks) == 1
    assert chunks[0].text.endswith("```sql\nSELECT 1;\n\nSELECT 2;\n```")


def test_a_big_code_block_keeps_its_fences_when_split() -> None:
    code = "\n".join(f"print('line {i} {'y' * 60}')" for i in range(120))
    chunks = chunk_markdown(f"## Script\n\n```python\n{code}\n```", "Page")
    assert len(chunks) > 1
    for chunk in chunks:
        body = chunk.text.split("\n\n", 1)[1]
        assert body.startswith("```python\n") and body.endswith("\n```")
        assert chunk.tokens <= MAX_TOKENS
