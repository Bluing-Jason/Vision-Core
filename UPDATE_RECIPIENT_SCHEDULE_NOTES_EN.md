# Vision Core recipient schedules and notes

Date: 2026-11-09

## Identifying notes

Each Email address and Telegram Chat ID now has a **Recipient note** field, such as a contact, customer or shift name. Notes accept up to 120 characters on one line. Save the relevant notification channel after editing.

Notes identify recipients on the platform only. They are excluded from outgoing messages, translation requests and image analysis. New notification jobs capture their creation-time note for delivery history. Later edits do not rewrite past jobs; old jobs without notes remain blank. Notes retain their original language.

## Per-recipient hours

Select the customer in Notifications, expand **Notification hours** under the recipient, and choose **Use customer schedule** or **Custom recipient schedule**. Custom schedules support weekdays, up to 21 windows, overnight periods and all-day selections. Turning off **Limit notification hours** inside a custom schedule gives that recipient independent 24/7 notifications.

Save using the Telegram or Email **Save settings** button, together with that channel's notes, languages and camera scopes. One group can receive daytime alerts, another nighttime alerts, and an Email contact can use a separate schedule.

**Custom hours replace the customer default for that recipient, rather than intersecting with it.** A nighttime group can therefore receive alerts outside a daytime customer default. Recipients without overrides retain their existing default. The top card is now called **Customer default notification schedule**, with existing settings retained.

## Existing safeguards

Schedules use Hong Kong time (UTC+8), inclusive starts and exclusive ends. Overnight weekdays refer to the starting day; adjacent/overlapping windows merge. Outside hours, events/media remain on the platform without notification jobs, queueing or catch-up in a later window. Translation, masking or retries cannot carry a job past its original window. Independent 24/7 recipients have no schedule closing deadline.

Enabled/alert switches, camera scopes, event filters, recipient languages, tenant authorization and face masking still apply. Custom hours bypass none of these controls.

Connection tests ignore camera scopes but only go to saved active recipients currently within their own hours. Others are skipped without catch-up. If all recipients are outside hours, no test is queued and an explanation is shown.

Saving a channel retains the existing cancellation of its previous pending/retry jobs and applies to subsequent new events. Editing the customer default still cancels all queued jobs for that customer across both channels, including custom recipients; new events then follow each recipient's effective schedule. Sent history is retained, and editing a note does not replay old events.

## Installation

Back up code and database, upload `VisionCore_Recipient_Schedule_Notes_Update_20261109.zip` to `/root/`, then run:

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Recipient_Schedule_Notes_Update_20261109.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

Press **Ctrl+F5**, edit recipient notes/hours and save the relevant channel. Existing recipients default to using the customer schedule without new overrides.

The package upgrades the previous customer-schedule release and includes the required notification-language/schedule modules if that patch was skipped. The platform must already have the current English report/AI Image Analysis release. Startup adds compatible job fields and recipient admission records. Legacy jobs inherit customer hours with blank notes. No new main-service Python dependencies are required. Configuration, databases, credentials, models, media and virtual environments are excluded.

Older clients omitting note/schedule retain saved values. An explicit empty note clears it; an explicit null schedule restores inheritance. Disable notifications before rollback because older versions cannot enforce these overrides. Do not overwrite with older UI/notification patches.

Local checks cover independent day/night windows, inheritance/replacement, private notes, historical snapshots, no catch-up, routing/language/masking, authorization and upgrades. Chinese/English desktop/mobile UI was checked. All records are synthetic and external delivery mocked; no VPS deployment or actual notifications were performed.
