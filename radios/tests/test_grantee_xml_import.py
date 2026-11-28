"""Regression tests for the maintenance-page grantee XML importer."""

import base64
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from radios.models import Radio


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
                b'<Row><fcc_id>2A222-TEST</fcc_id></Row>'
                b'<Row><fcc_id>2A222-TEST</fcc_id></Row>'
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
            },
            {
                'brand': 'Test Brand',
                'grantee_code': '2A222',
                'fcc_id': '2A222-NEW',
                'model': 'NEW',
            },
        ]
        encoded = base64.b64encode(
            json.dumps(radio_data).encode('utf-8'),
        ).decode('ascii')

        with patch(
            'radios.views_import.validate_fcc_brand_assignment',
            return_value={'resolved_brand_name': 'Test Brand'},
        ), patch(
            'radios.views_import._classify_fcc_device',
            return_value=(True, []),
        ), self.assertLogs('radios.views_import', level='INFO') as logs:
            response = self.client.post(
                reverse('import_grantee_radios'),
                {
                    'confirm_import': '1',
                    'radio_data_b64': encoded,
                },
            )

        self.assertEqual(response.status_code, 302)
        output = '\n'.join(logs.output)
        self.assertIn('[NEW]', output)
        self.assertIn('[DUPLICATE_SKIPPED]', output)
        self.assertIn('fcc_id=2A222-NEW', output)
        self.assertIn('fcc_id=2A222-EXISTING', output)
        self.assertIn('grantee_id=2A222', output)
