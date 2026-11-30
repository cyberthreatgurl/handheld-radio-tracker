"""Normalized radio identity and scoped alias matching."""

import re

from django.db.models import Q

from .fcc_id_utils import split_fcc_id

_MODEL_PREFIXES = ('UV-', 'UV', 'BF-', 'BF', 'H-', 'H')


def normalize_radio_identity(value):
    """Normalize punctuation/case while preserving distinguishing digits."""
    return re.sub(r'[^a-z0-9]+', '', (value or '').strip().lower())


def radio_identity_variants(value):
    """Return conservative normalized aliases for an exact model spelling."""
    raw = (value or '').strip()
    normalized = normalize_radio_identity(raw)
    if not normalized:
        return ()
    variants = {raw, normalized}
    upper = normalized.upper()
    for prefix in _MODEL_PREFIXES:
        normalized_prefix = normalize_radio_identity(prefix)
        if upper.startswith(normalized_prefix.upper()) and len(upper) > len(normalized_prefix):
            variants.add(normalized[len(normalized_prefix):])
    return tuple(sorted(variants, key=str.lower))


def sync_radio_aliases(radio):
    """Ensure model, part, and FCC product aliases exist for a saved radio."""
    from .models import RadioAlias

    grantee_code, product_code = split_fcc_id(radio.fcc_id)
    alias_values = (
        (radio.model, RadioAlias.Source.MODEL),
        (radio.part_number, RadioAlias.Source.PART_NUMBER),
        (product_code, RadioAlias.Source.FCC_PRODUCT),
    )
    for alias, source in alias_values:
        for variant in radio_identity_variants(alias):
            normalized = normalize_radio_identity(variant)
            if not normalized:
                continue
            RadioAlias.objects.get_or_create(
                radio=radio,
                normalized_alias=normalized,
                grantee_code=grantee_code,
                defaults={
                    'alias': alias,
                    'source': source,
                },
            )


def _normalized_grantee_brand_keys(grantee_code):
    """Return brand/manufacturer identities owned by one FCC grantee."""
    from .models import Brand

    keys = set()
    brands = list(
        Brand.objects.filter(
            grantee_code__iexact=grantee_code,
        ).prefetch_related('manufacturers')
    )
    for brand in brands:
        for value in (brand.name, brand.alias, brand.full_name):
            key = normalize_radio_identity(value)
            if key:
                keys.add(key)
        for manufacturer in brand.manufacturers.all():
            for value in (manufacturer.full_name, manufacturer.alias):
                key = normalize_radio_identity(value)
                if key:
                    keys.add(key)
    return keys


def find_radio_alias_matches(fcc_id, brand, model):
    """Return scoped, ambiguity-safe radio matches for an incoming identity."""
    from .models import RadioAlias

    grantee_code, product_code = split_fcc_id(fcc_id)
    candidates = set(radio_identity_variants(model))
    candidates.update(radio_identity_variants(product_code))
    keys = {
        normalize_radio_identity(value)
        for value in candidates
        if normalize_radio_identity(value)
    }
    if not keys:
        return [], 'none'

    aliases = RadioAlias.objects.filter(
        is_active=True,
        normalized_alias__in=keys,
    ).filter(
        Q(grantee_code=grantee_code) | Q(grantee_code=''),
    ).select_related('radio', 'radio__manufacturer')
    brand_keys = _normalized_grantee_brand_keys(grantee_code)
    incoming_brand_key = normalize_radio_identity(brand)
    matches = {}
    for alias in aliases:
        radio_brand_key = normalize_radio_identity(alias.radio.brand)
        manufacturer = alias.radio.manufacturer
        manufacturer_keys = set()
        if manufacturer:
            manufacturer_keys = {
                normalize_radio_identity(value)
                for value in (manufacturer.full_name, manufacturer.alias)
                if normalize_radio_identity(value)
            }
        brand_compatible = (
            alias.grantee_code == grantee_code
            or radio_brand_key in brand_keys
            or radio_brand_key == incoming_brand_key
            or bool(manufacturer_keys & brand_keys)
            or (
                incoming_brand_key
                and bool(manufacturer_keys & {incoming_brand_key})
            )
        )
        if brand_compatible:
            matches[alias.radio_id] = alias.radio
    if len(matches) == 1:
        return list(matches.values()), 'model_alias'
    if len(matches) > 1:
        return [], 'ambiguous'
    return [], 'none'


def radio_is_compatible_with_grantee(radio, grantee_code, incoming_brand=''):
    """Return whether a radio belongs to a brand/manufacturer for a grantee."""
    brand_keys = _normalized_grantee_brand_keys(grantee_code)
    radio_brand_key = normalize_radio_identity(radio.brand)
    incoming_brand_key = normalize_radio_identity(incoming_brand)
    manufacturer = radio.manufacturer
    manufacturer_keys = set()
    if manufacturer:
        manufacturer_keys = {
            normalize_radio_identity(value)
            for value in (manufacturer.full_name, manufacturer.alias)
            if normalize_radio_identity(value)
        }
    return (
        radio_brand_key in brand_keys
        or radio_brand_key == incoming_brand_key
        or bool(manufacturer_keys & brand_keys)
        or (
            incoming_brand_key
            and bool(manufacturer_keys & {incoming_brand_key})
        )
    )
