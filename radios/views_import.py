from django.shortcuts import render, redirect
from django.contrib import messages
from django.conf import settings
from django.core import signing
import logging
from collections import Counter
from .forms import ImportGranteeXMLForm
from .models import Radio, IgnoredGrantee
from .fcc_validation import validate_fcc_brand_assignment
from .fcc_utils import (
    _detect_noaa_and_bluetooth,
    _ensure_grantee_brand_and_manufacturer,
    _extract_original_equipment_summary,
    _sanitize_fcc_xml,
    _sync_radio_certifications,
)
from .fcc_id_utils import (
    split_fcc_id,
)
from .fcc_import_filter import (
    classify_fcc_frequency_rows,
    frequency_filter_options_from_values,
)
from .fcc_import_service import (
    build_authorization_candidates,
    find_radio_import_matches,
    mark_database_duplicate_outcomes,
)
from .accounts_decorators import staff_required
import xml.etree.ElementTree as ET
import os

RESULTS_XML = os.path.join(settings.BASE_DIR, 'data', 'results.xml')
logger = logging.getLogger(__name__)
_IMPORT_TOKEN_SALT = 'radios.authorization-xml-import'

def _actor_label(request):
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        return str(user)
    return 'anonymous'


def sanitize_xml_content(content):
    """
    Sanitize XML content to fix common issues like unescaped ampersands.
    FCC XML files often have '&' instead of '&amp;' in company names.
    """
    return _sanitize_fcc_xml(content)


def load_grantee_map(results_xml):
    with open(results_xml, 'r', encoding='iso-8859-1') as registry_file:
        root = ET.fromstring(sanitize_xml_content(registry_file.read()))
    grantee_map = {}
    for row in root.findall('Row'):
        code = row.findtext('grantee_code', '').strip()
        name = row.findtext('grantee_name', '').strip()
        if code:
            grantee_map[code] = name
    return grantee_map


def _secondary_metadata_from_import_data(data):
    rows = data.get('frequency_rows') or []
    if not rows:
        lower = (data.get('lower_freq_mhz') or '').strip()
        upper = (data.get('upper_freq_mhz') or '').strip()
        if lower or upper:
            rows = [{
                'grant_date': data.get('grant_date', ''),
                'lower_freq_mhz': lower,
                'upper_freq_mhz': upper,
                'power_output': data.get('power_output', ''),
                'emission_designator': data.get(
                    'emission_designator', '',
                ),
            }]
    return {
        'text_blob': data.get('text_blob', ''),
        'rule_parts': data.get('rule_parts', []),
        'original_equipment_rows': list(rows),
    }


def _frequency_decision(data, bypass_filter=False):
    metadata = _secondary_metadata_from_import_data(data)
    return classify_fcc_frequency_rows(
        data.get('fcc_id', ''),
        metadata['original_equipment_rows'],
        applicant_name=data.get('applicant_name', ''),
        options=frequency_filter_options_from_values(
            os.environ,
            bypass_filter=bypass_filter,
        ),
    )


_build_authorization_candidates = build_authorization_candidates


