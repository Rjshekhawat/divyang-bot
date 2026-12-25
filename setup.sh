#!/data/data/com.termux/files/usr/bin/bash
# Divyang bot: ek baar chalayein, phir Termux kholte hi bot chalu
set -e
pkg install -y python git
cd "$HOME"
[ -d divyang-bot ] || git clone https://github.com/Rjshekhawat/divyang-bot.git
cd divyang-bot
pip install -r requirements.txt

if [ ! -f .env ]; then
  read -rp "Bot token: " token
  read -rp "Channel username (@ ke saath): " channel
  read -rp "Aapki Telegram numeric ID: " admin
  printf 'BOT_TOKEN=%s\nCHANNEL_ID=%s\nADMIN_ID=%s\n' "$token" "$channel" "$admin" > .env
  chmod 600 .env
fi

cat > "$HOME/start.sh" <<'RUN'
cd ~/divyang-bot
if pgrep -f "python bot.py" >/dev/null; then
  echo "Bot pehle se chal raha hai"; exit
fi
termux-wake-lock
while true; do
  python bot.py
  echo "30 second mein dobara chalu hoga"; sleep 30
done
RUN
grep -q "start.sh" "$HOME/.bashrc" 2>/dev/null || echo 'bash ~/start.sh' >> "$HOME/.bashrc"
bash "$HOME/start.sh"
