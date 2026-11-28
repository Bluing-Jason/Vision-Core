# Event images in Email notifications (2026-10-30)

## Findings

The previous Email implementation constructed a plain-text message and an event link without attaching an event image. Missing images alone therefore did not establish that the recipient's mailbox was blocking them.

This update adds an available event image to actual event emails while preserving the text and event link that requires login. Images are embedded as CID MIME parts with filenames, with a plain-text alternative. No public event-image URL is required. The receiving mail client controls how it displays inline images; identical presentation across all clients is not guaranteed.

## Delivery rules

- Email and Telegram retain their independent camera scopes, recipients, enable/alert switches, event-type filters and synced-event options.
- An email with an available event image includes one JPEG/PNG image and event text. No video is sent.
- If an event was received under an image-masking requirement, Email now waits for local face masking, just like Telegram. It sends only the masked copy, never the original or a text-only substitute. Waiting for preparation does not consume an external delivery attempt or block other ready notifications.
- Masked-image preparation waits up to 24 hours. A timeout is recorded as failed and unsent for manual retry. An unreadable or invalid masked copy also fails without sending the original.
- Events without an image-masking requirement wait up to 60 seconds for a missing image, then send explanatory text. Unreadable, invalid or oversized unmasked images also produce an explanatory note. A late image does not trigger a second email automatically.
- The raw image limit is 10,000,000 bytes. Transport encoding increases the total email size. The SMTP provider's own limits still apply, and a rejected message is recorded as a delivery failure.
- A recipient already sent successfully is not automatically resent because another recipient failed. Existing temporary-SMTP retry behaviour remains. An image-related rejection does not trigger a second text-only message. Ambiguous SMTP responses retain the existing possibility of duplicate delivery.

**Send test email remains a plain-text SMTP connection test without an event source or image. Validate image delivery with a new real event that has a snapshot.** Connection tests also target all saved recipients with alerts enabled, independently of a camera scope.

## Install

This patch is for a platform already running `VisionCore_MiniMax_History_Fix_20261027.zip` or a later camera-routing release. It includes the current camera-routing and masked-image waiting notification code. Do not apply older notification patches afterward.

Upload `VisionCore_Email_Event_Image_Update_20261030.zip` to `/root/`. Stop the service and complete your existing backup procedure for the application and a consistent SQLite database before extracting:

```bash
cd /root/VisionCore
sudo systemctl stop aiep
# Complete the stopped-service backup before continuing.
unzip -o /root/VisionCore_Email_Event_Image_Update_20261030.zip -d /root/VisionCore
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager
```

Press **Ctrl+F5** in the browser. No new Python packages, SMTP credentials or reinstallation of an already verified face runtime are required. The archive contains notification code, the main page, the bilingual dictionary and these guides. It contains no configuration, business database, media, API keys or virtual environments.

Existing settings, camera scopes, source media and sent records are retained. Previously sent text-only emails are not automatically replayed. Unsent jobs and future events use the updated flow. If the earlier masked-image waiting patch was not installed, startup also adds its wait-timer column.

## Validate

1. Confirm that the target Email recipient is saved, has alerts enabled and includes the selected camera.
2. Generate a new event with a snapshot from that camera.
3. If masking is required, confirm that the protected image becomes ready and inspect the notification delivery history.
4. Check that the received email contains event text, a login-required link and the appropriate original or masked image under the event's saved policy.

Local validation uses synthetic data and mocked SMTP/Telegram to check MIME structure, PNG/JPEG parts, HTML escaping, camera routing, masking waits, retries, deduplication and history retention. No access to your mailbox, real delivery through your SMTP provider or VPS deployment has been performed.
