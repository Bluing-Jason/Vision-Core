# Vision Core AI圖片分析介面調整

日期：2026-11-04

- 隱藏事件詳情中整行分析來源／模型／分析狀態資訊，例如「MiniMax 分析 · MiniMax-M3 · 原始記錄已保留」。
- 左側選單、設定頁標題、設定卡片及功能權限卡片統一使用「AI圖片分析」，英文為 **AI Image Analysis**。
- 事件描述、原文查看功能及既有分析結果保留。實際服務地區、模型選項、API Key、接口路徑及權限行為保持原值；模型選項仍顯示其正式名稱。

這是介面顯示更新，沒有改寫歷史記錄或重新分析事件。沒有修改報表、通知、人臉馬賽克、本機翻譯或登入程式。

## 安裝

適用目前已更新英文報表的版本。先備份現有介面檔案，將 `VisionCore_AI_Image_Analysis_UI_Update_20261104.zip` 上傳至 `/root/`，執行：

```bash
cd /root/VisionCore &&
sudo systemctl stop aiep &&
unzip -o /root/VisionCore_AI_Image_Analysis_UI_Update_20261104.zip -d /root/VisionCore &&
sudo systemctl restart aiep
```

瀏覽器按 **Ctrl+F5**。中文應顯示「AI圖片分析」，英文應顯示「AI Image Analysis」，事件詳情不再顯示上述來源／模型資訊列。

本包只有 `static/index.html`、`static/i18n.js` 及中英文說明；不含設定、資料庫、金鑰、模型或虛擬環境。不要再以較舊介面更新包覆蓋本版本。

已通過本機瀏覽器中英文、設定草稿、設定儲存、事件描述與原文保留、桌面／手機及權限介面回歸；沒有連接 VPS 或實際呼叫外部分析服務。
