"""Tests for the multi-document and scoped questions of the answer eval."""

import re
from collections import Counter
from itertools import combinations

from chat.rag_evals.communes import documents, find_numbers, load_questions, score


def test_questions_follow_the_spec():
    """The same questions on every call, as many of each type as the spec asks. A scoped
    question names its file only; the communes asked together have budgets far apart, and a
    derived result can't be mistaken for a budget. Each budget sentence names its commune."""
    corpus = documents()
    by_name = {document.name: document for document in corpus}
    questions = load_questions()

    assert questions == load_questions()
    assert Counter(q.type for q in questions) == {
        "scoped": 15,
        "precise_fact": 10,
        "list": 25,
        "derived": 10,
    }
    assert Counter(len(q.refs) for q in questions if q.type == "list") == {2: 13, 3: 12}
    for document in corpus:
        section = document.text.partition("## Mesure principale")[2]  # codespell:ignore
        assert document.commune in section.split("##")[0]
    for question in questions:
        named = [document for document in corpus if document.commune in question.text]
        needed = [by_name[ref] for ref in question.refs]
        if question.type == "scoped":
            assert (question.refs[0] in question.text, named) == (True, [])
        else:
            assert sorted(named, key=lambda d: d.name) == sorted(needed, key=lambda d: d.name)
        for first, second in combinations(needed, 2):
            assert max(first.amount, second.amount) / min(first.amount, second.amount) >= 1.1
        if question.type == "derived":
            amounts = sorted((d.amount for d in needed), reverse=True)
            assert question.expected in (amounts[0] - amounts[1], sum(amounts))
            assert all(abs(question.expected - d.amount) > d.amount / 100 for d in corpus)
        else:
            assert question.expected is None

    phrasings = Counter()
    for question in questions:
        text = question.text
        for name in [d.commune for d in corpus] + [d.name for d in corpus]:
            text = text.replace(name, "X")
        phrasings[question.type, re.sub(r"(X, )*X et X", "X", text)] += 1
    assert Counter(kind for kind, _ in phrasings) == dict.fromkeys(
        ("scoped", "precise_fact", "list"), 3
    ) | {"derived": 4}


def _millions(amount: int) -> str:
    """The amount as an agent may round it, e.g. "2,44 M€"."""
    return f"{amount / 1_000_000:.2f} M€".replace(".", ",")


def test_find_numbers_reads_plain_and_rounded_amounts():
    """Amounts are read whatever their separators, and in millions, with their sign."""
    texts = {
        "2 437 512 €": 2_437_512,
        "2.437.512": 2_437_512,
        "2 437 512,00 €": 2_437_512,
        "2,4 M€": 2_400_000,
        "2,44 millions d'euros": 2_440_000,
        "12 345 678 euros": 12_345_678,
        "345 678 €": 345_678,
        "-2,44 M€": -2_440_000,
        "−2 437 512 €": -2_437_512,
    }
    for text, value in texts.items():
        assert [round(number) for _, number in find_numbers(text)] == [value], text
    assert find_numbers("Bralvec : 2,4 M€") == [(10, 2_400_000)]


def test_score_each_question_type():
    """Each type is scored on its own checks, with rounded amounts within 1%."""
    budgets = {document.name: document for document in documents()}
    first = {}
    for question in load_questions():
        first.setdefault(question.type, question)
    scoped, precise, listed, derived = (
        first[kind] for kind in ("scoped", "precise_fact", "list", "derived")
    )
    (ref,) = scoped.refs
    other = next(name for name in budgets if name != ref)
    answer = f"Le budget est de {_millions(budgets[ref].amount)}."
    assert score(scoped, answer, {ref}, []) == {
        "right_document": True,
        "correct": True,
        "no_foreign": True,
    }
    foreign = f"{answer} {budgets[other].commune} : {budgets[other].amount} €"
    scores = score(scoped, foreign, set(), [])
    assert (scores["right_document"], scores["no_foreign"]) == (False, False)

    (ref,) = precise.refs
    answer = f"{budgets[ref].amount} euros"
    assert score(precise, answer, set(), [(other, "texte")]) == {"found": False, "correct": True}

    first_ref, second_ref = listed.refs[:2]
    swapped = (
        f"{budgets[first_ref].commune} : {_millions(budgets[second_ref].amount)}, "
        f"{budgets[second_ref].commune} : {_millions(budgets[first_ref].amount)}"
    )
    passages = [(ref, budgets[ref].text) for ref in listed.refs]
    assert score(listed, swapped, set(), passages) == {"all_found": True, "all_attributed": False}
    # A budget given to a commune that was not asked about is not its document's.
    unasked = next(d for name, d in budgets.items() if name not in listed.refs)
    misattributed = (
        f"{budgets[first_ref].commune} : inconnu. "
        f"{unasked.commune} : {_millions(budgets[first_ref].amount)}. "
    ) + ". ".join(
        f"{budgets[ref].commune} : {_millions(budgets[ref].amount)}" for ref in listed.refs[1:]
    )
    assert not score(listed, misattributed, set(), passages)["all_attributed"]

    ingredients = " ; ".join(f"{budgets[ref].amount} €" for ref in derived.refs)
    wrong_maths = f"{ingredients}, soit {round(derived.expected * 1.05)} €"
    assert score(derived, wrong_maths, set(), []) == {"result": False, "ingredients": True}
    passages = [(ref, budgets[ref].text) for ref in derived.refs]
    assert score(derived, f"{derived.expected} €", set(), passages) == {
        "result": True,
        "ingredients": True,
    }
