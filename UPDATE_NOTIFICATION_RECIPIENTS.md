# 通知收件人介面更新 2026-10-08

Email 改為逐行收件人清單，支援啟停、警報勾選、加入、移除與測試。
Telegram 分開 Bot 設定與 Chat ID 清單，支援個別啟停、加入、移除與測試。
改動須按儲存設定生效；測試只使用已儲存、啟用且勾選警報的收件人。
原有收件人清單自動相容，既有 SMTP 密碼及 Bot Token 留空保留。
報表寄送尚未實作，介面明確標記未啟用並禁用該選項。
本次只改通知設定，不修改實時視頻四分屏。

## 更新
在現有 Email/Telegram 通知版本上，覆蓋 app/notifications.py 和 static/index.html。
先執行 sudo systemctl stop aiep，再將兩個檔案按目錄覆蓋到 /root/VisionCore。
執行 sudo systemctl restart aiep，並以 sudo systemctl status aiep --no-pager -l 查看狀態。
瀏覽器 Ctrl+F5 更新介面。config.yaml 及 data 不要覆蓋。

## 驗證
38 項離線 Python 測試通過；DOM 測試驗證加入、重複檢查、啟停、移除、儲存、重新載入、測試通知流程及密碼清空。
未對真實 SMTP 或 Telegram 發送測試訊息。未進行真實瀏覽器視覺驗證。
