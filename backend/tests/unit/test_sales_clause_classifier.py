from __future__ import annotations

import pytest

from app.agents.sales_agent.extraction import (
    Clause,
    _quoted_spans,
    _range_overlaps,
    classify_clauses,
)


def test_clause_is_frozen_dataclass_with_explicit_fields() -> None:
    clause = Clause(
        text="I work at Example Tech.",
        start=0,
        end=23,
        sentence_index=0,
        clause_index=0,
        quoted=False,
        conditional=False,
        negated=False,
        first_person=True,
        question=False,
    )
    query = "I work at Example Tech."
    assert clause.text == "I work at Example Tech."
    assert clause.start == 0
    # The end offset covers the complete text span, including the period.
    assert clause.end == 23
    assert clause.end == len(clause.text)
    assert query[clause.start : clause.end] == clause.text
    assert clause.sentence_index == 0
    assert clause.clause_index == 0
    assert clause.quoted is False
    assert clause.conditional is False
    assert clause.negated is False
    assert clause.first_person is True
    assert clause.question is False
    with pytest.raises(AttributeError):
        clause.text = "changed"  # type: ignore[assignment]


def test_clause_offsets_round_trip_into_original_text() -> None:
    query = "If I have time, I work at Example Tech. Do you need a supplier?"
    for clause in classify_clauses(query):
        assert clause.start < clause.end
        assert query[clause.start : clause.end] == clause.text


def test_clause_offsets_round_trip_with_unicode_and_punctuation() -> None:
    query = "Dr. Smith works at Example Tech… I work at Acme。The price is 3.14."
    for clause in classify_clauses(query):
        assert clause.start < clause.end
        assert query[clause.start : clause.end] == clause.text


def test_clause_index_resets_per_sentence() -> None:
    query = "I work at Example Tech. If I can, I need a supplier."
    clauses = classify_clauses(query)
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[1].sentence_index == 1
    assert clauses[1].clause_index == 0


def test_empty_query_returns_no_clauses() -> None:
    assert classify_clauses("") == []


def test_whitespace_query_yields_single_inert_clause() -> None:
    clauses = classify_clauses("   ")
    assert len(clauses) == 1
    clause = clauses[0]
    assert clause.text == "   "
    assert clause.conditional is False
    assert clause.negated is False
    assert clause.first_person is False
    assert clause.question is False


def test_conditional_scope_survives_semicolon() -> None:
    query = "If circumstances allow; I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert clauses[0].text == "If circumstances allow"
    assert clauses[0].conditional is True
    assert clauses[1].text == " I work at Example Tech."
    assert clauses[1].conditional is True


def test_conditional_scope_survives_comma() -> None:
    query = "If I have time, I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 1
    assert "," in clauses[0].text
    assert clauses[0].conditional is True


def test_negation_survives_comma_in_complement_construction() -> None:
    query = "I do not think, after many discussions, that I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 1
    assert clauses[0].negated is True


def test_quoted_assertion_receives_quoted_classification() -> None:
    query = 'The example "I work at Example Tech" is hypothetical.'
    clauses = classify_clauses(query)
    assert len(clauses) == 3
    assert clauses[0].text == "The example "
    assert clauses[0].quoted is False
    assert clauses[1].text == '"I work at Example Tech"'
    assert clauses[1].quoted is True
    assert clauses[2].text == " is hypothetical."
    assert clauses[2].quoted is False
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text
    # No clause overlaps both a quoted span and an unquoted assertion.
    assert not any(
        clause.quoted and "is hypothetical" in clause.text for clause in clauses
    )


def test_quoted_conditional_marker_does_not_conditionalize_later_clause() -> None:
    query = 'The example "If I work at Example Tech" is hypothetical, I work at Acme.'
    clauses = classify_clauses(query)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    quoted = [clause for clause in clauses if clause.quoted]
    assert quoted
    assert all(clause.text.startswith('"') for clause in quoted)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_email_conditional_marker_does_not_conditionalize_company_clause() -> None:
    query = "My email is if@example.com; I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    company = [clause for clause in clauses if "Example Tech" in clause.text]
    assert company
    assert all(clause.conditional is False for clause in company)
    assert all(clause.conditional is False for clause in clauses)


def test_url_conditional_marker_does_not_conditionalize_company_clause() -> None:
    query = "Our website is https://example.com/if; I work at Example Tech."
    clauses = classify_clauses(query)
    company = [clause for clause in clauses if "Example Tech" in clause.text]
    assert company
    # The conditional marker inside the URL must not fire.
    assert all(clause.conditional is False for clause in clauses)


