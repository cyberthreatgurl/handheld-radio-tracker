

### Prompt for your `radio-tracker` coding agent

Copy and submit the prompt below directly to your coding agent:

````markdown
# Task: Implement FCC ID Frequency-Based Import Filter in `radio-tracker`

## Objective
Add a deterministic, well-tested frequency classification and filtering step to the FCC ID import pipeline so that whenever a new FCC ID is queued or attempted for import, `radio-tracker` evaluates its FCC frequency grant ranges and automatically **skips (ignores)** non-target devices (Wi-Fi, Bluetooth, cellular, NFC, Qi chargers, ISM/key-fobs, RC toys, wireless microphones, and dedicated Emergency/Fire/Law Enforcement public-safety radios) and moves on to the next FCC ID—while **importing** Amateur, GMRS, FRS, MURS, CB, and Business/LMR radios.

---

## Step 1: Explore Existing Codebase Conventions First
Before writing any code:
1. Inspect how `radio-tracker` currently fetches, parses, validates, deduplicates, and imports FCC IDs (both single-ID imports and batch/bulk XML/API imports).
2. Identify the project's language, framework, architecture, logging conventions, error-handling patterns, configuration system, database models (if any), and test framework.
3. Follow all existing repository conventions, linters, type-checking, and architectural boundaries.

---

## Step 2: Core Decision Semantics (Critical — Multi-Row FCC IDs)
An FCC ID frequently has **multiple frequency grant entries** (e.g., a modern handheld radio may have a 2.4 GHz Bluetooth row *plus* 144–148 MHz and 420–450 MHz rows).

- **Evaluate every frequency range `(lower_freq_mhz, upper_freq_mhz)` associated with the FCC ID independently**, then aggregate at the FCC ID level:
  - **IMPORT (Keep):** If **at least one** frequency range classifies into a target radio category (`AMATEUR_*`, `GMRS`, `FRS/GMRS`, `MURS`, `CB`, `BUSINESS_*`). Collect the deduplicated union of all matched categories across the FCC ID's rows so they can be logged or stored as metadata/tags if supported by `radio-tracker`.
  - **IGNORE (Skip & continue to next FCC ID):** Only if **every** frequency range classifies as `IGNORE_*` (or if the FCC ID has no valid positive frequency ranges).
- **Never** reject an FCC ID solely because one of its rows is Wi-Fi, Bluetooth, NFC, or another `IGNORE_*` band.

---

## Step 3: Exact Frequency Classification Algorithm
Implement this as a **pure, stateless, side-effect-free module/service** with band definitions stored in clean, readable constants/data structures (not scattered magic numbers).

### Input Normalization
For each frequency range `(lo, hi)` in MHz:
- Parse numeric values safely; if missing, non-numeric, or `<= 0`, return `IGNORE_NO_FREQ`.
- If `hi < lo`, swap them.
- Compute `span = hi - lo`.
- Define two helpers:
  - `within(lo, hi, b_lo, b_hi)`: `lo >= b_lo && hi <= b_hi` (entire grant sits inside the band).
  - `overlaps(lo, hi, b_lo, b_hi)`: `lo <= b_hi && hi >= b_lo` (grant intersects the band).

### Phase A: Exclusion Rules (Check in Order — Short-Circuit to `IGNORE_*`)
1. **Dedicated Emergency / Fire / Law Enforcement (Public Safety) & Federal (`IGNORE_PUBLIC_SAFETY`)**
   Use **`within()` only** so wideband commercial/amateur transceivers (e.g., `136–174 MHz`, `400–470 MHz`) are **not** accidentally dropped:
   - VHF Low Public Safety: `33.40–34.00`, `37.00–37.45`, `39.00–40.00`, `42.00–42.96`, `44.60–46.60`
   - VHF High Public Safety / Federal: `153.73–154.46`, `154.65–156.25`, `158.72–159.48`, `162.00–174.00`
   - UHF Federal & Public Safety Pool: `380.00–420.00`, `453.00–454.00`, `458.00–459.00`, `460.00–460.65`, `465.00–465.65`
   - 700 / 800 MHz Public Safety & FirstNet: `758.00–775.00`, `788.00–805.00`, `806.00–815.00`, `851.00–869.00`
   - 4.9 GHz Public Safety: `4940.0–4990.0`
