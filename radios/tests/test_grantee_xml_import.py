"""Regression tests for the maintenance-page grantee XML importer."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import signing
from django.test import TestCase
from django.urls import reverse

from radios.models import Radio, RadioCertification
from radios.fcc_import_service import mark_database_duplicate_outcomes


class GranteeXmlImportTest(TestCase):
    """The importer must fail safely when its registry asset is missing."""

    def setUp(self):
        staff = User.objects.create_user(
            username='staff',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(staff)

    def test_missing_grantee_registry_returns_an_error_not_a_server_error(self):
        xml_file = SimpleUploadedFile(
            'grantee.xml',
            (
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<Results><Row><fcc_id>2A222-TEST</fcc_id></Row></Results>'
            ),
            content_type='text/xml',
        )

        with patch(
            'radios.views_import.RESULTS_XML',
            '/app/data/results.xml',
        ), patch(
            'radios.views_import.load_grantee_map',
            side_effect=FileNotFoundError(
                2,
                'No such file or directory',
                '/app/data/results.xml',
            ),
        ):
            response = self.client.post(
                reverse('import_grantee_radios'),
                {'xml_file': xml_file},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'FCC grantee registry is unavailable')

    def test_preview_logs_new_and_duplicate_fcc_ids(self):
        xml_file = SimpleUploadedFile(
            'grantee.xml',
            (
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<Results>'
                b'<Row><fcc_id>2A222-TEST</fcc_id>'
                b'<lower_freq_mhz>144</lower_freq_mhz>'
                b'<upper_freq_mhz>148</upper_freq_mhz></Row>'
                b'<Row><fcc_id>2A222-TEST</fcc_id>'
                b'<lower_freq_mhz>144</lower_freq_mhz>'
                b'<upper_freq_mhz>148</upper_freq_mhz></Row>'
                b'</Results>'
            ),
            content_type='text/xml',
        )

        with patch(
            'radios.views_import.load_grantee_map',
            return_value={'2A222': 'Test Brand'},
        ), self.assertLogs('radios.views_import', level='INFO') as logs:
            response = self.client.post(
                reverse('import_grantee_radios'),
                {'xml_file': xml_file},
            )

        self.assertEqual(response.status_code, 200)
        output = '\n'.join(logs.output)
        self.assertIn(
            '[NEW_IN_UPLOAD]',
            output,
        )
        self.assertIn(
            '[DUPLICATE_IN_UPLOAD]',
            output,
        )
        self.assertIn('fcc_id=2A222-TEST', output)
        self.assertIn('grantee_id=2A222', output)

    def test_confirmation_logs_new_and_duplicate_database_records(self):
        Radio.objects.create(
            brand='Test Brand',
            model='EXISTING',
            fcc_id='2A222-EXISTING',
        )
        radio_data = [
            {
                'brand': 'Test Brand',
                'grantee_code': '2A222',
                'fcc_id': '2A222-EXISTING',
                'model': 'EXISTING',
                'frequency_rows': [{
                    'lower_freq_mhz': '144',
                    'upper_freq_mhz': '148',
                }],
            },
            {
                'brand': 'Test Brand',
                'grantee_code': '2A222',
                'fcc_id': '2A222-NEW',
                'model': 'NEW',
                'frequency_rows': [{
                    'lower_freq_mhz': '144',
                    'upper_freq_mhz': '148',
                }],
            },
        ]
        encoded = signing.dumps(
            radio_data,
            salt='radios.authorization-xml-import',
            compress=True,
        )

        with patch(
            'radios.views_import.validate_fcc_brand_assignment',
            return_value={'resolved_brand_name': 'Test Brand'},
        ), self.assertLogs('radios.views_import', level='INFO') as logs:
            response = self.client.post(
                reverse('import_grantee_radios'),
                {
                    'confirm_import': '1',
                    'radio_data_token': encoded,
                },
            )

        self.assertEqual(response.status_code, 302)
        output = '\n'.join(logs.output)
        self.assertIn('[NEW]', output)
        self.assertIn('[DUPLICATE_SKIPPED]', output)
        self.assertIn('fcc_id=2A222-NEW', output)
        self.assertIn('fcc_id=2A222-EXISTING', output)
        self.assertIn('grantee_id=2A222', output)

    def test_preview_aggregates_mixed_rows_at_fcc_id_level(self):
        xml_file = SimpleUploadedFile(
            'mixed.xml',
            (
                b'<Results>'
                b'<Row><fcc_id>2A222-MIXED</fcc_id>'
                b'<lower_freq_mhz>2402</lower_freq_mhz>'
                b'<upper_freq_mhz>2480</upper_freq_mhz></Row>'
                b'<Row><fcc_id>2A222-MIXED</fcc_id>'
                b'<lower_freq_mhz>144</lower_freq_mhz>'
                b'<upper_freq_mhz>148</upper_freq_mhz></Row>'
                b'</Results>'
            ),
            content_type='text/xml',
        )
        with patch(
            'radios.views_import.load_grantee_map',
            return_value={'2A222': 'Test Brand'},
        ):
            response = self.client.post(
                reverse('import_grantee_radios'),
                {'xml_file': xml_file},
            )

        preview = response.context['preview']
        self.assertEqual(len(preview), 1)
        self.assertEqual(len(preview[0]['frequency_rows']), 2)
        self.assertTrue(preview[0]['should_import'])
        self.assertEqual(preview[0]['matched_categories'], ['AMATEUR_2M'])
        self.assertIn('IGNORE_GHZ', preview[0]['ignore_reasons'])

    def test_confirmation_creates_certification_rows_and_respects_dry_run(self):
        candidate = {
            'brand': 'Test Brand',
            'grantee_code': '2A222',
            'fcc_id': '2A222-CERT',
            'model': 'CERT',
            'frequency_rows': [
                {
                    'grant_date': '11/20/2026',
                    'lower_freq_mhz': '144',
                    'upper_freq_mhz': '148',
                    'emission_designator': '16K0F3E',
                },
                {
                    'grant_date': '11/20/2026',
                    'lower_freq_mhz': '420',
                    'upper_freq_mhz': '450',
                    'emission_designator': '7K60FXD',
                },
            ],
        }
        payload = {
            'confirm_import': '1',
            'radio_data_token': signing.dumps(
                [candidate],
                salt='radios.authorization-xml-import',
            ),
        }
        with patch(
            'radios.views_import.validate_fcc_brand_assignment',
            return_value={'resolved_brand_name': 'Test Brand'},
        ):
            response = self.client.post(
                reverse('import_grantee_radios'),
                {**payload, 'dry_run': 'on'},
            )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Radio.objects.filter(fcc_id='2A222-CERT').exists(),
        )

        with patch(
            'radios.views_import.validate_fcc_brand_assignment',
            return_value={'resolved_brand_name': 'Test Brand'},
        ):
            self.client.post(
                reverse('import_grantee_radios'),
                payload,
            )
        radio = Radio.objects.get(fcc_id='2A222-CERT')
        self.assertEqual(
            RadioCertification.objects.filter(radio=radio).count(),
            2,
        )

    def test_confirmation_rejects_tampered_preview_token(self):
        response = self.client.post(
            reverse('import_grantee_radios'),
            {
                'confirm_import': '1',
                'radio_data_token': 'tampered-token',
            },
        )

        self.assertRedirects(
            response,
            reverse('import_grantee_radios'),
            fetch_redirect_response=False,
        )
        self.assertFalse(Radio.objects.exists())

    def test_preview_marks_scoped_model_alias_as_duplicate(self):
        Radio.objects.create(
            brand='Baofeng',
            model='UV-5RH',
            fcc_id='2AJGM-UV-5RH',
        )
        candidates = [{
            'fcc_id': '2AJGM-5RH',
            'grantee_code': '2AJGM',
            'brand': 'Baofeng',
            'model': '5RH',
        }]

        marked = mark_database_duplicate_outcomes(candidates)

        self.assertEqual(marked[0]['database_outcome'], 'DUPLICATE')
        self.assertEqual(marked[0]['database_duplicate_by'], 'model_alias')