def test_multiple_masked_spans_do_not_introduce_conditional_markers() -> None:
    query = 'The example "If I can" and https://example.com/unless and me@x.com; I work at Acme.'
    clauses = classify_clauses(query)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.conditional is False for clause in acme)


def test_modal_request_is_not_conditional() -> None:
    query = "I work at Example Tech, I would like a supplier."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert all(clause.conditional is False for clause in clauses)


def test_conditional_opener_outside_masked_spans_activates_scope() -> None:
    query = "If circumstances allow, I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 1
    assert all(clause.conditional for clause in clauses)


def test_affirmative_assertion_is_not_conditional() -> None:
    query = "I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 1
    assert clauses[0].conditional is False
    assert clauses[0].negated is False
    assert clauses[0].first_person is True
    assert clauses[0].question is False


def test_unrelated_downstream_would_like_is_not_conditional() -> None:
    query = "I work at Example Tech and I would like a supplier."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert all(clause.conditional is False for clause in clauses)
    assert all(clause.first_person is True for clause in clauses)


def test_email_marker_words_do_not_produce_false_negation() -> None:
    query = "I work at Example Tech and my email is ann.not@example.com."
    clauses = classify_clauses(query)
    assert all(clause.negated is False for clause in clauses)


def test_url_marker_words_do_not_produce_false_negation() -> None:
    query = "I work at Example Tech, our URL is example.com/not."
    clauses = classify_clauses(query)
    assert all(clause.negated is False for clause in clauses)


def test_conditional_scope_does_not_leak_across_sentences() -> None:
    query = "I work at Example Tech. If I can, I need a supplier."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert clauses[0].sentence_index == 0
    assert clauses[0].conditional is False
    assert clauses[1].sentence_index == 1
    assert clauses[1].conditional is True


def test_negation_does_not_leak_across_clauses() -> None:
    query = "I do not work at Example Tech, I work at Acme Corp."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert clauses[0].negated is True
    assert clauses[1].negated is False


@pytest.mark.parametrize(
    "query",
    [
        "If I work at Example Tech, I may need a supplier.",
        "Unless circumstances change, I work at Example Tech.",
        "Assuming I can, I work at Example Tech.",
        "Maybe I work at Example Tech.",
        "In case I have time, I work at Example Tech.",
    ],
)
def test_existing_conditional_patterns_are_conditional(query: str) -> None:
    clauses = classify_clauses(query)
    assert any(clause.conditional for clause in clauses)


@pytest.mark.parametrize(
    "query",
    [
        "I would like a supplier.",
        "I could consider Example Tech.",
        "I may need a supplier.",
        "I should check the budget.",
    ],
)
def test_modal_without_conditional_opener_is_not_conditional(query: str) -> None:
    assert classify_clauses(query)[0].conditional is False


@pytest.mark.parametrize(
    "query",
    [
        "In the event I have time, I work at Example Tech.",
        "In the event that I have time, I work at Example Tech.",
        "In the event of sufficient time, I work at Example Tech.",
        "On the assumption that I have time, I work at Example Tech.",
        "Presuming I have time, I work at Example Tech.",
        "Provided that circumstances permit, I work at Example Tech.",
        "Were it possible, I would work at Example Tech.",
    ],
)
def test_new_conditional_patterns_are_conditional(query: str) -> None:
    clauses = classify_clauses(query)
    assert any(clause.conditional for clause in clauses)


def test_should_inversion_is_conditional() -> None:
    clauses = classify_clauses("Should circumstances permit, I work at Example Tech.")
    assert all(clause.conditional for clause in clauses)


def test_mid_sentence_should_is_not_conditional() -> None:
    assert classify_clauses("I should work at Example Tech.")[0].conditional is False


def test_conditional_scope_survives_comma_for_new_opener() -> None:
    query = "In the event I have time, I work at Example Tech."
    clauses = classify_clauses(query)
    assert any(clause.conditional for clause in clauses)


def test_conditional_scope_survives_semicolon_for_new_opener() -> None:
    query = "On the assumption that I have time; I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    assert all(clause.conditional for clause in clauses)


def test_conditional_scope_resets_between_sentences() -> None:
    query = "I work at Example Tech. In the event I have time, I work at Acme."
    clauses = classify_clauses(query)
    first = [clause for clause in clauses if clause.sentence_index == 0]
    second = [clause for clause in clauses if clause.sentence_index == 1]
    assert first
    assert second
    assert all(clause.conditional is False for clause in first)
    assert all(clause.conditional for clause in second)


def test_quoted_conditional_marker_does_not_conditionalize_new_patterns() -> None:
    query = 'The example "In the event I can" is hypothetical, I work at Acme.'
    clauses = classify_clauses(query)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.conditional is False for clause in acme)


