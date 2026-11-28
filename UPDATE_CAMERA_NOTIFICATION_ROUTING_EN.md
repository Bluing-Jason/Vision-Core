# Camera routing for Telegram and Email (2026-10-29)

## What changes

Each Telegram or Email recipient can now receive events from **All cameras** or **Selected cameras**. Telegram and Email are configured independently. One recipient can receive multiple cameras, and one camera can notify multiple recipients.

| Camera | Telegram | Email |
|---|---|---|
| Device A / CAM1 | Group A | a@example.com |
| Device A / CAM2 | Group B | b@example.com |
| Device B / CAM1 | Groups A and B | a@example.com and b@example.com |

Each customer continues to use its existing Telegram Bot and SMTP configuration. This feature routes cameras to different Chat IDs and email recipients; it does not configure a separate Bot or SMTP server for every camera.

## Configure routing

1. Sign in as a system administrator or customer administrator. Open **Notifications** and select the customer.
2. Add the required Chat IDs or email addresses in the appropriate recipient list.
3. Expand **Receive events from** for a recipient and change **Camera scope** to **Selected cameras**.
4. Select the cameras that should notify this recipient. Search by camera or device name. Each option shows the device name, camera name and VID to distinguish cameras with the same name on different devices.
5. Click **Save settings** in the corresponding Telegram or Email section. Saving one service does not clear unsaved changes in the other service.

Existing recipients remain on **All cameras**, including cameras added later. New cameras do not automatically join an existing **Selected cameras** scope. **An All cameras recipient still receives events that also match other recipients' selected cameras. To split delivery completely, configure Selected cameras for every relevant recipient.**

An empty selected scope cannot be saved and never means all cameras. Each recipient can select up to 200 cameras. Email and Telegram each support up to 20 recipients. Existing recipient enable/alert switches, event-type filters and synced-event options still apply; an event must also match the camera scope.

After adding cameras, use **Refresh cameras** to update the options without clearing selections or unsaved SMTP/Bot credentials. Renaming a camera or device does not change its routing identity. Removed or replaced cameras are marked; remove the old selection and select the replacement explicitly. Old rules are not automatically assigned to another camera with the same name or reused database ID.

## Delivery and history

- Telegram events requiring image face masking still wait for the local masked image, then send the image with text. They never send the original image or fall back to text-only delivery. No video is sent.
- Email continues to send text and an event link. Email attachments are outside this change.
- Existing per-event/per-recipient deduplication remains. Waiting for masking does not consume an external delivery attempt.
- Saving Telegram settings cancels unsent jobs using the old Telegram configuration; the same rule applies to Email. History and already sent notifications are not changed or automatically replayed.
- **Send test message / Send test email** tests connectivity without a camera source. It targets all saved recipients with alerts enabled. To verify routing, save the configuration and generate a new event from the selected camera.
- Customer administrators can select only their own customer's cameras. Viewers and support users do not gain notification-management rights. Camera options do not expose device credentials, SMTP passwords or Bot Tokens.

## Install the update

This is a follow-up patch for a platform already running `VisionCore_MiniMax_History_Fix_20261027.zip`. It also includes the previous Telegram masked-image waiting fix. Do not apply the older waiting patch afterward. You do not need to reinstall an already verified face runtime. This is not a first-time installation package.

Upload `VisionCore_Camera_Notification_Routing_Update_20261029.zip` to `/root/`. Stop the service and complete your existing backup procedure for the application and a consistent SQLite database before extracting:

```bash
cd /root/VisionCore
sudo systemctl stop aiep
# Complete the stopped-service backup before continuing.
unzip -o /root/VisionCore_Camera_Notification_Routing_Update_20261029.zip -d /root/VisionCore
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager
```

Press **Ctrl+F5** in the browser. The package contains two notification modules, the main page, the bilingual dictionary and these two guides. It contains no configuration, business database, event media, keys or virtual environment and requires no new Python dependencies. Camera scopes use the existing notification-settings storage. If the earlier waiting patch was not installed, startup also adds its wait-timer column while preserving business records.

Local tests use synthetic data, mocked Telegram/Email delivery, the real event processor and browser checks for routing, deduplication, tenant permissions, masking waits, drafts, languages and mobile layout. The update has not been deployed to your VPS and no real notifications have been sent. Validate it with a new camera event after installation.

Do not overwrite this release with older notification patches. If rollback is required, stop the service and restore your backup. Older application versions do not understand camera scopes and may send to all recipients. Disable automatic notifications before considering a rollback.
