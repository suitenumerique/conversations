"""Tests for scoring the expected spans of a question on the chunks the agent got."""

import pytest

from chat.rag_evals.agent_run import Search
from chat.rag_evals.dataset import Question, Source
from chat.rag_evals.spans import load_spans, span_scores

PARSED = """# Bulletin n°3

## Sommaire

Quelle est la durée de validité du bulletin ?

## Quelle est la durée de validité du bulletin ?

La loi ne prévoit pas de durée de validité pour l'extrait de casier judiciaire.
L'organisme qui vous le demande précise l'ancienneté souhaitée.

Il est gratuit.
"""


def _search(*chunks, document="b3.md"):
    """A search that returned the (content, score) `chunks` of `document`, in rank order."""
    return Search(
        query="q",
        document_id=None,
        refs=[document] * len(chunks),
        contents=[content for content, _ in chunks],
        scores=[score for _, score in chunks],
    )


def _spans(tmp_path, **expected):
    (tmp_path / "b3.md.md").write_text(PARSED)
    questions = [
        Question(name, "?", sources=(Source("b3.md", (span,)),)) for name, span in expected.items()
    ]
    return load_spans(questions, tmp_path)


def test_a_span_is_scored_on_the_chunks_that_hold_it(tmp_path):
    """span_recall@k is the share of the span in the first k chunks of the first search, the
    rank and score are those of the first chunk holding most of it. Words repeated
    elsewhere in the document (the table of contents) prove nothing. A word cut by the PDF
    layout still matches, and a span shorter than the 5-word runs is one run."""
    spans = _spans(
        tmp_path,
        validity="Quelle est la durée de validité du bulletin ? La loi ne prévoit pas de durée "
        "de validité pour l'extrait de casier judiciaire.",
        price="Il est gratuit.",
    )
    off_topic = ("## Sommaire\n\nQuelle est la durée de validité du bulletin ?", 0.9)
    answer = ("La loi ne prévoit pas de durée de vali-\ndité pour l'extrait de casier", 0.7)

    scores = span_scores(spans["validity"], [_search(off_topic, answer), _search()])

    assert scores == {
        "parsed": 1.0,
        "span_recall@1": 0.0,
        "span_recall@4": pytest.approx(2 / 3),
        "span_recall": pytest.approx(2 / 3),
        "span_mrr": 0.5,
        "relevant_score": 0.7,
        "irrelevant_score": 0.9,
    }
    found_later = span_scores(
        spans["price"], [_search(off_topic), _search(("Il est gratuit.", 0.5))]
    )
    assert (found_later["span_recall@4"], found_later["span_recall"]) == (0.0, 1.0)
    assert "relevant_score" not in found_later


def test_a_span_missing_from_the_parsed_document_is_only_scored_parsed(tmp_path):
    """A span the parser lost, or that is not quoted from the document, has nothing to
    look for in the chunks. Without a search, the search settings were not tried: it is
    not a retrieval miss either."""
    spans = _spans(
        tmp_path,
        lost="Le bulletin est délivré par le service du casier judiciaire national à Nantes.",
        price="Il est gratuit.",
    )

    assert span_scores(spans["lost"], [_search(("Il est gratuit.", 0.5))]) == {"parsed": 0.0}
    assert span_scores(spans["price"], []) == {"parsed": 1.0}


def test_a_span_is_also_scored_on_every_chunk_a_search_returns(tmp_path, settings):
    """With more than 4 chunks per search, span_recall@n scores them all."""
    settings.RAG_SEARCH_RESULTS_COUNT = 5
    spans = _spans(tmp_path, price="Il est gratuit.")
    off_topic = ("## Sommaire", 0.9)

    scores = span_scores(spans["price"], [_search(*[off_topic] * 4, ("Il est gratuit.", 0.5))])

    assert (scores["span_recall@4"], scores["span_recall@5"]) == (0.0, 1.0)