def test_email_conditional_marker_does_not_conditionalize_new_pattern() -> None:
    query = "My email is in the event@example.com; I work at Example Tech."
    clauses = classify_clauses(query)
    company = [clause for clause in clauses if "Example Tech" in clause.text]
    assert company
    assert all(clause.conditional is False for clause in clauses)


def test_url_conditional_marker_does_not_conditionalize_new_pattern() -> None:
    query = "Our website is https://example.com/unless; I work at Example Tech."
    clauses = classify_clauses(query)
    company = [clause for clause in clauses if "Example Tech" in clause.text]
    assert company
    assert all(clause.conditional is False for clause in clauses)


def test_first_person_detection() -> None:
    assert classify_clauses("I work at Example Tech.")[0].first_person is True
    assert classify_clauses("We need a supplier.")[0].first_person is True
    assert classify_clauses("Example Tech is a vendor.")[0].first_person is False


def test_question_detection() -> None:
    assert classify_clauses("Do you work at Example Tech?")[0].question is True
    assert classify_clauses("I work at Example Tech.")[0].question is False
    query = "I work at Example Tech. Do you need a supplier?"
    clauses = classify_clauses(query)
    assert clauses[0].question is False
    assert clauses[1].question is True


@pytest.mark.parametrize(
    "query, expected_negated",
    [
        ("I do not work at Example Tech.", True),
        ("I never work at Example Tech.", True),
        ("I cannot work at Example Tech.", True),
        ("I work at Example Tech.", False),
    ],
)
def test_negation_detection(query: str, expected_negated: bool) -> None:
    assert classify_clauses(query)[0].negated is expected_negated


def test_sentence_segmentation_does_not_split_after_abbreviation_before_name() -> None:
    query = "Dr. Smith works at Example Tech. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    smith = [clause for clause in clauses if "Smith" in clause.text][0]
    assert smith.sentence_index == 0
    acme = [clause for clause in clauses if "Acme" in clause.text][0]
    assert acme.sentence_index == 1


def test_sentence_segmentation_ignores_periods_inside_url() -> None:
    query = "Visit https://www.example.com/path. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    acme = [clause for clause in clauses if "Acme" in clause.text][0]
    assert acme.sentence_index == 1


def test_sentence_segmentation_ignores_periods_inside_email() -> None:
    query = "Contact me at a.b@example.com. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    acme = [clause for clause in clauses if "Acme" in clause.text][0]
    assert acme.sentence_index == 1


def test_sentence_segmentation_splits_on_ellipsis() -> None:
    query = "I work at Example Tech… If circumstances permit, I may need a supplier."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    second = [clause for clause in clauses if clause.sentence_index == 1]
    assert second
    assert all(clause.conditional for clause in second)


def test_sentence_segmentation_splits_on_ideographic_full_stop() -> None:
    query = "I work at Example Tech。If circumstances permit, I may need a supplier."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}


@pytest.mark.parametrize("delimiter", [".", "!", "?", "…", "。"])
def test_sentence_delimiters_split_without_following_whitespace(delimiter: str) -> None:
    query = f"I work at Acme{delimiter}If I can, I need a supplier."
    clauses = classify_clauses(query)

    assert {clause.sentence_index for clause in clauses} == {0, 1}
    first = [clause for clause in clauses if clause.sentence_index == 0]
    second = [clause for clause in clauses if clause.sentence_index == 1]
    assert first and all(not clause.conditional for clause in first)
    assert second and all(clause.conditional for clause in second)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_no_space_period_preserves_abbreviations_decimals_and_email() -> None:
    cases = (
        (
            "I live in the U.S.If I can, I work at Acme.",
            "U.S.",
        ),
        (
            "We discussed etc.If I can, I work at Acme.",
            "etc.",
        ),
        (
            "The price is 3.14.I need a supplier.",
            "3.14.",
        ),
        (
            "My email is alice@example.com.I work at Acme.",
            "alice@example.com.",
        ),
    )
    for query, first_sentence_content in cases:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0, 1}, query
        first = [clause for clause in clauses if clause.sentence_index == 0]
        second = [clause for clause in clauses if clause.sentence_index == 1]
        assert first and any(first_sentence_content in clause.text for clause in first)
        assert second
        assert all(not clause.conditional for clause in first)
        assert all(clause.conditional for clause in second) if "If I can" in query else all(
            not clause.conditional for clause in second
        )
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text


def test_sentence_segmentation_splits_after_decimal_not_inside_it() -> None:
    query = "The price is 3.14. I need a supplier."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    decimal = [clause for clause in clauses if "3.14" in clause.text][0]
    assert decimal.sentence_index == 0


