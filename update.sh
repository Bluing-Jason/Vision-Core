#!/bin/bash
# 更新程式碼。config.yaml 和 data/ 永遠不動。
set -e
# 自動偵測腳本所在目錄，安裝路徑改名（例如 /root/VisionCore）也能正常運作
APP="$(cd "$(dirname "$0")" && pwd)"
cd "$APP"

echo "== 檢查上傳的檔案是否為最新版（避免 WinSCP / 瀏覽器快取到舊版）=="
md5sum app/*.py run.py static/*.html | sed 's/^/   /'

echo "== 語法檢查 =="
for f in app/*.py run.py tools/*.py; do python3 -m py_compile "$f"; done
python3 - <<'PY'
import re, subprocess, sys
# 逐檔分開檢查：兩個頁面各自宣告 $ 等變數，併埋一齊會誤報重複宣告
bad = 0
for f in ("static/index.html", "static/wall.html"):
    h = open(f, encoding="utf-8").read()
    js = "\n".join(re.findall(r"<script>(.*?)</script>", h, re.S))
    tmp = "/tmp/_aiep_%s.js" % f.replace("/", "_")
    open(tmp, "w", encoding="utf-8").write(js)
    if subprocess.run(["node", "--check", tmp]).returncode:
        print("   %s 語法有問題" % f)
        bad = 1
sys.exit(bad)
PY
echo "   通過"

pip3 install -r requirements.txt --break-system-packages -q

echo "== 重啟服務 =="
systemctl restart aiep
sleep 3
systemctl --no-pager status aiep | head -6
curl -s -m 5 http://127.0.0.1:$(python3 -c "import yaml;print(yaml.safe_load(open('config.yaml'))['server']['port'])")/healthz
echo
