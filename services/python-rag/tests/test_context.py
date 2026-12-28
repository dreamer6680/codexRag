from app.context import ContextBuilder
from app.models import Citation


def citation(text: str) -> Citation:
    return Citation(
        document_id="doc-1",
        document_name="demo",
        version=1,
        excerpt=text,
        confidence=0.9,
    )


def test_context_deduplicates_and_obeys_budget():
    context, selected = ContextBuilder(max_chars=22).build(
        [citation("same text"), citation("same   text"), citation("another long text")]
    )

    assert context.startswith("[1] same text")
    assert len(context) <= 22
    assert len(selected) == 2


def test_context_keeps_identical_excerpt_from_distinct_documents_or_pages():
    c1 = Citation(document_id="doc-1", document_name="a.pdf", version=1, page=1, excerpt="同意", confidence=0.9)
    c2 = Citation(document_id="doc-2", document_name="b.pdf", version=1, page=1, excerpt="同意", confidence=0.9)

    context, selected = ContextBuilder(max_chars=100).build([c1, c2])

    assert context == "[1] 同意\n\n[2] 同意"
    assert selected == [c1, c2]
