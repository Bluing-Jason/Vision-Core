# 事件影片播放修正（2026-10-14）

修正事件影片已收到、能下載，但在平台及「查看影片」新分頁黑屏的問題。你提供的 360.mp4 是 H.265/HEVC，已用真實檔案重現瀏覽器解碼錯誤；本更新會在伺服器背景產生 H.264 相容播放副本，保留原片下載。這是事件短片的修正。

## 更新後的行為

- 新影片落檔後背景檢查；相容的 H.264 可直接使用，不重複轉碼。不相容影片轉成 H.264 / yuv420p，音軌存在時轉 AAC。
- 歷史影片在查看詳情或新分頁時按需準備。看到「影片正在準備播放」稍候即可，完成後自動載入相容影片，不需重新匯入事件。
- 點「查看影片」開啟相容播放頁；「下載原片」保存來源原檔。播放副本不會覆寫原始檔、checksum、AI 描述或通知附件。
- 新事件／媒體更新只刷新詳情資料，不重建正在播放的影片。播放位置、音量及速率保留；當目前事件被新事件擠出前100宗列表時也保留播放。明確切換事件或篩選時才切換詳情。
- 準備失敗、影片載入逾時、解碼錯誤及瀏覽器要求手動播放都有中英文提示。轉碼失敗至少等300秒後可按「重試播放」；不會持續自動重跑失敗工作。

採用單一背景工作者、最多兩條 CPU 執行緒及有界持久佇列，無需 GPU。探測、解碼及轉碼不持有資料庫寫鎖。播放副本會增加磁碟用量，並隨事件／設備刪除或租戶保存期限一併清理；共用的原始檔會保留至最後一個參照移除。

## VPS 安裝步驟

更新包：`VisionCore_Video_Playback_Fix_20261014.zip`。先保存目前要覆蓋的 app/main.py、app/config.py、app/media.py、app/processor.py、app/reconciler.py、static/index.html、static/i18n.js，並備份資料庫。更新包沒有 config.yaml 或 data/，不會覆蓋你的設定及事件資料。將 ZIP 上傳至 `/root/VisionCore/`。

先在伺服器安裝 FFmpeg / FFprobe（Debian／Ubuntu）：

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
```

再更新及檢查；所有步驟成功才重啟：

```bash
cd /root/VisionCore &&
ls -lh VisionCore_Video_Playback_Fix_20261014.zip &&
sudo systemctl stop aiep &&
unzip -o VisionCore_Video_Playback_Fix_20261014.zip -d /root/VisionCore &&
python3 tools/check_video_runtime.py &&
sudo systemctl restart aiep &&
sudo systemctl status aiep --no-pager -l
```

檢查會列出 ffmpeg／ffprobe 版本、確認 libx264 編碼器及最多兩條 CPU 執行緒；不修改 config.yaml。如果你的服務使用 Python 虛擬環境，而系統 python3 沒有 PyYAML，請用服務相同的 Python 執行檢查，例如 `.venv/bin/python tools/check_video_runtime.py`。

瀏覽器按 **Ctrl+F5**，重新選擇之前黑屏的事件，再點播放。首次觀看舊影片時需要等待準備。新分頁也改為同一條相容影片流程。這個包應套用在已交付中英介面的版本上；更新後不要再覆蓋舊介面更新包。

## 排錯與設定

```bash
cd /root/VisionCore
python3 tools/check_video_runtime.py
sudo journalctl -u aiep -n 80 --no-pager
```

服務未就緒時，先確認 FFmpeg 和 FFprobe 在服務使用者的 PATH 裡。可在現有 config.yaml 加入下列區塊；沒有這個區塊也會使用相同預設值：

```yaml
video_playback:
  enabled: true
  ffmpeg_path: ffmpeg
  ffprobe_path: ffprobe
  threads: 2
  timeout_seconds: 180
  retry_seconds: 300
  max_output_bytes: 314572800
```

預設單片所有處理階段合計最多180秒，輸出最多300 MiB。逾時／輸出超限會停止並清理暫存檔，原片仍可下載。長片或高解析度片需要較多時間；可按伺服器容量調整 timeout_seconds（最多600），CPU上限仍兩執行緒。FFmpeg 4.x 與新版本的影片時間軸參數分開處理。

「影片播放服務尚未就緒」通常表示依賴未安裝、功能停用或資料夾無法使用；檢查工具會顯示安全的錯誤代碼。詳細背景失敗代碼保存在播放工作記錄，API不回傳原始FFmpeg錯誤內容。原片損壞時仍可能無法轉換，不會保存或展示未驗證的部分輸出。

## 回滾

停止 aiep，還原保存的程式／前端檔，再重啟及 Ctrl+F5。不要還原或覆蓋 data/。新增 event_video_playback 表及副本可保留，舊程式不會使用；原始 event_media 資料沒有被轉碼覆寫。

## 驗證範圍

24項worker及24項API／權限／清理回歸通過；包含用你提供的 360.mp4 真實入列、背景 H.264 轉換、輸出完整解碼及原片SHA256不變。16組Chrome影片回歸通過，使用實際平台API／worker產生的副本播放至15秒片尾；亦驗證SSE、語言、快速選取、防過期回覆、原片下載、重試及逾時。原有29組中英介面回歸通過。

另外完成真實HTTP整合：本機Uvicorn運行實際main.app及轉碼worker，以360.mp4走processing→ready；Chrome透過實際簽名新分頁與登入後事件詳情，均播放至15.03秒片尾，實際CSP、Range206及原片下載也通過，沒有外網請求或瀏覽器錯誤。

上述在Windows本機完成；16組瀏覽器回歸的業務API為mock，額外HTTP整合使用真實平台路由與暫存測試資料。尚未部署你的VPS或量測其轉碼速度。本包不含360.mp4、播放副本、FFmpeg Windows工具、模型、開發環境、帳密或備份。

另外執行了原38項通知回歸，功能斷言沒有失敗；其中6項在Windows暫存資料庫／日誌清理出現既有WinError32，與原基線相同，沒有將其記為全套測試通過。