2. **LF / MF / Qi Wireless Chargers (`IGNORE_LF_MF`):** `hi < 1.8`
3. **6.78 MHz ISM / Wireless Power (`IGNORE_ISM_WPT`):** `within(lo, hi, 6.765, 6.795)`
4. **13.56 MHz NFC / RFID (`IGNORE_NFC_13.56`):** `within(lo, hi, 13.50, 13.66)`
5. **27 MHz Single-Channel RC Toys (`IGNORE_RC_TOY_27`):** `overlaps(lo, hi, 26.960, 27.410) && span < 0.05`
6. **40 / 49 MHz RC Toys & Baby Monitors (`IGNORE_RC_TOY_VHF_LOW`):**
   `within(lo, hi, 40.66, 40.70) || within(lo, hi, 49.82, 49.90) || (within(lo, hi, 29.7, 50.0) && span < 0.10)`
7. **Automotive HomeLink / Garage-Door Transmitters (`IGNORE_REMOTE_HOMELINK`):**
   `lo >= 280.0 && lo <= 320.0 && hi >= 433.0 && hi <= 435.0`
8. **433 MHz ISM / Smart-Home Remotes / Lutron (`IGNORE_ISM_433`):**
   `within(lo, hi, 430.5, 437.5) && span < 8.0`
   *(Excludes 433.92 MHz doorbells/blinds/clickers and 431–437 MHz lighting remotes while preserving 70cm Amateur `420–450` and `430–440` MHz grants.)*
9. **UHF Wireless Microphones / TV Band / T-Band (`IGNORE_WIRELESS_MIC_OR_TBAND`):**
   `within(lo, hi, 470.0, 608.0)`
   *(Excludes Part 74 wireless mics/IEMs while preserving wideband UHF radios like `400–512` and `450–512` where `lo < 470`.)*
10. **Cellular / TV Broadcast (`IGNORE_CELL_OR_TV`):** `lo >= 600.0 && hi < 900.0`
11. **900 MHz ISM / LoRa (`IGNORE_ISM_900`):** `within(lo, hi, 902.0, 928.0)`
12. **GHz Devices — Wi-Fi, Bluetooth, UWB, etc. (`IGNORE_GHZ`):** `lo >= 1000.0`
13. **Ultra-Wideband / Non-Radio Sweeps (`IGNORE_WIDEBAND`):** `span > 150.0`

### Phase B: Target Radio Inclusion Rules (Accumulate All Matching Categories)
- **`CB`:** `overlaps(lo, hi, 26.960, 27.410)` *(single-channel RC toys already excluded above)*
- **`MURS`:**
  `within(lo, hi, 151.80, 151.96) || within(lo, hi, 154.55, 154.62) || (lo >= 151.80 && lo <= 151.96 && hi >= 154.55 && hi <= 154.62)`
  *(Using explicit endpoint bounds ensures `152.0–153.5 MHz` business grants do not falsely match MURS.)*
- **`GMRS` / `FRS/GMRS`:**
  If `within(lo, hi, 462.54, 462.73) || within(lo, hi, 467.54, 467.73) || (lo >= 462.54 && lo <= 462.73 && hi >= 467.54 && hi <= 467.73)`:
  - If `(lo >= 467.54 && lo <= 467.555) || (hi >= 467.720 && hi <= 467.730)` → `GMRS` *(includes GMRS-only repeater input edges outside FRS `467.5625–467.7125`)*
  - Else → `FRS/GMRS`
  *(Using explicit endpoint bounds ensures `463.0–466.0 MHz` business grants do not falsely match FRS/GMRS.)*
- **`AMATEUR_HF`:** `overlaps` any US HF amateur band:
  `1.800–2.000`, `3.500–4.000`, `5.330–5.406`, `7.000–7.300`, `10.100–10.150`, `14.000–14.350`, `18.068–18.168`, `21.000–21.450`, `24.890–24.990`, `28.000–29.700`
- **`AMATEUR_6M`:** `overlaps(lo, hi, 50.0, 54.0)`
- **`AMATEUR_2M`:** `overlaps(lo, hi, 144.0, 148.0)`
- **`AMATEUR_1.25M`:** `overlaps(lo, hi, 222.0, 225.0)`
- **`AMATEUR_70CM`:** `overlaps(lo, hi, 420.0, 450.0)`
- **`BUSINESS_VHF_LOW`:** `overlaps(lo, hi, 29.7, 50.0)`
- **`BUSINESS_VHF`:** `overlaps(lo, hi, 150.8, 174.0)` AND matched categories are not exclusively `MURS`
- **`BUSINESS_220`:** `overlaps(lo, hi, 217.0, 222.0)`
- **`BUSINESS_UHF`:** `overlaps(lo, hi, 450.0, 512.0)` AND matched categories are not exclusively `FRS/GMRS` or `GMRS`

If no target categories match, return `IGNORE_OTHER`.

