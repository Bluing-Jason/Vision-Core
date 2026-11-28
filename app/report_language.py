"""Report-owned labels. Business names and source records are never rewritten."""

EN = {
    '報表總覽': 'Report Overview', '事件詳細記錄': 'Event Details',
    'AI 智能監察期間報表': 'AI Monitoring Period Report',
    '觸發警報總數': 'Total alerts', '已確認': 'Confirmed', '誤報': 'False alarm',
    '待覆核': 'Pending review', '01 警報類型分析': '01 Alert type analysis',
    '02 每日警報趨勢': '02 Daily alert trend', '警報類型': 'Alert type', '總數': 'Total',
    '此範圍沒有警報事件。': 'No alerts in this period.',
    '03 點位警報統計': '03 Alerts by camera', '每日警報明細': 'Daily alert counts',
    '點位': 'Camera', '裝置': 'Device', '警報數': 'Alerts', '日期': 'Date', '警報宗數': 'Alerts',
    '此範圍沒有點位事件。': 'No camera events in this period.',
    '平台首次記錄時間（同步事件保留來源建立時間）': 'First recorded time (synced events retain source creation time)',
    '事件發生時間': 'Event occurrence time',
    '每宗事件可有多個警報類型，類型合計可能大於事件总數。數量每宗固定為 1。':
        'An event may have multiple alert types. Type totals may exceed the event total. Quantity is 1 per event.',
    '匯出時間': 'Exported at', '篩選日期': 'Date filter', '客戶': 'Customer', '裝置範圍': 'Device scope',
    '編號': 'Event ID', '時間（香港）': 'Time (Hong Kong)', '覆核': 'Review', '數量': 'Quantity',
    '抓拍圖': 'Snapshot', 'AI 描述': 'AI description', '每日警報趨勢': 'Daily alert trend',
    '未有抓拍圖': 'No snapshot available', '未附抓拍圖': 'Snapshots not included',
    '抓拍圖無法讀取': 'Snapshot could not be read',
    '人臉馬賽克處理中，未附圖片': 'Face masking in progress; image withheld',
    '人臉馬賽克尚未完成，未附圖片': 'Face masking incomplete; image withheld',
    '全部裝置': 'All devices', '全部點位': 'All cameras', '(裝置已移除)': '(Device removed)',
    '(點位已移除)': '(Camera removed)', '(未指定點位)': '(Unspecified camera)', '(未分類)': '(Unclassified)',
}


def text(value, language='zh-Hant'):
    return EN.get(value, value) if language == 'en' else value