def test_clause_and_sentence_indices_after_unicode_boundaries() -> None:
    query = "I work at Example Tech… If circumstances permit, I may need a supplier."
    clauses = classify_clauses(query)
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[1].sentence_index == 1
    assert clauses[1].clause_index == 0

    query = "I work at Example Tech。If circumstances permit, I may need a supplier."
    clauses = classify_clauses(query)
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[1].sentence_index == 1
    assert clauses[1].clause_index == 0


def test_quoted_marker_in_one_query_does_not_influence_another_query() -> None:
    classify_clauses('The example "If I work at Example Tech" is hypothetical.')
    later = classify_clauses("I work at Acme.")
    assert all(clause.conditional is False for clause in later)


def test_email_and_url_markers_in_one_query_do_not_influence_another_query() -> None:
    classify_clauses("My email is if@example.com; I work at Example Tech.")
    classify_clauses("Our website is https://example.com/if; I work at Example Tech.")
    later = classify_clauses("I work at Acme.")
    assert all(clause.conditional is False for clause in later)


def test_classifier_is_stateless() -> None:
    query = "I work at Example Tech. If I can, I need a supplier."
    first = classify_clauses(query)
    second = classify_clauses(query)
    assert first == second
    unrelated = classify_clauses("I work at Acme.")
    assert unrelated[0].conditional is False


def test_quote_aware_case_a_internal_period_does_not_split_sentence() -> None:
    query = 'The quote is "I work at Example Tech. If I can, I need help." I work at Acme.'
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    quoted = [clause for clause in clauses if clause.quoted]
    assert quoted
    assert all("Example Tech" in clause.text for clause in quoted)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quote_aware_case_b_semicolon_inside_quote_does_not_split() -> None:
    query = 'The quote is \u201cA; If I can, C.\u201d I work at Acme.'
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    quoted = [clause for clause in clauses if clause.quoted]
    assert quoted
    assert all("A; If I can, C." in clause.text for clause in quoted)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quote_aware_nested_quotations_isolate_unquoted_assertion() -> None:
    query = 'She said "He told me \'I work at Example Tech.\'" I work at Acme.'
    clauses = classify_clauses(query)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    # No clause overlaps both a quoted span and an unquoted assertion.
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quote_aware_escaped_quotes_do_not_open_spans() -> None:
    query = r'The quote is \"I work at Example Tech. If I can.\" I work at Acme.'
    clauses = classify_clauses(query)
    assert all(clause.quoted is False for clause in clauses)
    # Escaped quotes do not create spans, so the unquoted "If" opener is real.
    assert any(clause.conditional for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quote_aware_quoted_text_with_multiple_commas_and_semicolons() -> None:
    query = 'The quote is "A, B; C, D." I work at Acme.'
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    quoted = [clause for clause in clauses if clause.quoted]
    assert quoted
    assert all("A, B; C, D." in clause.text for clause in quoted)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_case_a_company_suffix_continuation() -> None:
    query = "Acme Inc. supplies us. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    first = [clause for clause in clauses if clause.sentence_index == 0]
    assert all("Inc." in clause.text for clause in first)
    assert all("supplies us" in clause.text for clause in first)
    acme = [clause for clause in clauses if clause.sentence_index == 1]
    assert acme
    assert all("I work at Acme" in clause.text for clause in acme)


def test_abbreviation_case_b_abbreviation_ends_sentence() -> None:
    query = "We discussed etc. If I can, I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    first = [clause for clause in clauses if clause.sentence_index == 0]
    assert first
    assert all(clause.conditional is False for clause in first)
    second = [clause for clause in clauses if clause.sentence_index == 1]
    assert second
    assert all(clause.conditional is True for clause in second)


def test_abbreviation_sentence_endings() -> None:
    for query in [
        "We discussed etc. I work at Acme.",
        "I spoke with Dr. Smith. I work at Acme.",
        "Visit the U.S. office. I work at Acme.",
    ]:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0, 1}
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text


def test_abbreviation_multiple_in_one_sentence() -> None:
    # Titles stay inline; a company suffix before an uppercase word ends the
    # sentence (preserving postposed-correction detection).
    query = "Dr. Smith and Mr. Jones work at Acme Inc. I work there."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_company_suffix_followed_by_continuation() -> None:
    for query in [
        "Acme Corp. is hiring. I work at Acme.",
        "Acme Ltd. sent an offer. I work at Acme.",
        "Acme LLC. is nearby. I work at Acme.",
    ]:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0, 1}
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text


