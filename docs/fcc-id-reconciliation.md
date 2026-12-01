# FCC ID Reconciliation Runbook

After reconciliation, run FCC sync to discover genuinely absent radio records
and enrich reconciled existing records.

## FCC outage behavior

A forced sync can return:

```text
added=0 updated=0
```

This does not by itself prove that no FCC documents exist. A reproduced
`2AWL3-TDH8GMRS` failures showed:

- The FCC primary endpoint returned the grant.
- The deployed sync had queried the compact key `2AWL3TDH8GMRS`; that form
  returned an empty `<fCCIDInfoes/>`, so the sync ended before metadata
  processing. Specific FCC IDs now retain their hyphen for the first request
  and only fall back to compact/norm variants.
- FCC GenericSearch returned HTTP 503.
- The browser fallback timed out.
- The old code discarded the radio's stored `oet_page_url`.
- No technical metadata or exhibit list was discovered.
- The radio was therefore left unchanged despite attachments existing on FCC.

The updated sync separates these two concerns:

1. **Technical metadata** still remains pending when frequency/rule-part data
   cannot be retrieved. The FCC ID remains visible in **Pending FCC Imports**
   for retry.
2. **Existing OET exhibits** are recovered independently when a radio already
   has an FCC application/exhibit URL. The sync retries attachment downloads
   through the browser session after HTTP blocking and counts recovered
   document work as an update. A prior GenericSearch browser timeout no longer
   suppresses a bounded retry of a known exhibit URL.
3. Attachment ownership conflicts compare canonical FCC IDs. Hyphen variants
   such as `Y23-DM-UV4R` and `Y23DM-UV4R` are treated as the same grant.

An FCC outage may therefore yield recovered documents while technical metadata
remains pending. Re-run the sync later to finish metadata.
ws

3. **Sync reconciled IDs/grantees**
   - Individual ID:

   ```bash
   python manage.py sync_fcc --fcc-id 2AWL3-TDH8 --full-history
   ```

   - More efficient by grantee:

   ```bash
   python manage.py sync_fcc --fcc-id 2AWL3 --full-history
   ```

   This updates matched radios and downloads available certifications, reports,
   manuals, and OET documents. Use **Force FCC Refresh** on a radio detail page
   when recovering missing artifacts for an already-known FCC ID.

4. **Add genuinely missing radios**
   - Grantee full-history sync will create records absent from the database:

   ```bash
   python manage.py sync_fcc --all-grantees --full-history
   ```

   This is the broad cleanup pass, but it can be slow because each candidate may require FCC metadata/document lookups.

5. **Review outcomes**
   - Check newly created `[NEW]` records.
   - Check `[PENDING_METADATA]` records in Django admin; these retry after FCC outages.
   - Distinguish `PENDING_METADATA` from document recovery. A pending technical
     lookup can coexist with successfully downloaded OET files.
   - Re-run reconciliation for radios that remain without FCC IDs.
   - Revisit conflicts in the maintenance page.
   - Use FCC Lookup to verify `PRESENT`, `PRESENT_ALIAS`, and `MISSING`.

Recommended first pass:

```bash
FCC_IMPORT_DRY_RUN=1 python manage.py sync_fcc --fcc-id 2AWL3 --full-history
python manage.py sync_fcc --fcc-id 2AWL3 --full-history
```

The dry run previews classifications and predicted work without writing. Then proceed grantee-by-grantee before running the full `--all-grantees` operation.

## Throttling and request pacing

FCC requests are intentionally slow and serialized:

- Every FCC HTTP request passes through a process-wide request slot.
- Requests are paced by `FCC_REQUEST_MIN_INTERVAL` (default `1.0` second)
  plus random jitter up to `FCC_REQUEST_JITTER_MAX` (default `0.75` seconds).
- HTTP 429 honors the FCC `Retry-After` header when present.
- Missing `Retry-After` uses exponential backoff and a final 60-second
  cooldown after retries are exhausted.
