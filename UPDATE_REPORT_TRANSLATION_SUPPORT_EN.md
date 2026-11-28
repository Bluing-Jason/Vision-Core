# Vision Core English reports: local translation support

Date: 2026-11-04

## Purpose

The server reported that `tools/install_local_translation.py` does not exist. This confirms that the installer is missing, although it does not establish whether every model or dependency is absent. The earlier English report patch did not include these installation assets.

This package supplies the installer, pinned dependency list, translation bridge, inference worker, Chinese-to-English model, checksums and model notices. It does not replace report modules, templates, interface, authentication, notification routing, MiniMax or face masking. Install `VisionCore_Report_English_Update_20261104.zip` first. Its three app translation modules match the currently delivered MiniMax/history release.

## Installation

Upload **VisionCore_Report_Translation_Support_20261104.zip** to `/root/`. Back up existing code and database, then run:

```bash
cd /root/VisionCore &&
sudo apt-get install -y python3-venv &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Report_Translation_Support_20261104.zip -d /root/VisionCore &&
python3 tools/install_local_translation.py --enable-local &&
python3 tools/install_local_translation.py --check-only &&
sudo systemctl restart aiep
```

The installer verifies the bundled model, creates `.translation-venv`, installs dependencies, performs real inference and then enables local translation. Initial dependency installation requires access to PyPI. The model is included in the ZIP. Subsequent translation runs on the local CPU without a cloud translation key.

Successful installation prints **Real offline CPU translation passed. Restart aiep to use the local translator.** The subsequent read-only check prints **Real offline CPU translation passed. No files changed.**

If any step fails, `&&` stops the remaining commands and the service may remain stopped. Preserve the error output. Run `sudo systemctl restart aiep` to restore the platform while resolving installation; English translation still requires a successful installation.

## Configuration and data

`--enable-local` changes only the existing configuration's translation block: enabled, provider, local_model_dir and local_python. Other sections are retained, and changed configuration is backed up on the server with private permissions. An explicitly configured alternative translation provider is switched to local by this command.

The package contains no configuration, database, original event text, media, notification settings or completed reports. Dependencies are installed in `.translation-venv`, separate from the platform environment. `--check-only` verifies checksums, installation marker, versions and real inference without enabling configuration or modifying events.

## Generate again

After installation and restart, press **Ctrl+F5**, select **English**, and generate a small report covering one day first. Confirm the `_en.xlsx` filename and English descriptions before increasing the date range. Existing failed jobs do not restart automatically; create a new job.

If translation still fails, provide the installer output and report error, without configuration files, passwords or keys. Previously failed event translations can be retried from the English event view after the existing cooldown, followed by a new report. Existing time and queue limits continue to apply to large first-time translation workloads.

## Verification scope

Checks cover package integrity, every model checksum, installer regressions, compatibility over the delivered release, and actual CPU translation/report download using the packaged model with the already installed local isolated runtime. These checks do not constitute installation on the user's Ubuntu server; execute and verify the commands above there.
