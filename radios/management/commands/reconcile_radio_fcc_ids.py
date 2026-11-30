"""Preview and persist safe FCC-ID matches for radios without FCC IDs."""

import os
import xmltodict

os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from radios.fcc_reconciliation import (
    build_blank_fcc_reconciliation,
    persist_reconciliation_candidates,
)
from radios.fcc_utils import URL, _fcc_request_with_retry
from radios.models import Brand


class Command(BaseCommand):
    help = 'Find FCC IDs matching existing radios that have no FCC ID.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--grantee',
            help='Limit to one FCC grantee code.',
        )
        parser.add_argument(
            '--persist',
            action='store_true',
            help='Store review candidates in the database. No FCC IDs are applied.',
        )

    def handle(self, *args, **options):
        required_tables = {
            'radios_radioalias',
            'radios_fccreconciliationcandidate',
        }
        missing_tables = required_tables - set(connection.introspection.table_names())
        if missing_tables:
            raise CommandError(
                "Database schema is missing "
                f"{', '.join(sorted(missing_tables))}. Run "
                "`python manage.py migrate` before reconciliation."
            )
        grantees = Brand.objects.exclude(
            grantee_code__isnull=True,
        ).exclude(grantee_code='').order_by('grantee_code')
        requested = options.get('grantee')
        if requested:
            grantees = grantees.filter(grantee_code__iexact=requested.strip())

        proposed = 0
        conflicts = 0
        persisted = 0
        for brand in grantees:
            response = _fcc_request_with_retry(
                'get',
                f"{URL}fccId={brand.grantee_code}",
                impersonate='chrome124',
                timeout=15,
            )
            data = xmltodict.parse(response.text)
            records = (data.get('fCCIDInfoes') or {}).get('fccidInfo') or []
            if isinstance(records, dict):
                records = [records]
            proposals = build_blank_fcc_reconciliation(
                records,
                brand.grantee_code,
            )
            proposed += len(proposals)
            conflicts += sum(
                proposal['status'] == 'conflict' for proposal in proposals
            )
            if options['persist']:
                persisted += len(persist_reconciliation_candidates(proposals))
            for proposal in proposals:
                self.stdout.write(
                    f"{proposal['status'].upper()} "
                    f"radio_id={proposal['radio_id']} "
                    f"{proposal['brand']} {proposal['model']} -> "
                    f"{proposal['fcc_id']} "
                    f"({proposal['match_type']}/{proposal['confidence']})"
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Found {proposed} proposals, {conflicts} conflicts, "
                f"{persisted} persisted review records. No FCC IDs were applied."
            ),
        )
