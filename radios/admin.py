from django.contrib import admin
from .models import (
    Radio, RadioCertification, RadioServiceType, Brand,
    RadioManual, RadioFCCTestReport, RadioOETDocument, RadioFirmware,
    Manufacturer, IgnoredGrantee, SyncSkippedGrantee, FCCSyncState,
    GranteeSyncState, MembershipPlan, RadioComment, UserProfile,
    FCCReconciliationCandidate, PendingFCCImport, RadioAlias,
    delete_brand_and_related,
)


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ['name', 'grantee_code', 'full_name', 'country', 'created_at']
    search_fields = ['name', 'grantee_code', 'full_name']
    list_filter = ['created_at']
    ordering = ['name']

    actions = ['rename_brand_globally', 'sync_selected_grantees']

    def delete_model(self, request, obj):
        delete_brand_and_related(obj)

    def delete_queryset(self, request, queryset):
        for brand in queryset:
            delete_brand_and_related(brand)

    def rename_brand_globally(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Please select exactly one brand to rename.", level='error')
            return
        brand = queryset.first()
        from django import forms
        from django.shortcuts import render, redirect
        class RenameForm(forms.Form):
            new_name = forms.CharField(label='New Brand Name', max_length=200, initial=brand.name)
        if 'apply' in request.POST:
            form = RenameForm(request.POST)
            if form.is_valid():
                new_name = form.cleaned_data['new_name']
                old_name = brand.name
                # Update Brand
                Brand.objects.filter(name=old_name).update(name=new_name)
                # Update Radio
                from radios.models import Radio
                Radio.objects.filter(brand=old_name).update(brand=new_name)
                self.message_user(request, f"Renamed brand and all radios from '{old_name}' to '{new_name}'.")
                return
        else:
            form = RenameForm(initial={'new_name': brand.name})
        return render(request, 'admin/rename_brand.html', {'form': form, 'brand': brand})
    rename_brand_globally.short_description = "Globally rename selected brand (Brand & Radio)"

    def sync_selected_grantees(self, request, queryset):
        """Trigger FCC sync for selected brands with grantee codes."""
        from radios.fcc_utils import fetch_and_sync_fcc_id
        from radios.models import IgnoredGrantee
        from django.utils import timezone

        ignored_codes = IgnoredGrantee.ignored_codes()
        total_added = 0
        total_updated = 0
        synced = 0
        skipped = 0

        for brand in queryset:
            code = (brand.grantee_code or '').strip()
            if not code:
                skipped += 1
                continue
            if code in ignored_codes:
                skipped += 1
                continue
            added, updated, _ = fetch_and_sync_fcc_id(code)
            total_added += added
            total_updated += updated
            synced += 1

        self.message_user(
            request,
            f"Synced {synced} grantees. Added {total_added}, updated {total_updated} records."
            + (f" Skipped {skipped} (no grantee code or ignored)." if skipped else ""),
        )
    sync_selected_grantees.short_description = "FCC Sync — fetch grants for selected grantees"


@admin.register(Manufacturer)
class ManufacturerAdmin(admin.ModelAdmin):
    list_display = ['full_name', 'alias', 'country', 'brand_count']
    search_fields = ['full_name', 'alias', 'country']
    filter_horizontal = ['brands']
    ordering = ['full_name']

    def brand_count(self, obj):
        return obj.brands.count()
    brand_count.short_description = 'Brands'


@admin.register(IgnoredGrantee)
class IgnoredGranteeAdmin(admin.ModelAdmin):
    list_display = ['grantee_code', 'reason', 'updated_at']
    search_fields = ['grantee_code', 'reason', 'notes']
    ordering = ['grantee_code']


@admin.register(GranteeSyncState)
class GranteeSyncStateAdmin(admin.ModelAdmin):
    """Per-grantee last-sync dates. Delete a row to force a full-history sync."""

    list_display = ['grantee_code', 'last_synced_at']
    search_fields = ['grantee_code']
    ordering = ['grantee_code']


@admin.register(PendingFCCImport)
class PendingFCCImportAdmin(admin.ModelAdmin):
    list_display = [
        'fcc_id',
        'grantee_code',
        'grant_date',
        'status',
        'retry_count',
        'last_attempt_at',
        'resolved_at',
    ]
    list_filter = ['status', 'grantee_code']
    search_fields = ['fcc_id', 'grantee_code', 'grantee_name']
    readonly_fields = ['discovered_at', 'updated_at', 'resolved_at']
    ordering = ['status', '-grant_date']


@admin.register(RadioAlias)
class RadioAliasAdmin(admin.ModelAdmin):
    list_display = [
        'alias',
        'radio',
        'grantee_code',
        'source',
        'is_active',
    ]
    list_filter = ['source', 'is_active', 'grantee_code']
    search_fields = [
        'alias',
        'normalized_alias',
        'grantee_code',
        'radio__brand',
        'radio__model',
        'radio__fcc_id',
    ]


@admin.register(FCCReconciliationCandidate)
class FCCReconciliationCandidateAdmin(admin.ModelAdmin):
    list_display = [
        'fcc_id',
        'radio',
        'grantee_code',
        'confidence',
        'match_type',
        'status',
        'reviewed_at',
    ]
    list_filter = ['status', 'confidence', 'grantee_code']
    search_fields = ['fcc_id', 'radio__brand', 'radio__model', 'reason']


@admin.register(SyncSkippedGrantee)
class SyncSkippedGranteeAdmin(admin.ModelAdmin):
    list_display = ['grantee_code', 'reason', 'updated_at']
    search_fields = ['grantee_code', 'reason', 'notes']
    ordering = ['grantee_code']


@admin.register(Radio)
class RadioAdmin(admin.ModelAdmin):
    list_display = ['brand', 'model', 'fcc_id', 'last_fccid_lookup_at', 'grant_date', 'freq_bands_tx', 'power_watts', 'ip_rating', 'bluetooth', 'noaa_wx', 'cost_approx']
    list_filter = ['brand', 'last_fccid_lookup_at', 'grant_date', 'digital_dmr', 'gps', 'aprs', 'service_types']
    search_fields = ['brand', 'model', 'fcc_id']
    ordering = ['brand', 'model']
    filter_horizontal = ['service_types']

    fieldsets = (
        ('Basic Information', {
            'fields': ('brand', 'model', 'radio_type', 'is_a_whitelabel', 'manufacturer', 'service_types', 'fcc_id', 'last_fccid_lookup_at', 'grant_date')
        }),
        ('Technical Specifications', {
            'fields': ('freq_bands_tx', 'power_watts')
        }),
        ('Features', {
            'fields': ('satellite_tracking', 'harmonic_suppression', 'gps', 'aprs', 'air_band_rx', 'air_band_tx', 'digital_dmr', 'digital_c4fm', 'digital_p25', 'digital_nxdn', 'digital_m17')
        }),
        ('Hardware', {
            'fields': ('display', 'battery_mah', 'ip_rating')
        }),
        ('Hardware Features', {
            'fields': ('usb_c_charging', 'removable_antenna', 'unlockable', 'firmware_updates', 'bluetooth', 'noaa_wx')
        }),
        ('FCC Certification Summary', {
            'fields': ('rule_parts_summary', 'emission_designators_summary', 'authorization_type_summary')
        }),
        ('Pricing & Related', {
            'fields': ('cost_approx', 'rebadges_clones', 'white_label_vendors', 'website', 'review_url', 'youtube_video_urla')
        }),
        ('Additional Details', {
            'fields': ('notes',)
        }),
    )


@admin.register(RadioManual)
class RadioManualAdmin(admin.ModelAdmin):
    list_display = ['id', 'radio', 'status', 'extraction_confidence', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['radio__brand', 'radio__model', 'source_url']
    ordering = ['-created_at']


@admin.register(RadioFCCTestReport)
class RadioFCCTestReportAdmin(admin.ModelAdmin):
    list_display = ['id', 'radio', 'fcc_id', 'report_title', 'created_at']
    list_filter = ['created_at']
    search_fields = ['radio__brand', 'radio__model', 'fcc_id', 'report_title', 'source_url', 'product_designation']
    ordering = ['-created_at']


@admin.register(RadioOETDocument)
class RadioOETDocumentAdmin(admin.ModelAdmin):
    list_display = ['id', 'radio', 'fcc_id', 'view_attachment', 'exhibit_type', 'date_submitted_to_fcc', 'display_type', 'date_available']
    list_filter = ['exhibit_type', 'display_type', 'date_submitted_to_fcc', 'date_available']
    search_fields = ['radio__brand', 'radio__model', 'fcc_id', 'view_attachment', 'exhibit_type', 'document_url']
    ordering = ['fcc_id', 'exhibit_type', 'view_attachment']


@admin.register(RadioFirmware)
class RadioFirmwareAdmin(admin.ModelAdmin):
    list_display = ['id', 'radio', 'label', 'version', 'download_url', 'firmware_file', 'created_at']
    list_filter = ['created_at', 'updated_at']
    search_fields = ['radio__brand', 'radio__model', 'label', 'version']
    ordering = ['radio', 'label']


@admin.register(FCCSyncState)
class FCCSyncStateAdmin(admin.ModelAdmin):
    """Admin for the FCC sync singleton. Allows triggering full sync."""

    list_display = ['id', 'last_grantee_sync_at']
    actions = ['run_full_history_sync']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request):
        return False

    def run_full_history_sync(self, request, queryset):
        """Trigger a full-history FCC grantee sync."""
        from django.utils import timezone
        from radios.fcc_utils import fetch_and_sync_fcc_id
        from radios.models import IgnoredGrantee

        ignored_codes = IgnoredGrantee.ignored_codes()
        grantees = Brand.objects.exclude(grantee_code__isnull=True).exclude(grantee_code='')
        if ignored_codes:
            grantees = grantees.exclude(grantee_code__in=ignored_codes)

        total_added = 0
        total_updated = 0
        count = 0
        sync_state = FCCSyncState.get_instance()

        for brand in grantees:
            added, updated, _ = fetch_and_sync_fcc_id(
                brand.grantee_code, full_history=True,
            )
            total_added += added
            total_updated += updated
            count += 1

        sync_state.last_grantee_sync_at = timezone.now()
        sync_state.save(update_fields=['last_grantee_sync_at'])

        self.message_user(
            request,
            f"Full grantee sync complete. Processed {count} grantees. "
            f"Added {total_added}, updated {total_updated} records.",
        )
    run_full_history_sync.short_description = "Run FULL FCC sync for ALL grantees (slow)"


@admin.register(RadioCertification)
class RadioCertificationAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'radio', 'fcc_id', 'grant_date', 'authorization_type',
        'rule_parts', 'power_output_watts',
    ]
    list_filter = ['authorization_type', 'grant_date']
    search_fields = [
        'radio__brand', 'radio__model', 'fcc_id', 'rule_parts',
        'emission_designators',
    ]
    ordering = ['-grant_date']


@admin.register(RadioServiceType)
class RadioServiceTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'rule_part', 'sort_order', 'description']
    search_fields = ['name', 'rule_part', 'description']
    ordering = ['sort_order', 'name']


@admin.register(MembershipPlan)
class MembershipPlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'price_cents', 'interval', 'is_active']
    ordering = ['price_cents']


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = [
        'handle', 'callsign', 'account_type', 'membership_duration',
        'membership_expires_at', 'membership_active', 'admin_reviewed',
        'created_at',
    ]
    list_filter = ['account_type', 'membership_active', 'admin_reviewed']
    search_fields = ['user__username', 'user__email', 'callsign']
    ordering = ['-created_at']
    readonly_fields = ['membership_expires_at']

    def handle(self, obj):
        """The user's public handle (username)."""
        return obj.user.username
    handle.short_description = 'Handle'


@admin.register(RadioComment)
class RadioCommentAdmin(admin.ModelAdmin):
    list_display = ['radio', 'author_handle', 'created_at']
    search_fields = ['radio__brand', 'radio__model', 'author_handle', 'body']
    ordering = ['-created_at']
