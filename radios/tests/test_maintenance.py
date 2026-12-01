"""Regression tests for the maintenance page storage gauge."""

# pylint: disable=no-member, missing-function-docstring
# no-member: Django ORM metaclass-based managers are undetectable by pylint
# missing-function-docstring: test methods are self-documenting by name

from collections import namedtuple
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from radios.models import FCCReconciliationCandidate, Radio

DiskUsage = namedtuple('DiskUsage', 'total used free')


class MaintenanceStorageGaugeTest(TestCase):
    """The maintenance page must surface artifacts storage usage."""

    def _login_staff(self):
        user = User.objects.create_user(
            username='staff',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(user)

    def test_gauge_renders_with_storage_context(self):
        self._login_staff()
        with patch(
            'radios.views.shutil.disk_usage',
            return_value=DiskUsage(total=100_000_000_000, used=37_500_000_000, free=62_500_000_000),
        ):
            response = self.client.get(reverse('maintenance'))

        self.assertEqual(response.status_code, 200)
        storage = response.context['storage']
        self.assertEqual(storage['percent_used'], 37.5)
        self.assertEqual(storage['needle_angle'], -22.5)
        self.assertEqual(storage['needle_color'], '#10b981')
        self.assertContains(response, 'Storage Used by Artifacts')
        self.assertContains(response, '37.5%')

    def test_gauge_shows_fallback_when_storage_unavailable(self):
        self._login_staff()
        with patch(
            'radios.views.shutil.disk_usage',
            side_effect=OSError('unavailable'),
        ):
            response = self.client.get(reverse('maintenance'))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['storage'])
        self.assertContains(response, 'Storage information unavailable.')


class MaintenanceFccLookupTest(TestCase):
    def setUp(self):
        staff = User.objects.create_user(
            username='staff',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(staff)

    def test_lookup_marks_present_and_missing_fcc_ids(self):
        existing = Radio.objects.create(
            brand='Known Radio',
            model='KG-UVD1P',
            fcc_id='2AJGM-KG-UVD1P',
        )
        api_xml = """<?xml version="1.0"?>
            <fCCIDInfoes>
              <fccidInfo>
                <FCCId>2AJGMKG-UVD1P</FCCId>
                <applicationPurpose>Original Equipment</applicationPurpose>
                <grantDate>01/01/2025</grantDate>
                <grantee>Known Radio</grantee>
              </fccidInfo>
              <fccidInfo>
                <FCCId>WVT-WOUXUN23</FCCId>
                <applicationPurpose>Original Equipment</applicationPurpose>
                <grantDate>04/21/2021</grantDate>
                <grantee>Wouxun</grantee>
              </fccidInfo>
            </fCCIDInfoes>
        """
        response_mock = SimpleNamespace(status_code=200, text=api_xml)

        with patch(
            'radios.views.curl_requests.get',
            return_value=response_mock,
        ):
            response = self.client.get(
                reverse('fcc_lookup'),
                {'q': '2AJGM'},
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['present_count'], 1)
        self.assertEqual(payload['missing_count'], 1)
        self.assertEqual(
            [record['databaseStatus'] for record in payload['records']],
            ['PRESENT', 'MISSING'],
        )
        self.assertEqual(payload['records'][0]['radioId'], existing.id)
        self.assertEqual(payload['records'][0]['databaseBrand'], 'Known Radio')
        self.assertIsNone(payload['records'][1]['radioId'])

    def test_lookup_marks_normalized_model_alias_as_present_alias(self):
        radio = Radio.objects.create(
            brand='Baofeng',
            model='UV-5RH',
            fcc_id='2AJGM-UV-5RH',
        )
        api_xml = """<fCCIDInfoes><fccidInfo>
            <FCCId>2AJGM-5RH</FCCId>
            <applicationPurpose>Original Equipment</applicationPurpose>
            <grantDate>01/25/2024</grantDate>
        </fccidInfo></fCCIDInfoes>"""
        with patch(
            'radios.views.curl_requests.get',
            return_value=SimpleNamespace(status_code=200, text=api_xml),
        ):
            response = self.client.get(
                reverse('fcc_lookup'),
                {'q': '2AJGM-5RH'},
            )

        record = response.json()['records'][0]
        self.assertEqual(record['databaseStatus'], 'PRESENT_ALIAS')
        self.assertEqual(record['matchType'], 'model_alias')
        self.assertEqual(record['radioId'], radio.id)

    def test_lookup_requires_staff_access(self):
        self.client.logout()

        response = self.client.get(
            reverse('fcc_lookup'),
            {'q': '2AJGM'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)

    def test_reconciliation_get_and_apply_are_explicit(self):
        radio = Radio.objects.create(
            brand='Baofeng',
            model='5RH',
        )
        candidate = FCCReconciliationCandidate.objects.create(
            radio=radio,
            fcc_id='2AJGM-5RH',
            grantee_code='2AJGM',
            product_code='5RH',
            match_type='model_alias',
            confidence='HIGH',
            reason='Unique normalized alias',
        )
        with patch(
            'radios.views.apply_reconciliation',
            return_value=(True, 'applied'),
        ) as apply:
            response = self.client.post(
                reverse('fcc_reconciliation'),
                {'candidate_ids': [candidate.id]},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['results'][0]['applied'])
        apply.assert_called_once()

    def test_force_grantee_documents_queues_matching_radios_only(self):
        matching = Radio.objects.create(
            brand='Tidradio',
            model='TD-H8',
            fcc_id='2AWL3-TDH8',
        )
        other = Radio.objects.create(
            brand='Baofeng',
            model='UV-5R',
            fcc_id='2AJGM-UV5R',
        )
        with patch(
            'radios.views._run_sync_grantee_documents',
        ), patch(
            'radios.views.threading.Thread',
        ) as thread:
            response = self.client.post(
                reverse('force_grantee_oet'),
                {'grantee_code': '2AWL3'},
            )

        self.assertEqual(response.status_code, 302)
        matching.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(matching.oet_sync_status, 'queued')
        self.assertEqual(other.oet_sync_status, 'not_checked')
        thread.assert_called_once()

    @patch('radios.views.threading.Thread')
    def test_radio_detail_first_view_queues_lazy_documents(self, thread):
        radio = Radio.objects.create(
            brand='Tidradio',
            model='TD-H8',
            fcc_id='2AWL3-TDH8',
        )

        response = self.client.get(
            reverse('radio_detail', args=[radio.id]),
        )

        self.assertEqual(response.status_code, 200)
        radio.refresh_from_db()
        self.assertEqual(radio.oet_sync_status, 'queued')
        thread.assert_called_once()

    def test_oet_status_endpoint_returns_current_worker_state(self):
        radio = Radio.objects.create(
            brand='Tidradio',
            model='TD-H8',
            fcc_id='2AWL3-TDH8',
            oet_sync_status='partial',
            oet_documents_discovered_count=12,
            oet_documents_downloaded_count=0,
        )

        response = self.client.get(
            reverse('radio_oet_sync_status', args=[radio.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'partial')
        self.assertEqual(response.json()['discovered'], 12)