- HTTP 403 is not retried rapidly; it is treated as an access refusal and
  surfaced for operator review.
- 503 retains the existing fast-fail behavior so browser fallback is attempted
  promptly rather than repeatedly hitting an overloaded endpoint.

The implementation does not rotate IP addresses, use proxy/VPN behavior, or
generate additional identities. If the FCC still blocks the source address,
pause the batch and wait for the cooldown period rather than bypassing it.

## Lazy document loading

Bulk FCC sync defers OET/test document downloads by default:

- `FCC_DEFER_DOCUMENT_DOWNLOADS=1` (default) keeps normal sync focused on FCC
  identity and technical metadata.
- Opening a radio detail page queues one OET download pass for that radio.
- A worker may claim a `queued` state; stale `queued`/`syncing` states older
  than ten minutes are automatically recovered on the next detail view.
- `not_checked`, `queued`, `syncing`, `complete`, `partial`,
  `rate_limited`, and `failed` states are stored on the radio.
- A five-minute cooldown prevents repeated lazy retries after a 429.
- Partial document syncs are retried after five minutes, while radio detail
  pages poll terminal worker state instead of leaving a stale syncing badge.
- The document worker explicitly enables synchronous ORM access because
  Playwright establishes an async context; without this, document discovery
  can succeed and the following Django queries fail with
  `SynchronousOnlyOperation`.
- Checking **Force reload** on the radio's FCC Update bypasses lazy deferral
  and requests documents immediately.

For an explicit backfill, staff can use **Maintenance → FCC Sync API →
Force OET Documents for Grantee**. This ad hoc action queues forced OET
downloads only for radios whose FCC ID belongs to the submitted grantee code.

Migration `0057_lazy_oet_sync_state` stores the lazy state fields and was
applied to the shared PostgreSQL database during implementation. The normal
Docker entrypoint remains responsible for applying it in other deployments.

The OET performance refinements are:

- OET/manual records are persisted synchronously, while OCR and spec
  extraction run in a named background thread after the PDF is saved.
- Manual processing uses `processing`, `linked`, or `error` status.
- OET discovery counts use deduplicated document URL and attachment-name keys.
- A successful OET sync updates the lazy state to `complete`, preventing a
  redundant sync after redirecting from Force reload.
- Browser table waits were reduced from 15 seconds to 5 seconds before the
  hyphen-product fallback is attempted.

## Reconciliation conflict example

`TIDRADIO TD-H8-GMRS` matched FCC ID `2AWL3-TDH8GMRS`, but that FCC ID was
already owned by `Tidradio TDH8GMRS`. Applying the red candidate correctly
performed no assignment or deletion.

Do not overwrite the FCC ID or blindly delete either row:

1. Open the linked owning radio from the reconciliation conflict.
2. Compare fields and linked manuals, certifications, OET documents, reports,
   images, and comments.
3. Select both rows in the radio list and use **Merge Selected Radios**.
4. Keep the FCC-enriched row's FCC ID, grant date, certifications, and OET
   artifacts unless a reviewed field is demonstrably better on the manual row.
5. Re-run the FCC lookup and force refresh after merging.

## Expected operational results

- Green/review candidates should be applied only after checking the proposed
  model and grantee.
- Red conflicts are not selectable and require manual duplicate review.
- Applied candidates retain existing manually entered values because sync uses
  `preserve_existing=True`.
- A failed FCC page lookup is not treated as proof that exhibits do not exist.
- Do not mark an issue resolved solely because the primary FCC grant exists;
  verify the OET artifact counts and Pending FCC Imports state.

## Incremental grantee cutoff

Grant-date cutoffs are optimizations, not proof that an FCC ID was handled.
An old grant bypasses the cutoff when it is not represented by a radio,
reconciliation match, or `PendingFCCImport` disposition. Once imported,
filtered, or queued, its persisted state allows future incremental syncs to
skip it. This prevents newly discovered historical IDs such as
`2BN9AUV8000` from being hidden by an advanced grantee timestamp.