"""Tests for centralized terminology_lexicon.py bag-of-words and query expansion."""

from app.agents.terminology_lexicon import expand_query_with_lexicon, get_terminology_lexicon


def test_lexicon_entries_have_benign_alternatives() -> None:
    lexicon = get_terminology_lexicon()
    assert len(lexicon) >= 15
    for term, entry in lexicon.items():
        assert entry.term == term
        assert len(entry.possible_meanings) >= 1
        assert len(entry.benign_alternatives) >= 1


def test_query_expansion_adds_related_bag_of_words() -> None:
    expanded = expand_query_with_lexicon("payment for drug delivery")
    assert "rate" in expanded or "cash" in expanded
    assert "packet" in expanded or "drop" in expanded or "maal" in expanded

    unchanged = expand_query_with_lexicon("completely unrelated sentence")
    assert unchanged == "completely unrelated sentence"