def test_url_ending_semicolon_creates_two_clauses() -> None:
    query = "Our website is https://example.com/if; I work at Example Tech."
    clauses = classify_clauses(query)
    assert len(clauses) == 2
    first, second = clauses
    assert "https://example.com/if" in first.text
    assert ";" not in first.text
    assert "I work at Example Tech" in second.text
    assert first.quoted is False
    assert second.quoted is False
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_ending_semicolon_after_www_and_bare_domain() -> None:
    for query in [
        "Visit www.example.com/if; I work at Acme.",
        "See example.com/if; I work at Acme.",
    ]:
        clauses = classify_clauses(query)
        assert len(clauses) == 2, query
        assert ";" not in clauses[0].text, query
        assert "I work at Acme" in clauses[1].text, query
        assert all(clause.conditional is False for clause in clauses), query
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text, query


def test_no_clause_mixes_quoted_span_and_unquoted_assertion() -> None:
    query = 'The quote is "I work at Example Tech. If I can, I need help." I work at Acme.'
    quoted_spans = _quoted_spans(query)
    clauses = classify_clauses(query)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text
        assert clause.quoted == _range_overlaps(
            clause.start, clause.end, quoted_spans
        )
    # The unquoted Acme assertion is its own clause, not merged with the quote.
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)


def test_unquoted_assertion_after_quoted_receives_own_classification() -> None:
    query = 'The example "If I work at Example Tech" is hypothetical, I work at Acme.'
    clauses = classify_clauses(query)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    assert all(clause.first_person is True for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_conditional_scope_does_not_leak_from_quoted_text() -> None:
    query = 'The quote is "If I work at Example Tech" I work at Acme.'
    clauses = classify_clauses(query)
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_conditional_scope_does_not_leak_from_masked_url() -> None:
    query = "Our website is https://example.com/if; I work at Example Tech."
    clauses = classify_clauses(query)
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_unicode_punctuation_preserves_offsets() -> None:
    query = "I work at Example Tech… If circumstances permit, I may need a supplier。"
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quoted_case_a_exact_counts() -> None:
    query = 'The quote is "I work at Example Tech. If I can, I need help." I work at Acme.'
    clauses = classify_clauses(query)
    # Exact sentence count: the internal period stays inside the quote.
    assert {clause.sentence_index for clause in clauses} == {0}
    # Exact clause count: lead-in, quoted segment, unquoted assertion.
    assert len(clauses) == 3
    assert clauses[0].text == "The quote is "
    assert clauses[0].quoted is False
    assert clauses[1].text == '"I work at Example Tech. If I can, I need help."'
    assert clauses[1].quoted is True
    assert clauses[2].text == " I work at Acme."
    assert clauses[2].quoted is False
    assert clauses[2].conditional is False
    # Internal quote punctuation creates no sentence or clause boundary.
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quoted_case_b_exact_counts() -> None:
    query = 'The quote is \u201cA; If I can, C.\u201d I work at Acme.'
    clauses = classify_clauses(query)
    # Exact sentence count: the semicolon stays inside the curly quote.
    assert {clause.sentence_index for clause in clauses} == {0}
    # Exact clause count: lead-in, quoted segment, unquoted assertion.
    assert len(clauses) == 3
    assert clauses[1].quoted is True
    assert "A; If I can, C." in clauses[1].text
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    assert all(clause.conditional is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_semicolon_scheme_prefixed_exact_counts() -> None:
    query = "Our website is https://example.com/if; I work at Example Tech."
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    assert len(clauses) == 2
    first, second = clauses
    assert "https://example.com/if" in first.text
    assert ";" not in first.text
    assert "I work at Example Tech" in second.text
    assert first.quoted is False
    assert second.quoted is False
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_semicolon_www_exact_counts() -> None:
    query = "Visit www.example.com/if; I work at Acme."
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    assert len(clauses) == 2
    assert ";" not in clauses[0].text
    assert "www.example.com/if" in clauses[0].text
    assert "I work at Acme" in clauses[1].text
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_semicolon_bare_domain_exact_counts() -> None:
    query = "See example.com/if; I work at Acme."
    clauses = classify_clauses(query)
    assert len({clause.sentence_index for clause in clauses}) == 1
    assert len(clauses) == 2
    assert ";" not in clauses[0].text
    assert "example.com/if" in clauses[0].text
    assert "I work at Acme" in clauses[1].text
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_unmatched_quote_does_not_open_span() -> None:
    query = 'Visit https://example.com?q="if; I work at Acme.'
    clauses = classify_clauses(query)
    # The quote inside the URL does not open a quotation span.
    assert all(clause.quoted is False for clause in clauses)
    # URL contents cannot contaminate conditional classification.
    assert all(clause.conditional is False for clause in clauses)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_paired_quotes_inside_url() -> None:
    query = 'Visit https://example.com?q="a"&x="b"; I work at Acme.'
    clauses = classify_clauses(query)
    # Quotes inside the URL do not open spans that leak out.
    assert all(clause.quoted is False for clause in clauses)
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_url_unmatched_curly_quote_inside_url() -> None:
    query = "Visit https://example.com?q=\u201cif; I work at Acme."
    clauses = classify_clauses(query)
    assert all(clause.quoted is False for clause in clauses)
    assert all(clause.conditional is False for clause in clauses)
    acme = [clause for clause in clauses if "Acme" in clause.text]
    assert acme
    assert all(clause.quoted is False for clause in acme)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_quoted_assertion_outside_url_is_still_quoted() -> None:
    # Ordinary quotation rejection outside URLs is not weakened.
    query = 'Visit https://example.com. "I work at Example Tech" is hypothetical.'
    clauses = classify_clauses(query)
    quoted = [clause for clause in clauses if clause.quoted]
    assert quoted
    assert all("Example Tech" in clause.text for clause in quoted)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_email_apostrophe_does_not_open_quote() -> None:
    query = "Contact o'brien@example.com. I work at Acme."
    clauses = classify_clauses(query)
    assert all(clause.quoted is False for clause in clauses)
    assert all(clause.conditional is False for clause in clauses)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_etc_lowercase_sentence_start() -> None:
    query = "We discussed etc. if I can, I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    first = [clause for clause in clauses if clause.sentence_index == 0]
    assert first
    assert all("etc." in clause.text for clause in first)
    assert all(clause.conditional is False for clause in first)
    second = [clause for clause in clauses if clause.sentence_index == 1]
    assert second
    assert all(clause.conditional is True for clause in second)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_inc_company_suffix() -> None:
    query = "Acme Inc. supplies us. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    first = [clause for clause in clauses if clause.sentence_index == 0]
    assert first
    assert all("Inc." in clause.text for clause in first)
    assert all("supplies us" in clause.text for clause in first)
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_dr_title() -> None:
    query = "Dr. Smith works at Example Tech. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_followed_by_lowercase_sentence() -> None:
    for query in [
        "We discussed etc. if I can, I work at Acme.",
        "Read the U.S. office notes. if I can, I work at Acme.",
    ]:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0, 1}
        first = [clause for clause in clauses if clause.sentence_index == 0]
        assert first
        assert all(clause.conditional is False for clause in first)
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text


def test_abbreviations_at_sentence_endings() -> None:
    for query in [
        "We discussed etc. I work at Acme.",
        "I spoke with Dr. Smith. I work at Acme.",
        "Visit the U.S. office. I work at Acme.",
    ]:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0, 1}
        for clause in clauses:
            assert query[clause.start : clause.end] == clause.text


