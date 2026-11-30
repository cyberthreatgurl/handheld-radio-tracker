"""Bulk reconciliation tests for radios without FCC IDs."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from radios.fcc_reconciliation import (
    apply_reconciliation,
    build_blank_fcc_reconciliation,
)
from radios.models import FCCReconciliationCandidate, Radio


class FccReconciliationTest(TestCase):
    def test_builds_unique_product_alias_proposal(self):
        radio = Radio.objects.create(
            brand='Baofeng',
            model='UV-5RH',
        )

        proposals = build_blank_fcc_reconciliation(
            [{
                'FCCId': '2AJGM5RH',
                'grantee': 'Baofeng',
                'applicationPurpose': 'Original Equipment',
                'grantDate': '01/25/2024',
            }],
            '2AJGM',
        )

        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]['radio_id'], radio.id)
        self.assertEqual(proposals[0]['fcc_id'], '2AJGM-5RH')
        self.assertEqual(proposals[0]['confidence'], 'HIGH')

    def test_excludes_same_model_from_incompatible_grantee(self):
        Radio.objects.create(
            brand='Wouxun',
            model='5RH',
        )

        proposals = build_blank_fcc_reconciliation(
            [{
                'FCCId': '2AJGM5RH',
                'grantee': 'PO FUNG ELECTRONIC',
            }],
            '2AJGM',
        )

        self.assertEqual(proposals, [])

    def test_existing_fcc_id_without_blank_match_is_not_a_candidate(self):
        Radio.objects.create(
            brand='Baofeng',
            model='GM-5RH',
            fcc_id='2AJGM-5RH',
        )

        proposals = build_blank_fcc_reconciliation(
            [{
                'FCCId': '2AJGM5RH',
                'grantee': 'Baofeng',
            }],
            '2AJGM',
        )

        self.assertEqual(proposals, [])

    def test_apply_preserves_existing_radio_and_runs_enrichment(self):
        radio = Radio.objects.create(brand='Baofeng', model='5RH')
        candidate = FCCReconciliationCandidate.objects.create(
            radio=radio,
            fcc_id='2AJGM-5RH',
            grantee_code='2AJGM',
            product_code='5RH',
            match_type='model_alias',
            confidence='HIGH',
            reason='Unique alias',
        )
        user = User.objects.create_user(username='reviewer')

        with patch(
            'radios.fcc_utils.fetch_and_sync_fcc_id',
            return_value=(0, 1, ['Synced metadata']),
        ):
            applied, _message = apply_reconciliation(candidate, user)

        self.assertTrue(applied)
        self.assertEqual(Radio.objects.count(), 1)
        radio.refresh_from_db()
        self.assertEqual(radio.fcc_id, '2AJGM-5RH')
        candidate.refresh_from_db()
        self.assertEqual(
            candidate.status,
            FCCReconciliationCandidate.Status.APPLIED,
        )
