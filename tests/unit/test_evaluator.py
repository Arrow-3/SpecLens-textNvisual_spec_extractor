"""Unit tests for scripts.evaluate.

Tests the ground-truth matching logic — comma handling, multi-value splitting,
parenthesised qualifier stripping, token-set equality, number-set containment.
These are the rules that turn "99 percent precision" from a scoring artifact
into a trustworthy metric.
"""
from __future__ import annotations

#import sys
#from pathlib import Path

import pytest

# evaluate.py lives in scripts/, not src/, so we need to add it to path
#sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from evaluate import is_empty, matches, norm, numbers


# ---------- normalization ----------

class TestNorm:
    def test_lowercase(self):
        assert norm("Supply Voltage") == norm("supply voltage")

    def test_whitespace_collapsed(self):
        assert norm("10   V    DC") == norm("10 V DC")

    def test_ellipsis_normalized(self):
        assert norm("10 \u2026 30 V") == norm("10 ... 30 V")

    def test_none_returns_empty(self):
        assert norm(None) == ""

    def test_unicode_minus(self):
        assert norm("\u221240 C") == norm("-40 C")


# ---------- number extraction ----------

class TestNumbers:
    def test_integers_extracted(self):
        assert numbers("supply 10 V to 30 V DC") == {"10", "30"}

    def test_decimals_extracted(self):
        assert numbers("accuracy 0.25 degrees") == {"0.25"}

    def test_negatives_extracted(self):
        assert numbers("range -40 to +118 C") == {"-40", "118"}

    def test_commas_in_numbers_stripped(self):
        # With comma-stripping normalisation, 9,000 → 9000
        assert "9000" in numbers("9,000 rpm")

    def test_no_numbers_empty_set(self):
        assert numbers("IO-Link interface") == set()


# ---------- emptiness ----------

class TestIsEmpty:
    @pytest.mark.parametrize("value", [None, "", "null", "none", "n/a", "-", "—"])
    def test_sentinel_values_are_empty(self, value):
        assert is_empty(value) is True

    def test_real_value_is_not_empty(self):
        assert is_empty("10 V DC") is False

    def test_zero_is_not_empty(self):
        assert is_empty("0") is False


# ---------- lenient matching ----------

class TestMatchesExact:
    def test_identical_strings(self):
        assert matches("10 V DC", "10 V DC") is True

    def test_case_insensitive(self):
        assert matches("IP67", "ip67") is True

    def test_whitespace_differences_allowed(self):
        assert matches("IP65 / IP67", "IP65/IP67") is True


class TestMatchesComma:
    def test_number_with_comma_matches_without(self):
        assert matches("9,000", "9000") is True

    def test_large_number_with_comma(self):
        assert matches("80,000 mm", "80000 mm") is True

    def test_switching_frequency(self):
        assert matches("1,000 Hz", "1000 Hz") is True


class TestMatchesAlternatives:
    def test_pipe_separator(self):
        assert matches("IP67", "IP65 | IP67") is True

    def test_slash_separator(self):
        assert matches("IP67", "IP65 / IP67") is True

    def test_prediction_not_in_alternatives_fails(self):
        assert matches("IP20", "IP65 / IP67") is False


class TestMatchesMultiValue:
    def test_comma_separated_all_items_present(self):
        pred = "Compressed air, Argon, nitrogen, carbon dioxide"
        truth = "Compressed air, Argon, nitrogen, carbon dioxide"
        assert matches(pred, truth) is True

    def test_prediction_has_extra_qualifier(self):
        pred = "Compressed air (ISO 8573-1:2010), Argon, nitrogen, carbon dioxide"
        truth = "Compressed air, Argon, nitrogen, carbon dioxide"
        assert matches(pred, truth) is True

    def test_missing_item_fails(self):
        pred = "Compressed air, Argon"
        truth = "Compressed air, Argon, nitrogen, carbon dioxide"
        assert matches(pred, truth) is False


class TestMatchesQualifier:
    def test_parenthesised_qualifier_stripped(self):
        pred = "G ¼ (according to DIN ISO 228-1)"
        truth = "G ¼"
        assert matches(pred, truth) is True


class TestMatchesTokenSet:
    def test_word_order_insensitive(self):
        pred = "M12 male connector, 4-pin"
        truth = "Male connector M12, 4-pin"
        assert matches(pred, truth) is True

    def test_different_token_sets_fail(self):
        pred = "M12 female connector"
        truth = "Male connector M12, 4-pin"
        assert matches(pred, truth) is False


class TestMatchesNumberContainment:
    def test_predicted_numbers_subset_of_truth(self):
        assert matches("9000", "≤ 9000 min⁻¹") is True

    def test_predicted_has_wrong_number_fails(self):
        assert matches("5 V", "10 V DC ... 30 V DC") is False