def test_us_sentence_ending_then_conditional() -> None:
    # U.S. ends the sentence when followed by a new-sentence opener.
    query = "I live in the U.S. If I can, I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "I live in the U.S."
    assert clauses[0].conditional is False
    assert clauses[1].text == " If I can, I work at Acme."
    assert clauses[1].conditional is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_us_inline_before_noun() -> None:
    # U.S. stays inline when it modifies a following noun.
    query = "We have a U.S. office. I need help."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "We have a U.S. office."
    assert clauses[0].conditional is False
    assert clauses[1].text == " I need help."
    assert clauses[1].conditional is False
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_uk_inline_before_noun() -> None:
    # U.K. stays inline when it modifies a following noun.
    query = "We have a U.K. office. I need help."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "We have a U.K. office."
    assert clauses[0].conditional is False
    assert clauses[1].text == " I need help."
    assert clauses[1].conditional is False
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_uk_sentence_ending() -> None:
    # U.K. ends the sentence when followed by a new-sentence opener.
    query = "We have a U.K. office. If I can, I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "We have a U.K. office."
    assert clauses[0].conditional is False
    assert clauses[1].conditional is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_lowercase_inline() -> None:
    # Company suffix stays inline before a lowercase continuation verb.
    query = "Acme Corp. supplies us with products."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0}
    assert len(clauses) == 1
    assert clauses[0].text == "Acme Corp. supplies us with products."
    assert clauses[0].conditional is False
    assert query[clauses[0].start : clauses[0].end] == clauses[0].text


