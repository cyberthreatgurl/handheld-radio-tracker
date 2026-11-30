"""
Script to ingest FCC XML search results for radios, using results.xml for grantee code lookup.
"""
import os
import django
import xml.etree.ElementTree as ET

# Setup Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'radio_database.settings')
django.setup()

from radios.models import Radio
from radios.fcc_utils import (
    _sanitize_fcc_xml,
    _sync_radio_certifications,
)
from radios.fcc_import_service import (
    build_authorization_candidates,
    find_radio_import_matches,
)
from radios.fcc_import_filter import frequency_filter_options_from_values

XML_PATH = 'authorization_search_results.xml'  # Update path if needed
RESULTS_XML = os.path.join('data', 'results.xml')


def _parse_xml_file(filepath):
    """Parse an XML file, sanitizing malformed content before parsing.

    FCC XML responses often contain unescaped ampersands in company
    names and addresses, which cause xml.etree.ElementTree to fail.
    """
    with open(filepath, 'rb') as f:
        raw_bytes = f.read()
    try:
        raw = raw_bytes.decode('utf-8')
    except UnicodeDecodeError:
        raw = raw_bytes.decode('iso-8859-1', errors='replace')
    sanitized = _sanitize_fcc_xml(raw)
    return ET.fromstring(sanitized)


def load_grantee_map(results_xml):
    root = _parse_xml_file(results_xml)
    grantee_map = {}
    for row in root.findall('Row'):
        code = row.findtext('grantee_code', '').strip()
        name = row.findtext('grantee_name', '').strip()
        if code:
            grantee_map[code] = name
    return grantee_map


def parse_fcc_xml(xml_path, grantee_map):
    root = _parse_xml_file(xml_path)
    candidates, duplicate_rows = build_authorization_candidates(
        root,
        grantee_map,
        filter_options=frequency_filter_options_from_values(os.environ),
    )
    radios = []
    for candidate in candidates:
        if not candidate['should_import']:
            print(
                f"SKIP {candidate['fcc_id']} "
                f"{candidate['ignore_reasons']} "
                f"{candidate['frequency_ranges']}"
            )
            continue
        purpose = candidate.get('application_purpose', '')
        grant_date = candidate.get('grant_date', '')
        ranges = ', '.join(candidate.get('frequency_ranges', []))
        radios.append({
            **candidate,
            'notes': (
                f"FCC Grant Date: {grant_date}; Purpose: {purpose}; "
                f"Freq: {ranges} MHz"
            ),
        })
    print(
        f"Selected {len(radios)} of {len(candidates)} FCC IDs; "
        f"duplicate XML rows={len(duplicate_rows)}."
    )
    return radios


def ingest_radios(radios):
    count = 0
    skipped_existing = 0
    for radio_data in radios:
        fcc_matches, existing, _match_type = find_radio_import_matches(
            radio_data['fcc_id'],
            radio_data['brand'],
            radio_data['model'],
        )
        if fcc_matches or existing:
            skipped_existing += 1
            continue
        radio = Radio.objects.create(
            brand=radio_data['brand'],
            model=radio_data['model'],
            fcc_id=radio_data['fcc_id'],
            notes=radio_data['notes'],
            allowlist_terms=radio_data.get('matched_categories', []),
        )
        _sync_radio_certifications(
            radio,
            radio_data['fcc_id'],
            {
                'original_equipment_rows': radio_data.get(
                    'frequency_rows', [],
                ),
                'rule_parts': [],
            },
        )
        count += 1
    print(f"Imported {count} new radios (skipped {skipped_existing} already existing).")

if __name__ == '__main__':
    grantee_map = load_grantee_map(RESULTS_XML)
    radios = parse_fcc_xml(XML_PATH, grantee_map)
    ingest_radios(radios)
