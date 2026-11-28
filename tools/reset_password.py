#!/usr/bin/env python3
"""密碼重設與解鎖工具。

當所有管理員都登入不到（忘記密碼、帳號被鎖、介面出問題）時，
這是唯一的救援途徑。必須在伺服器上以 root 身分執行。

用法：
  python3 tools/reset_password.py --list
  python3 tools/reset_password.py admin                    產生隨機密碼
  python3 tools/reset_password.py admin --password 自訂密碼
  python3 tools/reset_password.py admin --unlock           只解鎖，不改密碼
"""
import os
import sys
import string
import secrets
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db                                    # noqa: E402
from app.config import get_config                     # noqa: E402

# 去掉容易混淆的字元（0/O、1/l/I），因為這串密碼多數要人手抄寫或口頭轉達
ALPHABET = ("ABCDEFGHJKLMNPQRSTUVWXYZ"
            "abcdefghijkmnopqrstuvwxyz"
            "23456789")


def gen(n=16):
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def main():
    ap = argparse.ArgumentParser(description="Bluing 平台密碼重設工具")
    ap.add_argument("username", nargs="?", help="要處理的帳號")
    ap.add_argument("--password", "-p", help="指定新密碼（至少 10 個字元）")
    ap.add_argument("--unlock", "-u", action="store_true", help="只解除鎖定，不更改密碼")
    ap.add_argument("--list", "-l", action="store_true", help="列出所有帳號")
    a = ap.parse_args()

    cfg = get_config()
    path = cfg["storage"]["db_path"]
    if not os.path.exists(path):
        print("找不到資料庫：%s" % path)
        print("請確認在專案目錄下執行，例如 cd /root/VisionCore")
        return 2
    db.init(path)
    conn = db.get()

    if a.list or not a.username:
        rows = conn.execute(
            "SELECT u.id, u.username, u.display_name, u.role, u.status,"
            " u.failed_attempts, u.locked_until, u.last_login_at, t.name AS tenant"
            " FROM users u LEFT JOIN tenants t ON t.id=u.tenant_id ORDER BY u.id"
        ).fetchall()
        print("%-4s %-16s %-12s %-16s %-8s %-10s %s"
              % ("ID", "帳號", "姓名", "角色", "狀態", "客戶", "備註"))
        for r in rows:
            note = []
            if r["locked_until"]:
                note.append("鎖定至 %s" % r["locked_until"][:19])
            if r["failed_attempts"]:
                note.append("失敗 %d 次" % r["failed_attempts"])
            if not r["last_login_at"]:
                note.append("從未登入")
            print("%-4s %-16s %-12s %-16s %-8s %-10s %s"
                  % (r["id"], r["username"], r["display_name"] or "", r["role"],
                     r["status"], r["tenant"] or "跨客戶", "、".join(note)))
        if not a.username:
            print("\n用法：python3 tools/reset_password.py <帳號> [--password 新密碼] [--unlock]")
        return 0

    row = conn.execute("SELECT * FROM users WHERE username=?", (a.username,)).fetchone()
    if row is None:
        print("找不到帳號：%s" % a.username)
        print("用 --list 查看所有帳號。")
        return 1

    if a.unlock:
        with db.writing() as w:
            w.execute("UPDATE users SET failed_attempts=0, locked_until=NULL,"
                      " status='active' WHERE id=?", (row["id"],))
            w.commit()
        print("已解除 %s 的鎖定，密碼不變。" % a.username)
        return 0

    pw = a.password or gen()
    if len(pw) < 10:
        print("密碼至少 10 個字元。")
        return 1

    with db.writing() as w:
        w.execute("UPDATE users SET password_hash=?, failed_attempts=0, locked_until=NULL,"
                  " status='active', must_change_password=? WHERE id=?",
                  (db.hash_password(pw), 0 if a.password else 1, row["id"]))
        w.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
        w.commit()
    db.audit(row["tenant_id"], None, "user.password_reset_cli", "user", row["id"],
             "由命令列工具重設", None)

    print("─" * 52)
    print("  帳號　%s" % a.username)
    print("  密碼　%s" % pw)
    print("─" * 52)
    if not a.password:
        print("這是隨機產生的密碼，對方首次登入後須自行更改。")
    print("所有現有登入工作階段已失效，不需要重啟服務。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