def test_company_suffix_lowercase_independent_assertion() -> None:
    # A demonstrative reference after a company suffix starts a new sentence
    # even though it begins lowercase.
    query = "My company is Acme Corp. that company is not my employer."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[0].conditional is False
    assert clauses[1].text == " that company is not my employer."
    assert clauses[1].conditional is False
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_uppercase_sentence() -> None:
    # Uppercase word after a company suffix starts a new sentence.
    query = "My company is Acme Corp. That company is not my employer."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[1].text == " That company is not my employer."
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_continued_phrase() -> None:
    # Lowercase continuation after a company suffix stays in one sentence.
    query = "Acme Corp. is hiring. I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "Acme Corp. is hiring."
    assert clauses[0].conditional is False
    assert clauses[1].text == " I work at Acme."
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_abbreviation_lowercase_sentence_start() -> None:
    # etc. ends the sentence even when the next sentence begins lowercase.
    query = "We discussed etc. if I can, I work at Acme."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "We discussed etc."
    assert clauses[0].conditional is False
    assert clauses[1].conditional is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_offset_invariant_unicode_quotes_urls_punctuation() -> None:
    queries = [
        'The quote is "I work at Example Tech. If I can, I need help." I work at Acme.',
        'The quote is \u201cA; If I can, C.\u201d I work at Acme.',
        "Visit https://example.com?q=\"if; I work at Acme.",
        "Visit www.example.com/if; I work at Acme.",
        "See example.com/if; I work at Acme.",
        "We discussed etc. if I can, I work at Acme.",
        "Acme Inc. supplies us. I work at Acme.",
        "I live in the U.S. If I can, I work at Acme.",
        "We have a U.K. office. I need help.",
        "My company is Acme Corp. that company is not my employer.",
        "I work at Example Tech… If circumstances permit, I may need a supplier。",
        "Contact o'brien@example.com. I work at Acme.",
    ]
    for query in queries:
        clauses = classify_clauses(query)
        assert clauses, query
        for clause in clauses:
            assert clause.start < clause.end, query
            assert query[clause.start : clause.end] == clause.text, query


def test_company_suffix_lowercase_pronoun_correction_not() -> None:
    query = "My company is Acme Corp. it is not my employer."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[0].negated is False
    assert clauses[1].text == " it is not my employer."
    assert clauses[1].negated is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_lowercase_pronoun_correction_isnt() -> None:
    query = "My company is Acme Corp. it isn't my employer."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[0].negated is False
    assert clauses[1].text == " it isn't my employer."
    assert clauses[1].negated is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_lowercase_pronoun_correction_no_longer() -> None:
    query = "My company is Acme Corp. it is no longer my employer."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[0].negated is False
    assert clauses[1].text == " it is no longer my employer."
    assert clauses[1].negated is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_lowercase_pronoun_correction_they() -> None:
    query = "My company is Acme Corp. they are not affiliated with us."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].text == "My company is Acme Corp."
    assert clauses[0].negated is False
    assert clauses[1].text == " they are not affiliated with us."
    assert clauses[1].negated is True
    for clause in clauses:
        assert query[clause.start : clause.end] == clause.text


def test_company_suffix_inline_continuation() -> None:
    for query in [
        "Acme Corp. supplies us with products.",
        "Acme Corp. is hiring.",
        "Acme Corp. it is hiring.",
    ]:
        clauses = classify_clauses(query)
        assert {clause.sentence_index for clause in clauses} == {0}, query
        assert len(clauses) == 1, query
        assert clauses[0].negated is False, query
        assert query[clauses[0].start : clauses[0].end] == clauses[0].text, query


def test_company_suffix_lowercase_ordinary_continuation_no_split() -> None:
    # A lowercase continuation without correction structure stays inline.
    query = "Acme Corp. it provides products."
    clauses = classify_clauses(query)
    assert {clause.sentence_index for clause in clauses} == {0}
    assert len(clauses) == 1
    assert clauses[0].negated is False
    assert query[clauses[0].start : clauses[0].end] == clauses[0].text


def test_offset_invariant_pronoun_corrections() -> None:
    queries = [
        "My company is Acme Corp. it is not my employer.",
        "My company is Acme Corp. it isn't my employer.",
        "My company is Acme Corp. they are not affiliated with us.",
        "My company is Acme Corp. it is no longer my employer.",
        "Acme Corp. supplies us with products.",
        "Acme Corp. it is hiring.",
    ]
    for query in queries:
        clauses = classify_clauses(query)
        assert clauses, query
        for clause in clauses:
            assert clause.start < clause.end, query
            assert query[clause.start : clause.end] == clause.text, query


# --- Step 2.5: Pronoun-led correction and relationship-context tests ---

