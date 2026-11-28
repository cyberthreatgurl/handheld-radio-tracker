"""Deterministic frequency filtering for FCC authorization records."""

from dataclasses import dataclass
from typing import Iterable, Mapping


PUBLIC_SAFETY_BANDS = (
    (33.40, 34.00),
    (37.00, 37.45),
    (39.00, 40.00),
    (42.00, 42.96),
    (44.60, 46.60),
    (153.73, 154.46),
    (154.65, 156.25),
    (158.72, 159.48),
    (162.00, 174.00),
    (380.00, 420.00),
    (453.00, 454.00),
    (458.00, 459.00),
    (460.00, 460.65),
    (465.00, 465.65),
    (758.00, 775.00),
    (788.00, 805.00),
    (806.00, 815.00),
    (851.00, 869.00),
    (4940.0, 4990.0),
)

AMATEUR_HF_BANDS = (
    (1.800, 2.000),
    (3.500, 4.000),
    (5.330, 5.406),
    (7.000, 7.300),
    (10.100, 10.150),
    (14.000, 14.350),
    (18.068, 18.168),
    (21.000, 21.450),
    (24.890, 24.990),
    (28.000, 29.700),
)


def _within(lower: float, upper: float, band_lower: float,
            band_upper: float) -> bool:
    return lower >= band_lower and upper <= band_upper


def _overlaps(lower: float, upper: float, band_lower: float,
              band_upper: float) -> bool:
    return lower <= band_upper and upper >= band_lower


@dataclass(frozen=True)
class FrequencyFilterOptions:
    """Optional exclusions that are intentionally separate from core rules."""

    ignore_marine_ais: bool = False
    ignore_fcc_test_grantees: bool = True
    bypass_filter: bool = False


def frequency_filter_options_from_values(
    values: Mapping[str, str],
    *,
    bypass_filter: bool = False,
) -> FrequencyFilterOptions:
    """Build configurable filter options from environment-like values."""

    def enabled(name: str, default: bool = False) -> bool:
        raw = values.get(name)
        if raw is None:
            return default
        return raw.lower() in {'1', 'true', 'yes', 'on'}

    return FrequencyFilterOptions(
        ignore_marine_ais=enabled('FCC_IMPORT_IGNORE_MARINE_AIS'),
        ignore_fcc_test_grantees=enabled(
            'FCC_IMPORT_IGNORE_TEST_GRANTEES',
            True,
        ),
        bypass_filter=bypass_filter,
    )


@dataclass(frozen=True)
class FrequencyRangeEvaluation:
    """Decision for one normalized frequency range."""

    lower_mhz: float | None
    upper_mhz: float | None
    categories: tuple[str, ...] = ()
    ignore_reason: str = ""
    original_lower: str = ""
    original_upper: str = ""

    @property
    def should_import(self) -> bool:
        return bool(self.categories) and not self.ignore_reason


@dataclass(frozen=True)
class FccImportDecision:
    """Aggregated filter decision for all frequency rows of one FCC ID."""

    fcc_id: str
    should_import: bool
    matched_categories: tuple[str, ...]
    ignore_reasons: tuple[str, ...]
    evaluated_ranges: tuple[FrequencyRangeEvaluation, ...]
    bypassed: bool = False

    @property
    def ranges_for_log(self) -> list[str]:
        return [
            f"{row.lower_mhz:g}-{row.upper_mhz:g}"
            if row.lower_mhz is not None and row.upper_mhz is not None
            else f"{row.original_lower or '?'}-{row.original_upper or '?'}"
            for row in self.evaluated_ranges
        ]


