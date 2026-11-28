#!/bin/bash
# 首次安裝。可重複執行：config.yaml 與 data/ 都不會被覆蓋。
#   雲端（VPS）：  bash install.sh cloud
#   現場機：       bash install.sh edge
set -e
APP="$(cd "$(dirname "$0")" && pwd)"
cd "$APP"
ROLE="${1:-}"

if [ -z "$ROLE" ]; then
  echo "本機角色："
  echo "  1) cloud — VPS 中央平台"
  echo "  2) edge  — 現場本地機（可離線運作）"
  read -rp "請選擇 1 或 2: " a
  [ "$a" = "2" ] && ROLE=edge || ROLE=cloud
fi
[ "$ROLE" = "cloud" ] || [ "$ROLE" = "edge" ] || { echo "角色只可為 cloud 或 edge"; exit 1; }

echo "== 安裝相依套件 =="
pip3 install -r requirements.txt --break-system-packages -q

echo "== 建立設定檔 =="
if [ -f config.yaml ]; then
  echo "   config.yaml 已存在，保持原狀（角色不會被更改）"
else
  cp config.yaml.example config.yaml
  python3 - "$ROLE" "$APP" <<'PY'
import secrets, sys, re
role, app = sys.argv[1], sys.argv[2]
s = open("config.yaml", encoding="utf-8").read()
s = s.replace("CHANGE_ME_ON_INSTALL", secrets.token_urlsafe(48))
s = s.replace('role: "cloud"', 'role: "%s"' % role, 1)
s = re.sub(r'(\n  token: )""', r'\1"%s"' % secrets.token_urlsafe(24), s, count=1)
s = s.replace("/root/bluing-aiep/data", app + "/data")
open("config.yaml", "w", encoding="utf-8").write(s)
PY
  echo "   已產生 config.yaml（role=$ROLE，已填入隨機 session_secret 與值班屏 token）"
fi

mkdir -p data/media data/spool data/archive
chmod 700 data

echo "== 安裝 systemd 服務 =="
sed "s#/root/bluing-aiep#$APP#g" deploy/aiep.service > /etc/systemd/system/aiep.service
systemctl daemon-reload
systemctl enable aiep
systemctl restart aiep
sleep 3
systemctl --no-pager -l status aiep | head -12

PORT=$(python3 -c "import yaml;print(yaml.safe_load(open('config.yaml'))['server']['port'])")
TOKEN=$(python3 -c "import yaml;print(yaml.safe_load(open('config.yaml'))['wall'].get('token',''))")
IP=$(hostname -I 2>/dev/null | awk '{print $1}')

echo
echo "完成。角色：$ROLE"
echo "  介面：      http://$IP:$PORT"
echo "  帳號：      admin / admin123 （首次登入請立即更改）"
echo "  值班屏：    http://$IP:$PORT/wall?k=$TOKEN"
echo
if [ "$ROLE" = "cloud" ]; then
  cat <<'TXT'
接住做：
  1. 編輯 config.yaml 的 server.base_url 為對外網址
  2. cp deploy/nginx-aiep.conf /etc/nginx/sites-available/aiep
     ln -s /etc/nginx/sites-available/aiep /etc/nginx/sites-enabled/
     certbot --nginx -d aiep.bluing.tech && nginx -t && systemctl reload nginx
  3. 在介面「設備管理」新增 AI Server，將兩條推送地址填入原廠推送管理
  4. 如有現場機，於介面「現場機」新增場地，並將 site_key 交予現場機
TXT
else
  cat <<'TXT'
接住做：
  1. 在雲端平台「現場機」新增一個場地，記下 site_key
  2. 編輯本機 config.yaml 的 edge 段：
       site_key / site_name / upstream_url
     然後 systemctl restart aiep
  3. 「設備管理」新增 AI Server，把推送地址填入原廠推送管理
     （地址請用本機內網 IP，而非雲端網址）
  4. 值班屏平板或電視以 kiosk 模式開啟上方的 /wall 網址

完全沒有對外網絡的場地：不必填寫 upstream_url，本機一樣完整運作。
日後接回網絡或加裝 4G 後，系統會自動把積壓的事件補傳上去。
TXT
fi
