# Vision Core

版本 **v1.0.1** · [English](README_EN.md)

Vision Core 是以 FastAPI、SQLite 及 HTML/JavaScript 建立的人工智能事件管理平台。接收分析設備推送的事件、圖片和影片，供客戶及管理員查閱、跟進及匯出報表；可作中央平台或現場離線節點運行。

## 主要功能

- 多客戶、使用者角色與資料權限；事件列表、搜尋、狀態跟進及值班屏。
- 繁體中文／英文介面、本機中文事件英譯、按介面語言下載 Excel 報表。
- 事件圖片及影片、人臉遮蔽副本，以及瀏覽器相容影片轉碼；保留原始媒體。
- 每客戶的 Email／Telegram 通知，可按收件人設定鏡頭通道、語言、備註及接收時段；時段外保留平台事件、不補發通知。
- Email 事件圖片及文字；Telegram 圖片及文字；啟用遮臉的事件等待遮臉副本，未完成不傳原圖。
- 可選 AI 圖片分析、四畫面實時視頻、現場事件離線保存及恢復連線後同步。

## 全新安裝（Ubuntu / systemd）

建議 Python 3.12。以下步驟只適用於全新環境；既有服務先備份程式、私人設定及資料，並核對路徑。

```bash
git clone --branch VisionCore https://github.com/Bluing-Jason/Vision-Core.git VisionCore
cd VisionCore
sudo apt-get update
sudo apt-get install -y python3-pip python3-venv ffmpeg
sudo bash install.sh cloud
# 現場離線節點則使用：sudo bash install.sh edge
```

安裝器建立私人 `config.yaml` 及隨機 session secret，安裝並啟動 `aiep` 服務。設定 `server.base_url`、儲存路徑、Nginx 及 HTTPS；`deploy/` 為範本，需按環境核對。首次登入使用 `admin / admin123`，立即更改密碼。設定完成後重啟服務。

## 本機翻譯與人臉遮蔽

Git 倉庫不含大型翻譯權重、虛擬環境或實際事件資料。從 Git 安裝時，**先準備模型，再執行翻譯安裝器**；只執行安裝器會報模型缺失。首次下載模型／Python 套件需要網絡，完成後本機翻譯與遮臉推論不需外部模型 API。

```bash
python3 tools/prepare_local_models.py
python3 tools/install_local_translation.py --enable-local
python3 tools/install_local_translation.py --check-only
python3 tools/install_face_privacy.py
python3 tools/install_face_privacy.py --check-only
sudo systemctl restart aiep
```

遮臉環境驗證後，仍需在介面為所需客戶啟用圖片／影片遮蔽。YuNet 偵測模型及授權位於 `app/privacy_assets/`；翻譯模型來源及授權見 [MODEL_NOTICES.md](MODEL_NOTICES.md)。AI 圖片分析需另外在平台設定供應商 API Key，並遵守遮臉設定。

## 開發與驗證

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt httpx
.venv/bin/python -m unittest discover -s tests -v
```

Windows 使用 `.venv\Scripts\python.exe`。真實翻譯／遮臉測試另需上述模型及隔離環境；瀏覽器測試在 `tools/test_*.cjs`，需要 Playwright 及其瀏覽器，部分工具可透過 `VISIONCORE_NODE_MODULES` 指定 Node 套件位置。舊版 API 測試在 Windows 可能遇到 SQLite 暫存檔清理鎖定，不能將離線測試等同生產環境驗證。

## 版本與資料

`VERSION` 及 `app.__version__` 記錄版本。`UPDATE_*.md` 是歷次功能更新指引，其中 ZIP 檔名代表當次補丁，並非從 Git 安裝的必要檔案。

本庫只保存程式、測試、設定範本及必要公開模型／報表範本。不提交 `config.yaml`、`data/`、帳密、Token、私鑰、真實媒體、虛擬環境、備份壓縮包或私人交接記錄。SMTP、Telegram 和 AI 供應商憑證由管理員於部署環境自行設定。
