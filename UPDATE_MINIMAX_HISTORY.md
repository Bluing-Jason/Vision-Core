# MiniMax 接口及歷史記錄修正（2026-10-27）

## 畫面提示的原因

「遮臉服務尚未就緒」指本機人臉偵測環境未安裝、未驗證，或影片工具未就緒。這與 MiniMax 無關。MiniMax 負責圖片內容分析，不會代替本機人臉馬賽克。

本版新增與 AIBox 同類的 MiniMax 設定頁：API Key、Global／中國地區、模型、啟用開關、儲存及測試連線；沒有複製 AIBox 的帳密或設定。

## 歷史記錄如何保留

- 每宗事件首次接收時保存圖片／影片遮臉規則；之後更改開關只影響新接收的事件。稍後到達的同宗事件附件沿用該事件規則。
- 升級時按舊設定的生效時間及審計紀錄重建歷史規則。早於遮臉功能啟用、沒有當時啟用證據的舊事件維持原件。接收時已啟用遮臉的記錄繼續受保護，不會因日後關閉開關而改回原件。
- 原始事件描述、接收資料及圖片／影片檔案不覆寫。遮臉是獨立副本；需要遮臉的記錄遇到本機服務失敗會顯示錯誤，不會偷偷提供原件。
- 已完成的 Excel 報表不會因新設定失效或被改寫；仍受原有登入權限及保存期限限制。
- MiniMax 只處理啟用後新接收、帶圖片的事件；不補分析歷史記錄，不在查看頁面或重啟時自動重新提交。分析完成的中英文結果分開保存，原始描述保留在事件詳情。

歷史規則取決於伺服器保留的時間及審計資料；沒有保存的過往畫面狀態不能憑空還原。刪除事件、媒體保存期限及報表到期仍按原有功能執行。

## 安裝更新包

將 `VisionCore_MiniMax_History_Fix_20261027.zip` 上傳至 `/root/`，停止服務並備份目前程式、資料庫及一致的 WAL 狀態，再執行：

```bash
cd /root/VisionCore
sudo systemctl stop aiep
# 在這一步完成你現有的停機備份，再繼續解壓。
unzip -o /root/VisionCore_MiniMax_History_Fix_20261027.zip -d /root/VisionCore
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager
```

服務名稱如不是 `aiep`，改用實際名稱。必須完整解壓，不能只上傳 `main.py`。包內包含 `app/minimax.py`、人臉模型及安裝器；不含 `config.yaml`、客戶資料庫、媒體、API Key、測試資料或開發虛擬環境。MiniMax 接口本身不需要新增 Python 套件。瀏覽器按 **Ctrl+F5**。

若本機遮臉仍未就緒，在已完整解壓的新版本內執行：

```bash
cd /root/VisionCore
sudo apt-get install python3-venv ffmpeg
python3 tools/install_face_privacy.py
python3 tools/install_face_privacy.py --check-only
sudo systemctl restart aiep
```

安裝器需要 Python **3.9–3.12**；如預設 Python 不符，可使用已安裝的 `python3.11` 執行以上兩條安裝器指令。主服務 Python 不必更換。正常結果應顯示 `Face image runtime: verified` 及 `Face video runtime: verified`。安裝只建立獨立 `.privacy-venv`，不會自動開啟客戶的遮臉設定。更多限制見 `UPDATE_FACE_PRIVACY.md`。

## 設定 MiniMax

1. 以系統管理員或客戶管理員登入左側「MiniMax 設定」，選擇客戶。委派用戶可由「功能權限」授予 MiniMax 設定權限，只管理自己的客戶。
2. 選擇與你的 Key 相符的 Global／中國地區，輸入該地區的有效 MiniMax API Key；不要把 Key 貼到聊天記錄。
3. 選擇 `MiniMax-M3` 或 `MiniMax-M3.1-Flash`，先儲存，再按「測試連線」。測試只發送平台產生的測試圖片，不使用客戶事件；測試也可能按供應商規則計費。
4. 確認連線成功、需要分析時開啟「啟用 MiniMax 圖片分析」並儲存，再接收一宗新的帶圖事件。預設關閉，單純安裝不會自動發送圖片。

Key 留空代表保留原 Key；頁面不會讀回明文 Key。勾選清除 Key 會取消尚未完成的工作；已發出的外部請求無法收回，但取消後不保存新結果。已完成的分析不受清除 Key 影響。設定及未完成工作所需的 Key 保存在平台伺服器資料庫，應依既有方式保護及備份資料庫。

啟用後會把新事件圖片交給所選地區的 MiniMax 雲端服務，按其帳戶方案計費。事件接收時若要求圖片遮臉，只會發送本機處理後的圖片；遮臉服務未就緒時停止分析，不發送原圖。自動偵測有漏臉或誤判的可能。

工作採單次提交；遇到連線、格式錯誤或中途停機會保留失敗狀態，不自動重試以免重複收費。等待圖片最多 24 小時，全平台最多 200 宗未完成工作，超出時不自動加入分析。儲存新設定不會修改已接收工作的模型／地區，也不會重新分析歷史記錄。

接口依 MiniMax 官方 OpenAI 相容圖片分析規格：
[官方文件](https://platform.minimax.io/docs/api-reference/text-openai-api)。

## 驗證與恢復

已用本機合成資料驗證新事件接收、權限、歷史保留、API 請求格式、圖片保護及瀏覽器介面。沒有使用真實付費 MiniMax Key，沒有部署或連線到你的 VPS；更新後需在設定頁用你的 Key 完成測試。

如安裝失敗，保留錯誤輸出並修復本機環境。舊程式不理解本版保存的歷史規則，直接降級可能重新套用目前開關或提供原件；如需要維持遮臉，應保留本版修復環境。不要為回滾刪除業務資料或原始媒體。
