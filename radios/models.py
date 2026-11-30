"""
Radio tracker database models.

Brand, Radio, Manufacturer, and supporting models for the
ham radio equipment database.
"""
# pylint: disable=no-member, broad-except, global-statement, too-few-public-methods, too-many-ancestors, import-outside-toplevel, too-many-branches
# no-member: Django ORM metaclass-based managers are undetectable by pylint
# broad-except: intentionally broad at module boundary call-sites
# global-statement: used sparingly for module-level singleton patterns
# too-few-public-methods, too-many-ancestors: normal for Django model classes
# import-outside-toplevel: lazy imports avoid circular deps in model methods
# too-many-branches: Radio.save() branching reflects real-world FCC ID logic

import calendar
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone


logger = logging.getLogger(__name__)


def normalize_grantee_code(value):
    """Strip whitespace and uppercase a grantee code string."""
    return (value or '').strip().upper()


def _add_months(value, months):
    """Add ``months`` calendar months to a datetime, clamping the day."""
    month = value.month - 1 + months
    year = value.year + month // 12
    month = month % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


class Brand(models.Model):
    """Model representing a radio manufacturer with FCC Grantee Code"""

    name = models.CharField(
        max_length=200, unique=True,
        help_text="Official manufacturer/brand name",
    )
    alias = models.CharField(
        max_length=100, blank=True,
        help_text="Short/common brand alias (e.g., Senhaix, Baofeng)",
    )
    grantee_code = models.CharField(
        max_length=20, unique=True, blank=True, null=True,
        help_text="FCC Grantee Code (e.g., 2AJGM, 2AZSA)",
    )
    full_name = models.CharField(
        max_length=500, blank=True,
        help_text="Full legal company name",
    )
    website = models.URLField(
        max_length=500, blank=True,
        help_text="Official website",
    )
    country = models.CharField(
        max_length=100, blank=True,
        help_text="Country of origin",
    )
    parent_brand = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='subsidiaries',
        help_text="Select primary brand if this is a subsidiary "
                  "or shell company (e.g., EVOTE -> Wouxun)",
    )
    white_label_vendors = models.CharField(
        max_length=500, blank=True,
        help_text="Comma-separated list of white label vendors",
    )
    notes = models.TextField(
        blank=True,
        help_text="Additional notes about the manufacturer",
    )

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_modified_date = models.DateTimeField(auto_now=True, null=True, blank=True, db_index=True)

    class Meta:
        """Model options: default ordering, verbose names, indexes."""
        ordering = ['name']
        verbose_name = 'Brand'
        verbose_name_plural = 'Brands'
        indexes = [
            models.Index(fields=['grantee_code']),
            models.Index(fields=['alias']),
        ]

    def __str__(self):
        parts = []
        if self.name:
            parts.append(self.name)
        if self.full_name and self.full_name != self.name:
            parts.append(f"[{self.full_name}]")
        if self.alias:
            parts.append(f"({self.alias})")
        if self.grantee_code:
            parts.append(f"FCC: {self.grantee_code}")
        return " - ".join(parts)

    def delete(self, *args, **kwargs):
        return delete_brand_and_related(self, *args, **kwargs)


