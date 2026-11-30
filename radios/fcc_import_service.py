"""Shared persistence lookups used by FCC API and XML import flows."""

import logging

from radios.fcc_id_utils import (
    canonical_fcc_id,
    fcc_id_stripped_expression,
    split_fcc_id,
    strip_fcc_id_hyphens,
)
from radios.fcc_import_filter import classify_fcc_frequency_rows
from radios.models import Radio, RadioAlias
from radios.radio_identity import (
    find_radio_alias_matches,
    normalize_radio_identity,
    radio_identity_variants,
)

logger = logging.getLogger(__name__)


def find_radio_import_matches(fcc_id: str, brand: str, model: str):
    """Return FCC-ID matches first, then scoped aliases and brand/model."""
    fcc_matches = list(
        Radio.objects.annotate(
            _fcc_stripped=fcc_id_stripped_expression('fcc_id'),
        ).filter(
            _fcc_stripped__iexact=strip_fcc_id_hyphens(fcc_id),
        )
    )
    fallback = None
    match_type = 'none'
    if not fcc_matches:
        alias_matches, match_type = find_radio_alias_matches(
            fcc_id,
            brand,
            model,
        )
        if len(alias_matches) == 1:
            fallback = alias_matches[0]
        elif match_type == 'none':
            fallback = Radio.objects.filter(
                brand=brand,
                model=model,
            ).first()
            if fallback is not None:
                match_type = 'brand_model'
        elif match_type == 'ambiguous':
            logger.warning(
                "FCC import alias ambiguous fcc_id=%s brand=%s model=%s",
                fcc_id,
                brand,
                model,
            )
    else:
        match_type = 'fcc_id'
    return fcc_matches, fallback, match_type


def mark_database_duplicate_outcomes(candidates):
    """Annotate normalized candidates using two bulk database reads."""
    radios = list(
        Radio.objects.exclude(fcc_id__isnull=True).values_list(
            'fcc_id',
            'brand',
            'model',
        )
    )
    known_fcc_ids = {
        strip_fcc_id_hyphens(fcc_id)
        for fcc_id, _brand, _model in radios
        if fcc_id
    }
    known_brand_models = {
        ((brand or '').lower(), (model or '').lower())
        for _fcc_id, brand, model in radios
    }
    alias_index = {}
    for alias in RadioAlias.objects.filter(
        is_active=True,
    ).values_list('normalized_alias', 'grantee_code', 'radio_id'):
        alias_index.setdefault(
            (alias[1], alias[0]),
            set(),
        ).add(alias[2])
    for candidate in candidates:
        fcc_duplicate = (
            strip_fcc_id_hyphens(candidate.get('fcc_id', ''))
            in known_fcc_ids
        )
        brand_model_duplicate = (
            (candidate.get('brand', '').lower(), candidate.get('model', '').lower())
            in known_brand_models
        )
        alias_radio_ids = set()
        for value in radio_identity_variants(candidate.get('model', '')):
            key = normalize_radio_identity(value)
            alias_radio_ids.update(
                alias_index.get(
                    (candidate.get('grantee_code', ''), key),
                    (),
                ),
            )
        alias_duplicate = len(alias_radio_ids) == 1
        candidate['database_outcome'] = (
            'DUPLICATE'
            if fcc_duplicate or brand_model_duplicate or alias_duplicate
            else 'AMBIGUOUS'
            if len(alias_radio_ids) > 1
            else 'NEW'
        )
        candidate['database_duplicate_by'] = (
            'fcc_id'
            if fcc_duplicate
            else 'model_alias'
            if alias_duplicate
            else 'brand_model'
            if brand_model_duplicate
            else ''
        )
    return candidates


def build_authorization_candidates(root, grantee_map, *, filter_options=None):
    """Normalize and group authorization XML rows by canonical FCC ID."""
    candidates = {}
    duplicate_rows = []
    for row in root.findall('Row'):
        raw_fcc_id = (row.findtext('fcc_id', '') or '').strip()
        if not raw_fcc_id:
            continue
        grantee_code, model = split_fcc_id(raw_fcc_id)
        if not grantee_code or not model:
            logger.warning(
                "FCC XML [UNKNOWN_GRANTEE] fcc_id=%s",
                raw_fcc_id,
            )
            continue
        fcc_id = canonical_fcc_id(raw_fcc_id, grantee_code)
        frequency_row = {
            'grant_date': (row.findtext('grant_date', '') or '').strip(),
            'lower_freq_mhz': (
                row.findtext('lower_freq_mhz', '') or ''
            ).strip(),
            'upper_freq_mhz': (
                row.findtext('upper_freq_mhz', '') or ''
            ).strip(),
            'power_output': (
                row.findtext('power_output', '') or ''
            ).strip(),
            'emission_designator': (
                row.findtext('emission_designator', '') or ''
            ).strip(),
        }
        frequency_key = (
            frequency_row['grant_date'],
            frequency_row['lower_freq_mhz'],
            frequency_row['upper_freq_mhz'],
            frequency_row['emission_designator'],
        )
        if fcc_id not in candidates:
            candidates[fcc_id] = {
                'brand': grantee_map.get(grantee_code, grantee_code),
                'grantee_code': grantee_code,
                'fcc_id': fcc_id,
                'model': model,
                'country': (row.findtext('country', '') or '').strip(),
                'applicant_name': (
                    row.findtext('applicant_name', '') or ''
                ).strip(),
                'application_purpose': (
                    row.findtext('application_purpose', '') or ''
                ).strip(),
                'grant_date': frequency_row['grant_date'],
                'frequency_rows': [frequency_row],
                '_frequency_keys': {frequency_key},
            }
        elif frequency_key in candidates[fcc_id]['_frequency_keys']:
            duplicate_rows.append(fcc_id)
        else:
            candidates[fcc_id]['_frequency_keys'].add(frequency_key)
            candidates[fcc_id]['frequency_rows'].append(frequency_row)
            if not candidates[fcc_id]['country']:
                candidates[fcc_id]['country'] = (
                    row.findtext('country', '') or ''
                ).strip()

    preview = []
    for candidate in candidates.values():
        candidate.pop('_frequency_keys', None)
        decision = classify_fcc_frequency_rows(
            candidate['fcc_id'],
            candidate['frequency_rows'],
            applicant_name=candidate.get('applicant_name', ''),
            options=filter_options,
        )
        candidate.update({
            'should_import': decision.should_import,
            'matched_categories': list(decision.matched_categories),
            'ignore_reasons': list(decision.ignore_reasons),
            'frequency_ranges': decision.ranges_for_log,
        })
        preview.append(candidate)
    return preview, duplicate_rows
