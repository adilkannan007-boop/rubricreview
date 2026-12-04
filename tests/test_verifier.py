"""Unit tests for verbatim quote verification."""

from app.verifier import verify_quote


def test_exact_match() -> None:
    essay = "High schools should adopt bell-to-bell phone bans because notifications fracture focus."
    assert verify_quote(essay, "notifications fracture focus") is True


def test_whitespace_normalization() -> None:
    essay = "High schools should\nadopt   bell-to-bell\tphone bans."
    quote = "should adopt bell-to-bell phone bans."
    assert verify_quote(essay, quote) is True


def test_curly_vs_straight_quotes() -> None:
    essay = 'Teachers say “put your phone away” during a student’s lab period.'
    quote = 'Teachers say "put your phone away" during a student\'s lab period.'
    assert verify_quote(essay, quote) is True


def test_non_verbatim_quote_fails() -> None:
    essay = "Banning smartphones helps students pay attention in chemistry class."
    assert verify_quote(essay, "Banning phones helps learners focus in class.") is False


def test_empty_inputs_return_false() -> None:
    essay = "Some essay text."
    assert verify_quote(essay, "") is False
    assert verify_quote(essay, "   \n\t  ") is False
    assert verify_quote("", "Some") is False
