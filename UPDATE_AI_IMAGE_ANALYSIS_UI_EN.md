# Vision Core AI Image Analysis interface update

Date: 2026-11-04

- Removes the complete analysis-provider/model/status line from event details, including the original-record-preserved message.
- Renames the navigation item, settings page title, settings card and feature permission card to **AI Image Analysis** (Chinese: **AI圖片分析**).
- Retains analyzed descriptions, the original-text viewer and saved results. Service regions, actual model options, API keys, endpoint paths and authorization retain their existing values. Model options keep their official names.

This display-only update does not rewrite history or analyze events again. Report, notification, face masking, local translation and login modules are unchanged.

## Installation

For the current version with the English report update installed. Back up the existing interface files and upload `VisionCore_AI_Image_Analysis_UI_Update_20261104.zip` to `/root/`, then run:

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_AI_Image_Analysis_UI_Update_20261104.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

Press **Ctrl+F5**. The Chinese interface should show AI圖片分析 and the English interface AI Image Analysis. Event details should no longer show the provider/model/status line.

The package contains only `static/index.html`, `static/i18n.js` and these bilingual notes. It contains no configuration, database, keys, models or virtual environments. Do not overwrite it with an older interface patch.

Local browser regressions cover both languages, unsaved settings, saving, analyzed/original descriptions, desktop/mobile layouts and permission UI. No VPS access or actual external analysis requests were performed.
