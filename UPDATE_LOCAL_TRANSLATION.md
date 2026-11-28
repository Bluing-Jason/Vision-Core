# VisionCore 本機中英翻譯更新（2026-10-09）

這次更新包含真正的中文 → 英文翻譯模型，以平台伺服器的 CPU 處理事件描述，無需 API Key 或 GPU。繁體及簡體都可處理。英文界面首次顯示中文事件時會背景翻譯並快取；之後直接顯示英文。中文界面、詳情原文及來源資料保留中文。

先前 `VisionCore_Event_English_Update_20261008.zip` 只接入可選翻譯服務，沒有模型；這個新包取代該包。只上傳程式檔仍不足夠，需執行一次安裝器建立隔離的翻譯環境。

## VPS 更新步驟

更新包：`VisionCore_Local_Translation_Update_20261009.zip`。先保存目前要覆蓋的 app/config.py、app/main.py、app/event_translation.py、static/index.html、static/wall.html、static/i18n.js，並備份實際 config.yaml 及資料庫。把 ZIP 上傳至 `/root/VisionCore/`，執行：

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o VisionCore_Local_Translation_Update_20261009.zip -d /root/VisionCore &&
python3 tools/install_local_translation.py --enable-local &&
sudo systemctl restart aiep &&
sudo systemctl status aiep --no-pager -l
```

安裝器成功後再重啟；若顯示安裝失敗，先依提示修正再執行安裝器。安裝器會：

1. 校驗隨包模型 SHA-256，檢查 Python 與平台支援。
2. 在專案內建立 `.translation-venv`，安裝固定版本的 CTranslate2 / SentencePiece。
3. 實際翻譯一句中文，成功後才寫入就緒標記。
4. `--enable-local` 啟用本機翻譯，只修改現有 config.yaml 的 translation 區塊，保存其餘設定並建立本機備份。沒有 config.yaml 時使用程式預設值，不建立假設定。

首次安裝需要連線下載 Python 執行套件；模型已包含在 ZIP。正常事件翻譯不需要連線至外部翻譯服務，事件文字不會外送。套件安裝在隔離環境，不更動主平台的 Python 套件。需要 Python 3.9 以上；Linux 需相容的 x86-64 / ARM64 環境，glibc 2.27 以上。若缺少 venv，按安裝器提示安裝系統對應的 python3-venv 套件。

瀏覽器按 Ctrl+F5，右上角選 English。概覽、事件列表／詳情及值班屏會先顯示 `Translating…`，完成後英文描述旁標示 `Machine translation`。把游標移到翻譯文字可查看原文，事件詳情也有原文區域。切回繁體中文即顯示來源文字。

現有歷史事件在英文界面可見時按需翻譯，不需要重新匯入。採用單一背景 worker、最多兩條 CPU 執行緒；速度取決於伺服器，首次大量顯示事件時需要等待。

## 檢查及排錯

只檢查已安裝環境與真實模型，不修改設定：

```bash
cd /root/VisionCore
python3 tools/install_local_translation.py --check-only
sudo journalctl -u aiep -n 80 --no-pager
```

- `Local translation model is not installed`：模型檔未完整解壓。
- `Local translation runtime is not installed`：尚未執行安裝器，或設定的 Python 路徑不存在。
- `Local translation setup is incomplete`：一次性安裝／模型驗證未完成，重新執行安裝器。
- `Translation is disabled`：現有設定明確停用；用 `--enable-local` 啟用。
- `Translation failed`：模型處理失敗或逾時。先通過 `--check-only`，冷卻結束後按 `Retry translation`。

本機翻譯是機器翻譯，可能有措辭或語義誤差。原文始終保留，沒有用固定句子假裝翻譯任意 AI 描述。模型來源及授權見 MODEL_NOTICES.md。

## 回滾

停止 aiep，還原這次保存的程式／前端檔和安裝器修改前的 config.yaml，再重啟及 Ctrl+F5。不要用更新包覆蓋 data/。新加的翻譯快取表可以保留；原事件資料未修改。`.translation-venv` 及 models/ 可保留，舊版程式不會使用。

本包不包含 config.yaml、data/、帳密、Token 或備份；沒有自動部署到 VPS。

## 本機驗證

Windows 本機已完成真實安裝及 `--check-only` 推論；唯讀檢查前後檔案快照無變更。44 項翻譯／安裝器回歸、4 組真實 CPU 模型 API → 背景 worker → 快取完整流程、29 組 Chrome 瀏覽器回歸通過。真實模型驗證包括你截圖中的猴子餵食／梯臺描述、未知類型、簡體中文與否定句；原文及 raw_payload 保留，來源改變使譯文失效，跨租戶不可讀，沒有呼叫外部 HTTP 翻譯。

瀏覽器回歸使用模擬業務 API；4 組模型測試使用真實本機推論與暫存資料庫。尚未在你的 VPS 安裝或量測速度，不把本機驗證當作 VPS 實機驗證。原有通知測試在 Windows 的暫存檔清理錯誤記錄仍保留於 LOCAL_HANDOFF_REVIEW.md，本次沒有宣稱全部專案測試通過。