@staff_required
def import_grantee_radios(request):
    if request.method == 'POST':
        logger.info("User action xml_import submit actor=%s", _actor_label(request))
        # Check if this is confirmation of a preview (radio_data passed via hidden field)
        if (
            'confirm_import' in request.POST
            and 'radio_data_token' in request.POST
        ):
            radio_data_token = request.POST.get('radio_data_token', '')
            overwrite = request.POST.get('overwrite_records') == 'on'
            bypass_filter = request.POST.get('bypass_filter') == 'on'
            dry_run = request.POST.get('dry_run') == 'on'
            try:
                radio_list = signing.loads(
                    radio_data_token,
                    salt=_IMPORT_TOKEN_SALT,
                    max_age=86400,
                )
            except (
                ValueError,
                signing.BadSignature,
            ) as e:
                logger.exception("XML import confirmation decode error actor=%s", _actor_label(request))
                messages.error(request, f"Invalid import data. Please try again. ({e})")
                return redirect('import_grantee_radios')
            
            created_count = 0
            updated_count = 0
            skipped_count = 0
            filter_skip_reasons = Counter()
            total_records = len(radio_list)
            
            # Get grantee info from first record
            grantee_code = radio_list[0]['grantee_code'] if radio_list else ''
            grantee_name = radio_list[0]['brand'] if radio_list else ''
            for data in radio_list:
                brand = data['brand']
                model = data['model']
                g_code = data['grantee_code']
                if IgnoredGrantee.is_ignored(g_code):
                    skipped_count += 1
                    logger.info(
                        "XML import [IGNORED_GRANTEE] "
                        "source=authorization_xml actor=%s grantee_id=%s "
                        "grantee_name=%s",
                        _actor_label(request),
                        g_code,
                        brand,
                    )
                    continue
                fcc_id = data.get('fcc_id', '').strip()
                if not fcc_id:
                    fcc_id = (
                        f"{g_code}{model}"
                        if '-' not in model
                        else f"{g_code}-{model}"
                    )
                decision = _frequency_decision(data, bypass_filter=bypass_filter)
                if not decision.should_import:
                    skipped_count += 1
                    filter_skip_reasons.update(decision.ignore_reasons)
                    logger.info(
                        "XML import [FILTER_SKIPPED] source=authorization_xml "
                        "actor=%s fcc_id=%s grantee_id=%s brand=%s model=%s "
                        "ranges=%s ignore_reasons=%s",
                        _actor_label(request),
                        fcc_id,
                        g_code,
                        brand,
                        model,
                        decision.ranges_for_log,
                        decision.ignore_reasons,
                    )
                    continue
                if dry_run:
                    logger.info(
                        "XML import [DRY_RUN] source=authorization_xml "
                        "actor=%s fcc_id=%s grantee_id=%s brand=%s model=%s "
                        "matched_categories=%s ranges=%s",
                        _actor_label(request),
                        fcc_id,
                        g_code,
                        brand,
                        model,
                        decision.matched_categories,
                        decision.ranges_for_log,
                    )
                    continue

                validation = validate_fcc_brand_assignment(fcc_id, brand)
                if validation.get('status') == 'white_label_possible':
                    logger.info(
                        "FCC validation white-label candidate source=xml_import actor=%s fcc_id=%s inferred_grantee=%s grantee_brand=%s provided_brand=%s resolved_brand=%s",
                        _actor_label(request),
                        fcc_id,
                        validation.get('inferred_grantee_code', ''),
                        validation.get('grantee_brand_name', ''),
                        validation.get('provided_brand_name', ''),
                        validation.get('resolved_brand_name', ''),
                    )
                elif validation.get('status') == 'invalid_fcc_id':
                    logger.warning(
                        "FCC validation invalid id source=xml_import actor=%s fcc_id=%s provided_brand=%s",
                        _actor_label(request),
                        fcc_id,
                        validation.get('provided_brand_name', ''),
                    )

                resolved_brand = validation.get('resolved_brand_name') or brand

                sec_meta = _secondary_metadata_from_import_data(data)
                sec_meta['rule_parts'] = list(
                    sec_meta.get('rule_parts', []),
                )
                primary = {
                    'FCCId': fcc_id,
                    'grantee': brand,
                    'grantDate': data.get('grant_date', ''),
                    'applicationPurpose': data.get(
                        'application_purpose', '',
                    ),
                }
                equipment_summary = _extract_original_equipment_summary(
                    primary,
                    sec_meta,
                )
                noaa_wx, bluetooth = _detect_noaa_and_bluetooth(
                    equipment_summary,
                    sec_meta,
                )
                import_notes = (
                    f"FCC Grant Date: {data.get('grant_date', '') or 'N/A'} "
                    f"| Purpose: "
                    f"{data.get('application_purpose', '') or 'N/A'}"
                )

                auth_brand, auth_mfr = _ensure_grantee_brand_and_manufacturer(
                    g_code,
                    brand,
                )
                if (
                    auth_brand
                    and data.get('country')
                    and not auth_brand.country
                ):
                    auth_brand.country = data['country']
                    auth_brand.save(update_fields=['country'])

                fcc_matches, existing_radio, match_type = find_radio_import_matches(
                    fcc_id,
                    resolved_brand,
                    model,
                )
                if existing_radio is None and fcc_matches:
                    existing_radio = fcc_matches[0]

                if existing_radio is None:
                    radio_obj = Radio.objects.create(
                        brand=resolved_brand,
                        model=model,
                        fcc_id=fcc_id,
                        manufacturer=auth_mfr,
                        notes=import_notes,
                        grant_date=equipment_summary.get('grant_date'),
                        freq_bands_tx=equipment_summary.get(
                            'freq_bands_tx', '',
                        ),
                        noaa_wx=noaa_wx,
                        bluetooth=bluetooth,
                        allowlist_terms=list(
                            decision.matched_categories,
                        ),
                    )
                    _sync_radio_certifications(
                        radio_obj,
                        fcc_id,
                        sec_meta,
                    )
                    created_count += 1
                    logger.info(
                        "XML import [NEW] source=authorization_xml actor=%s "
                        "radio_id=%s brand=%s model=%s fcc_id=%s "
                        "grantee_id=%s validation_status=%s overwrite=%s",
                        _actor_label(request),
                        radio_obj.id,
                        resolved_brand,
                        model,
                        fcc_id,
                        g_code,
                        validation.get('status', ''),
                        overwrite,
                    )
                elif overwrite:
                    radio_obj = existing_radio
                    radio_obj.brand = resolved_brand
                    radio_obj.model = model
                    radio_obj.fcc_id = fcc_id
                    radio_obj.manufacturer = auth_mfr
                    if import_notes not in radio_obj.notes:
                        radio_obj.notes = (
                            f"{import_notes}\n{radio_obj.notes}"
                        ).strip()
                    if equipment_summary.get('grant_date'):
                        radio_obj.grant_date = equipment_summary['grant_date']
                    if equipment_summary.get('freq_bands_tx'):
                        radio_obj.freq_bands_tx = equipment_summary[
                            'freq_bands_tx'
                        ]
                    radio_obj.noaa_wx = radio_obj.noaa_wx or noaa_wx
                    radio_obj.bluetooth = radio_obj.bluetooth or bluetooth
                    radio_obj.allowlist_terms = sorted(set(
                        (radio_obj.allowlist_terms or [])
                        + list(decision.matched_categories)
                    ))
                    radio_obj.save()
                    updated_count += 1
                    _sync_radio_certifications(
                        radio_obj,
                        fcc_id,
                        sec_meta,
                    )
                    logger.info(
                        "XML import [DUPLICATE_UPDATED] "
                        "source=authorization_xml actor=%s radio_id=%s "
                        "brand=%s model=%s fcc_id=%s grantee_id=%s "
                        "validation_status=%s overwrite=%s",
                        _actor_label(request),
                        radio_obj.id,
                        resolved_brand,
                        model,
                        fcc_id,
                        g_code,
                        validation.get('status', ''),
                        overwrite,
                    )
                elif match_type == 'model_alias':
                    radio_obj = existing_radio
                    radio_obj.fcc_id = fcc_id
                    radio_obj.manufacturer = auth_mfr
                    radio_obj.allowlist_terms = sorted(set(
                        (radio_obj.allowlist_terms or [])
                        + list(decision.matched_categories)
                    ))
                    radio_obj.save()
                    updated_count += 1
                    _sync_radio_certifications(
                        radio_obj,
                        fcc_id,
                        sec_meta,
                    )
                    logger.info(
                        "XML import [DUPLICATE_UPDATED_ALIAS] "
                        "source=authorization_xml actor=%s radio_id=%s "
                        "brand=%s model=%s fcc_id=%s grantee_id=%s "
                        "match_type=%s",
                        _actor_label(request),
                        radio_obj.id,
                        radio_obj.brand,
                        radio_obj.model,
                        fcc_id,
                        g_code,
                        match_type,
                    )
                else:
                    skipped_count += 1
                    logger.info(
                        "XML import [DUPLICATE_SKIPPED] "
                        "source=authorization_xml actor=%s radio_id=%s "
                        "brand=%s model=%s fcc_id=%s grantee_id=%s "
                        "reason=exists validation_status=%s overwrite=%s",
                        _actor_label(request),
                        existing_radio.id,
                        resolved_brand,
                        model,
                        fcc_id,
                        g_code,
                        validation.get('status', ''),
                        overwrite,
                    )

            logger.info(
                "XML import confirmation result actor=%s total=%s created=%s "
                "updated=%s skipped=%s overwrite=%s dry_run=%s "
                "bypass_filter=%s filter_reasons=%s",
                _actor_label(request),
                total_records,
                created_count,
                updated_count,
                skipped_count,
                overwrite,
                dry_run,
                bypass_filter,
                dict(sorted(filter_skip_reasons.items())),
            )
            
            # Build detailed success message
            msg_parts = [f"Grantee {grantee_code} ({grantee_name}): Processed {total_records} records"]
            if created_count:
                msg_parts.append(f"{created_count} new radios added")
            if updated_count:
                msg_parts.append(f"{updated_count} existing radios updated")
            if skipped_count:
                msg_parts.append(f"{skipped_count} duplicates skipped")
            messages.success(request, " • ".join(msg_parts))
            return redirect('import_grantee_radios')
        
        # Initial upload - parse XML and show preview
        form = ImportGranteeXMLForm(request.POST, request.FILES)
        if form.is_valid():
            xml_file = form.cleaned_data['xml_file']
            overwrite = form.cleaned_data.get('overwrite_records', False)
            bypass_filter = form.cleaned_data.get('bypass_filter', False)
            dry_run = form.cleaned_data.get('dry_run', False)
            logger.info(
                "XML upload attempt actor=%s filename=%s size=%s overwrite=%s "
                "dry_run=%s bypass_filter=%s",
                _actor_label(request),
                getattr(xml_file, 'name', ''),
                getattr(xml_file, 'size', 0),
                overwrite,
                dry_run,
                bypass_filter,
            )
            
            raw_xml = xml_file.read()
            try:
                xml_content = raw_xml.decode('utf-8')
            except UnicodeDecodeError:
                xml_content = raw_xml.decode('iso-8859-1', errors='replace')
            
            xml_content = sanitize_xml_content(xml_content)
            
            # Parse sanitized XML
            try:
                root = ET.fromstring(xml_content)
            except ET.ParseError as e:
                logger.exception("XML parse error actor=%s filename=%s", _actor_label(request), getattr(xml_file, 'name', ''))
                messages.error(request, f"XML parsing error: {e}")
                return render(request, 'radios/import_grantee_radios.html', {'form': form})
            
            # Load grantee code -> name map
            try:
                grantee_map = load_grantee_map(RESULTS_XML)
            except (OSError, ET.ParseError) as e:
                logger.exception(
                    "Grantee registry unavailable actor=%s path=%s",
                    _actor_label(request),
                    RESULTS_XML,
                )
                messages.error(
                    request,
                    "The FCC grantee registry is unavailable. "
                    "Please rebuild the application image or restore "
                    f"the file at {RESULTS_XML}. ({e})",
                )
                return render(
                    request,
                    'radios/import_grantee_radios.html',
                    {'form': form},
                )
            
            preview, duplicate_row_ids = _build_authorization_candidates(
                root,
                grantee_map,
                filter_options=frequency_filter_options_from_values(
                    os.environ,
                    bypass_filter=bypass_filter,
                ),
            )
            mark_database_duplicate_outcomes(preview)
            for duplicate_fcc_id in duplicate_row_ids:
                grantee_code, _ = split_fcc_id(duplicate_fcc_id)
                logger.info(
                    "XML import [DUPLICATE_IN_UPLOAD] "
                    "source=authorization_xml actor=%s fcc_id=%s "
                    "grantee_id=%s",
                    _actor_label(request),
                    duplicate_fcc_id,
                    grantee_code,
                )
            for candidate in preview:
                outcome = (
                    'FILTER_SKIPPED'
                    if not candidate['should_import']
                    else 'DUPLICATE_IN_DATABASE'
                    if candidate['database_outcome'] == 'DUPLICATE'
                    else 'NEW_IN_UPLOAD'
                )
                logger.info(
                    "XML import [%s] source=authorization_xml actor=%s "
                    "fcc_id=%s grantee_id=%s brand=%s model=%s ranges=%s "
                    "matched_categories=%s ignore_reasons=%s "
                    "database_duplicate_by=%s",
                    outcome,
                    _actor_label(request),
                    candidate['fcc_id'],
                    candidate['grantee_code'],
                    candidate['brand'],
                    candidate['model'],
                    candidate['frequency_ranges'],
                    candidate['matched_categories'],
                    candidate['ignore_reasons'],
                    candidate['database_duplicate_by'],
                )

            logger.info(
                "XML preview generated actor=%s records=%s importable=%s "
                "filter_skipped=%s duplicate_rows=%s dry_run=%s "
                "bypass_filter=%s filter_reasons=%s",
                _actor_label(request),
                len(preview),
                sum(1 for row in preview if row['should_import']),
                sum(1 for row in preview if not row['should_import']),
                len(duplicate_row_ids),
                dry_run,
                bypass_filter,
                dict(sorted(Counter(
                    reason
                    for row in preview
                    for reason in row['ignore_reasons']
                ).items())),
            )
            radio_data_token = signing.dumps(
                preview,
                salt=_IMPORT_TOKEN_SALT,
                compress=True,
            )
            return render(request, 'radios/import_grantee_radios.html', {
                'form': form,
                'preview': preview,
                'overwrite': overwrite,
                'dry_run': dry_run,
                'bypass_filter': bypass_filter,
                'radio_data_token': radio_data_token,
            })
    else:
        logger.info("User action xml_import view actor=%s", _actor_label(request))
        form = ImportGranteeXMLForm()
    return render(request, 'radios/import_grantee_radios.html', {'form': form})
