# 報表中心更新（2026-10-14）

本更新依提供的 AIBox Excel 版式，加入平台「報表中心」。
介面支援繁體中文及 English；本版下載的 Excel 採範本的繁體中文。

## 功能

- 選擇香港日期範圍、裝置、點位、警報類型及覆核狀態；管理員可選單一客戶。
- 預覽總事件、已確認、誤報、待覆核、前期比較、類型分析、每日趨勢及點位統計。
- 背景產生 Excel，於「下載紀錄」查看進度、錯誤或下載；檔案保留 7 天。
- Excel 保留「報表總覽」「事件詳細記錄」兩張表；每宗事件一行，包含香港時間、装置、點位、類型、覆核、數量、抓拍圖及原始 AI 描述。每日趨勢是原生 Excel 圖表。

「已確認」包含 acknowledged/resolved，不表示已完成現場處理；誤報由覆核狀態決定。
數量每宗固定為 1，不是 AI 辨識物件數。一宗事件有多個類型時會分別計入各類，類型合計可高於事件總數。

預設依平台首次記錄時間 events.created_at；同步事件保留來源建立時間，因此不是 VPS 收到同步的時間。
可切換為事件發生時間。香港（UTC+8）起訖日期包含完整最後一天，前期比較採緊接之前的相同天數；上期零宗不顯示誤導百分比。
預覽按查詢當刻資料計算，工作執行時重新統計；新事件或覆核變化可能令下載結果更新。

報表維持事件讀取的租戶權限，不能跨客戶讀取或下載。檔案是產生當刻的資料快照，後續事件修改不會改寫已下載的報表；平台暫存報表在 7 天後到期。
不會改動原事件、原圖、翻譯快取或覆核。未啟用定時寄送／電郵報表，通知頁面的寄送選項仍維持停用。

## 更新 VPS

先將 `VisionCore_Report_Center_Update_20261014.zip` 上傳至 `/root/`。
此包基於目前中英文平台版本，並合併先前完成的影片相容播放修正及其必要模組，避免新版 `main.py` 引用缺失的影片模組。
若已有影片修正，這些模組內容相同；如尚未設定 FFmpeg，報表仍可使用，影片播放請按包内 `UPDATE_VIDEO_PLAYBACK.md` 完成工具安裝與檢查。
本機翻譯仍需要它本身的模型、隔離 runtime 和安裝步驟；報表更新不會代替翻譯安裝。

```bash
cd /root/VisionCore
sudo systemctl stop aiep
```

先自行備份更新前的程式和 SQLite 資料庫（停服務後備份，不需要將備份傳回）。然後：

```bash
unzip -o /root/VisionCore_Report_Center_Update_20261014.zip -d /root/VisionCore
python3 -m py_compile app/main.py app/config.py app/reports.py app/report_workbook.py
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager
```

如果服務使用獨立 Python venv，語法檢查可使用該 venv 的 Python。報表功能無新增 Python 套件，VPS 不需要 Node.js、openpyxl 或外部翻譯服務。
重新開啟平台並按 Ctrl+F5；左侧會出現「報表中心」。先選一小段已有事件的日期預覽，再產生及下載 Excel。
登入權限仍有效；直接無登入訪問下載 API 會拒絕。啟動會自動建立 report_jobs 工作表，原業務資料不作格式轉換。

報表功能的 8 個檔案：

1. app/main.py
2. app/config.py
3. app/reports.py
4. app/report_workbook.py
5. app/assets/report_template.xlsx（不含範本歷史客戶資料或圖片）
6. static/index.html
7. static/i18n.js
8. UPDATE_REPORT_CENTER.md

另合併 8 個既有影片修正檔：app/media.py、app/processor.py、app/reconciler.py、app/video_playback.py、app/media_response.py、static/video.html、tools/check_video_runtime.py、UPDATE_VIDEO_PLAYBACK.md。合共 16 個白名單檔案。

不含 config.yaml、data/、原範本、模型、帳密、開發工具或備份。
回滾時先停服務，恢復這批更新前的程式，再啟動。新 report_jobs 表可保留；不要為回滾刪原事件或媒體。

## 限制

每次最多 366 天、5,000 宗事件；附圖最多 1,000 宗。超出會明確拒絕，請增加篩選或取消附圖，不會默默截掉事件。
每張圖片最多 5 MiB、總圖片最多 250 MiB；缺失、損壞、格式或大小不合要求的图片在對應儲存格顯示提示，原圖不刪除。
僅嵌入同客戶的 JPEG/PNG 抓拍圖。圖片保持比例；長文字可增加行高至 Excel 上限，仍可在儲存格編輯列查看全文。
超出 Excel 每格 32,767 字元的資料會令工作失敗並顯示上限原因，不會靜默截斷。
單一背景工作執行，最長 180 秒；每帳戶最多 3 個未完成工作，全平台最多 20 個排隊／處理中工作，7 天內最多 200 份未到期記錄。

驗證為本機 Windows、臨時資料庫與合成圖片；不表示已部署或完成 VPS 實機驗證。
