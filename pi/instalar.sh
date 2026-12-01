#!/bin/bash
# Instala o James no Raspberry Pi (Raspberry Pi OS Lite).
# Uso:  bash instalar.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
USUARIO="$(whoami)"
echo "==> Instalando James em $DIR (usuário $USUARIO)"

sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  python3-opencv python3-flask python3-pygame python3-numpy python3-requests \
  python3-venv python3-pip libportaudio2 alsa-utils espeak-ng unzip wget parted v4l-utils mpg123

echo "==> Ambiente Python"
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade vosk sounddevice

echo "==> Modelo de voz offline (português, ~31 MB)"
mkdir -p "$DIR/modelos"
if [ ! -d "$DIR/modelos/vosk-pt" ]; then
  wget -q --show-progress -O /tmp/vosk-pt.zip https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip
  unzip -q /tmp/vosk-pt.zip -d "$DIR/modelos"
  mv "$DIR/modelos/vosk-model-small-pt-0.3" "$DIR/modelos/vosk-pt"
  rm -f /tmp/vosk-pt.zip
fi

mkdir -p "$HOME/fotos"
sudo usermod -aG video,audio,render,input "$USUARIO"

echo "==> Serviço (liga sozinho no boot)"
sed -e "s|__USUARIO__|$USUARIO|g" -e "s|__DIR__|$DIR|g" "$DIR/james.service" \
  | sudo tee /etc/systemd/system/james.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable james

echo "==> Deixando o Pi 3 leve"
# sem área de trabalho: liga direto em modo texto (o James desenha a tela sozinho)
sudo systemctl set-default multi-user.target
# desliga serviços que o James não usa (libera RAM e CPU)
for s in bluetooth hciuart ModemManager triggerhappy cups cups-browsed apt-daily.timer apt-daily-upgrade.timer man-db.timer; do
  sudo systemctl disable --now "$s" 2>/dev/null || true
done
# swap comprimida na RAM (zram): segura picos sem gastar o HD
if ! /sbin/swapon --show | grep -q zram; then
  sudo apt-get install -y --no-install-recommends systemd-zram-generator 2>/dev/null || true
  printf '[zram0]\nzram-size = ram / 2\ncompression-algorithm = zstd\n' | sudo tee /etc/systemd/zram-generator.conf >/dev/null
fi
# logs só na memória com limite (menos escrita, menos RAM)
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=50M\nRuntimeMaxUse=30M\n' | sudo tee /etc/systemd/journald.conf.d/james.conf >/dev/null
# CPU sempre no máximo: resposta instantânea à palavra "James"
printf '[Unit]\nDescription=CPU performance\n[Service]\nType=oneshot\nExecStart=/bin/sh -c "echo performance | tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor"\n[Install]\nWantedBy=multi-user.target\n' \
  | sudo tee /etc/systemd/system/cpu-performance.service >/dev/null
sudo systemctl enable --now cpu-performance 2>/dev/null || true

# não apagar o monitor depois de 10 min
CMDLINE=/boot/firmware/cmdline.txt
if [ -f "$CMDLINE" ] && ! grep -q "consoleblank=0" "$CMDLINE"; then
  sudo sed -i '1 s/$/ consoleblank=0/' "$CMDLINE"
fi

sudo systemctl restart james
echo
echo "Pronto! Abra http://$(hostname).local no celular ou no computador."
echo "Ver o que o James está fazendo:  journalctl -u james -f"
