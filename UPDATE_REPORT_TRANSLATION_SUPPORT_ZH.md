# Vision Core 英文報表：補齊本機翻譯

日期：2026-11-04

## 問題及本包用途

伺服器執行 `python3 tools/install_local_translation.py --check-only` 時回報檔案不存在，確認缺少本機翻譯安裝工具。這不代表已確認伺服器所有模型及依賴均缺失，但上一份英文報表小包沒有附上它們，無法靠該小包完成首次安裝。

本補齊包包含安裝器、依賴清單、翻譯橋接程式、離線推論程式、中文至英文模型、模型雜湊及授權說明。不覆蓋 `app/reports.py`、英文報表樣式、介面、登入、通知分流、MiniMax 或遮臉程式；須先安裝 `VisionCore_Report_English_Update_20261104.zip`。本包中的三個 app 翻譯檔與目前 MiniMax／歷史版本相同，補齊缺檔，不降級其他模組。

## 安裝

將 **VisionCore_Report_Translation_Support_20261104.zip** 上傳至 `/root/`。先備份現有程式及資料庫，再執行：

```bash
cd /root/VisionCore &&
sudo apt-get install -y python3-venv &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_Report_Translation_Support_20261104.zip -d /root/VisionCore &&
python3 tools/install_local_translation.py --enable-local &&
python3 tools/install_local_translation.py --check-only &&
sudo systemctl restart aiep
```

安裝器會先校驗模型，建立獨立 `.translation-venv`，下載並安裝依賴，執行真實翻譯測試，最後才啟用本機翻譯。首次安裝需能連線至 PyPI 下載套件；模型已在 ZIP 內，不需另外下載。翻譯時使用本機 CPU，不需雲端翻譯 Key。

成功時應看到：

```text
Bundled Chinese to English model checksums verified.
Real offline CPU translation passed. Restart aiep to use the local translator.
```

接著 `--check-only` 應顯示：

```text
Real offline CPU translation passed. No files changed.
```

若其中一步失敗，`&&` 會停止後續指令，服務可能仍處於停止狀態。請保留錯誤輸出；可先執行 `sudo systemctl restart aiep` 恢復平台服務，再處理安裝問題，英文翻譯則須待安裝成功才可使用。

## 設定與資料

`--enable-local` 只更改現有 `config.yaml` 的 `translation` 區塊，設定 enabled、provider、local_model_dir 和 local_python，其他區塊保持不變。若設定真的改動，會先在伺服器建立具私有權限的設定備份。若原本明確選用其他文字翻譯服務，本指令會改為本機服務。已有 config、資料庫、原始中文、媒體、通知設定及已完成報表都不在更新包內，不會因解壓被替換。

套件安裝至 `.translation-venv`，不安裝進平台的主要 Python 環境。`--check-only` 校驗模型、安裝標記、依賴版本及真實推論，不啟用設定或改寫事件。

## 重新產生報表

安裝成功並重啟後，瀏覽器按 **Ctrl+F5**，切換 **English**，先選一天及少量事件產生報表，確認下載 `_en.xlsx` 及英文描述，再擴大日期範圍。截圖中的「產生失敗」工作不會自動重跑，請建立新工作。

如果仍出現翻譯錯誤，請提供安裝器最後的輸出及報表錯誤文字；毋須提供 config、密碼或 Key。既有事件若已留下翻譯失敗快取，可在英文事件頁按翻譯重試，遵守原有冷卻時間，再重新產生報表。大量事件首次翻譯仍受現有報表時間及佇列上限限制。

## 驗證範圍

本包已驗證 ZIP 檔案完整性、每項模型雜湊、安裝器回歸、套用已交付版本後的相容性，以及利用包內模型和本機既有獨立環境進行真實 CPU 翻譯及英文報表下載。驗證不等同於已在使用者 Ubuntu 伺服器完成安裝；仍須按以上指令執行與確認。
