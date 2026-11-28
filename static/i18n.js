/* VisionCore interface and event display translations. Local CPU event translation. */
(() => {
const EN = {
  "Bluing AI 事件管理平台": "Bluing AI Event Management",
  "事件管理平台": "Event Management",
  "請登入以繼續": "Sign in to continue",
  "帳號": "Username",
  "密碼": "Password",
  "登入": "Sign in",
  "概覽": "Overview",
  "事件中心": "Events",
  "即時畫面": "Live View",
  "設備管理": "Devices",
  "攝像機": "Cameras",
  "現場機": "Edge Sites",
  "客戶與用戶": "Customers & Users",
  "通知設定": "Notifications",
  "接收日誌": "Ingest Logs",
  "連線中": "Connecting",
  "更改密碼": "Change password",
  "登出": "Sign out",
  "過去 24 小時的接收情況": "Ingest activity over the past 24 hours",
  "每小時事件量": "Events per hour",
  "24 小時前": "24 hours ago",
  "現在": "Now",
  "事件類型": "Event types",
  "最新事件": "Latest events",
  "設備健康": "Device health",
  "新事件會即時出現在列表頂部": "New events appear at the top of the list in real time",
  "關鍵字": "Keywords",
  "攝像機、事件類型或描述": "Camera, event type, or description",
  "處理狀態": "Review status",
  "全部": "All",
  "未處理": "Pending",
  "已確認": "Acknowledged",
  "已完成": "Completed",
  "誤報": "False alarm",
  "狀態": "Status",
  "偵測中": "Triggered",
  "已取得圖片": "Snapshot ready",
  "已結束": "Ended",
  "已取得影片": "Video ready",
  "缺少圖片或影片": "Missing snapshot or video",
  "分析主機": "AI Server",
  "套用": "Apply",
  "匯出 CSV": "Export CSV",
  "全選本頁": "Select all on this page",
  "已選": "Selected",
  "清除選取": "Clear selection",
  "刪除所選": "Delete selected",
  "每部 AI Server 使用獨立金鑰。更換金鑰後，舊的推送地址會即時失效。": "Each AI Server has its own key. Rotating the key immediately invalidates its previous push URLs.",
  "新增 AI Server": "Add AI Server",
  "首次收到事件時自動建立，可另行設定自訂名稱。": "Cameras are created automatically when their first event arrives. You can set a custom name later.",
  "畫面由分析主機直接傳送到你的瀏覽器，不經平台轉存。閒置五分鐘會自動關閉。": "Video streams directly from the AI Server to your browser without being stored by this platform. The view closes automatically after five minutes.",
  "每個用戶都必須綁定一個客戶。綁定之後，該用戶只會看到自己客戶的場地、設備與事件。": "Users are assigned to a customer and can only see that customer's sites, devices, and events.",
  "完整的原始 Header 與 Body，用於核對原廠實際送出的內容。": "Original headers and bodies for checking the payloads sent by the vendor system.",
  "通道": "Channel",
  "消息": "Messages",
  "檔案": "Files",
  "測試": "Test",
  "只看解析失敗": "Show parsing failures only",
  "否": "No",
  "是": "Yes",
  "重新載入": "Reload",
  "Email 與 Telegram 按客戶獨立設定。Telegram 發送事件圖片及文字說明，不發送影片。": "Email and Telegram are configured separately for each customer. Telegram sends event images and descriptions without video.",
  "Email 與 Telegram 均支援事件圖片及文字，並按客戶獨立設定；不發送影片。": "Email and Telegram support event images and text, configured separately for each customer. No video is sent.",
  "Email 圖片格式或大小不合，未發送郵件": "The Email image format or size is invalid; no email was sent",
  "實際事件郵件會附上可用的事件圖片；SMTP 測試郵件只發文字，不包含事件圖片。": "Event emails include an available event image. SMTP connection-test emails contain text only, without an event image.",
  "儲存後只處理新事件，並取消對應通知方式舊設定的待發通知。事件先等候約 10 秒以補齊描述。Email 與 Telegram 均發送事件圖片及文字，不發送影片；需要遮臉的事件會等圖片遮臉完成才發送，不改發純文字。等候最長 24 小時，超時保留失敗紀錄供手動重試。未啟用圖片遮臉的事件，缺圖最多等候 60 秒，之後發送文字及說明。Email 另附需要登入的事件連結。": "Saving applies to new events and cancels pending jobs using the previous configuration for that notification service. Events wait about 10 seconds for descriptions. Email and Telegram send event images with text, without video. Events requiring masking wait for the masked image and do not fall back to text-only delivery. After 24 hours, an unsent job is marked as failed for manual retry. Unmasked events wait up to 60 seconds for an image before sending explanatory text. Email also includes an event link that requires login.",
  "客戶": "Customer",
  "發送紀錄": "Delivery history",
  "重新整理紀錄": "Refresh history",
  "上一頁": "Previous",
  "下一頁": "Next",
  "請先選擇客戶。": "Select a customer first.",
  "未登入": "Not signed in",
  "從未": "Never",
  " 秒前": " seconds ago",
  " 分鐘前": " minutes ago",
  " 小時前": " hours ago",
  " 日前": " days ago",
  "請先更改密碼": "Please change your password first",
  "即時連線正常": "Real-time connection active",
  "即時連線中斷": "Real-time connection interrupted",
  "分析主機離線：": "AI Server offline: ",
  "分析主機恢復連線": "AI Server reconnected",
  "今日事件": "Events in 24 hours",
  "高風險": "High risk",
  "缺少媒體": "Missing media",
  "設備在線": "Devices online",
  "待處理佇列": "Processing queue",
  " 宗": " events",
  "24 小時內未有事件": "No events in the past 24 hours",
  "無圖": "No image",
  "未分類事件": "Unclassified event",
  "圖": "Image",
  "片": "Video",
  "還未收到事件": "No events received yet",
  "未新增分析主機": "No AI Servers added",
  "在線": "Online",
  "離線": "Offline",
  "未接通": "Not connected",
  "左側選擇一宗事件查看詳情": "Select an event on the left to view its details",
  "沒有符合條件的事件。": "No matching events.",
  "若剛完成對接，請先到接收日誌確認推送是否已送達。": "If setup was just completed, check the ingest logs to confirm that pushes have arrived.",
  "選取事件": "Select event",
  "刪除所選（": "Delete selected (",
  "永久刪除這宗事件？\n\n": "Permanently delete this event?\n\n",
  "\n\n連同截圖、影片與處理記錄一併刪除，無法還原。": "\n\nIts snapshots, videos, and action history will also be deleted. This cannot be undone.",
  "已刪除事件，移除 ": "Event deleted; removed ",
  " 個媒體檔": " media files",
  "永久刪除已選的 ": "Permanently delete the selected ",
  " 宗事件？\n\n連同截圖、影片與處理記錄一併刪除，無法還原。": " events?\n\nTheir snapshots, videos, and action history will also be deleted. This cannot be undone.",
  "再確認一次：將刪除 ": "Confirm again: delete ",
  " 宗事件，此操作無法還原。": " events. This cannot be undone.",
  "刪除中…": "Deleting…",
  "已刪除 ": "Deleted ",
  " 宗事件，移除 ": " events; removed ",
  "目標": "Object",
  "事件抓拍圖": "Event snapshot",
  "圖片檔案已收到，但內容無法解碼。請到接收日誌核對原廠送出的位元組。": "The image file arrived but could not be decoded. Check the ingest logs to inspect the bytes sent by the vendor system.",
  "播放影片": "Play video",
  "圖片正在傳送中": "Image transfer in progress",
  "逾時仍未收到圖片": "Image not received before timeout",
  "此事件沒有圖片": "No image for this event",
  "圖片": "Image",
  "影片": "Video",
  "熱力圖": "Heatmap",
  "特徵圖": "Feature map",
  "查看": "View ",
  "系統": "System",
  "未分類": "Unclassified",
  "發生地點": "Location",
  "觸發時間": "Trigger time",
  "結束時間": "End time",
  "偵測目標": "Detected objects",
  " 個": " objects",
  "，最高信心 ": ", highest confidence ",
  "處理記錄": "Action history",
  "技術資訊（僅管理員可見）": "Technical details (administrators only)",
  "來源編號": "Source ID",
  "事件 UUID": "Event UUID",
  "生命週期": "Lifecycle",
  "圖片路徑": "Image path",
  "影片路徑": "Video path",
  "確認": "Acknowledge",
  "標為誤報": "Mark as false alarm",
  "完成處理": "Resolve",
  "加備註": "Add comment",
  "分析主機後台": "AI Server console",
  "刪除事件": "Delete event",
  "返回圖片": "Back to image",
  "備註內容": "Comment",
  "處理說明（可留空）": "Action notes (optional)",
  "已記錄": "Recorded",
  "名稱": "Name",
  "最後 keepalive": "Last keepalive",
  "推送地址": "Push URLs",
  "複製": "Copy",
  "相容格式（設備無法使用上方網址時改用）": "Compatibility URLs (use if the device cannot use the URLs above)",
  "需管理員權限": "Administrator access required",
  "編輯": "Edit",
  "換金鑰": "Rotate key",
  "刪除": "Delete",
  "尚未新增任何 AI Server。請先新增一部，再把產生的兩條推送地址填入原廠「系統管理 → 推送管理」。": "No AI Servers have been added. Add one, then enter its two push URLs in the vendor console under System Management → Push Management.",
  "已複製": "Copied",
  "例：荃灣分店 VLM Server": "e.g. Tsuen Wan Branch VLM Server",
  "型號": "Model",
  "原廠後台網址": "Vendor console URL",
  "來源 IP 白名單": "Source IP allowlist",
  "逗號分隔，留空即不限": "Comma-separated; leave blank to allow any IP",
  "建立並產生金鑰": "Create and generate key",
  "取消": "Cancel",
  "請在原廠「系統管理 → 推送管理」分別填入以下兩條地址：": "Enter these two URLs in the vendor console under System Management → Push Management:",
  "HTTP 推送地址（消息）": "HTTP push URL (messages)",
  "HTTP 文件接收地址（圖片及影片）": "HTTP file ingest URL (images and videos)",
  "編輯：": "Edit: ",
  "例：觀塘地盤 VLM #1": "e.g. Kwun Tong Site VLM #1",
  "VLM Server 第二代": "VLM Server Generation 2",
  "媒體網址": "Media URL",
  "備註": "Notes",
  "即時畫面（預設關閉）": "Live view (disabled by default)",
  "啟用": "Enable",
  "停用": "Disable",
  "對外位址（瀏覽器連得到）": "Public URL (accessible from the browser)",
  "串流位址 sip": "Stream address (sip)",
  "留空則沿用上欄": "Leave blank to use the URL above",
  "原廠帳號": "Vendor username",
  "原廠密碼": "Vendor password",
  "已設定，留空不變": "Set; leave blank to keep unchanged",
  "未設定": "Not set",
  "儲存": "Save",
  "名稱建議填能辨識機器的名字（例如「觀塘地盤 VLM #1」），公司名應設在「客戶與用戶」那一層。": "Use a name that identifies the device (e.g. Kwun Tong Site VLM #1). Set the company name under Customers & Users.",
  "已更新": "Updated",
  "連線失敗": "Connection failed",
  "刪除「": "Deleting “",
  "」會一併永久刪除：\n\n": "” will also permanently delete:\n\n",
  "　事件　": "  Events: ",
  " 宗\n　鏡頭　": "\n  Cameras: ",
  " 個\n　媒體檔　": "\n  Media files: ",
  " 個\n\n": "\n\n",
  "此操作無法復原。確定要繼續嗎？": "This cannot be undone. Continue?",
  "再確認一次：所有歷史事件與截圖影片都會消失，且無法還原。": "Confirm again: all historical events, snapshots, and videos will be deleted. This cannot be undone.",
  "已刪除，移除 ": "Deleted; removed ",
  " 宗事件、": " events and ",
  " 個檔案": " files",
  "已刪除": "Deleted",
  "更換金鑰後，原廠現有的推送地址會即時失效，需要重新填寫。是否繼續？": "Rotating the key immediately invalidates the vendor's current push URLs. They must be updated. Continue?",
  "已產生新金鑰，請記得更新原廠設定": "New key generated. Please update the vendor settings",
  "原廠 vid": "Vendor vid",
  "原廠名稱": "Vendor name",
  "Bluing 名稱": "Bluing name",
  "最後事件": "Last event",
  "自訂名稱": "Custom name",
  "尚未收到任何事件，因此仍未有攝像機記錄。": "No events have been received, so there are no camera records yet.",
  "沒有可檢視的主機。": "No servers available to view.",
  "即時畫面須由管理員在「設備管理」逐部啟用，並在「客戶與用戶」逐個帳號授權。": "An administrator must enable live view for each server under Devices and grant access to each account under Customers & Users.",
  "鏡頭（最多 9 個）": "Cameras (up to 9 selections)",
  "開啟畫面": "Open live view",
  "關閉": "Close",
  "尚未有鏡頭記錄": "No camera records yet",
  "請至少選擇一個鏡頭": "Select at least one camera",
  "連線中…": "Connecting…",
  "畫面直接由分析主機傳送，不經平台儲存。關閉分頁或逾時後連線即中止。": "Video streams directly from the AI Server without being stored by this platform. Closing this page or reaching the time limit stops the connection.",
  "無法與畫面通訊：": "Unable to communicate with the live view: ",
  " 後自動關閉": " until automatic close",
  "即時畫面已自動關閉": "Live view closed automatically",
  "畫面偵測到新事件": "New event detected in the live view",
  "更改我的密碼": "Change my password",
  "目前密碼": "Current password",
  "新密碼（至少 10 個字元）": "New password (at least 10 characters)",
  "再次輸入新密碼": "Confirm new password",
  "確定": "Confirm",
  "改完你仍然保持登入，其他裝置上的登入會失效。": "You will stay signed in. Sessions on other devices will be signed out.",
  "新密碼至少 10 個字元": "The new password must contain at least 10 characters",
  "兩次輸入的新密碼不一致": "The new passwords do not match",
  "新密碼不可與目前密碼相同": "The new password must differ from the current password",
  "密碼已更改": "Password changed",
  "代號": "Code",
  "媒體保存期": "Media retention",
  "用戶數": "Users",
  " 日": " days",
  "新客戶名稱": "New customer name",
  "例：新鴻基地產": "e.g. Sun Hung Kai Properties",
  "媒體保存期（日）": "Media retention (days)",
  "新增客戶": "Add customer",
  "新增用戶": "Add user",
  "用戶": "Users",
  "姓名": "Display name",
  "所屬客戶": "Customer",
  "角色": "Role",
  "最後登入": "Last sign-in",
  "跨客戶（可見全部）": "Across customers (all data)",
  "未改密碼": "Password change required",
  "連續登入失敗已被鎖定，按此解除": "Locked after repeated sign-in failures; click to unlock",
  "已鎖定・解鎖": "Locked · Unlock",
  "跨客戶角色一律可看": "Roles with access across customers can always view live video",
  "可看即時畫面": "Live view allowed",
  "不可看即時畫面": "Live view blocked",
  "改密碼": "Change password",
  "英數字，登入用": "Letters and numbers; used to sign in",
  "陳大文": "Chris Chan",
  "建立": "Create",
  "系統會自動產生一次性密碼。跨客戶角色不會綁定客戶，其餘角色只看得到所選客戶的資料。": "The system generates a one-time password. Roles with access across customers are not assigned to a customer; other roles can only access the selected customer's data.",
  "用戶已建立。請把以下一次性密碼交給對方，對方首次登入後必須自行更改。": "User created. Share the one-time password below with them. They must change it after their first sign-in.",
  "這個密碼只會顯示一次。": "This password is shown only once.",
  "客戶已新增": "Customer added",
  "更改密碼：": "Change password: ",
  "（你自己）": " (you)",
  "自行輸入，或按右邊產生": "Enter a password or generate one using the button",
  "產生隨機密碼": "Generate random password",
  "確定更改": "Confirm change",
  "改完對方會即時被登出，需用新密碼重新登入。請自行把密碼交給對方。": "The user will be signed out immediately and must sign in with the new password. Share the password with them yourself.",
  "密碼至少 10 個字元": "The password must contain at least 10 characters",
  "密碼已更改。": "Password changed. ",
  "你仍然保持登入。": "You are still signed in.",
  "請把以下密碼交給對方：": "Share the following password with the user:",
  "已解除鎖定": "Account unlocked",
  "已收回即時畫面權限": "Live view access revoked",
  "已授予即時畫面權限": "Live view access granted",
  "上行同步": "Upstream Sync",
  "本機為現場機。沒有網絡時仍會照常接收事件及發出告警，恢復網絡後會自動補傳。": "This is an edge instance. It continues receiving events and issuing alerts while offline, then uploads pending data automatically when the network returns.",
  "已連線": "Connected",
  "與雲端連接": "Cloud connection",
  "待補傳事件": "Events awaiting upload",
  "待補傳媒體": "Media awaiting upload",
  "已同步事件": "Synced events",
  "場地：": "Site: ",
  "上游：": "Upstream: ",
  "未設定（純離線模式）": "Not set (offline-only mode)",
  "最後成功：": "Last success: ",
  "未曾成功": "No successful sync yet",
  "最後錯誤：": "Last error: ",
  "立即同步": "Sync now",
  "同步紀錄": "Sync history",
  "時間": "Time",
  "結果": "Result",
  "事件": "Event",
  "媒體": "Media",
  "成功": "Succeeded",
  "失敗": "Failed",
  "未有同步紀錄": "No sync history yet",
  "離線場地的本地平台。新增場地後，請把 site_key 填入該現場機的 config.yaml。": "Local instances for offline sites. After adding a site, enter its site_key in that edge instance's config.yaml.",
  "新增現場機": "Add edge site",
  "場地": "Site",
  "最後同步": "Last sync",
  "已收事件": "Events received",
  "已收媒體": "Media received",
  "未有近期同步": "No recent sync",
  "正常": "OK",
  "尚未新增現場機。": "No edge sites have been added.",
  "有對外網絡的場地不需要現場機，AI 伺服器可直接推送事件至平台。": "Sites with internet access can send events directly from the AI Server to the platform without an edge instance.",
  "同步中…": "Syncing…",
  "已補傳 ": "Uploaded ",
  " 個媒體": " media files",
  "場地名稱": "Site name",
  "例：屯門地盤（無外網）": "e.g. Tuen Mun Site (no internet)",
  "4G / 完全離線 / 每週上門同步": "4G / fully offline / weekly on-site sync",
  "請在該現場機的 ": "Enter the following in the edge instance's ",
  " 填入：": ":",
  "改完 systemctl restart aiep。這組 key 只會顯示一次，請立即記下。": "After editing, run systemctl restart aiep. This key is shown only once; save it now.",
  "來源 IP": "Source IP",
  "大小": "Size",
  "解析": "Parsing",
  "內容": "Content",
  "展開": "Expand",
  "(二進制檔案：": "(Binary file: ",
  "尚未有接收記錄。若原廠已設定推送地址，請先以測試接口確認網絡是否連通。": "No ingest records yet. If the vendor's push URLs are configured, use the test endpoint to check network connectivity.",
  " 通知": " notifications",
  "進階通知篩選": "Advanced notification filters",
  "事件類型（每行一個，留空代表全部）": "Event types (one per line; blank means all)",
  "現場機同步事件": "Synced edge events",
  "不通知（避免重複）": "Do not notify (avoid duplicates)",
  "包括儲存後建立的同步事件": "Include synced events created after saving",
  "警報收件人": "Alert recipients",
  "接收通知的 Chat ID": "Chat IDs receiving notifications",
  "最多 20 位；加入、移除或切換選項後，按「儲存設定」生效。": "Up to 20 recipients. Click Save settings after adding, removing, or changing options to apply them. ",
  "報表寄送尚未啟用。": "Report delivery is not enabled yet.",
  "新增收件人": "Add recipient",
  "-1001234567890 或 @頻道名稱": "-1001234567890 or @channelname",
  "加入": "Add",
  "寄測試郵件": "Send test email",
  "發送測試訊息": "Send test message",
  "儲存設定": "Save settings",
  "測試使用已儲存且啟用警報的收件人；新加入的收件人請先儲存。": "Tests use saved recipients with alerts enabled. Save newly added recipients before testing.",
  "啟用 ": "Enable ",
  " 警報": " Alerts",
  "平台尚未提供報表寄送": "Report delivery is not available yet",
  " 報表（未啟用）": " Reports (not enabled)",
  "移除": "Remove",
  "尚未加入收件人": "No recipients added yet",
  "請填寫有效電郵地址": "Enter a valid email address",
  "請填寫有效 Chat ID 或 @頻道名稱": "Enter a valid Chat ID or @channelname",
  "最多 20 位收件人": "Up to 20 recipients are allowed",
  "這位收件人已存在": "This recipient already exists",
  "只有系統管理員及客戶管理員可以管理通知。": "Only system administrators and customer administrators can manage notifications.",
  "載入中…": "Loading…",
  "尚未有可設定的客戶。": "No customers available to configure.",
  "儲存後只處理新事件，並取消此通道舊設定的待發通知。事件先等候約 10 秒以補齊描述。Telegram 發送圖片及文字，不發送影片；未收到圖片最多等候 60 秒，之後先發文字，遲到圖片不再補發。Email 維持文字及事件連結。": "After saving, only new events are processed, and pending notifications using this channel's previous settings are cancelled. Events wait about 10 seconds for a complete description. Telegram sends images and text without video; if an image has not arrived within 60 seconds, it sends text only and does not resend late images. Email contains text and an event link.",
  "Email 通知": "Email notifications",
  "郵件伺服器": "Mail server",
  "SMTP 主機": "SMTP host",
  "SMTP 連接埠": "SMTP port",
  "連線加密": "Connection security",
  "STARTTLS（通常為 587）": "STARTTLS (usually port 587)",
  "SSL/TLS（通常為 465）": "SSL/TLS (usually port 465)",
  "SMTP 帳號": "SMTP username",
  "SMTP 密碼／應用程式密碼": "SMTP password / app password",
  "已儲存密碼；留空保留原值。": "Password saved; leave blank to keep it.",
  "尚未儲存密碼。": "No password saved yet.",
  " 清除已儲存密碼": " Clear saved password",
  "寄件電郵": "Sender email",
  "Telegram 通知": "Telegram notifications",
  "填寫 BotFather 提供的 Bot Token。私人對話須先向 Bot 按 Start；群組須先加入 Bot 並允許發訊息及圖片。測試按鈕只發文字；實際事件會附上圖片。": "Enter the Bot Token provided by BotFather. For private chats, start the bot first. For groups, add the bot and allow it to send messages and images. Tests send text only; actual events include an image when available.",
  "已儲存 Token；留空保留原值。": "Token saved; leave blank to keep it.",
  "尚未儲存 Token。": "No Token saved yet.",
  " 清除已儲存 Token": " Clear saved Token",
  "憑證已儲存；留空保留原值。": "Credentials saved; leave blank to keep them.",
  "尚未儲存憑證。": "No credentials saved yet.",
  "通知設定已儲存": "Notification settings saved",
  "待發送": "Pending",
  "發送中": "Sending",
  "等待重試": "Awaiting retry",
  "已送出": "Sent",
  "已取消": "Cancelled",
  "共 ": "Total: ",
  " 筆紀錄": " records",
  "建立時間": "Created",
  "通道／事件": "Channel / Event",
  "收件人": "Recipient",
  "嘗試次數": "Attempts",
  "結果／操作": "Result / Actions",
  "下次：": "Next attempt: ",
  "重試": "Retry",
  "尚未有通知紀錄。可先儲存設定，再發送測試通知。": "No notification history yet. Save the settings, then send a test notification.",
  "已排隊重試": "Retry queued",
  "現場值班屏": "Site Monitor",
  "等待事件": "Waiting for events",
  "待處理 ": "Pending ",
  "確認收到": "Acknowledge",
  "下一宗": "Next event",
  "靜音": "Mute",
  "一切正常": "All clear",
  "分析主機 ": "AI Servers ",
  "已連接雲端": "Connected to cloud",
  "．待傳 ": " · Awaiting upload: ",
  "雲端平台": "Cloud platform",
  "過去 24 小時 ": "Past 24 hours: ",
  " 宗事件．全部已處理": " events · All reviewed",
  "低": "Low",
  "注意": "Attention",
  "已收到圖片，但無法解碼": "Image received but could not be decoded",
  "圖片傳送中": "Image transfer in progress",
  "　第 ": "  Event ",
  "偵測到 ": "Detected ",
  " 個目標": " objects",
  "已靜音": "Muted",
  "帳號或密碼錯誤": "Incorrect username or password",
  "帳號已停用": "This account is disabled",
  "嘗試次數過多，請稍後再試": "Too many attempts. Please try again later",
  "登入已失效": "This sign-in is no longer valid",
  "登入已過期": "Your session has expired",
  "沒有操作權限": "You do not have permission for this action",
  "需要管理員權限": "Administrator access is required",
  "找不到資料": "Record not found",
  "沒有權限指派這個角色": "You do not have permission to assign this role",
  "尚未建立任何客戶": "No customers have been created yet",
  "客戶不存在": "Customer does not exist",
  "只有現場機可以手動同步": "Only edge instances can sync manually",
  "name 必填": "Name is required",
  "舊密碼不正確": "The current password is incorrect",
  "帳號至少 3 個字元，只可用英數字、底線和點": "The username must contain at least 3 characters using only letters, numbers, underscores, and dots",
  "帳號已存在": "Username already exists",
  "找不到用戶": "User not found",
  "不可以移除自己的管理權限": "You cannot remove your own administrator access",
  "不可以停用自己的帳號": "You cannot disable your own account",
  "需要 super admin": "Super administrator access is required",
  "code 和 name 必填": "Code and name are required",
  "code 已存在": "Code already exists",
  "找不到設備": "Device not found",
  "找不到攝像機": "Camera not found",
  "找不到事件": "Event not found",
  "沒有指定事件": "No events specified",
  "一次最多刪除 500 宗": "You can delete up to 500 events at a time",
  "請提供 ids 陣列": "Provide an ids array",
  "ids 必須是整數": "ids must be integers",
  "找不到媒體": "Media not found",
  "檔案已刪除": "The file has been deleted",
  "找不到主機": "Server not found",
  "這部主機尚未有鏡頭記錄": "This server has no camera records yet",
  "系統有多個客戶，請在 config.yaml 的 wall.tenant_id 指定這部值班屏屬於哪一個": "This system has multiple customers. Set wall.tenant_id in config.yaml to assign this site monitor to a customer",
  "未設定即時畫面位址": "The live view URL has not been set",
  "未設定原廠帳號": "The vendor username has not been set",
  "原廠登入被拒（HTTP %s）": "Vendor sign-in rejected (HTTP %s)",
  "連線不到原廠系統：%s": "Unable to connect to the vendor system: %s",
  "原廠未回傳 accessToken": "The vendor system did not return an accessToken",
  "這部主機未啟用即時畫面": "Live view is disabled for this server",
  "你的帳號未獲授權查看即時畫面": "Your account is not authorized to view live video",
  "找不到客戶": "Customer not found",
  "找不到通知通道": "Notification channel not found",
  "設定內容過大": "Settings payload is too large",
  "請重新載入設定後再儲存": "Reload the settings before saving",
  "文字欄位格式不正確或過長": "A text field has an invalid format or is too long",
  "不支援的通知通道或設定格式": "Unsupported notification channel or settings format",
  "啟用選項必須為是或否": "Enable options must be yes or no",
  "事件類型最多 100 項": "Up to 100 event types are allowed",
  "收件人最多 20 個": "Up to 20 recipients are allowed",
  "收件人設定格式不正確": "Invalid recipient settings format",
  "收件人及啟用選項格式不正確": "Invalid recipient or enable option format",
  "收件人不可重複": "Recipients must not be duplicated",
  "SMTP 主機只填主機名稱或 IP，不要填網址": "Enter only the SMTP hostname or IP address, without a URL",
  "SMTP 連接埠須介乎 1–65535": "The SMTP port must be between 1–65535",
  "請選擇 STARTTLS 或 SSL/TLS": "Select STARTTLS or SSL/TLS",
  "請填寫有效的電郵地址（不含顯示名稱）": "Enter a valid email address without a display name",
  "Telegram Bot Token 格式不正確": "Invalid Telegram Bot Token format",
  "Telegram 請填 Chat ID 或 @頻道名稱": "For Telegram, enter a Chat ID or @channelname",
  "請先設定收件人": "Configure recipients first",
  "請先設定 SMTP 主機及寄件地址": "Configure the SMTP host and sender address first",
  "請先設定 Telegram Bot Token": "Configure the Telegram Bot Token first",
  "請先儲存通知設定": "Save notification settings first",
  "請先啟用至少一位警報收件人": "Enable at least one alert recipient first",
  "請等候 30 秒再發送測試通知": "Wait 30 seconds before sending another test notification",
  "尚未收到事件圖片，先發送文字通知": "No event image received yet; sending a text notification",
  "事件圖片路徑無效，改發文字通知": "Invalid event image path; sending a text notification instead",
  "事件圖片超過上傳大小限制，改發文字通知": "Event image exceeds the upload size limit; sending a text notification instead",
  "事件圖片格式無效，改發文字通知": "Invalid event image format; sending a text notification instead",
  "事件圖片無法讀取，改發文字通知": "Unable to read the event image; sending a text notification instead",
  "只可重試發送失敗的通知": "Only failed notifications can be retried",
  "通知已停用；請先啟用或發送新的測試通知": "Notifications are disabled; enable them or send a new test notification first",
  "原收件人已從設定移除，不會重發": "The original recipient was removed from the settings; the notification will not be resent",
  "系統管理員（可見所有客戶）": "System administrator (all customers)",
  "技術支援（可見所有客戶）": "Technical support (all customers)",
  "客戶管理員": "Customer administrator",
  "主管": "Supervisor",
  "操作員": "Operator",
  "只可檢視": "Viewer",
  "稽核": "Auditor",
  "這是現場機的佔位設備，請在「現場機」頁面移除該場地": "This is an edge site's placeholder device. Remove the site from the Edge Sites page",
  "測試通知已排隊，請查看發送紀錄": "Test notification queued. Check the delivery history",
  "設定已被其他人修改，請重新載入": "Someone else changed these settings. Please reload",
  "服务重启，待重新尝试": "Service restarted; awaiting retry",
  "服務重啟，待重新嘗試": "Service restarted; awaiting retry",
  "設定已更改，取消舊設定的待發通知": "Settings changed; pending notifications using the previous settings cancelled",
  "SMTP 認證失敗，請檢查帳號及應用程式密碼": "SMTP authentication failed. Check the username and app password",
  "SMTP 拒絕收件地址": "SMTP rejected the recipient address",
  "SMTP 回應錯誤（%s）": "SMTP response error (%s)",
  "SMTP TLS 憑證或加密連線失敗": "SMTP TLS certificate or secure connection failed",
  "SMTP 不支援所選加密或認證方式": "SMTP does not support the selected security or authentication method",
  "SMTP 連線失敗或逾時，請檢查主機、連接埠及網絡": "SMTP connection failed or timed out. Check the host, port, and network",
  "Telegram 無法處理圖片，已改發文字通知": "Telegram could not process the image; a text notification was sent instead",
  "Telegram 回應錯誤（%s）；請檢查 Bot、Chat ID 及群組權限": "Telegram response error (%s); check the Bot, Chat ID, and group permissions",
  "Telegram 連線失敗或逾時": "Telegram connection failed or timed out",
  "Telegram 未確認接收（%s）": "Telegram did not confirm receipt (%s)",
  "已達自動重試上限；可手動重試": "Automatic retry limit reached; you can retry manually",
  "通知設定已停用或更改": "Notification settings disabled or changed",
  "事件內容無法產生通知，請檢查事件資料": "Unable to generate a notification from the event. Check the event data",
  "事件已刪除或標記為誤報": "Event deleted or marked as a false alarm",
  "等候事件圖片（最多 60 秒）": "Waiting for event image (up to 60 seconds)",
  "通知處理失敗，請檢查設定": "Notification processing failed. Check the settings",
  "payload 不是 JSON 物件": "The payload is not a JSON object",
  "未知 event 類型: %r": "Unknown event type: %r",
  "%s 消息缺少 uuid": "%s message is missing uuid",
  "JSON 解析失敗: %s": "JSON parsing failed: %s",
  "缺少或不合法的 path header": "Missing or invalid path header",
  "檔案為空": "The file is empty",
  "檔案超過上限 (%d bytes)": "The file exceeds the limit (%d bytes)",
  "無法辨識檔案格式": "Unable to identify the file format",
  "不接受的格式: %s": "Unsupported format: %s",
  "base64 解碼失敗": "base64 decoding failed",
  "熱力圖大小不合法": "Invalid heatmap size",
  "熱力圖格式不合法": "Invalid heatmap format",
  "(空)": "(Empty)",
  "[文字] magic=%s\n%s": "[Text] magic=%s\n%s",
  "[二進位] magic=%s": "[Binary] magic=%s",
  "static/wall.html 不存在": "static/wall.html does not exist",
  "static/index.html 不存在": "static/index.html does not exist",
  "storage_key 越界: %r": "storage_key is out of bounds: %r",
  "分析主機 {online}/{total}": "AI Servers {online}/{total}",
  "離線．待傳 {count}": "Offline · Awaiting upload: {count}",
  "過去 24 小時 {count} 宗事件．全部已處理": "Past 24 hours: {count} events · All reviewed",
  "{count} 宗": "{count} events",
  "第 {index} / {total} 宗": "Event {index} / {total}",
  "偵測到 {count} 個目標，最高信心 {score}%。": "Detected {count} objects, highest confidence {score}%.",
  "偵測到 {count} 個目標。": "Detected {count} objects.",
  "秒前": "seconds ago",
  "分鐘前": "minutes ago",
  "小時前": "hours ago",
  "日前": "days ago",
  "宗": "events",
  "永久刪除這宗事件？": "Permanently delete this event?",
  "連同截圖、影片與處理記錄一併刪除，無法還原。": "Its snapshots, videos, and action history will also be deleted. This cannot be undone.",
  "已刪除事件，移除": "Event deleted; removed",
  "個媒體檔": "media files",
  "永久刪除已選的": "Permanently delete the selected",
  "宗事件？\n\n連同截圖、影片與處理記錄一併刪除，無法還原。": "events?\n\nTheir snapshots, videos, and action history will also be deleted. This cannot be undone.",
  "再確認一次：將刪除": "Confirm again: delete",
  "宗事件，此操作無法還原。": "events. This cannot be undone.",
  "宗事件，移除": "events; removed",
  "個": "objects",
  "，最高信心": ", highest confidence",
  "」會一併永久刪除：": "” will also permanently delete:",
  "宗\n　鏡頭": "Cameras:",
  "個\n　媒體檔": "Media files:",
  "已刪除，移除": "Deleted; removed",
  "宗事件、": "events and",
  "個檔案": "files",
  "後自動關閉": "until automatic close",
  "日": "days",
  "已補傳": "Uploaded",
  "個媒體": "media files",
  "請在該現場機的": "Enter the following in the edge instance's",
  "填入：": ":",
  "通知": "notifications",
  "警報": "Alerts",
  "報表（未啟用）": "Reports (not enabled)",
  "清除已儲存密碼": "Clear saved password",
  "清除已儲存 Token": "Clear saved Token",
  "共": "Total:",
  "筆紀錄": "records",
  "待處理": "Pending",
  "．待傳": "· Awaiting upload:",
  "過去 24 小時": "Past 24 hours:",
  "宗事件．全部已處理": "events · All reviewed",
  "第": "Event",
  "偵測到": "Detected",
  "個目標": "objects",
  "disabled title=\"跨客戶角色一律可看\"": "disabled title=\"Roles with access across customers can always view live video\"",
  "{0} 宗": "{0} events",
  "啟用 {0}": "Enable {0}",
  "界面語言": "Interface language",
  "啟用 Email 通知": "Enable Email notifications",
  "啟用 Telegram 通知": "Enable Telegram notifications",
  "已就緒": "Ready",
  "等待中": "Waiting",
  "缺失": "Missing",
  "無": "None",
  "查看原文": "View original text",
  "事件影片": "Event video",
  "下載原片": "Download original",
  "按此播放": "Play video",
  "重試播放": "Retry playback",
  "影片正在準備播放，請稍候。": "Preparing the video for playback. Please wait.",
  "影片播放準備功能已停用，請聯絡管理員。": "Video preparation is disabled. Please contact your administrator.",
  "影片播放服務尚未就緒，請聯絡管理員。": "The video playback service is not ready. Please contact your administrator.",
  "原始影片不存在，無法準備播放。": "The original video is unavailable and cannot be prepared for playback.",
  "影片未能準備完成。可稍後重試或下載原片。": "The video could not be prepared. Retry later or download the original.",
  "請在 {0} 秒後重試。": "Retry in {0} seconds.",
  "影片載入逾時，請重試播放或下載原片。": "The video took too long to load. Retry playback or download the original.",
  "影片無法載入，請重試播放或下載原片。": "The video could not be loaded. Retry playback or download the original.",
  "影片無法播放，請重試播放或下載原片。": "The video could not be played. Retry playback or download the original.",
  "影片載入中…": "Loading video…",
  "瀏覽器已暫停自動播放，請按此播放。": "The browser paused automatic playback. Press Play video to continue.",
  "影片狀態查詢逾時，請重試。": "The video status request timed out. Please retry.",
  "影片狀態無法讀取，請重試。": "The video status could not be loaded. Please retry.",
  "影片連結已失效，請返回平台重新開啟。": "This video link has expired. Open it again from the platform.",
  "原始影片已保留，你可以隨時下載原片。": "The original video is preserved and available to download.",
  "報表中心": "Report Center",
  "按範本產生報表總覽與事件詳細記錄，可附抓拍圖片。": "Create a report overview and detailed event log matching the template, with optional snapshots.",
  "日期範圍": "Date range",
  "今天": "Today",
  "昨天": "Yesterday",
  "最近 7 天": "Last 7 days",
  "本月": "This month",
  "自訂日期": "Custom dates",
  "開始日期": "Start date",
  "結束日期": "End date",
  "統計時間": "Time basis",
  "平台首次記錄時間": "First recorded time",
  "事件發生時間": "Event occurrence time",
  "裝置範圍": "Device scope",
  "全部裝置": "All devices",
  "點位": "Location",
  "全部點位": "All locations",
  "警報類型": "Alert type",
  "全部類型": "All types",
  "覆核": "Review",
  "待覆核": "Awaiting review",
  "包含抓拍圖片": "Include snapshots",
  "預覽報表": "Preview report",
  "產生 Excel 報表": "Generate Excel report",
  "日期及統計均採香港時間（UTC+8）；同步事件的首次記錄時間保留來源建立時間。": "Dates and statistics use Hong Kong time (UTC+8). Synced events retain their original creation time as the first recorded time.",
  "Excel 依範本以繁體中文匯出，AI 描述保留原文。已確認包含已完成，表示覆核結果，不代表已完成現場處理。": "Excel exports follow the Traditional Chinese template and preserve original AI descriptions. Acknowledged includes completed reviews and does not imply on-site action is complete.",
  "每次最多 {0} 天、{1} 宗事件；附圖最多 {2} 宗。": "Maximum {0} days and {1} events per report; snapshots for up to {2} events.",
  "選擇篩選條件後，按「預覽報表」查看統計。": "Choose your filters, then select Preview report to view the statistics.",
  "警報類型分析": "Alert type analysis",
  "同一事件可包含多個類型，類型合計可能大於事件總數。": "An event can have multiple types, so type counts may exceed the total number of events.",
  "每日警報趨勢": "Daily alert trend",
  "點位警報統計": "Alerts by location",
  "每日明細": "Daily breakdown",
  "事件詳細記錄（預覽前 10 宗）": "Detailed event log (first 10 events)",
  "報表下載紀錄": "Report downloads",
  "背景產生報表，可離開此頁；完成後從紀錄下載。檔案保留 7 天。": "Reports are generated in the background. You can leave this page and download them here when ready. Files are kept for 7 days.",
  "香港時間（UTC+8）": "Hong Kong time (UTC+8)",
  "請選擇開始及結束日期": "Choose a start date and an end date",
  "日期範圍須為 1 至 {0} 天": "The date range must be between 1 and {0} days",
  "符合條件的事件超過 {0} 筆，請縮短日期或增加篩選條件": "More than {0} events match. Shorten the date range or add filters.",
  "附圖事件超過 {0} 筆，請縮短範圍或取消附圖": "More than {0} events have snapshots. Reduce the range or exclude snapshots.",
  "正在計算報表…": "Calculating report…",
  "此範圍內沒有事件。": "No events in this range.",
  "觸發警報總數": "Total alerts",
  "上期（相同天數）共 {0} 宗。": "Previous period of the same length: {0} events.",
  "上期為零，未計算百分比變化。": "The previous period had no events; percentage change is not calculated.",
  "較上期變化：{0}%。": "Change from the previous period: {0}%.",
  "事件數": "Events",
  "日期（香港）": "Date (Hong Kong)",
  "編號": "ID",
  "時間（香港）": "Time (Hong Kong)",
  "裝置": "Device",
  "數量": "Quantity",
  "抓拍圖": "Snapshot",
  "AI 描述（原文）": "AI description (original)",
  "有圖片": "Available",
  "無圖片": "Unavailable",
  "報表已加入佇列，完成後可在下載紀錄取得。": "Report queued. Download it from the report history when ready.",
  "排隊中": "Queued",
  "讀取事件中": "Reading events",
  "產生檔案中": "Creating file",
  "處理中": "Processing",
  "可下載": "Ready to download",
  "產生失敗": "Failed",
  "已到期": "Expired",
  "建立時間（香港）": "Created (Hong Kong)",
  "檔案／操作": "File / action",
  "下載 Excel": "Download Excel",
  "請重新產生報表": "Generate a new report",
  "尚未產生報表。": "No reports generated yet.",
  "尚未有可用客戶": "No active customers are available",
  "找不到裝置": "Device not found",
  "找不到點位": "Location not found",
  "日期超出可用範圍": "Dates are outside the supported range",
  "報表條件須為物件": "Report filters must be an object",
  "包含不支援的報表條件": "Unsupported report filters",
  "time_basis 須為 recorded 或 event": "Time basis must be recorded or event",
  "覆核條件不正確": "Invalid review filter",
  "include_images 須為 true 或 false": "Include snapshots must be true or false",
  "點位不屬於所選裝置": "The location does not belong to the selected device",
  "事件類型格式不正確": "Invalid alert type",
  "報表條件過長": "Report filters are too long",
  "報表條件不是有效 JSON": "Report filters are not valid JSON",
  "找不到報表": "Report not found",
  "報表工作已達上限，請等待現有工作完成或報表到期": "The report limit has been reached. Wait for existing reports to finish or expire.",
  "報表尚未完成或已到期": "The report is not ready or has expired",
  "報表檔案已不存在，請重新產生": "The report file is unavailable. Generate a new report.",
  "客戶已停用或移除": "The customer is inactive or has been removed",
  "報表檔案超過大小上限，請縮小範圍或取消附圖": "The report file exceeds the size limit. Reduce the range or exclude snapshots.",
  "報表產生逾時，請縮小範圍": "Report generation timed out. Reduce the range.",
  "報表產生失敗，請重新產生": "Report generation failed. Generate a new report.",
  "start_date 須為 YYYY-MM-DD": "The start date must use YYYY-MM-DD",
  "end_date 須為 YYYY-MM-DD": "The end date must use YYYY-MM-DD",
  "start_date 日期不正確": "Invalid start date",
  "end_date 日期不正確": "Invalid end date",
  "tenant_id 格式不正確": "Invalid customer ID",
  "ai_server_id 格式不正確": "Invalid device ID",
  "camera_id 格式不正確": "Invalid location ID",
  "日期超出可用比較範圍": "Dates are outside the supported comparison range",
  "裝置 #{0}": "Device #{0}",
  "點位 #{0}": "Location #{0}",
  "(未指定點位)": "(Unspecified location)",
  "預覽按查詢時資料計算；背景產生報表時會重新統計。": "Preview statistics reflect the query time. They are recalculated when the report is generated.",
  "報表文字超過 Excel 每格 32,767 字元上限，請調整篩選條件": "Report text exceeds Excel's limit of 32,767 characters per cell. Adjust the filters.",
  "人臉馬賽克": "Face privacy",
  "按客戶設定圖片及事件影片的人臉遮罩。": "Configure face masking for each customer's images and event videos.",
  "柔化人臉，保留其餘畫面。": "Soften faces while preserving the rest of the scene.",
  "客戶共用設定": "Shared customer settings",
  "圖片人臉馬賽克": "Image face masking",
  "影片人臉馬賽克": "Video face masking",
  "套用到此客戶的平台圖片、Telegram 圖片及 Excel 報表。": "Applies to this customer's platform images, Telegram images and Excel reports.",
  "套用到此客戶的事件影片播放及下載；在本機逐格處理人臉。": "Applies to this customer's event-video playback and downloads. Faces are processed locally in every frame.",
  "影片處理另需 FFmpeg；安裝後重新啟動平台。": "Video processing also requires FFmpeg. Restart the platform after installation.",
  "你可以檢視設定；修改需管理員或獲授權帳戶。": "You can view these settings. An administrator or delegated account is required to change them.",
  "關閉時使用可用原件；原件保留，歷史媒體會按需產生遮罩副本。": "When disabled, available originals are used. Originals are retained, and masked copies of historical media are created on demand.",
  "啟用後若處理失敗，不會退回未遮罩原件。已下載或已發送的媒體無法收回。": "When enabled, a processing failure never falls back to an unmasked original. Media already downloaded or sent cannot be recalled.",
  "自動偵測可能漏掉遠處或側面人臉；此設定不套用到四畫面即時視頻。": "Automatic detection may miss distant faces or profiles. These settings do not apply to the four live-view panels.",
  "重新載入設定": "Reload settings",
  "功能權限": "Feature permissions",
  "允許查看已授權客戶的即時畫面。": "Allow live viewing within the account's customer scope.",
  "控制此客戶共用的圖片及影片人臉遮罩設定。": "Manage this customer's shared face-masking settings for images and videos.",
  "設定帳號：{0}": "Account: {0}",
  "角色既有權限保持有效；一般帳戶預設不獲授遮罩設定權限。": "Existing role permissions remain in effect. Regular accounts are not granted access to face settings by default.",
  "遮臉服務尚未就緒，請完成本機安裝。": "The face-masking service is not ready. Complete the local installation.",
  "影片遮臉另需 FFmpeg，請完成影片工具設定。": "Video masking also requires FFmpeg. Complete the video-tool setup.",
  "人臉遮罩設定已儲存。": "Face-masking settings saved.",
  "設定已由其他用戶更新。請重新載入後再修改。": "Another user updated these settings. Reload them before making changes.",
  "圖片人臉遮罩處理中，請稍候。": "Image face masking is in progress. Please wait.",
  "影片人臉遮罩處理中，完成後即可播放。": "Video face masking is in progress. Playback will be available when it finishes.",
  "圖片檔案已不存在。": "The image file is no longer available.",
  "遮臉服務尚未就緒，請聯絡管理員。": "The face-masking service is not ready. Contact an administrator.",
  "圖片遮臉未能完成；不會提供未遮罩原圖。": "Image masking failed. The unmasked original will not be provided.",
  "影片遮臉未能完成；不會提供未遮罩原片。": "Video masking failed. The unmasked original will not be provided.",
  "重試圖片": "Retry image",
  "下載遮臉影片": "Download masked video",
  "影片播放未能完成，請重試或下載遮臉影片。": "Video playback failed. Retry playback or download the masked video.",
  "此影片套用客戶的人臉遮罩設定，下載亦使用遮臉副本。": "This video follows the customer's face-masking settings. Downloads also use the masked copy.",
  "尚未儲存": "Unsaved",
  "已開啟": "Enabled",
  "已關閉": "Disabled",
  "儲存中…": "Saving…",
  "未獲授人臉馬賽克設定權限": "This account has not been granted access to face-masking settings.",
  "客戶格式不正確": "Invalid customer ID",
  "設定內容過長": "The settings payload is too long",
  "設定格式不正確": "Invalid settings format",
  "包含不支援的設定": "The request contains unsupported settings",
  "圖片及影片開關須為 true 或 false": "Image and video settings must be true or false",
  "設定版本格式不正確": "Invalid settings version",
  "設定已被其他帳號更新，請重新載入後再儲存": "Another account updated these settings. Reload them before saving.",
  "重試設定格式不正確": "Invalid retry settings",
  "MiniMax 圖片分析": "AI Image Analysis",
  "與 AIBox 相同的圖片分析接口；分析文字與本機人臉馬賽克是獨立功能。": "The same image-analysis interface as AIBox. Text analysis and local face masking are separate features.",
  "只分析啟用後收到的新事件圖片，分別保存繁體中文及英文結果，不改寫原始描述或歷史記錄。": "Only new events received after activation are analyzed. Chinese and English results are saved separately; original descriptions and history are preserved.",
  "留空保留已設定金鑰": "Leave blank to keep the saved key",
  "地區": "Region",
  "中國大陸 (api.minimaxi.com)": "Mainland China (api.minimaxi.com)",
  "視覺模型": "Vision model",
  "開啟圖片分析": "Enable image analysis",
  "新事件圖片會送往所選地區的 MiniMax 服務，按帳戶方案計費。": "New event images are sent to MiniMax in the selected region and billed under your account plan.",
  "清除已儲存的 API Key": "Clear the saved API key",
  "API Key 已設定；留空可保留。": "API key saved. Leave blank to keep it.",
  "尚未設定 API Key。": "No API key has been saved.",
  "啟用圖片遮臉的事件只會傳送遮臉副本；本機遮臉未就緒時不會傳送原圖。": "Events with image masking enabled send only a masked copy. Originals are not sent if local masking is unavailable.",
  "測試連線只傳送測試色塊，不使用歷史事件圖片。請先儲存設定再測試。": "Connection tests send only a test color image, never a historical event. Save settings before testing.",
  "測試連線": "Test connection",
  "MiniMax 設定已儲存，只會套用於新事件。": "MiniMax settings saved. They apply to new events only.",
  "正在測試 MiniMax 圖片接口…": "Testing the MiniMax image interface…",
  "MiniMax 圖片接口連線成功。": "MiniMax image connection succeeded.",
  "設定此客戶的新事件圖片分析服務。": "Configure image analysis for this customer’s new events.",
  "開關只影響之後的新記錄；每宗事件保留接收時的設定，歷史圖片及影片不會隨開關改變。": "Switches affect future records only. Each event keeps its reception-time settings; historical images and videos do not change.",
  "新記錄啟用遮臉後，處理失敗不會退回原件；既有歷史記錄保持原來的顯示及下載方式。": "New masked records never fall back to originals on failure. Existing records keep their original display and download behavior.",
  "控制此客戶之後新記錄的圖片及影片人臉遮罩設定。": "Configure image and video face masking for this customer’s future records.",
  "未獲授 MiniMax 設定權限": "MiniMax settings permission is required",
  "MiniMax 權限格式不正確": "Invalid MiniMax permission",
  "MiniMax 開關格式不正確": "Invalid MiniMax switch setting",
  "請選擇支援的 MiniMax 地區及視覺模型": "Select a supported MiniMax region and vision model",
  "MiniMax API Key 格式不正確": "Invalid MiniMax API key format",
  "請先設定 MiniMax API Key": "Save a MiniMax API key first",
  "請等候 60 秒後再測試": "Wait 60 seconds before testing again",
  "MiniMax 認證失敗，請檢查 API Key 及權限": "MiniMax authentication failed. Check the API key and permissions.",
  "MiniMax 額度或速率受限，請檢查帳戶": "MiniMax quota or rate limit reached. Check your account.",
  "MiniMax 回應錯誤，請檢查模型及服務狀態": "MiniMax returned an error. Check the model and service status.",
  "MiniMax 未完成圖片分析": "MiniMax did not complete image analysis",
  "MiniMax 連線失敗或逾時，未自動重試": "MiniMax connection failed or timed out; no automatic retry was made.",
  "MiniMax 雙語分析回應格式不正確": "MiniMax returned an invalid bilingual analysis",
  "MiniMax 回應超過大小上限": "MiniMax response exceeded the size limit",
  "本機遮臉未就緒，未向 MiniMax 發送圖片": "Local masking is unavailable; no image was sent to MiniMax",
  "上次分析中斷，未自動重試": "The previous analysis was interrupted; no automatic retry was made",
  "MiniMax 分析失敗，原始記錄已保留": "MiniMax analysis failed. The original record was preserved.",
  "分析期間圖片已更新，結果未保存": "The image changed during analysis; the result was not saved",
  "MiniMax 分析": "MiniMax analysis",
  "原始記錄已保留": "Original record preserved",
  "分析中…": "Analyzing…",
  "未收到圖片，等待分析": "Waiting for an image to analyze",
  "本機遮臉環境未安裝或未完成驗證，請在設定頁查看安裝狀態。": "The local face runtime is missing or unverified. Check its status in settings.",
  "MiniMax 地區或視覺模型不支援": "Unsupported MiniMax region or vision model",
  "圖片格式或大小不適合 MiniMax 分析": "The image format or size is not supported for MiniMax analysis",
  "24 小時內未收到圖片": "No image was received within 24 hours",
  "分析已停止，未自動重試": "Analysis stopped; no automatic retry was made",
  "圖片校驗不符，未發送圖片": "Image integrity check failed; no image was sent",
  "圖片已更新，未發送圖片": "The image changed; no image was sent",
  "API Key 已清除，工作已取消": "The API key was cleared and the job was canceled",
  "等候人臉馬賽克完成，尚未發送通知": "Waiting for face masking to finish; notification has not been sent",
  "人臉馬賽克失敗，等候重試；尚未發送通知": "Face masking failed; waiting to retry without sending the notification",
  "遮臉服務或圖片尚未就緒，通知暫緩發送": "The face masking service or image is not ready; notification is on hold",
  "等候事件圖片及人臉馬賽克，尚未發送通知": "Waiting for the event image and face masking; notification has not been sent",
  "等候遮臉圖片超過 24 小時，未發送通知；可手動重試": "Waited over 24 hours for the masked image; nothing was sent. You can retry manually",
  "遮臉圖片無法傳送，未發送通知；請檢查圖片後重試": "The masked image cannot be sent; nothing was sent. Check the image and retry",
  "圖片準備失敗，未發送通知；可手動重試": "Image preparation failed; nothing was sent. You can retry manually",
  "全部通道": "All cameras",
  "指定通道（{0}）": "Selected cameras ({0})",
  "接收通道": "Receive events from",
  "接收範圍": "Camera scope",
  "指定鏡頭通道": "Selected cameras",
  "搜尋鏡頭或設備": "Search cameras or devices",
  "已移除或更換的通道": "Removed or replaced camera",
  "尚未有鏡頭通道；請先讓設備上傳事件。": "No cameras are available yet. Allow the device to send an event first.",
  "請至少選擇一個鏡頭通道；沒有選擇不會當作全部。": "Select at least one camera. An empty selection does not mean all cameras.",
  "每位收件人最多選擇 200 個鏡頭通道": "Each recipient can select up to 200 cameras",
  "無法載入鏡頭通道，請重新載入通知設定後再試": "Camera options could not be loaded. Reload notification settings and try again.",
  "每位收件人可獨立選擇全部或指定鏡頭通道；Telegram 與 Email 分開設定。": "Each recipient can receive all cameras or selected cameras. Telegram and Email are configured independently.",
  "更新通道清單": "Refresh cameras",
  "測試訊息不分鏡頭，會發送至所有已儲存且啟用警報的收件人；新加入的收件人請先儲存。": "Connection tests are not camera-specific. They go to every saved recipient with alerts enabled. Save new recipients first.",
  "請選擇 1 至 200 個有效的鏡頭通道，或選擇全部通道": "Select 1 to 200 valid cameras, or choose All cameras",
  "鏡頭通道不存在、已更換或不屬於此客戶，請重新選擇": "A selected camera was removed, replaced, or belongs to another customer. Select the cameras again.",
  "事件不符合收件人的鏡頭通道設定": "The event does not match this recipient's camera scope",
  "原事件已不符合收件人的鏡頭通道設定，不會重發": "The original event no longer matches this recipient's camera scope and will not be resent",
  "儲存後只處理新事件，並取消此通道舊設定的待發通知。事件先等候約 10 秒以補齊描述。Telegram 發送圖片及文字，不發送影片；需要遮臉的事件會等圖片遮臉完成才發送，不改發純文字。等候最長 24 小時，超時保留失敗紀錄供手動重試。未啟用圖片遮臉的事件維持原有缺圖處理。Email 維持文字及事件連結。": "Saving applies to new events and cancels pending notifications using the previous channel settings. Events wait about 10 seconds for descriptions. Telegram sends images with text, without video. Events requiring face masking wait for the masked image and do not fall back to text-only alerts. After 24 hours, an unsent job is marked as failed and can be retried manually. Events without image masking keep the existing missing-image behavior. Email continues to send text and event links.",
  "Excel 跟隨產生時的介面語言。英文版會使用英文描述，缺少翻譯時透過既有翻譯服務處理；原始記錄不變。已確認表示覆核結果，不代表已完成現場處理。": "Excel uses the interface language selected when generating the report. English reports use English descriptions and request missing translations from the existing translation service. Source records are retained. Confirmed is a review result; it does not mean on-site action is complete.",
  "英文描述將在產生報表時翻譯": "The English description will be translated when generating the report",
  "翻譯事件中": "Translating events",
  "報表語言": "Report language",
  "英文": "English",
  "產生英文版": "Generate English version",
  "產生中文版": "Generate Chinese version",
  "不支援的報表語言": "Unsupported report language",
  "事件內容已變更，請重新產生報表": "Event content changed. Generate the report again.",
  "英文翻譯尚未就緒，請檢查本機翻譯服務後重新產生報表": "English translation is not ready. Check the local translation service and generate the report again.",
  "AI 描述": "AI description",
  "繁體中文": "Traditional Chinese",
  "AI圖片分析": "AI Image Analysis",
  "通知語言": "Notification language",
  "通知語言須為繁體中文或 English": "Notification language must be Traditional Chinese or English",
  "英文翻譯服務尚未就緒，通知暫緩發送": "English translation service is not ready; notification postponed",
  "英文翻譯失敗，通知尚未發送；請重試事件翻譯": "English translation failed; notification not sent. Retry the event translation.",
  "等候英文翻譯完成，通知尚未發送": "Waiting for English translation; notification not sent",
  "等候英文翻譯超過 24 小時，未發送通知；可手動重試": "English translation exceeded 24 hours; notification not sent. Manual retry is available.",
  "英文翻譯不完整，未發送通知；請檢查事件翻譯": "English translation is incomplete; notification not sent. Check the event translation.",
  "通知語言按收件人儲存，不會跟隨介面切換；英文通知會等候英文翻譯完成，最長 24 小時。": "Notification language is saved per recipient and does not follow interface changes. English notifications wait for translation for up to 24 hours.",
  "客戶通知時段": "Customer notification schedule",
  "本客戶的 Telegram 及 Email 共用此時段，採香港時間（UTC+8）。時段外只保留平台事件，不發通知，也不在下一時段補發。": "Telegram and Email share this customer schedule in Hong Kong time (UTC+8). Outside these hours, events remain on the platform without notifications or later catch-up delivery.",
  "限制通知發送時段": "Limit notification hours",
  "只在以下時段發送通知": "Send notifications only during the following hours",
  "目前為全天通知（每週七天）": "Currently notifying 24 hours a day, seven days a week",
  "新增時段": "Add time window",
  "儲存通知時段": "Save notification schedule",
  "通知時段已儲存": "Notification schedule saved",
  "結束時間早於開始時間代表跨午夜；星期以開始當日計。開始時間包含在內，結束時間不包含在內。": "An earlier end time means the next day. Weekdays refer to the starting day. The start is inclusive and the end is exclusive.",
  "儲存時段會取消本客戶已排隊的通知；測試通知同樣受時段限制。": "Saving cancels this customer's queued notifications. Connection tests also follow this schedule.",
  "全日": "All day",
  "開始時間": "Start time",
  "星期一": "Monday",
  "星期二": "Tuesday",
  "星期三": "Wednesday",
  "星期四": "Thursday",
  "星期五": "Friday",
  "星期六": "Saturday",
  "星期日": "Sunday",
  "最多 21 個通知時段": "Up to 21 notification time windows",
  "通知時段設定格式不正確": "Invalid notification schedule format",
  "請重新載入通知時段設定": "Reload the notification schedule",
  "通知時段須使用香港時間及有效開關": "Use Hong Kong time and a valid schedule switch",
  "啟用時請設定 1 至 21 個通知時段": "Set 1 to 21 time windows when enabled",
  "每個通知時段至少選擇一個星期日子": "Select at least one weekday for each time window",
  "通知時段時間須為 HH:MM": "Schedule times must use HH:MM",
  "開始及結束時間不可相同；全日請勾選全日": "Start and end must differ. Select All day for a full day.",
  "通知時段已被其他人修改，請重新載入": "Another user changed this schedule. Reload before saving.",
  "不在客戶通知時段內，只保留平台記錄，不補發通知": "Outside customer notification hours. Events remain on the platform without catch-up notifications.",
  "客戶通知時段已更改，取消待發通知；不補發": "Customer schedule changed. Queued notification cancelled without catch-up delivery.",
  "原通知時段已結束，取消通知；不會在下一時段補發": "The original notification window ended. Notification cancelled without delivery in the next window.",
  "收件人備註": "Recipient note",
  "例如：張先生／保安組": "e.g. Mr Cheung / Security team",
  "通知時段": "Notification hours",
  "沿用客戶時段": "Use customer schedule",
  "自訂時段（{0}）": "Custom windows ({0})",
  "全天通知（獨立設定）": "24/7 (independent)",
  "時段設定方式": "Schedule mode",
  "自訂收件人時段": "Custom recipient schedule",
  "自訂時段會取代此收件人的客戶預設時段，採香港時間；時段外不發通知，也不補發。": "A custom schedule replaces the customer default for this recipient. Hong Kong time applies. Outside these hours there are no notifications or catch-up delivery.",
  "收件人備註只供平台辨識，不會加入通知內容。每位收件人可沿用客戶時段或設定自己的時段。": "Notes identify recipients on the platform and are not included in outgoing notifications. Each recipient can use the customer schedule or set their own hours.",
  "收件人通知時段格式不正確": "Invalid recipient notification schedule",
  "收件人通知時段已更改，取消通知；不補發": "Recipient schedule changed. Notification cancelled without catch-up delivery.",
  "所有收件人目前均不在通知時段內；未發送測試通知": "All recipients are outside their notification hours; no test notification was sent.",
  "測試只發送至目前在通知時段內的收件人，時段外不補發。": "Tests only go to recipients currently within their notification hours, with no later catch-up.",
  "客戶預設通知時段": "Customer default notification schedule",
  "未自訂的收件人沿用此客戶預設時段；自訂時段以各收件人的設定為準。香港時間（UTC+8），時段外不補發。": "Recipients without custom hours use this customer default. Custom hours follow each recipient's own settings. Hong Kong time (UTC+8); no catch-up delivery."
};
// Embedded in static/i18n.js by build_i18n_runtime.cjs. No framework dependency.
const STORAGE_KEY = 'visioncore.language';
const reverse = new Map(Object.entries(EN).map(([zh,en]) => [en,zh]));
let language = 'zh-HK';
try { if (localStorage.getItem(STORAGE_KEY) === 'en') language = 'en'; } catch (_) {}
const callbacks = new WeakMap();
const dynamicSources = new WeakMap();
const attributeSources = new WeakMap();
const source = value => reverse.get(String(value ?? '')) || String(value ?? '');
// Event content has its own source data. Never run arbitrary descriptions through EN.
const EVENT_TYPES = {
  '闖入':'Intrusion','闯入':'Intrusion','吸煙':'Smoking','吸烟':'Smoking',
  '跌倒':'Fall detected','尾隨警告':'Tailgating alert','尾随警告':'Tailgating alert',
  '異常投喂馬騮':'Unusual monkey feeding','异常投喂马骝':'Unusual monkey feeding',
  '不正當使用梯臺':'Improper ladder/platform use','不正當使用梯台':'Improper ladder/platform use',
  '不正当使用梯台':'Improper ladder/platform use','(未分類)':'Uncategorized'
};
const eventCache = new Map();
const eventTypeCache = new Map();
let eventEndpoint = '', eventTimer = null, eventBusy = false;
const hasHan = value => /[\u3400-\u9fff]/.test(value || '');
const eventKey = e => JSON.stringify([e.id || null,e.event_types || [],e.description || '']);
const htmlEscape = value => String(value ?? '').replace(/[&<>"']/g,c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function eventType(value) { return language === 'en' ? eventTypeCache.get(value) || EVENT_TYPES[value] || value : value; }
function eventText(e, field, fallback = '', allowRetry = true) {
  const data = {id:e.id || null,event_types:e.event_types || [],description:e.description || '',english:e.english || null,minimax:e.minimax || null,field,fallback};
  return `<span class="event-copy" data-event-copy="${htmlEscape(JSON.stringify(data))}"><span class="value"></span><small class="note" style="margin-left:.5em;font-size:11px;color:var(--muted,#8295a8)" hidden></small>${allowRetry ? '<button type="button" data-event-retry hidden style="margin-left:.5em;padding:0;border:0;background:transparent;color:var(--info,#69baff);font:inherit;font-size:11px;text-decoration:underline;cursor:pointer">Retry translation</button>' : ''}</span>`;
}
function eventData(node) { try { return JSON.parse(node.getAttribute('data-event-copy')); } catch (_) { return null; } }
function validEnglish(value, data) {
  return value && Array.isArray(value.event_types) && value.event_types.length === data.event_types.length
    && value.event_types.every(x=>typeof x==='string') && typeof value.description==='string';
}
function rememberEventTypes(data, english) {
  if (!validEnglish(english,data)) return false;
  let changed = false;
  data.event_types.forEach((original,i) => {
    const translated = english.event_types[i];
    if (translated !== original && eventTypeCache.get(original) !== translated) {
      eventTypeCache.set(original,translated); changed = true;
    }
  });
  return changed;
}
function applyEvent(node) {
  const data = eventData(node);
  if (!data) return;
  const cached = eventCache.get(eventKey(data));
  const english = cached?.english || (validEnglish(data.english,data) ? data.english : null);
  const original = data.field === 'types' ? data.event_types.join('、') : data.description;
  let text = original;
  if (language === 'en') text = data.field === 'types'
    ? data.event_types.map((x,i)=> eventType(english?.event_types[i] || x)).join(', ')
    : english?.description || original;
  if (!text) text = t(data.fallback);
  const mm=data.field==='description' && data.minimax?.status==='ready' ? data.minimax : null;
  if(mm)text=(language==='en'?mm.en:mm.zh)||text;
  const value = node.querySelector('.value'), note = node.querySelector('.note');
  if (value && value.textContent !== text) value.textContent = text;
  const status = english?.status || 'pending';
  const needsTranslation = !mm && language === 'en' && hasHan(text) && !!original && status !== 'ready';
  if (note) {
    const machine = !mm && language === 'en' && data.field === 'description' && status === 'ready' && english?.machine === true;
    const unavailable = {
      local_model_missing:'Local translation model is not installed',
      local_runtime_missing:'Local translation runtime is not installed',
      local_install_incomplete:'Local translation setup is incomplete',
      local_model_invalid:'Local translation model needs repair',
      disabled:'Translation is disabled'
    };
    note.hidden = (!needsTranslation && !machine) || !data.id;
    note.textContent = machine ? 'Machine translation'
      : status === 'unavailable' ? unavailable[english?.unavailable_reason] || 'English translation unavailable'
      : status === 'failed' ? 'Translation failed' + (english?.retry_after_seconds > 0 ? ` · Retry in ${Math.ceil(english.retry_after_seconds)}s` : '') : 'Translating…';
  }
  const retry = node.querySelector('[data-event-retry]');
  if (retry) retry.hidden = !needsTranslation || status !== 'failed' || !data.id || !eventEndpoint;
  node.title = language === 'en' && original && text !== original ? 'Original text: ' + original : '';
}
function configureEventTranslations(endpoint) { eventEndpoint = endpoint; scheduleEventTranslations(); }
function refreshEventTranslations(id) {
  if (Number.isSafeInteger(id)) for (const key of eventCache.keys()) {
    if (JSON.parse(key)[0] === id) eventCache.delete(key);
  }
  scheduleEventTranslations();
}
async function retryEventTranslation(node) {
  const data = eventData(node);
  if (!data || !eventEndpoint || language !== 'en' || eventBusy) return;
  const button = node.querySelector('[data-event-retry]');
  if (button) button.disabled = true;
  eventBusy = true;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),15000);
  try {
    const response = await fetch(eventEndpoint,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({event_ids:[data.id],retry_failed:true}),signal:controller.signal});
    if (!response.ok) throw new Error('translation retry failed');
    const result = await response.json();
    for (const copy of result.events || []) {
      if (copy.id !== data.id || !Array.isArray(copy.event_types) || !validEnglish(copy.english,copy)) continue;
      eventCache.set(eventKey(copy),{english:copy.english,attempts:0,nextAt:0});
      copy.event_types.forEach((x,i)=>{if(copy.english.event_types[i] !== x) eventTypeCache.set(x,copy.english.event_types[i]);});
    }
    apply(document);
  } catch (_) { /* Keep the original text and the explicit retry control. */ }
  finally {
    clearTimeout(timeout);
    eventBusy = false;
    if (button) button.disabled = false;
    scheduleEventTranslations();
  }
}
// Capture before a surrounding event row's click handler, preserving its selection.
document.addEventListener('click', event => {
  const button = event.target.closest?.('[data-event-retry]');
  if (!button) return;
  event.preventDefault(); event.stopPropagation();
  retryEventTranslation(button.closest('[data-event-copy]'));
},true);
function scheduleEventTranslations(delay = 100) {
  if (!eventEndpoint || language !== 'en' || eventBusy) return;
  clearTimeout(eventTimer);
  eventTimer = setTimeout(fetchEventTranslations,delay);
}
async function fetchEventTranslations() {
  eventTimer = null;
  if (!eventEndpoint || language !== 'en' || eventBusy) return;
  const wanted = new Map(), now = Date.now();
  let nextDue = Infinity;
  for (const node of document.querySelectorAll('[data-event-copy]')) {
    if (!node.getClientRects().length) continue;
    const data = eventData(node);
    if (!data || !Number.isSafeInteger(data.id) || data.id <= 0) continue;
    if(data.field==='description' && data.minimax?.status==='ready')continue;
    if (!hasHan(data.description) && !data.event_types.some(x=>hasHan(EVENT_TYPES[x] || x))) continue;
    const key = eventKey(data), cached = eventCache.get(key);
    const english = cached?.localFailure && cached.nextAt <= now ? data.english : cached?.english || data.english;
    if (['ready','original','unavailable','failed'].includes(english?.status)) continue;
    if (cached?.nextAt > now) {
      if (english?.status === 'pending') nextDue = Math.min(nextDue,cached.nextAt);
      continue;
    }
    wanted.set(data.id,data);
    if (wanted.size === 50) break;
  }
  if (!wanted.size) {
    if (Number.isFinite(nextDue)) scheduleEventTranslations(Math.max(100,nextDue-now+100));
    return;
  }
  eventBusy = true;
  let pending = false;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),15000);
  try {
    const response = await fetch(eventEndpoint,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({event_ids:[...wanted.keys()]}),signal:controller.signal});
    if (!response.ok) throw new Error('translation request failed');
    const result = await response.json();
    if (!Array.isArray(result.events)) throw new Error('invalid translation response');
    const received = new Set();
    for (const data of result.events) {
      if (!wanted.has(data.id) || !Array.isArray(data.event_types) || !validEnglish(data.english,data)) continue;
      received.add(data.id);
      const key = eventKey(data), prev = eventCache.get(key);
      const attempts = (prev?.attempts || 0) + 1;
      eventCache.set(key,{english:data.english,attempts,nextAt:Date.now()+(attempts < 60 ? 2000 : 300000)});
      // Pair only labels belonging to this response; descriptions are never dictionary entries.
      data.event_types.forEach((x,i)=>{if(data.english.event_types[i] !== x) eventTypeCache.set(x,data.english.event_types[i]);});
      if (data.english.status === 'pending') pending = true;
    }
    for (const [id,data] of wanted) if (!received.has(id)) eventCache.set(eventKey(data),{
      english:{event_types:data.event_types.map(x=>EVENT_TYPES[x] || x),description:data.description,status:'failed'},
      nextAt:Date.now()+300000,localFailure:true
    });
    // Update text nodes only: inputs, selected events, media and wall controls stay intact.
    apply(document);
  } catch (_) {
    for (const data of wanted.values()) eventCache.set(eventKey(data),{
      english:{event_types:data.event_types.map(x=>EVENT_TYPES[x] || x),description:data.description,status:'failed'},
      nextAt:Date.now()+300000,localFailure:true
    });
    apply(document);
  } finally {
    clearTimeout(timeout);
    eventBusy = false;
    if (pending) scheduleEventTranslations(2100);
    else scheduleEventTranslations(); // A later batch may still be waiting.
  }
}
function t(key, values = {}) {
  key = source(key);
  let result = key;
  if (language === 'en') {
    if (Object.hasOwn(EN,key)) result = EN[key];
    else if (Object.hasOwn(EN,key.trim())) result = key.replace(key.trim(),EN[key.trim()]);
  }
  return result.replace(/\{([a-zA-Z0-9_]+)\}/g, (all,name) => Object.hasOwn(values,name) ? String(values[name]) : all);
}
const roleKeys = {
  super_admin:'系統管理員（可見所有客戶）', support:'技術支援（可見所有客戶）',
  customer_admin:'客戶管理員', supervisor:'主管', operator:'操作員', viewer:'只可檢視', auditor:'稽核'
};
const statusKeys = {ready:'已就緒',expected:'等待中',missing:'缺失',none:'無',
  triggered:'偵測中',snapshot_ready:'已取得圖片',ended:'已結束',video_ready:'已取得影片',
  completed:'已完成',incomplete:'缺少圖片或影片',pending:'待發送',sending:'發送中',retry:'等待重試',
  sent:'已送出',failed:'失敗',cancelled:'已取消'};
