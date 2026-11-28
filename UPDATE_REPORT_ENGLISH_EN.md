# Vision Core bilingual reports update

Date: 2026-11-04

## Usage

Select **English**, open Report Center, choose filters and click **Generate Excel report**. Once ready, **Download Excel** downloads an `_en.xlsx` file. The Chinese interface generates Traditional Chinese reports ending in `_zh.xlsx`.

English reports contain Report Overview and Event Details, with English headings, columns, review states, chart labels, notes, snapshot states and AI descriptions. The existing layout and event-count rules remain: quantity is 1 per event and times use Hong Kong time (UTC+8). Customer, device and camera names retain their configured spelling, including Chinese names.

## Existing reports

Completed files remain unchanged. History now shows each report's language; pre-update jobs default to Traditional Chinese. In the English interface, a Chinese file offers **Generate English version** instead of downloading the wrong language. This creates a separate job with the saved filters. The Chinese interface similarly offers a Chinese version of English reports. Regeneration uses current records, so subsequent reviews or retention may affect the new results. It never overwrites the previous file.

## English descriptions

The exporter reuses saved MiniMax English analysis or a translation matching the source content. An explicit English export queues missing translations through the existing translation worker; previews do not invoke a model. With the existing local runtime installed, translation runs on the local CPU without a new MiniMax key. Exporting a report never starts MiniMax image analysis. An explicitly configured alternative text translation provider continues to follow the administrator's settings.

Original descriptions, event types and media are retained. Missing services, translation failures or timeouts produce a failed job with an explanation; untranslated Chinese descriptions are never silently exported as English. Restore the local translation service first. Failed event translations can be retried from the English event view after the existing cooldown, followed by a fresh export. If installation is required, use `tools/install_local_translation.py --enable-local` from the earlier local translation update and restart the service. This small patch does not bundle the large translation model.

Existing limits apply: 180 seconds by default, up to 366 days, 5,000 events and 1,000 snapshots. First-time translation of many events can take longer; narrow the date range or generate again after translations finish. A job retains its creation language regardless of later interface changes or other users.

Snapshots continue to use the face policy captured for each event. Unready protected images are withheld with a localized note; source photographs are never substituted. Notification routing, Telegram, Email, login verification and other settings are outside this change.

## Installation

Requires the 2026-10-27 MiniMax/history release or a subsequent compatible version. No new Python packages are needed. Existing configuration, records, models and virtual environments are retained. Back up server code and database first. Upload `VisionCore_Report_English_Update_20261104.zip` to `/root/`, then run:

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Report_English_Update_20261104.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

Press **Ctrl+F5**, select English and generate a report. If extraction fails, complete extraction before restarting. Do not overwrite this release with an older report or interface patch.

## Verification

Local synthetic-data checks cover bilingual XLSX output, English formulas and recalculation, embedded images, the translation queue, real offline CPU translation, tenant authorization, unchanged historical files and desktop/mobile UI. No VPS access, actual Telegram/Email delivery or paid MiniMax calls were performed. Validate against real records after deployment.
