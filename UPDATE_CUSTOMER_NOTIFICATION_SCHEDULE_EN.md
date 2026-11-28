# Vision Core customer notification schedules

Date: 2026-11-09

## Usage

Open Notifications, select a customer, and enable **Limit notification hours** in **Customer notification schedule**. Choose weekdays and start/end times, add up to 21 windows, then click **Save notification schedule**. This independent button does not save unsaved SMTP, Bot, recipient or camera drafts.

Each customer has one schedule shared by Telegram and Email. Existing recipient switches, camera scopes and languages continue to apply. Times always use Hong Kong time (UTC+8), regardless of server/browser timezone. Customers without a saved schedule retain 24/7 notifications; installing this patch does not enable restrictions automatically.

## Time rules

- Start is inclusive; end is exclusive. A 09:00–18:00 window closes at 18:00.
- An earlier end time means the next day. Friday 20:00–08:00 covers Friday evening through Saturday before 08:00.
- Weekdays refer to the starting day, including Sunday-to-Monday windows.
- All day covers local midnight to the following midnight for selected weekdays.
- Overlapping or adjacent windows merge into a continuous window. Gaps remain closed.
- Disabling restrictions allows 24/7 delivery and retains saved windows for later use.

## Platform records only outside hours; no catch-up

Events, images, videos, reviews and reports continue normally. Outside notification hours, no notification jobs are created and nothing waits for the next window. The original first-recorded time and current processing time determine eligibility, preventing late attachments or repeated processing from creating catch-up alerts. Device-reported occurrence time does not control admission. Synced events retain their stored source creation time, so old events crossing a window are not replayed.

Jobs queued inside an allowed window are cancelled if coalescing, translation, masking, retries or a restart carry them beyond that original window. They are not sent when a subsequent window opens, and manual retry cannot override this rule. Time is checked again before starting the external request. Requests already started inside allowed hours cannot be recalled; external services may deliver them later.

Connection-test Telegram messages and Email obey the same schedule. Tests outside allowed hours are rejected without queueing. Sent history, original events and photographs are retained.

Saving a schedule cancels all queued/retry jobs for that customer across both channels, including tests, to prevent delivery under the previous schedule. Changes apply to subsequent new events without historical backfill. Already sent records are unchanged.

## Installation

Back up code and database, upload `VisionCore_Customer_Notification_Schedule_Update_20261109.zip` to `/root/`, then run:

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Customer_Notification_Schedule_Update_20261109.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

Press **Ctrl+F5** and configure/save each customer's schedule. Validate a few test events at boundaries and confirm existing recipient routing.

The patch targets the current English report/AI Image Analysis release and includes the modules needed for the latest recipient-language functionality; the previous notification-language patch need not be installed separately. Startup creates schedule/admission records and adds compatible job-version/deadline columns. No new main-service Python dependencies are required. Existing translation and masking runtimes are retained; the translation model is not included.

Configuration, databases, media, keys and virtual environments are excluded. Disable Telegram and Email before rollback because older code cannot enforce these windows. Do not overwrite this release with older notification/UI patches.

## Verification

Local synthetic records and mocked delivery cover weekday boundaries, overnight windows, shared channels, tenant authorization, conflicts, expiry, late-attachment suppression, recipient languages, camera scopes, masking, deduplication and release upgrades. Chinese/English desktop and mobile layouts were checked. No VPS deployment or actual Telegram/Email delivery was performed; validate after installation.