def test_a_long_span_is_held_by_the_chunks_it_is_cut_into(tmp_path):
    """A span longer than two chunks has less than half of it in each: a chunk made
    mostly of the span still holds it."""
    span = (
        "Les sauvegardes doivent être chiffrées, testées chaque mois, conservées hors ligne "
        "sur un support distinct et restaurées régulièrement afin de vérifier leur intégrité "
        "complète."
    )
    (tmp_path / "guide.md.md").write_text(f"# Sauvegarde\n\n{span}\n")
    question = Question("backup", "?", sources=(Source("guide.md", (span,)),))
    off_topic = ("Il faut aussi nommer un responsable de la sécurité.", 0.9)
    cut = [
        ("Les sauvegardes doivent être chiffrées, testées chaque mois,", 0.7),
        ("conservées hors ligne sur un support distinct et", 0.6),
        ("restaurées régulièrement afin de vérifier leur intégrité complète.", 0.5),
    ]

    search = _search(off_topic, *cut, document="guide.md")
    scores = span_scores(load_spans([question], tmp_path)["backup"], [search])

    assert scores["span_recall@4"] == pytest.approx(0.6)
    assert (scores["span_mrr"], scores["relevant_score"]) == (0.5, 0.7)


def test_a_span_matches_through_links_and_wrapped_hyphens(tmp_path):
    """A quote is the visible text: a link destination is not part of it, a hyphen
    reads the same whether the parser wrapped the line there or not, and "œ" as "oe"."""
    (tmp_path / "doc.md.md").write_text(
        "Le [service](https://exemple.fr) est gratuit pour le certificat de non-\ngage en ligne, "
        "sa mise en œuvre est simple."
    )
    span = (
        "Le service est gratuit pour le certificat de non-gage en ligne, sa mise en oeuvre "
        "est simple."
    )
    question = Question("q", "?", sources=(Source("doc.md", (span,)),))

    assert load_spans([question], tmp_path)["q"].parsed == 1.0


def test_several_spans_are_all_needed(tmp_path):
    """The recall is the share of all the spans' words found, a chunk holding any one of
    them is relevant, and a span the parser lost leaves only parsed, so that the other
    span alone does not score full recall."""
    (tmp_path / "b3.md.md").write_text(PARSED)
    validity = "La loi ne prévoit pas de durée de validité pour l'extrait de casier judiciaire."
    lost = "Le bulletin est délivré par le service du casier judiciaire national à Nantes."
    question = Question("q", "?", sources=(Source("b3.md", (validity, "Il est gratuit.")),))
    both = load_spans(
        [question, Question("lost", "?", sources=(Source("b3.md", (validity, lost)),))], tmp_path
    )
    off_topic = ("## Sommaire", 0.9)

    scores = span_scores(both["q"], [_search(off_topic, ("Il est gratuit.", 0.5))])

    # The validity span (15 words) has 11 runs of 5 words, the price span 1 run of 3.
    assert scores["span_recall"] == pytest.approx(1 / 12)
    assert (scores["span_mrr"], scores["relevant_score"]) == (0.5, 0.5)
    assert span_scores(both["lost"], [_search((validity, 0.5))]) == {"parsed": 0.0}


def test_a_span_only_counts_in_a_chunk_of_its_own_document(tmp_path):
    """The same sentence in another document is not the expected one, and the spans of all
    the sources are pooled. When a needed document has no spans, its chunks may be relevant:
    nothing is ranked or called irrelevant."""
    for name in ("a.md", "b.md", "c.md"):
        (tmp_path / f"{name}.md").write_text("Il est gratuit.")
    span = ("Il est gratuit.",)
    sources = (Source("a.md", span), Source("b.md", span))
    questions = [
        Question("q", "?", sources=sources),
        Question("no spans in c", "?", sources=(*sources, Source("c.md"))),
    ]
    expected = load_spans(questions, tmp_path)
    chunk = ("Il est gratuit.", 0.5)

    one = span_scores(expected["q"], [_search(chunk, document="a.md")])
    other = span_scores(expected["q"], [_search(chunk, document="c.md")])
    needed = span_scores(expected["no spans in c"], [_search(chunk, document="c.md")])

    assert (one["span_recall"], one["span_mrr"]) == (0.5, 1.0)
    assert (other["span_recall"], other["span_mrr"], other["irrelevant_score"]) == (0.0, 0.0, 0.5)
    assert needed["span_recall"] == 0.0
    assert not {"span_mrr", "irrelevant_score"} & needed.keys()