### Optional Configurable Flags (Keep Separate from Core Frequency Rules)
Expose clean config toggles (defaulting safely) if appropriate for `radio-tracker`:
- `ignore_marine_ais` (e.g., `within(lo, hi, 156.0, 162.05)` → `IGNORE_MARINE_AIS`)
- `ignore_fcc_test_grantees` (e.g., applicant containing `"FCC Laboratory Test Grantee"`)
- `bypass_filter` / `--force` flag for manually importing a specific FCC ID when needed, and a `--dry-run` mode to preview keep/skip decisions.

---

## Step 4: Integration, Observability, and Edge-Case Resilience
1. **Integration Point:** Wire the classifier into the FCC ID import flow **before** expensive downstream work (scraping attachments/manuals, fetching full grant details, LLM enrichment, or database writes) so ignored FCC IDs fail fast and advance immediately to the next item.
2. **Structured Return Type:** Return a clear decision object containing:
   - `should_import: bool`
   - `fcc_id: str`
   - `matched_categories: list[str]`
   - `ignore_reasons: list[str]`
   - `evaluated_ranges: list[...]` (per-row breakdown)
3. **Logging & Import Summary:**
   - Log each skipped FCC ID with its `fcc_id`, frequency ranges, and `ignore_reasons` so false negatives can be audited easily.
   - Include counts of `imported`, `skipped_by_filter` (broken down by reason), and `errors` in batch import summaries.
4. **Raw FCC XML Resilience (if `radio-tracker` ingests raw FCC XML):**
   - FCC's XML exports contain `ISO-8859-1` encoding, CRLF (`\r\n`) endings, and **unescaped `&` characters** (e.g., `<address>Room 2001 & 2004...</address>`) that crash strict XML parsers. Ensure the parser sanitizes/handles these gracefully.

---

## Step 5: Automated Tests (Required)
Add thorough unit tests for the classifier and integration tests for the importer covering all of the following cases:

**Must IMPORT (True Positives):**
- Amateur HF / 6m (`14.0–14.35`, `1.8–54.0` like KM3KM amp, Icom HF)
- CB (`26.965–27.405` — e.g., President, Ranger)
- MURS (`151.82–154.60`, or separate `151.82–151.94` & `154.57–154.60` rows)
- FRS/GMRS (`462.5625–462.7125` → `FRS/GMRS`; `462.550–467.725` → `GMRS`)
- Amateur VHF/UHF & Business LMR (`136–174`, `222–225`, `400–480`, `400–512`, `152.0–153.5`, `463.0–466.0`)
- **Multi-row mixed FCC ID:** An FCC ID with `2402–2480 MHz` (Bluetooth) + `13.56 MHz` (NFC) + `144–148 MHz` (`AMATEUR_2M`) → **MUST IMPORT** with `AMATEUR_2M`.

**Must IGNORE (True Negatives):**
- Qi wireless charger (`0.111–0.205`, `0.360`) → `IGNORE_LF_MF`
- NFC/RFID (`13.56–13.65`) → `IGNORE_NFC_13.56`
- 27 MHz single-channel RC toy (`27.145–27.145`) → `IGNORE_RC_TOY_27`
- 40 / 49 MHz RC toy (`40.68–40.68`, `49.86–49.86`) → `IGNORE_RC_TOY_VHF_LOW`
- 433.92 MHz doorbell/remote (`433.92–433.92`) & Lutron (`431.0–437.0`) → `IGNORE_ISM_433`
- HomeLink garage remote (`288.0–433.92`) → `IGNORE_REMOTE_HOMELINK`
- UHF wireless microphone (`470.0–608.0`, `518.0–554.0`) → `IGNORE_WIRELESS_MIC_OR_TBAND`
- Dedicated Public Safety / Emergency (`42.0–42.94`, `154.65–156.24`, `162.0–174.0`, `453.025–453.975`, `460.025–460.625`, `769.0–775.0`, `799.0–805.0`, `851.0–869.0`, `4940.0–4990.0`) → `IGNORE_PUBLIC_SAFETY`
- LTE Cellular (`665.5–695.5`, `699.7–715.3`, `824.2–848.8`) → `IGNORE_CELL_OR_TV`
- 900 MHz ISM/LoRa (`902.6–927.8`) → `IGNORE_ISM_900`
- Wi-Fi / Bluetooth / UWB (`2402–2480`, `5180–5825`, `5955–7115`, `6500–8000`) → `IGNORE_GHZ`
- Missing/zero/malformed frequencies → `IGNORE_NO_FREQ`
- Importer integration test: a batch containing a mix of ignored and valid FCC IDs skips the ignored ones cleanly, logs the reasons, and imports only the valid radios without aborting the batch.

---

## Deliverables
1. Summary of where the filter was integrated in the import pipeline.
2. Clean, modular implementation + configuration options.
3. Passing unit and integration test results (run the full relevant test suite and report output).
````