class IgnoredGrantee(models.Model):
    """FCC grantee codes that should be excluded from sync/import workflows."""

    grantee_code = models.CharField(
        max_length=20,
        unique=True,
        db_index=True,
        help_text="FCC grantee code to exclude from sync/import workflows.",
    )
    reason = models.CharField(
        max_length=255,
        blank=True,
        help_text="Short reason this grantee should be ignored.",
    )
    notes = models.TextField(
        blank=True,
        help_text="Optional notes about why this grantee is out of scope.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['grantee_code']
        verbose_name = 'Ignored Grantee ID'
        verbose_name_plural = 'Ignored Grantee IDs'

    def __str__(self):
        if self.reason:
            return f"{self.grantee_code} - {self.reason}"
        return self.grantee_code

    def save(self, *args, **kwargs):
        self.grantee_code = normalize_grantee_code(self.grantee_code)
        super().save(*args, **kwargs)

    @classmethod
    def ignored_codes(cls):
        """Return list of all grantee codes that should be ignored."""
        return list(cls.objects.values_list('grantee_code', flat=True))

    @classmethod
    def is_ignored(cls, grantee_code):
        """Return True if the given grantee code is in the ignore list."""
        normalized_code = normalize_grantee_code(grantee_code)
        if not normalized_code:
            return False
        return cls.objects.filter(grantee_code=normalized_code).exists()


class SyncSkippedGrantee(models.Model):
    """FCC grantee codes to skip during bulk FCC sync
    ('Update All Known Grantees').

    Unlike ``IgnoredGrantee`` (which completely blocks import workflows), this
    model simply skips the grantee during ``--all-grantees`` sync operations.
    Existing radios from these grantees remain in the database and are updated
    via other pathways (e.g. individual FCC ID lookups).
    """

    grantee_code = models.CharField(
        max_length=20,
        unique=True,
        db_index=True,
        help_text="FCC grantee code to skip during bulk FCC sync (--all-grantees).",
    )
    reason = models.CharField(
        max_length=255,
        blank=True,
        help_text="Short reason this grantee is skipped during sync "
                  "(e.g. 'Rarely adds new models').",
    )
    notes = models.TextField(
        blank=True,
        help_text="Optional notes about why this grantee is out of sync scope.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['grantee_code']
        verbose_name = 'Sync-Skipped Grantee ID'
        verbose_name_plural = 'Sync-Skipped Grantee IDs'

    def __str__(self):
        if self.reason:
            return f"{self.grantee_code} - {self.reason}"
        return self.grantee_code

    def save(self, *args, **kwargs):
        self.grantee_code = normalize_grantee_code(self.grantee_code)
        super().save(*args, **kwargs)

    @classmethod
    def skipped_codes(cls):
        """Return all grantee codes that should be skipped during bulk sync."""
        return list(cls.objects.values_list('grantee_code', flat=True))


class RadioServiceType(models.Model):
    """Service classification for a radio (GMRS, FRS, Amateur, etc.)."""

    name = models.CharField(max_length=100, unique=True)
    rule_part = models.CharField(
        max_length=100, blank=True,
        help_text="Corresponding 47 CFR part, e.g. 'Part 95E'",
    )
    description = models.TextField(blank=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['sort_order', 'name']
        verbose_name = 'Radio Service Type'
        verbose_name_plural = 'Radio Service Types'

    def __str__(self):
        if self.rule_part:
            return f"{self.name} ({self.rule_part})"
        return self.name


class RadioCertification(models.Model):
    """A single FCC grant/certification for a radio model.

    A radio can have multiple certifications (e.g. Part 90 + Part 95E
    dual-certified). Each row holds per-grant metadata: rule parts,
    frequency range, power output, and emission designators.
    """

    class AuthorizationType(models.TextChoices):
        """FCC authorization type choices."""
        CERTIFICATION = 'certification', 'Certification'
        SDOC = 'sdoc', ("Supplier's Declaration of Conformity (SDoC)")
        VERIFICATION = 'verification', 'Verification'

    radio = models.ForeignKey(
        'Radio', on_delete=models.CASCADE,
        related_name='certifications',
    )
    fcc_id = models.CharField(
        max_length=50, blank=True,
        help_text="May differ from radio.fcc_id for Change-in-ID grants",
    )
    grant_date = models.DateField(null=True, blank=True)
    authorization_type = models.CharField(
        max_length=20, choices=AuthorizationType.choices,
        blank=True, default='certification',
    )
    rule_parts = models.CharField(
        max_length=500, blank=True,
        help_text="Comma-separated 47 CFR parts, e.g. 'Part 95E, Part 90'",
    )
    freq_range_lower_mhz = models.DecimalField(
        max_digits=12, decimal_places=6, null=True, blank=True,
    )
    freq_range_upper_mhz = models.DecimalField(
        max_digits=12, decimal_places=6, null=True, blank=True,
    )
    power_output_watts = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True,
    )
    power_type = models.CharField(
        max_length=20, blank=True,
        help_text="ERP, EIRP, or Conducted",
    )
    emission_designators = models.CharField(
        max_length=500, blank=True,
        help_text="Comma-separated, e.g. '11K0F3E, 7K60FXD'",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, indexes, verbose names."""
        ordering = ['-grant_date']
        indexes = [
            models.Index(fields=['radio', 'fcc_id']),
        ]
        verbose_name = 'Radio Certification'
        verbose_name_plural = 'Radio Certifications'

    def __str__(self):
        parts = [str(self.radio)]
        if self.rule_parts:
            parts.append(self.rule_parts)
        if self.grant_date:
            parts.append(str(self.grant_date))
        return ' — '.join(parts)


class Radio(models.Model):
    """Model representing a ham radio device."""

    # Radio type choices
    class RadioType(models.TextChoices):
        """Choices for radio form factor (base/mobile/portable)."""
        BASE = 'base', 'Base'
        MOBILE = 'mobile', 'Mobile'
        PORTABLE = 'portable', 'Portable'

    # Basic information
    brand = models.CharField(
        max_length=100, db_index=True,
        help_text="Radio manufacturer/brand",
    )
    model = models.CharField(
        max_length=200,
        help_text="Radio model name/number",
    )
    part_number = models.CharField(
        max_length=200, blank=True,
        help_text="Manufacturer part number / SKU / product code",
    )
    is_a_whitelabel = models.BooleanField(
        default=False,
        help_text="Is this radio a white label model?",
    )
    is_toy = models.BooleanField(
        default=False,
        help_text="Is this a toy radio (not a functional two-way transceiver)?",
    )
    manufacturer = models.ForeignKey(
        'Manufacturer', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='manufactured_models',
        help_text="The legal manufacturing entity that built this radio",
    )
    radio_type = models.CharField(
        max_length=20,
        choices=RadioType.choices,
        blank=True,
        help_text="Type of radio (Base, Mobile, Portable)"
    )
    service_types = models.ManyToManyField(
        RadioServiceType, blank=True,
        related_name='radios',
        help_text="Service classifications for this radio",
    )
    fcc_id = models.CharField(
        max_length=50, blank=True,
        help_text="FCC ID (e.g., 2AJGM-UV5R)",
    )
    allowlist_terms = models.JSONField(
        default=list, blank=True, null=True,
        help_text="Allowlist terms that matched this radio's FCC record "
                  "during ingestion (searchable for radio type filtering)",
    )
    last_fccid_lookup_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp of the last FCC ID lookup attempt for this radio",
    )
    oet_page_url = models.URLField(
        max_length=1000,
        blank=True,
        help_text="FCC EAS OET exhibits page URL (auto-populated by FCC Update)",
    )
    oet_sync_status = models.CharField(
        max_length=24,
        default='not_checked',
        choices=[
            ('not_checked', 'Not checked'),
            ('queued', 'Queued'),
            ('syncing', 'Syncing'),
            ('complete', 'Complete'),
            ('partial', 'Partial'),
            ('rate_limited', 'Rate limited'),
            ('failed', 'Failed'),
        ],
        db_index=True,
    )
    oet_documents_last_attempt_at = models.DateTimeField(null=True, blank=True)
    oet_documents_last_success_at = models.DateTimeField(null=True, blank=True)
    oet_documents_discovered_count = models.PositiveIntegerField(default=0)
    oet_documents_downloaded_count = models.PositiveIntegerField(default=0)
    oet_documents_failure_reason = models.TextField(blank=True)
    grant_date = models.DateField(
        null=True, blank=True,
        help_text="Date of FCC grant",
    )

    # Technical specifications
    freq_bands_tx = models.CharField(
        max_length=200, blank=True,
        help_text="Frequency bands (TX) (e.g., VHF, UHF, 220)",
    )
    power_watts = models.CharField(
        max_length=100, blank=True,
        help_text="Power output (e.g., 5W, 10W)",
    )

    # Features
    satellite_tracking = models.BooleanField(
        default=False,
        verbose_name='Satellite Tracking',
        help_text="Has satellite tracking capability",
    )
    harmonic_suppression = models.CharField(
        max_length=100, blank=True,
        help_text="Harmonic suppression status (e.g., Good, Excellent, Poor)",
    )
    gps = models.CharField(
        max_length=50, blank=True,
        help_text="GPS capability (Yes/No/Optional)",
    )
    aprs = models.CharField(
        max_length=100, blank=True,
        help_text="APRS support (e.g., Yes, Analog, Digital, Beacon)",
    )
    air_band_rx = models.BooleanField(
        default=False,
        verbose_name='Air Band Receive',
        help_text="Receives the air band (108-137 MHz)",
    )
    air_band_tx = models.BooleanField(
        default=False,
        verbose_name='Air Band Transmit',
        help_text="Transmits on the air band (108-137 MHz)",
    )
    digital_dmr = models.BooleanField(
        default=False,
        verbose_name='DMR',
        help_text="DMR (Digital Mobile Radio) digital mode",
    )
    digital_c4fm = models.BooleanField(
        default=False,
        verbose_name='C4FM',
        help_text="C4FM digital mode (Yaesu System Fusion)",
    )
    digital_p25 = models.BooleanField(
        default=False,
        verbose_name='P25',
        help_text="P25 (APCO Project 25) digital mode",
    )
    digital_nxdn = models.BooleanField(
        default=False,
        verbose_name='NXDN',
        help_text="NXDN digital mode",
    )
    digital_m17 = models.BooleanField(
        default=False,
        verbose_name='M17',
        help_text="M17 open-source digital mode",
    )

    # Hardware details
    display = models.CharField(
        max_length=200, blank=True,
        help_text="Display type (e.g., LCD, Color TFT, Dot-matrix)",
    )
    channels = models.IntegerField(
        null=True, blank=True,
        help_text="Number of memory channels",
    )
    battery_mah = models.IntegerField(
        null=True, blank=True,
        help_text="Battery capacity in mAh",
    )
    ip_rating = models.CharField(
        max_length=50, blank=True,
        help_text="Ingress Protection (IP) rating (e.g., IP54, IP67, IP68)",
    )

    # Hardware features
    usb_c_charging = models.BooleanField(
        default=False,
        verbose_name='USB-C Charging',
        help_text="Has USB-C charging port",
    )
    usb_programmable = models.BooleanField(
        default=False,
        verbose_name='USB Programmable',
        help_text="Programmable via USB cable/software",
    )
    bluetooth = models.BooleanField(
        default=False,
        verbose_name='Bluetooth',
        help_text="Has Bluetooth (2.4 GHz ISM band: 2402-2480 MHz). "
                  "Used for programming and/or wireless audio accessories.",
    )
    noaa_wx = models.BooleanField(
        default=False,
        verbose_name='NOAA Weather Radio',
        help_text="Receives NOAA Weather Radio (162.40-162.55 MHz). "
                  "Receive-only VHF weather band.",
    )
    removable_antenna = models.BooleanField(
        default=True,
        verbose_name='Removable Antenna',
        help_text="Antenna is user-removable (vs. fixed)",
    )
    unlockable = models.BooleanField(
        default=False,
        verbose_name='Unlockable',
        help_text="Can be unlocked/widened via key combo or software",
    )
    firmware_updates = models.BooleanField(
        default=False,
        verbose_name='Firmware Updates',
        help_text="Manufacturer provides firmware updates",
    )

    # Pricing and related models
    cost_approx = models.CharField(
        max_length=100, blank=True,
        help_text="Approximate cost (e.g., $50, $100-150)",
    )
    rebadges_clones = models.TextField(
        blank=True,
        help_text="Known rebadges or clones",
    )
    white_label_vendors = models.CharField(
        max_length=500, blank=True,
        help_text="Comma-separated list of white label vendors",
    )
    website = models.URLField(
        max_length=500, blank=True,
        help_text="Manufacturer website",
    )
    review_url = models.URLField(
        max_length=500, blank=True,
        help_text="Link to review (e.g., eHam.net)",
    )
    youtube_video_urla = models.TextField(
        blank=True,
        help_text="One YouTube URL per line.",
    )
    youtube_videos_refreshed_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Last time this radio's YouTube URLs were refreshed.",
    )

    # FCC certification summary (auto-computed from certifications)
    rule_parts_summary = models.CharField(
        max_length=500, blank=True,
        help_text="Auto-computed: unique rule parts across all certifications",
    )
    emission_designators_summary = models.CharField(
        max_length=500, blank=True,
        help_text="Auto-computed: unique emission designators across all "
                  "certifications",
    )
    authorization_type_summary = models.CharField(
        max_length=100, blank=True,
        help_text="Auto-computed: e.g. 'Certification' or 'Certification + SDoC'",
    )

    # Additional notes
    notes = models.TextField(
        blank=True,
        help_text="Additional notes or specifications",
    )

    # Website spec import provenance
    spec_source_url = models.URLField(
        max_length=1000, blank=True,
        help_text="Source product page URL for scraped specifications",
    )
    spec_extracted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Timestamp of the last successful spec extraction",
    )
    spec_confidence = models.FloatField(
        null=True, blank=True,
        help_text="Aggregate extraction confidence (0.0-1.0)",
    )

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, uniqueness, indexes, verbose names."""
        ordering = ['brand', 'model']
        unique_together = ['brand', 'model']
        indexes = [
            models.Index(fields=['brand', 'model']),
            models.Index(fields=['fcc_id']),
        ]
        verbose_name = 'Radio'
        verbose_name_plural = 'Radios'

    def __str__(self):
        return f"{self.brand} {self.model}"

    def get_absolute_url(self):
        """Return the URL for this radio's detail page."""
        return reverse('radio_detail', kwargs={'pk': self.pk})

    def recompute_certification_summary(self, save=True):
        """Derive summary fields from all linked RadioCertification records.

        Sets rule_parts_summary, emission_designators_summary, and
        authorization_type_summary by collecting unique values across
        all certifications.  Optionally persists with save().
        """
        certs = list(self.certifications.all())
        if not certs:
            self.rule_parts_summary = ''
            self.emission_designators_summary = ''
            self.authorization_type_summary = ''
            if save:
                self.save(
                    update_fields=[
                        'rule_parts_summary',
                        'emission_designators_summary',
                        'authorization_type_summary',
                    ],
                )
            return

        rule_parts = set()
        emission_designators = set()
        auth_types = set()
        for cert in certs:
            for part in (cert.rule_parts or '').split(','):
                part = part.strip()
                if part:
                    rule_parts.add(part)
            for ed_item in (cert.emission_designators or '').split(','):
                ed_item = ed_item.strip()
                if ed_item:
                    emission_designators.add(ed_item)
            if cert.authorization_type:
                auth_types.add(cert.get_authorization_type_display())

        self.rule_parts_summary = ', '.join(sorted(rule_parts))
        self.emission_designators_summary = ', '.join(
            sorted(emission_designators),
        )
        self.authorization_type_summary = ' + '.join(sorted(auth_types))
        if save:
            self.save(
                update_fields=[
                    'rule_parts_summary',
                    'emission_designators_summary',
                    'authorization_type_summary',
                ],
            )

    def save(self, *args, **kwargs):
        """Override save to ensure brand exists in Brand table"""
        # Canonicalize the FCC ID so only the correctly-hyphenated
        # GRANTEE-PRODUCT form is ever persisted (e.g. "K44524000" ->
        # "K44-524000").  Comparisons elsewhere strip hyphens, but the stored
        # value should always carry the single, correctly-placed hyphen.
        if self.fcc_id:
            from .fcc_id_utils import canonical_fcc_id
            self.fcc_id = canonical_fcc_id(self.fcc_id)

        # If the radio's brand string exactly matches a known brand's alias,
        # update it to the canonical brand name before saving the Radio.
        # Skip this if the value is already a canonical Brand.name — that takes priority.
        if self.brand and not Brand.objects.filter(name__iexact=self.brand).exists():
            alias_match = Brand.objects.filter(alias__iexact=self.brand).first()
            if alias_match and alias_match.name != self.brand:
                self.brand = alias_match.name

        # Automatically correlate manufacturer and white_label status using FCC ID
        if self.fcc_id and not self.manufacturer:
            fcc_upper = self.fcc_id.upper().strip()
            grantee_match = None

            # Check hyphenated prefix first
            if '-' in fcc_upper:
                prefix = fcc_upper.split('-')[0]
                grantee_match = Brand.objects.filter(grantee_code__iexact=prefix).first()

            # Fallback to standard 5-char and 3-char grantee codes
            if not grantee_match and len(fcc_upper) >= 5:
                grantee_match = Brand.objects.filter(grantee_code__iexact=fcc_upper[:5]).first()
            if not grantee_match and len(fcc_upper) >= 3:
                grantee_match = Brand.objects.filter(grantee_code__iexact=fcc_upper[:3]).first()

            if grantee_match:
                # Walk up to the true parent brand for white-label detection
                true_brand = (
                    grantee_match.parent_brand
                    if grantee_match.parent_brand
                    else grantee_match
                )

                # Resolve the Manufacturer record via the Brand's M2M relation
                resolved_mfr = true_brand.manufacturers.first()
                if resolved_mfr is None:
                    # Fallback: try the raw grantee brand before walking to parent
                    resolved_mfr = grantee_match.manufacturers.first()

                if resolved_mfr:
                    self.manufacturer = resolved_mfr

                # If the radio's brand differs from the true brand name/alias it's a white label
                if self.brand:
                    b_lower = self.brand.lower()
                    m_name = true_brand.name.lower()
                    m_alias = true_brand.alias.lower() if true_brand.alias else ''

                    if b_lower != m_name and (not m_alias or b_lower != m_alias):
                        self.is_a_whitelabel = True

        # Validation telemetry to catch suspicious FCC/brand assignments from any ingestion path.
        if self.fcc_id and self.brand:
            from .fcc_validation import validate_fcc_brand_assignment
            validation = validate_fcc_brand_assignment(self.fcc_id, self.brand)
            if validation.get('status') == 'white_label_possible':
                logger.info(
                    "FCC validation white-label candidate "
                    "source=radio_model_save radio_id=%s brand=%s "
                    "fcc_id=%s inferred_grantee=%s grantee_brand=%s "
                    "resolved_brand=%s",
                    self.pk,
                    self.brand,
                    self.fcc_id,
                    validation.get('inferred_grantee_code', ''),
                    validation.get('grantee_brand_name', ''),
                    validation.get('resolved_brand_name', ''),
                )
            elif validation.get('status') == 'unknown_grantee':
                logger.warning(
                    "FCC validation unknown grantee "
                    "source=radio_model_save radio_id=%s brand=%s "
                    "fcc_id=%s inferred_grantee=%s",
                    self.pk,
                    self.brand,
                    self.fcc_id,
                    validation.get('inferred_grantee_code', ''),
                )
            elif validation.get('status') == 'invalid_fcc_id':
                logger.warning(
                    "FCC validation invalid id "
                    "source=radio_model_save radio_id=%s brand=%s "
                    "fcc_id=%s",
                    self.pk,
                    self.brand,
                    self.fcc_id,
                )

        super().save(*args, **kwargs)

        # Automatically create Brand entry if it doesn't exist
        if self.brand:
            Brand.objects.get_or_create(name=self.brand)

        from .radio_identity import sync_radio_aliases
        sync_radio_aliases(self)


class RadioAlias(models.Model):
    """Reviewed identity key that links alternate names to one radio."""

    class Source(models.TextChoices):
        MODEL = 'model', 'Model'
        FCC_PRODUCT = 'fcc_product', 'FCC product code'
        PART_NUMBER = 'part_number', 'Part number'
        MANUAL = 'manual', 'Manual'

    radio = models.ForeignKey(
        Radio,
        on_delete=models.CASCADE,
        related_name='aliases',
    )
    alias = models.CharField(max_length=200)
    normalized_alias = models.CharField(max_length=200, db_index=True)
    grantee_code = models.CharField(max_length=20, blank=True, db_index=True)
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.MODEL,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['alias']
        constraints = [
            models.UniqueConstraint(
                fields=['radio', 'normalized_alias', 'grantee_code'],
                name='radio_alias_unique_per_radio_scope',
            ),
        ]
        indexes = [
            models.Index(
                fields=['normalized_alias', 'grantee_code'],
                name='radio_alias_lookup_idx',
            ),
        ]

    def __str__(self):
        return f"{self.alias} -> {self.radio}"


class YouTubeRefreshLog(models.Model):
    """One manual YouTube refresh request; used for the global daily cap."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='youtube_refreshes',
    )
    radio = models.ForeignKey(
        Radio, on_delete=models.CASCADE,
        related_name='youtube_refreshes',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        """Model options."""
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} refreshed {self.radio} at {self.created_at}'


def manual_upload_to(_instance, filename):
    """Upload path for manual PDF files."""
    manuals_dir = getattr(settings, 'MANUALS_DIR', 'artifacts/manuals').strip('/ ')
    return f"{manuals_dir}/{filename}"


def test_report_upload_to(_instance, filename):
    """Upload path for FCC test report PDFs."""
    reports_dir = getattr(settings, 'FCC_TEST_REPORTS_DIR', 'artifacts/test_reports').strip('/ ')
    return f"{reports_dir}/{filename}"


def oet_document_upload_to(_instance, filename):
    """Upload path for FCC OET exhibit documents."""
    oet_dir = getattr(settings, 'OET_DOCUMENTS_DIR', 'artifacts/oet_documents').strip('/ ')
    return f"{oet_dir}/{filename}"


def firmware_upload_to(_instance, filename):
    """Upload path for firmware binary files."""
    firmware_dir = getattr(settings, 'FIRMWARE_DIR', 'artifacts/firmware').strip('/ ')
    return f"{firmware_dir}/{filename}"


def radio_image_upload_to(instance, filename):
    """Upload path for radio product images, organised by radio PK."""
    images_dir = getattr(settings, 'RADIO_IMAGES_DIR', 'artifacts/images').strip('/ ')
    radio_pk = getattr(instance.radio, 'pk', 'unknown') if instance.radio_id else 'unknown'
    return f"{images_dir}/{radio_pk}/{filename}"


class RadioManual(models.Model):
    """Uploaded document files linked to a radio (manuals, test reports, etc.)."""

    class ProcessingStatus(models.TextChoices):
        """Document processing state."""
        UPLOADED = 'uploaded', 'Uploaded'
        REVIEW = 'review', 'Needs Review'
        LINKED = 'linked', 'Linked'
        PROCESSING = 'processing', 'Processing'
        ERROR = 'error', 'Error'

    class DocType(models.TextChoices):
        """Categorisation of uploaded document type."""
        TEST_REPORT = 'test_report', 'Test Report'
        CHANGE_IN_ID = 'change_in_id', 'Change in Identification'
        AUTHORIZATION = 'authorization', 'Authorization'
        MANUAL = 'manual', 'Manual'
        FIRMWARE = 'firmware', 'Firmware'
        CPS = 'cps', 'CPS'
        OTHER = 'other', 'Other'

    radio = models.ForeignKey(
        Radio,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='manuals',
    )
    manual_pdf = models.FileField(upload_to=manual_upload_to)
    doc_type = models.CharField(
        max_length=20,
        choices=DocType.choices,
        default=DocType.MANUAL,
        db_index=True,
        verbose_name='Document Type',
    )
    source_url = models.URLField(max_length=500, blank=True)
    extraction_confidence = models.FloatField(default=0.0)
    extracted_data = models.JSONField(default=dict, blank=True)
    extracted_text = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.UPLOADED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, indexes, verbose names."""
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['doc_type']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        linked = f" -> {self.radio}" if self.radio else ''
        return f"{self.get_doc_type_display()} {self.id}{linked}"


class RadioFCCTestReport(models.Model):
    """FCC test report PDFs linked to a radio."""

    radio = models.ForeignKey(
        Radio,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fcc_test_reports',
    )
    fcc_id = models.CharField(max_length=50, db_index=True)
    report_pdf = models.FileField(upload_to=test_report_upload_to)
    source_url = models.URLField(max_length=1000, blank=True)
    report_title = models.CharField(max_length=500, blank=True)
    product_designation = models.CharField(max_length=300, blank=True)
    extracted_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, indexes, verbose names."""
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['fcc_id']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        linked = f" -> {self.radio}" if self.radio else ''
        label = self.report_title or self.report_pdf.name
        return f"FCC Test Report {self.id}: {label}{linked}"


class RadioOETDocument(models.Model):
    """FCC OET exhibit/document row linked to an FCC ID and optional radio."""

    radio = models.ForeignKey(
        Radio,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='oet_documents',
    )
    fcc_id = models.CharField(max_length=50, db_index=True)
    view_attachment = models.CharField(max_length=500, blank=True)
    exhibit_type = models.CharField(max_length=200, blank=True)
    date_submitted_to_fcc = models.DateField(null=True, blank=True)
    display_type = models.CharField(max_length=100, blank=True)
    date_available = models.DateField(null=True, blank=True)
    document_url = models.URLField(max_length=1000, blank=True)
    document_file = models.FileField(upload_to=oet_document_upload_to, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, indexes, constraints, verbose names."""
        ordering = ['exhibit_type', 'view_attachment', 'id']
        indexes = [
            models.Index(fields=['fcc_id']),
            models.Index(fields=['exhibit_type']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['radio', 'fcc_id', 'document_url', 'view_attachment'],
                name='uniq_oet_document_per_radio_fcc',
            ),
        ]

    def __str__(self):
        return f"{self.fcc_id} - {self.view_attachment or self.exhibit_type}"


class RadioFirmware(models.Model):
    """Firmware versions for a radio (e.g. main firmware and APRS module)."""

    radio = models.ForeignKey(
        Radio,
        on_delete=models.CASCADE,
        related_name='firmware_versions',
    )
    label = models.CharField(
        max_length=100,
        blank=True,
        help_text="Component label, e.g. 'Main Radio' or 'APRS Module'",
    )
    version = models.CharField(
        max_length=100,
        blank=True,
        help_text="Firmware version string, e.g. 'v1.23'",
    )
    download_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="Official firmware download page URL",
    )
    firmware_file = models.FileField(
        upload_to=firmware_upload_to,
        blank=True,
        null=True,
        help_text="Optional: upload a copy of the firmware file for local download",
    )
    notes = models.TextField(
        blank=True,
        help_text="Additional notes about this firmware version",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['radio', 'label']
        verbose_name = 'Radio Firmware'
        verbose_name_plural = 'Radio Firmware Versions'

    def __str__(self):
        parts = [str(self.radio)]
        if self.label:
            parts.append(self.label)
        if self.version:
            parts.append(self.version)
        return ' \u2013 '.join(parts)


class Manufacturer(models.Model):
    """Legal manufacturing entity that may sell under one or more brand labels."""

    full_name = models.CharField(
        max_length=500,
        unique=True,
        help_text="Full legal company name, e.g. 'Hiroyasu Electronics (Hong Kong) Co., Ltd'",
    )
    alias = models.CharField(
        max_length=200,
        blank=True,
        help_text="Common short name used commercially, e.g. 'Hiroyasu'",
    )
    brands = models.ManyToManyField(
        Brand,
        blank=True,
        related_name='manufacturers',
        help_text="Brand labels this manufacturer sells under",
    )
    website = models.URLField(max_length=500, blank=True)
    country = models.CharField(max_length=100, blank=True)
    address = models.TextField(
        blank=True,
        help_text="Full street/mailing address, used for geo-mapping manufacturing locations.",
    )
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocode_failed = models.BooleanField(
        default=False,
        help_text="Set when Nominatim could not resolve the address.",
    )
    geocode_precision = models.CharField(
        max_length=20,
        blank=True,
        help_text="Resolution level achieved: full, city, state, country, "
                  "or empty when not yet geocoded.",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['full_name']
        verbose_name = 'Manufacturer'
        verbose_name_plural = 'Manufacturers'

    def __str__(self):
        if self.alias:
            return f"{self.alias} ({self.full_name})"
        return self.full_name


class RadioImage(models.Model):
    """Product image for a Radio, uploaded directly or imported from a URL."""

    radio = models.ForeignKey(
        Radio,
        on_delete=models.CASCADE,
        related_name='images',
    )
    image_file = models.ImageField(upload_to=radio_image_upload_to)
    caption = models.CharField(max_length=255, blank=True)
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="Original URL the image was fetched from, if imported via URL.",
    )
    original_width = models.PositiveIntegerField(null=True, blank=True)
    original_height = models.PositiveIntegerField(null=True, blank=True)
    display_width = models.PositiveIntegerField(null=True, blank=True)
    display_height = models.PositiveIntegerField(null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(
        default=0,
        help_text="Lower numbers appear first in the carousel.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['sort_order', 'created_at']
        verbose_name = 'Radio Image'
        verbose_name_plural = 'Radio Images'

    def __str__(self):
        label = self.caption or self.image_file.name or f'Image {self.pk}'
        return f"{self.radio} — {label}"


def delete_radios_and_related(radio_queryset):
    """Delete a queryset of radios and all related sub-records.

    Returns a dict of counts per model type.
    """
    radio_ids = list(radio_queryset.values_list('id', flat=True))

    manual_count = RadioManual.objects.filter(radio_id__in=radio_ids).delete()[0]
    report_count = RadioFCCTestReport.objects.filter(radio_id__in=radio_ids).delete()[0]
    oet_count = RadioOETDocument.objects.filter(radio_id__in=radio_ids).delete()[0]
    firmware_count = RadioFirmware.objects.filter(radio_id__in=radio_ids).delete()[0]
    cert_count = RadioCertification.objects.filter(radio_id__in=radio_ids).delete()[0]
    radio_count = radio_queryset.count()
    radio_queryset.delete()

    return {
        'radios_deleted': radio_count,
        'manuals_deleted': manual_count,
        'test_reports_deleted': report_count,
        'oet_documents_deleted': oet_count,
        'firmware_deleted': firmware_count,
        'certifications_deleted': cert_count,
    }


def delete_brand_and_related(brand, *args, **kwargs):
    """Delete a brand, its radios, and orphaned manufacturers.

    Returns a dict of counts per model type.
    """
    radio_queryset = Radio.objects.filter(brand__iexact=brand.name).distinct()
    linked_manufacturer_ids = list(
        Manufacturer.objects.filter(brands=brand).values_list('id', flat=True)
    )

    manufacturers_to_delete = list(
        Manufacturer.objects.annotate(brand_count=models.Count('brands', distinct=True))
        .filter(id__in=linked_manufacturer_ids)
        .annotate(brand_count=models.Count('brands', distinct=True))
        .filter(brand_count=1)
        .values_list('id', flat=True)
    )

    grantee_code = normalize_grantee_code(brand.grantee_code)
    grantee_ignored = False

    with transaction.atomic():
        delete_summary = delete_radios_and_related(radio_queryset)
        models.Model.delete(brand, *args, **kwargs)
        manufacturer_count = Manufacturer.objects.filter(id__in=manufacturers_to_delete).delete()[0]
        if grantee_code:
            _, grantee_ignored = IgnoredGrantee.objects.get_or_create(
                grantee_code=grantee_code,
                defaults={'reason': 'Brand deleted from database'},
            )

    return {
        **delete_summary,
        'manufacturers_deleted': manufacturer_count,
        'grantee_code': grantee_code,
        'grantee_ignored': grantee_ignored,
    }


class FCCSyncState(models.Model):
    """Singleton tracking the last 'Update All Known Grantees' sync run.

    Only one row (pk=1) should ever exist.  Use ``FCCSyncState.get_instance()``
    to retrieve or lazily create it.
    """

    last_grantee_sync_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp of the last successful 'Update All Known Grantees' "
                  "FCC sync. Used as start-date filter on subsequent runs.",
    )

    class Meta:
        """Model options: verbose names."""
        verbose_name = 'FCC Sync State'
        verbose_name_plural = 'FCC Sync State'

    @classmethod
    def get_instance(cls):
        """Return the singleton FCCSyncState row, creating it if it does not exist."""
        instance, _ = cls.objects.get_or_create(pk=1)
        return instance

    def __str__(self):
        if self.last_grantee_sync_at:
            return f"Last grantee sync: {self.last_grantee_sync_at.strftime('%Y-%m-%d %H:%M UTC')}"
        return "Never synced"


class GranteeSyncState(models.Model):
    """Per-grantee record of the last completed FCC API sync.

    A grantee-code sync with no explicit date window only processes grants
    dated on or after ``last_synced_at``; older grants were already handled
    by an earlier sync.
    """

    grantee_code = models.CharField(
        max_length=20,
        unique=True,
        db_index=True,
        help_text="FCC grantee code (e.g. '2ASNS').",
    )
    last_synced_at = models.DateTimeField(
        help_text="Grants dated on or after this day are processed by the "
                  "next grantee sync. Clear this row to force a full-history "
                  "sync for the grantee.",
    )

    class Meta:
        """Model options: verbose names and ordering."""
        verbose_name = 'Grantee Sync State'
        verbose_name_plural = 'Grantee Sync State'
        ordering = ['grantee_code']

    def __str__(self):
        return f"{self.grantee_code}: {self.last_synced_at.strftime('%Y-%m-%d %H:%M UTC')}"


class PendingFCCImport(models.Model):
    """FCC ID discovered by primary sync but awaiting complete metadata."""

    class Status(models.TextChoices):
        PENDING_METADATA = 'pending_metadata', 'Pending metadata'
        IMPORTED = 'imported', 'Imported'
        UPDATED = 'updated', 'Updated'
        FILTERED = 'filtered', 'Filtered'

    fcc_id = models.CharField(max_length=50, unique=True, db_index=True)
    grantee_code = models.CharField(max_length=20, db_index=True)
    grantee_name = models.CharField(max_length=255, blank=True)
    grant_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_METADATA,
        db_index=True,
    )
    failure_reason = models.TextField(blank=True)
    filter_reasons = models.TextField(blank=True)
    discovered_at = models.DateTimeField(auto_now_add=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    resolved_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Pending FCC Import'
        verbose_name_plural = 'Pending FCC Imports'
        ordering = ['status', '-grant_date', 'fcc_id']
        indexes = [
            models.Index(
                fields=['grantee_code', 'status'],
                name='radio_pending_grant_status_idx',
            ),
        ]

    def __str__(self):
        return f"{self.fcc_id} ({self.status})"


class FCCReconciliationCandidate(models.Model):
    """Reviewable proposal linking an FCC ID to an existing radio."""

    class Status(models.TextChoices):
        REVIEW = 'review', 'Review required'
        APPROVED = 'approved', 'Approved'
        APPLIED = 'applied', 'Applied'
        REJECTED = 'rejected', 'Rejected'
        CONFLICT = 'conflict', 'Conflict'
        PENDING_METADATA = 'pending_metadata', 'Pending metadata'

    radio = models.ForeignKey(
        Radio,
        on_delete=models.CASCADE,
        related_name='fcc_reconciliation_candidates',
    )
    conflict_radio = models.ForeignKey(
        Radio,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fcc_reconciliation_conflicts',
    )
    fcc_id = models.CharField(max_length=50)
    grantee_code = models.CharField(max_length=20, db_index=True)
    product_code = models.CharField(max_length=200)
    match_type = models.CharField(max_length=40)
    confidence = models.CharField(max_length=20)
    reason = models.TextField()
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.REVIEW,
        db_index=True,
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['radio', 'fcc_id'],
                name='fcc_reconciliation_unique_radio_id',
            ),
        ]

    def __str__(self):
        return f"{self.fcc_id} -> {self.radio}"


# ---------------------------------------------------------------------------
# User accounts, membership, and community comments
# ---------------------------------------------------------------------------


class MembershipPlan(models.Model):
    """A subscription tier that gates database search access.

    Currently a stub: the only expected plan is a nominal "$1/month" tier.
    Payment processing (Stripe/PayPal/etc.) is wired in later — see
    ``radios.accounts_backends`` for the intended integration points.
    """

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    price_cents = models.PositiveIntegerField(
        default=100,
        help_text="Price in cents (100 = $1.00).",
    )
    interval = models.CharField(
        max_length=20, default='month',
        help_text="Billing interval: month, year, ...",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options: ordering, verbose names."""
        ordering = ['price_cents']
        verbose_name = 'Membership Plan'
        verbose_name_plural = 'Membership Plans'

    def __str__(self):
        return f"{self.name} (${self.price_cents / 100:.2f}/{self.interval})"


class UserProfile(models.Model):
    """One-to-one extension of the built-in ``User`` model.

    Holds the non-auth profile fields (call sign) plus membership state.
    ``User.username`` serves as the public "handle"; first name, last name,
    email, and call sign are private and must never be shown to other users.
    """

    class AccountType(models.TextChoices):
        """Membership/account tiers."""
        ADMIN = 'admin', 'Admin'
        USER = 'user', 'User'
        USER_FREE = 'user_free', 'User (Free)'
        VENDOR = 'vendor', 'Vendor'
        OEM = 'oem', 'OEM'

    class MembershipDuration(models.TextChoices):
        """Membership length measured from the date the user was added."""
        ONE_MONTH = '1', '1 month'
        SIX_MONTHS = '6', '6 months'
        TWELVE_MONTHS = '12', '12 months'
        NEVER = 'never', 'Never'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    callsign = models.CharField(
        max_length=20, blank=True,
        help_text="FCC call sign (private).",
    )
    account_type = models.CharField(
        max_length=20,
        choices=AccountType.choices,
        default=AccountType.USER_FREE,
        db_index=True,
        help_text="Membership/account tier.",
    )
    membership_duration = models.CharField(
        max_length=10,
        choices=MembershipDuration.choices,
        default=MembershipDuration.ONE_MONTH,
        help_text="Membership length from the date the user was added.",
    )
    membership_plan = models.ForeignKey(
        MembershipPlan,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='subscribers',
    )
    membership_active = models.BooleanField(
        default=False,
        help_text="Whether the user has an active paid membership.",
    )
    membership_started_at = models.DateTimeField(null=True, blank=True)
    membership_expires_at = models.DateTimeField(null=True, blank=True)
    # Admin notification bookkeeping: False means "new user not yet reviewed".
    admin_reviewed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: verbose names."""
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'

    def __str__(self):
        return self.user.username

    @property
    def handle(self):
        """Public handle — the only user identifier other users may see."""
        return self.user.username

    @property
    def is_admin_account(self):
        """True for Admin-type accounts and Django superusers."""
        if self.account_type == self.AccountType.ADMIN:
            return True
        user = self.user
        return bool(user is not None and user.is_superuser)

    @property
    def is_free_account(self):
        """Free and admin accounts never expire."""
        return self.is_admin_account or (
            self.account_type == self.AccountType.USER_FREE)

    def is_expired(self):
        """Whether the current membership has passed its expiry date."""
        if self.is_free_account or self.membership_expires_at is None:
            return False
        return self.membership_expires_at < timezone.now()

    def refresh_membership_status(self, save=True):
        """Deactivate an expired membership; return True if it changed."""
        if self.is_expired() and self.membership_active:
            self.membership_active = False
            if save:
                self.save(update_fields=['membership_active'])
            return True
        return False

    def _never_expires(self):
        """Admin/free accounts, superusers, and 'never' durations never end."""
        if self.account_type in (self.AccountType.ADMIN, self.AccountType.USER_FREE):
            return True
        if self.membership_duration == self.MembershipDuration.NEVER:
            return True
        if self.user_id:
            return get_user_model().objects.filter(
                pk=self.user_id, is_superuser=True).exists()
        return False

    def save(self, *args, **kwargs):
        """Derive ``membership_expires_at`` when tier or duration changes."""
        update_fields = kwargs.get('update_fields')
        recompute = (
            self._state.adding
            or update_fields is None
            or 'account_type' in update_fields
            or 'membership_duration' in update_fields
        )
        if recompute:
            if self._never_expires():
                self.membership_expires_at = None
            else:
                base = self.created_at or timezone.now()
                self.membership_expires_at = _add_months(
                    base, int(self.membership_duration))
        super().save(*args, **kwargs)

    @property
    def has_search_access(self):
        """Paid search access: Admin always; others only while active."""
        if self.is_admin_account:
            return True
        return self.membership_active and not self.is_expired()


class RadioComment(models.Model):
    """A user comment attached to a radio.

    Users can create, edit, and delete only their own comments. The author's
    handle is snapshotted at creation time so the comment stays attributable
    even if the user later changes their handle.
    """

    radio = models.ForeignKey(
        Radio, on_delete=models.CASCADE, related_name='comments',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='radio_comments',
    )
    author_handle = models.CharField(
        max_length=150, blank=True,
        help_text="Snapshot of the author's public handle at creation time.",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options: ordering."""
        ordering = ['created_at']

    def __str__(self):
        return f"{self.author_handle or self.user.username} on {self.radio}"

    def save(self, *args, **kwargs):
        # Snapshot the handle on first save so comment history stays stable.
        if not self.author_handle and self.user_id:
            self.author_handle = self.user.username
        super().save(*args, **kwargs)
