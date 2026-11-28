# Vision Core

Version **v1.0.1** · [繁體中文](README.md)

Vision Core is an AI event management platform built with FastAPI, SQLite and HTML/JavaScript. It receives events, images and videos from analysis devices for review, follow-up and reporting. It can run as a central platform or an offline site node.

## Features

- Multiple customers, user roles and access controls; event search, review status and a wall display.
- Traditional Chinese / English interface, local Chinese-to-English event translation, and Excel reports in the selected interface language.
- Event images and videos, face-masked derivatives and browser-compatible video transcoding, with original media retained.
- Customer Email / Telegram notifications with per-recipient camera selection, language, notes and delivery hours. Events outside delivery hours remain in the platform without later catch-up notifications.
- Email image and text notifications; Telegram image and text notifications. Protected events wait for masked images and do not send originals when masking is incomplete.
- Optional AI image analysis, four-pane live video, offline event storage and synchronization when connectivity returns.

## Fresh installation (Ubuntu / systemd)

Python 3.12 is recommended. These steps are for a new environment. Back up an existing installation's code, private configuration and data, and check its paths before upgrading.

```bash
git clone --branch VisionCore https://github.com/Bluing-Jason/Vision-Core.git VisionCore
cd VisionCore
sudo apt-get update
sudo apt-get install -y python3-pip python3-venv ffmpeg
sudo bash install.sh cloud
# For an offline site node: sudo bash install.sh edge
```

The installer creates private `config.yaml` settings with a random session secret, installs and starts the `aiep` service. Configure `server.base_url`, storage paths, Nginx and HTTPS. Files in `deploy/` are templates to adapt to the environment. Sign in initially with `admin / admin123` and immediately change the password. Restart after configuration.

## Local translation and face masking

Git excludes large translation weights, virtual environments and event data. When installing from Git, **prepare the models before running the translation installer**. Running only the installer will report missing models. Initial model and Python package downloads require network access; local inference subsequently needs no external model API.

```bash
python3 tools/prepare_local_models.py
python3 tools/install_local_translation.py --enable-local
python3 tools/install_local_translation.py --check-only
python3 tools/install_face_privacy.py
python3 tools/install_face_privacy.py --check-only
sudo systemctl restart aiep
```

After verification, enable image/video masking for the intended customer in the interface. The YuNet detector and its license are in `app/privacy_assets/`. Translation model attribution is in [MODEL_NOTICES.md](MODEL_NOTICES.md). Optional AI image analysis requires separate provider API credentials and follows the event's privacy settings.

## Development and verification

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt httpx
.venv/bin/python -m unittest discover -s tests -v
```

On Windows use `.venv\Scripts\python.exe`. Real translation and masking tests also need the models and isolated runtimes above. Browser checks in `tools/test_*.cjs` require Playwright and its browser; some accept `VISIONCORE_NODE_MODULES` to locate Node packages. Older API tests can encounter SQLite temporary-file cleanup locks on Windows. Offline checks do not replace production verification.

## Version and data

`VERSION` and `app.__version__` record the version. `UPDATE_*.md` files document earlier feature updates; their ZIP filenames refer to historical patches and are not prerequisites for installation from Git.

This repository contains source, tests, configuration templates and required public detector/report assets. It excludes `config.yaml`, `data/`, credentials, tokens, private keys, real media, virtual environments, backup archives and private handoff notes. Administrators configure SMTP, Telegram and AI provider credentials in their own deployment.
