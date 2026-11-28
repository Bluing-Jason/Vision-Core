# Vision Core per-recipient notification languages

Date: 2026-11-06

## Usage

Open Notifications, select a customer, and choose **Traditional Chinese** or **English** beside each Telegram Chat ID and Email recipient. Camera scopes remain independent per recipient. Save the relevant notification channel before testing.

Existing and new recipients default to Traditional Chinese. Changing the interface language never changes recipient preferences. Connection tests use each recipient's saved language but still go to all saved recipients with alerts enabled, regardless of camera scopes. Tests have no event image. The delivery history displays the job's language below the recipient.

## Content and translation

English alerts use English subjects/titles, event types, field labels, descriptions, action links and missing-image notes. Configured site, device and camera names keep their original spelling. Chinese alerts retain the existing template and original description.

Saved English translations or completed AI Image Analysis English descriptions are reused. Missing English content is queued through the existing text translation worker. An enabled local provider runs on the CPU; report/notification generation does not start new paid MiniMax image analysis. An explicitly configured alternative text provider retains its existing behavior.

English jobs wait for translations instead of sending Chinese descriptions. Waiting consumes no delivery attempt and allows ready recipients to proceed. The maximum wait is 24 hours, after which an unsent job fails and can be retried manually. Failed event translations require the existing explicit retry in the English event view after the cooldown, followed by notification retry. Incomplete English containing untranslated Chinese event content fails without sending.

Actual Telegram and Email event notifications include available event images. Email uses inline MIME images with a plain-text alternative. Connection-test Email remains text only. Captured face policies remain enforced: protected images wait for masking and never fall back to originals. No video is sent. Existing unprotected missing-image behavior remains.

## History and compatibility

Jobs capture their language at creation. Existing sent jobs, source events and images are retained without replay. Legacy jobs default to Chinese. Saving settings continues to cancel pending/retry jobs using the previous settings for that channel and applies to new events. Manual retry preserves the failed job's original language. Older clients omitting language preserve a retained recipient's saved language and camera restrictions.

## Installation

For the current platform with English reports and the AI Image Analysis UI update. This patch does not bundle the translation model. Install and enable the previously supplied `VisionCore_Report_Translation_Support_20261104.zip` if needed.

Back up code and database, upload `VisionCore_Notification_Language_Update_20261106.zip` to `/root/`, then run:

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Notification_Language_Update_20261106.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

Press **Ctrl+F5**, choose and save each recipient's language, then test. Startup adds compatible job-language and translation-wait columns. No new main-service Python packages are needed. Configuration, records, keys, models and virtual environments are excluded. Disable notifications before rollback because older code does not understand English preferences.

Verification uses synthetic records and mocked SMTP/Telegram, covering bilingual content, authorization, upgrade, deduplication, routing, masking waits, MIME and actual local CPU translation. No VPS deployment or real external delivery was performed.