def test_pronoun_correction_contracted_straight_apostrophe() -> None:
    """it's with straight apostrophe triggers sentence split and negation."""
    query = "My company is Acme Corp. it's not my employer."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[0].negated is False
    assert clauses[1].sentence_index == 1
    assert clauses[1].clause_index == 0
    assert clauses[1].negated is True
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_contracted_curly_apostrophe() -> None:
    """it's with curly apostrophe triggers sentence split and negation."""
    query = "My company is Acme Corp. it\u2019s not my employer."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[1].negated is True
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_they_re_contracted() -> None:
    """they're triggers sentence split and negation."""
    query = "My company is Acme Corp. they're not affiliated with us."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[1].negated is True
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_he_she_we_contracted() -> None:
    """he's, she's, we're trigger sentence split and negation."""
    for pronoun in ("he's", "she's", "we're"):
        query = f"My company is Acme Corp. {pronoun} not my employer."
        clauses = classify_clauses(query)
        assert {c.sentence_index for c in clauses} == {0, 1}, query
        assert len(clauses) == 2, query
        assert clauses[1].negated is True, query
        for c in clauses:
            assert query[c.start : c.end] == c.text, query


def test_pronoun_correction_punctuation_after_pronoun() -> None:
    """Punctuation after pronoun (it, however,) does not block split."""
    query = "Acme Corp. it, however, is not my employer."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[1].negated is True
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_punctuation_around_negation() -> None:
    """Punctuation around negation (not, in fact,) does not block split."""
    query = "Acme Corp. it is not, in fact, my employer."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    # Sentence splits; clause split at comma is separate behavior
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[0].negated is False
    # Second sentence has negation
    second_sentence = [c for c in clauses if c.sentence_index == 1]
    assert any(c.negated for c in second_sentence)
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_negation_at_four_word_boundary() -> None:
    """Negation exactly at 4-word lookahead triggers split."""
    # "it is definitely not" -> negation at 4th word after pronoun
    query = "My company is Acme Corp. it is definitely not my employer."
    clauses = classify_clauses(query)
    assert {c.sentence_index for c in clauses} == {0, 1}
    assert len(clauses) == 2
    assert clauses[1].negated is True
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_pronoun_correction_negation_beyond_four_word_boundary() -> None:
    """Negation just beyond 4-word lookahead does NOT trigger split."""
    # "it is definitely certainly absolutely not" -> negation at 5th word
    query = "My company is Acme Corp. it is definitely certainly absolutely not my employer."
    clauses = classify_clauses(query)
    # Should stay as one sentence (no split)
    assert {c.sentence_index for c in clauses} == {0}
    for c in clauses:
        assert query[c.start : c.end] == c.text


def test_unrelated_negative_pronoun_no_split() -> None:
    """Unrelated negative pronoun (it is not raining) must not split."""
    query = "Acme Corp. it is not raining today."
    clauses = classify_clauses(query)
    # No sentence split because no company relationship context
    assert {c.sentence_index for c in clauses} == {0}
    assert len(clauses) == 1
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    # Clause is negated but sentence doesn't split
    assert clauses[0].negated is True
    assert query[clauses[0].start : clauses[0].end] == clauses[0].text


def test_unrelated_negative_pronoun_with_prefix_no_split() -> None:
    """Unrelated negative pronoun with prefix must not split sentence."""
    query = "My company is Acme Corp. it is not raining today."
    clauses = classify_clauses(query)
    # No sentence split because no company relationship context
    assert {c.sentence_index for c in clauses} == {0}
    assert len(clauses) == 1
    assert clauses[0].sentence_index == 0
    assert clauses[0].clause_index == 0
    assert clauses[0].negated is True
    assert query[clauses[0].start : clauses[0].end] == clauses[0].text


def test_pronoun_correction_multiple_variations() -> None:
    """Test various pronoun and negation combinations."""
    test_cases = [
        ("My company is Acme Corp. it is not my employer.", True),
        ("My company is Acme Corp. it isn't my employer.", True),
        ("My company is Acme Corp. it's not my employer.", True),
        ("My company is Acme Corp. it\u2019s not my employer.", True),
        ("My company is Acme Corp. it is no longer my employer.", True),
        ("My company is Acme Corp. they are not affiliated with us.", True),
        ("My company is Acme Corp. he is not my employer.", True),
        ("My company is Acme Corp. she is not my employer.", True),
        ("My company is Acme Corp. we are not affiliated with them.", True),
    ]
    for query, should_split in test_cases:
        clauses = classify_clauses(query)
        if should_split:
            assert {c.sentence_index for c in clauses} == {0, 1}, query
            assert len(clauses) == 2, query
            assert clauses[1].negated is True, query
        else:
            assert {c.sentence_index for c in clauses} == {0}, query
        for c in clauses:
            assert query[c.start : c.end] == c.text, query
