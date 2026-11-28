"""Tests for deterministic FCC frequency classification."""

from django.test import SimpleTestCase

from radios.fcc_import_filter import (
    FrequencyFilterOptions,
    classify_fcc_frequency_rows,
    classify_frequency_range,
)


class FrequencyRangeClassifierTest(SimpleTestCase):
    def assert_category(self, lower, upper, category):
        result = classify_frequency_range(
            lower, upper,
            options=FrequencyFilterOptions(ignore_fcc_test_grantees=False),
        )
        self.assertEqual(result.categories, (category,))

    def test_target_ranges_are_classified(self):
        cases = [
            ("14.0", "14.35", "AMATEUR_HF"),
            ("26.965", "27.405", "CB"),
            ("151.82", "154.60", "MURS"),
            ("462.5625", "462.7125", "FRS/GMRS"),
            ("462.550", "467.725", "GMRS"),
            ("144", "148", "AMATEUR_2M"),
        ]
        for lower, upper, category in cases:
            with self.subTest(lower=lower, upper=upper):
                self.assertIn(
                    category,
                    classify_frequency_range(lower, upper).categories,
                )

    def test_ignored_ranges_are_classified_in_order(self):
        cases = [
            ("0.111", "0.205", "IGNORE_LF_MF"),
            ("6.78", "6.79", "IGNORE_ISM_WPT"),
            ("13.56", "13.65", "IGNORE_NFC_13.56"),
            ("27.145", "27.145", "IGNORE_RC_TOY_27"),
            ("40.68", "40.68", "IGNORE_RC_TOY_VHF_LOW"),
            ("49.86", "49.86", "IGNORE_RC_TOY_VHF_LOW"),
            ("433.92", "433.92", "IGNORE_ISM_433"),
            ("288", "433.92", "IGNORE_REMOTE_HOMELINK"),
            ("518", "554", "IGNORE_WIRELESS_MIC_OR_TBAND"),
            ("42.0", "42.94", "IGNORE_PUBLIC_SAFETY"),
            ("154.65", "156.24", "IGNORE_PUBLIC_SAFETY"),
            ("162.0", "174.0", "IGNORE_PUBLIC_SAFETY"),
            ("453.025", "453.975", "IGNORE_PUBLIC_SAFETY"),
            ("460.025", "460.625", "IGNORE_PUBLIC_SAFETY"),
            ("769", "775", "IGNORE_PUBLIC_SAFETY"),
            ("799", "805", "IGNORE_PUBLIC_SAFETY"),
            ("851", "869", "IGNORE_PUBLIC_SAFETY"),
            ("4940", "4990", "IGNORE_PUBLIC_SAFETY"),
            ("665.5", "695.5", "IGNORE_CELL_OR_TV"),
            ("699.7", "715.3", "IGNORE_CELL_OR_TV"),
            ("824.2", "848.8", "IGNORE_CELL_OR_TV"),
            ("902.6", "927.8", "IGNORE_ISM_900"),
            ("2402", "2480", "IGNORE_GHZ"),
            ("", "146", "IGNORE_NO_FREQ"),
        ]
        for lower, upper, reason in cases:
            with self.subTest(lower=lower, upper=upper):
                self.assertEqual(
                    classify_frequency_range(lower, upper).ignore_reason,
                    reason,
                )

    def test_optional_marine_exclusion_does_not_change_default(self):
        default = classify_frequency_range("156.1", "162.0")
        self.assertNotEqual(default.ignore_reason, "IGNORE_MARINE_AIS")

        configured = classify_frequency_range(
            "156.1",
            "162.0",
            options=FrequencyFilterOptions(ignore_marine_ais=True),
        )
        self.assertEqual(configured.ignore_reason, "IGNORE_MARINE_AIS")

    def test_bypass_filter_is_explicit(self):
        result = classify_frequency_range(
            "2402",
            "2480",
            options=FrequencyFilterOptions(bypass_filter=True),
        )
        self.assertTrue(result.should_import)
        self.assertEqual(result.categories, ("BYPASS_FILTER",))

    def test_wide_public_safety_ranges_only_exclude_when_entirely_within(self):
        self.assertEqual(
            classify_frequency_range("136", "174").ignore_reason,
            "",
        )
        self.assertIn(
            "BUSINESS_VHF",
            classify_frequency_range("136", "174").categories,
        )

    def test_reversed_range_is_normalized(self):
        result = classify_frequency_range("148", "144")
        self.assertEqual((result.lower_mhz, result.upper_mhz), (144.0, 148.0))
        self.assertIn("AMATEUR_2M", result.categories)

    def test_mixed_device_imports_for_positive_row(self):
        decision = classify_fcc_frequency_rows(
            "TEST-MIXED",
            [
                {"lower_freq_mhz": "2402", "upper_freq_mhz": "2480"},
                {"lower_freq_mhz": "13.56", "upper_freq_mhz": "13.65"},
                {"lower_freq_mhz": "144", "upper_freq_mhz": "148"},
            ],
        )
        self.assertTrue(decision.should_import)
        self.assertEqual(decision.matched_categories, ("AMATEUR_2M",))
        self.assertIn("IGNORE_GHZ", decision.ignore_reasons)
        self.assertIn("IGNORE_NFC_13.56", decision.ignore_reasons)

    def test_all_ignored_device_is_rejected(self):
        decision = classify_fcc_frequency_rows(
            "TEST-WIFI",
            [{"lower_freq_mhz": "2402", "upper_freq_mhz": "2480"}],
        )
        self.assertFalse(decision.should_import)
        self.assertEqual(decision.ignore_reasons, ("IGNORE_GHZ",))

    def test_fcc_test_grantee_requires_opt_in_bypass_or_option(self):
        result = classify_frequency_range(
            "144",
            "148",
            applicant_name="FCC Laboratory Test Grantee Company",
        )
        self.assertEqual(result.ignore_reason, "IGNORE_FCC_TEST_GRANTEE")

        included = classify_frequency_range(
            "144",
            "148",
            applicant_name="FCC Laboratory Test Grantee Company",
            options=FrequencyFilterOptions(ignore_fcc_test_grantees=False),
        )
        self.assertIn("AMATEUR_2M", included.categories)
