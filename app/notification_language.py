"""Notification-only labels and safe final event-action link parsing."""
import re

_LINK = re.compile(r'\n(?P<label>查看事件（需要登入）|View event \(sign-in required\))[:：](?: )?(?P<url>https?://[^\s<>]+)')


def link_info(text):
    matches = list(_LINK.finditer(text))
    return matches[-1] if matches else None


def note_text(text, language):
    if language != 'en':
        return text
    return {
        '尚未收到事件圖片，先發送文字通知': 'Event image not received; sending a text notification',
        '事件圖片路徑無效，改發文字通知': 'Event image path is invalid; sending a text notification',
        '事件圖片超過上傳大小限制，改發文字通知': 'Event image exceeds the upload limit; sending a text notification',
        '事件圖片格式無效，改發文字通知': 'Event image format is invalid; sending a text notification',
        '事件圖片無法讀取，改發文字通知': 'Event image could not be read; sending a text notification',
        '圖片未能傳送，請在平台查看。': 'The image could not be sent. View it on the platform.',
    }.get(text, 'Event image unavailable; view the event on the platform')
