"""Dry-run and apply reconciliation for radios missing FCC IDs."""

import logging

from django.db.models import Q
from django.utils import timezone

from .fcc_id_utils import (
    canonical_fcc_id,
    split_fcc_id,
    strip_fcc_id_hyphens,
)
from .models import (
    FCCReconciliationCandidate,
    Radio,
    RadioAlias,
)
from .radio_identity import (
    normalize_radio_identity,
    radio_identity_variants,
    radio_is_compatible_with_grantee,
)

logger = logging.getLogger(__name__)


def build_blank_fcc_reconciliation(records, grantee_code):
    """Return review candidates for blank-FCC radios and FCC primary records."""
    aliases = RadioAlias.objects.filter(
        is_active=True,
    ).filter(
        Q(grantee_code=grantee_code) | Q(grantee_code=''),
    ).select_related('radio', 'radio__manufacturer')
    blank_radios = {
        radio.id: radio
        for radio in Radio.objects.filter(
            Q(fcc_id='') | Q(fcc_id__isnull=True),
        ).select_related('manufacturer')
    }
    alias_index = {}
    for alias in aliases:
        if alias.radio_id in blank_radios:
            alias_index.setdefault(alias.normalized_alias, set()).add(
                alias.radio_id,
            )

    proposals = []
    seen_fcc_ids = set()
    for record in records:
        raw_fcc_id = record.get('FCCId', '')
        fcc_grantee, product_code = split_fcc_id(raw_fcc_id)
        if fcc_grantee != grantee_code or not product_code:
            continue
        fcc_id = canonical_fcc_id(raw_fcc_id, grantee_code)
        comparison_id = strip_fcc_id_hyphens(fcc_id)
        if comparison_id in seen_fcc_ids:
            continue
        seen_fcc_ids.add(comparison_id)
        keys = {
            normalize_radio_identity(value)
            for value in radio_identity_variants(product_code)
            if normalize_radio_identity(value)
        }
        matched_ids = set()
        match_types = set()
        for key in keys:
            for radio_id in alias_index.get(key, ()):
                radio = blank_radios.get(radio_id)
                if not radio or not radio_is_compatible_with_grantee(
                    radio,
                    grantee_code,
                    record.get('grantee', ''),
                ):
                    continue
                matched_ids.add(radio_id)
                match_types.add('model_alias')

        existing_owner = Radio.objects.filter(
            fcc_id__isnull=False,
        ).exclude(fcc_id='').filter(
            fcc_id__iexact=fcc_id,
        ).first()
        if existing_owner and len(matched_ids) == 0:
            continue

        if len(matched_ids) == 1:
            radio = blank_radios[next(iter(matched_ids))]
            if radio is None:
                continue
            proposals.append({
                'radio_id': radio.id,
                'brand': radio.brand,
                'model': radio.model,
                'fcc_id': fcc_id,
                'grantee_code': fcc_grantee,
                'product_code': product_code,
                'match_type': next(iter(match_types)),
                'confidence': 'HIGH',
                'reason': (
                    'Unique normalized product alias within FCC grantee.'
                    + (
                        f' FCC ID already belongs to radio '
                        f'{existing_owner.id} ({existing_owner.brand} '
                        f'{existing_owner.model}).'
                        if existing_owner else ''
                    )
                ),
                'status': (
                    FCCReconciliationCandidate.Status.CONFLICT
                    if existing_owner is not None
                    else FCCReconciliationCandidate.Status.REVIEW
                ),
                'conflict_radio_id': (
                    existing_owner.id if existing_owner else None
                ),
            })
        elif len(matched_ids) > 1:
            for radio_id in sorted(matched_ids):
                radio = blank_radios[radio_id]
                proposals.append({
                    'radio_id': radio.id,
                    'brand': radio.brand,
                    'model': radio.model,
                    'fcc_id': fcc_id,
                    'grantee_code': fcc_grantee,
                    'product_code': product_code,
                    'match_type': 'ambiguous_alias',
                    'confidence': 'LOW',
                    'reason': (
                        f"{len(matched_ids)} blank-FCC radios share this "
                        "normalized product alias."
                    ),
                    'status': FCCReconciliationCandidate.Status.CONFLICT,
                    'conflict_radio_id': None,
                })
        else:
            logger.info(
                "FCC reconciliation no match grantee=%s fcc_id=%s "
                "product_code=%s",
                grantee_code,
                fcc_id,
                product_code,
            )
    return proposals


def persist_reconciliation_candidates(proposals):
    candidates = []
    for proposal in proposals:
        candidate, _created = FCCReconciliationCandidate.objects.update_or_create(
            radio_id=proposal['radio_id'],
            fcc_id=proposal['fcc_id'],
            defaults={
                'grantee_code': proposal['grantee_code'],
                'product_code': proposal['product_code'],
                'match_type': proposal['match_type'],
                'confidence': proposal['confidence'],
                'reason': proposal['reason'],
                'status': proposal['status'],
                'conflict_radio_id': proposal.get('conflict_radio_id'),
            },
        )
        candidates.append(candidate)
    return candidates


def apply_reconciliation(candidate, user):
    """Assign and enrich one approved candidate; never merge/delete rows."""
    if candidate.status not in {
        FCCReconciliationCandidate.Status.REVIEW,
        FCCReconciliationCandidate.Status.APPROVED,
    }:
        return False, f"Candidate is {candidate.status}; no action taken."
    radio = candidate.radio
    if radio.fcc_id and (
        strip_fcc_id_hyphens(radio.fcc_id)
        != strip_fcc_id_hyphens(candidate.fcc_id)
    ):
        candidate.status = FCCReconciliationCandidate.Status.CONFLICT
        candidate.reason = (
            f"Radio already has FCC ID {radio.fcc_id}; no overwrite performed."
        )
        candidate.reviewed_at = timezone.now()
        candidate.reviewer = user
        candidate.save()
        return False, candidate.reason
    from .fcc_utils import fetch_and_sync_fcc_id

    radio.fcc_id = candidate.fcc_id
    radio.save(update_fields=['fcc_id'])
    added, updated, messages = fetch_and_sync_fcc_id(
        candidate.fcc_id,
        force_reload=True,
        honor_skip_lists=False,
        preserve_existing=True,
    )
    candidate.status = FCCReconciliationCandidate.Status.APPLIED
    candidate.reviewer = user
    candidate.reviewed_at = timezone.now()
    candidate.applied_at = timezone.now()
    candidate.reason = (
        f"Applied via FCC sync; added={added}, updated={updated}. "
        + ' '.join(str(message) for message in messages[-3:])
    )
    candidate.save()
    return True, candidate.reason