def _parse_frequency(value) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def classify_frequency_range(
    lower_mhz,
    upper_mhz,
    *,
    applicant_name: str = "",
    options: FrequencyFilterOptions | None = None,
) -> FrequencyRangeEvaluation:
    """Classify one frequency range without side effects."""
    options = options or FrequencyFilterOptions()
    raw_lower = "" if lower_mhz is None else str(lower_mhz)
    raw_upper = "" if upper_mhz is None else str(upper_mhz)
    lower = _parse_frequency(lower_mhz)
    upper = _parse_frequency(upper_mhz)

    if lower is None or upper is None:
        return FrequencyRangeEvaluation(
            None, None, original_lower=raw_lower,
            original_upper=raw_upper, ignore_reason="IGNORE_NO_FREQ",
        )

    if upper < lower:
        lower, upper = upper, lower
    span = upper - lower

    if options.bypass_filter:
        return FrequencyRangeEvaluation(
            lower, upper, categories=("BYPASS_FILTER",),
            original_lower=raw_lower, original_upper=raw_upper,
        )

    if (
        options.ignore_fcc_test_grantees
        and "FCC LABORATORY TEST GRANTEE" in applicant_name.upper()
    ):
        return FrequencyRangeEvaluation(
            lower, upper, original_lower=raw_lower,
            original_upper=raw_upper,
            ignore_reason="IGNORE_FCC_TEST_GRANTEE",
        )

    if any(
        _within(lower, upper, band_lower, band_upper)
        for band_lower, band_upper in PUBLIC_SAFETY_BANDS
    ):
        reason = "IGNORE_PUBLIC_SAFETY"
    elif upper < 1.8:
        reason = "IGNORE_LF_MF"
    elif _within(lower, upper, 6.765, 6.795):
        reason = "IGNORE_ISM_WPT"
    elif _within(lower, upper, 13.50, 13.66):
        reason = "IGNORE_NFC_13.56"
    elif _overlaps(lower, upper, 26.960, 27.410) and span < 0.05:
        reason = "IGNORE_RC_TOY_27"
    elif (
        _within(lower, upper, 40.66, 40.70)
        or _within(lower, upper, 49.82, 49.90)
        or (_within(lower, upper, 29.7, 50.0) and span < 0.10)
    ):
        reason = "IGNORE_RC_TOY_VHF_LOW"
    elif (
        280.0 <= lower <= 320.0
        and 433.0 <= upper <= 435.0
    ):
        reason = "IGNORE_REMOTE_HOMELINK"
    elif _within(lower, upper, 430.5, 437.5) and span < 8.0:
        reason = "IGNORE_ISM_433"
    elif _within(lower, upper, 470.0, 608.0):
        reason = "IGNORE_WIRELESS_MIC_OR_TBAND"
    elif lower >= 600.0 and upper < 900.0:
        reason = "IGNORE_CELL_OR_TV"
    elif _within(lower, upper, 902.0, 928.0):
        reason = "IGNORE_ISM_900"
    elif lower >= 1000.0:
        reason = "IGNORE_GHZ"
    elif span > 150.0:
        reason = "IGNORE_WIDEBAND"
    elif (
        options.ignore_marine_ais
        and _within(lower, upper, 156.0, 162.05)
    ):
        reason = "IGNORE_MARINE_AIS"
    else:
        reason = ""

    if reason:
        return FrequencyRangeEvaluation(
            lower, upper, original_lower=raw_lower,
            original_upper=raw_upper, ignore_reason=reason,
        )

    categories: set[str] = set()
    if _overlaps(lower, upper, 26.960, 27.410):
        categories.add("CB")

    if (
        _within(lower, upper, 151.80, 151.96)
        or _within(lower, upper, 154.55, 154.62)
        or (
            151.80 <= lower <= 151.96
            and 154.55 <= upper <= 154.62
        )
    ):
        categories.add("MURS")

    if (
        _within(lower, upper, 462.54, 462.73)
        or _within(lower, upper, 467.54, 467.73)
        or (
            462.54 <= lower <= 462.73
            and 467.54 <= upper <= 467.73
        )
    ):
        if (
            467.54 <= lower <= 467.555
            or 467.720 <= upper <= 467.730
        ):
            categories.add("GMRS")
        else:
            categories.add("FRS/GMRS")

    if any(
        _overlaps(lower, upper, band_lower, band_upper)
        for band_lower, band_upper in AMATEUR_HF_BANDS
    ):
        categories.add("AMATEUR_HF")
    if _overlaps(lower, upper, 50.0, 54.0):
        categories.add("AMATEUR_6M")
    if _overlaps(lower, upper, 144.0, 148.0):
        categories.add("AMATEUR_2M")
    if _overlaps(lower, upper, 222.0, 225.0):
        categories.add("AMATEUR_1.25M")
    if _overlaps(lower, upper, 420.0, 450.0):
        categories.add("AMATEUR_70CM")
    if _overlaps(lower, upper, 29.7, 50.0):
        categories.add("BUSINESS_VHF_LOW")
    if (
        _overlaps(lower, upper, 150.8, 174.0)
        and categories != {"MURS"}
    ):
        categories.add("BUSINESS_VHF")
    if _overlaps(lower, upper, 217.0, 222.0):
        categories.add("BUSINESS_220")
    if (
        _overlaps(lower, upper, 450.0, 512.0)
        and categories not in ({"FRS/GMRS"}, {"GMRS"})
    ):
        categories.add("BUSINESS_UHF")

    return FrequencyRangeEvaluation(
        lower,
        upper,
        categories=tuple(sorted(categories)),
        original_lower=raw_lower,
        original_upper=raw_upper,
        ignore_reason="" if categories else "IGNORE_OTHER",
    )


def classify_fcc_frequency_rows(
    fcc_id: str,
    rows: Iterable[Mapping],
    *,
    applicant_name: str = "",
    options: FrequencyFilterOptions | None = None,
) -> FccImportDecision:
    """Aggregate row decisions for one FCC ID."""
    options = options or FrequencyFilterOptions()
    evaluated = tuple(
        classify_frequency_range(
            row.get("lower_freq_mhz"),
            row.get("upper_freq_mhz"),
            applicant_name=applicant_name,
            options=options,
        )
        for row in rows
    )
    if not evaluated:
        evaluated = (
            FrequencyRangeEvaluation(
                None,
                None,
                ignore_reason="IGNORE_NO_FREQ",
            ),
        )

    categories = tuple(sorted({
        category
        for row in evaluated
        for category in row.categories
    }))
    ignore_reasons = tuple(sorted({
        row.ignore_reason for row in evaluated if row.ignore_reason
    }))
    should_import = bool(categories) or options.bypass_filter
    return FccImportDecision(
        fcc_id=fcc_id,
        should_import=should_import,
        matched_categories=categories,
        ignore_reasons=ignore_reasons,
        evaluated_ranges=evaluated,
        bypassed=options.bypass_filter,
    )