function role(code, fallback) { return t(roleKeys[code] || fallback || code); }
function status(code) { return t(statusKeys[code] || code); }
const errorPatterns = Object.entries(EN).filter(([key]) => /%(?:s|d|r)|\{[^}]+\}/.test(key)).map(([key,value]) => {
  const names = [];
  const pattern = key.split(/(%[sdr]|\{[^}]+\})/).map(part => {
    if (/^(?:%[sdr]|\{[^}]+\})$/.test(part)) { names.push(part); return '(.+?)'; }
    return part.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
  }).join('');
  return {key,value,names,regex:new RegExp('^'+pattern+'$')};
});
function error(value) {
  if (value == null) return '';
  if (typeof value !== 'string') return language === 'en' ? 'Please check the input format.' : '請檢查輸入格式。';
  const key = source(value);
  if (Object.hasOwn(EN,key)) return t(key);
  if (language !== 'en') return value;
  for (const entry of errorPatterns) {
    const m = entry.regex.exec(value);
    if (m) {
      let at = 0;
      return entry.value.replace(/%[sdr]|\{[^}]+\}/g, () => m[++at] ?? '');
    }
  }
  return value;
}
// These nodes contain compiler-marked system labels only, never API business data.
function canonicalUI(text) {
  if (reverse.has(text)) return reverse.get(text);
  if (language !== 'en') return text;
  // Relative ages are the only composed system labels emitted into such nodes.
  for (const key of [' 秒前',' 分鐘前',' 小時前',' 日前']) {
    const en = EN[key];
    if (en && text.endsWith(en)) return text.slice(0,-en.length) + key;
  }
  return text;
}
function translateUI(text) {
  const translated = t(text);
  if (translated !== text) return translated;
  for (const key of [' 秒前',' 分鐘前',' 小時前',' 日前']) {
    if (text.endsWith(key)) return text.slice(0,-key.length) + t(key);
  }
  return error(text);
}
function setText(node, callback) {
  if (!node) return '';
  node.removeAttribute?.('data-i18n');
  node.removeAttribute?.('data-i18n-dynamic');
  dynamicSources.delete(node);
  callbacks.set(node, callback);
  const value = String(callback() ?? '');
  if (node.textContent !== value) node.textContent = value;
  return value;
}
function setHTML(node, html) {
  if (!node) return '';
  callbacks.delete(node);
  dynamicSources.delete(node);
  node.removeAttribute('data-i18n');
  node.removeAttribute('data-i18n-dynamic');
  node.innerHTML = html;
  apply(node);
  return html;
}
function elements(root) {
  return [...(root.nodeType === 1 ? [root] : []), ...root.querySelectorAll('*')];
}
function apply(root = document) {
  const nodes = elements(root);
  let labelsChanged = false;
  // Seed event labels before rendering statistics or bounding boxes, regardless of DOM order.
  for (const node of nodes) if (node.hasAttribute('data-event-copy')) {
    const data = eventData(node);
    if (data) labelsChanged = rememberEventTypes(data,eventCache.get(eventKey(data))?.english || data.english) || labelsChanged;
  }
  for (const node of nodes) {
    if (node.hasAttribute('data-event-copy')) applyEvent(node);
    if (node.hasAttribute('data-event-original-panel')) node.hidden = language !== 'en';
    const callback = callbacks.get(node);
    if (callback) {
      try { const value=String(callback() ?? ''); if(node.textContent!==value) node.textContent=value; } catch (_) {}
    } else if (node.hasAttribute('data-i18n-error')) {
      const value = error(node.getAttribute('data-i18n-error'));
      if (node.textContent !== value) node.textContent = value;
    } else if (node.hasAttribute('data-i18n')) {
      const value = t(node.getAttribute('data-i18n'));
      if (node.textContent !== value) node.textContent = value;
    } else if (node.hasAttribute('data-i18n-dynamic')) {
      if (!dynamicSources.has(node)) dynamicSources.set(node,canonicalUI(node.textContent));
      const value = translateUI(dynamicSources.get(node));
      if (node.textContent !== value) node.textContent = value;
    }
    for (const name of ['placeholder','title','aria-label']) {
      if (node.hasAttribute('data-i18n-'+name+'-dynamic')) {
        if(!attributeSources.has(node)) attributeSources.set(node,{});
        const saved=attributeSources.get(node);
        if(!(name in saved)) saved[name]=canonicalUI(node.getAttribute(name) || '');
        const value=translateUI(saved[name]);
        if(node.getAttribute(name)!==value) node.setAttribute(name,value);
      }
      const key = node.getAttribute('data-i18n-'+name);
      if (key == null) continue;
      const params = {};
      for (let i=0;node.hasAttribute('data-i18n-'+name+'-param-'+i);i++) params[i]=node.getAttribute('data-i18n-'+name+'-param-'+i);
      const value = t(key,params);
      if (node.getAttribute(name) !== value) node.setAttribute(name,value);
    }
    if (node.hasAttribute('data-media-status')) node.title = t(node.getAttribute('data-i18n')) + ': ' + status(node.getAttribute('data-media-status'));
    if (node.matches('[data-language-switch]')) node.value = language;
  }
  if (labelsChanged) for (const node of document.querySelectorAll('[data-event-copy]')) {
    if (eventData(node)?.field === 'types') applyEvent(node);
  }
  scheduleEventTranslations();
}
function setLanguage(value) {
  if (value !== 'en' && value !== 'zh-HK') return;
  language = value;
  try { localStorage.setItem(STORAGE_KEY,language); } catch (_) {}
  document.documentElement.lang = language;
  apply(document);
  window.dispatchEvent(new CustomEvent('visioncore:languagechange',{detail:{language}}));
}
window.VisionI18n = {t,source,error,role,status,setText,setHTML,apply,setLanguage,eventType,eventText,configureEventTranslations,refreshEventTranslations,get language(){return language;}};
document.documentElement.lang = language;
document.addEventListener('change', event => { if(event.target.matches('[data-language-switch]')) setLanguage(event.target.value); });
function start() {
  apply(document);
  const observer = new MutationObserver(records => {
    const roots = new Set();
    for (const record of records) for (const node of record.addedNodes) if(node.nodeType===1) roots.add(node);
    for (const node of roots) if(node.isConnected) apply(node);
  });
  observer.observe(document.body,{subtree:true,childList:true});
}
if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',start,{once:true}); else start();
window.addEventListener('storage', event => {if(event.key===STORAGE_KEY && ['en','zh-HK'].includes(event.newValue)) setLanguage(event.newValue);});

})();
