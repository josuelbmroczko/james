#!/bin/bash
# Formata o HD USB como disco de fotos do James e monta em ~/fotos (automático no boot).
# APAGA TUDO NO HD.  Uso:  bash preparar_hd.sh /dev/sda
set -e
DISCO="$1"
DESTINO="$HOME/fotos"

if [ -z "$DISCO" ]; then
  echo "Discos encontrados:"; lsblk -d -o NAME,SIZE,TRAN,MODEL
  echo; echo "Uso: bash preparar_hd.sh /dev/sdX"; exit 1
fi

# segurança: nunca mexer no disco onde o sistema está
RAIZ="/dev/$(lsblk -no PKNAME "$(findmnt -no SOURCE /)")"
if [ "$DISCO" = "$RAIZ" ]; then echo "ERRO: $DISCO é o disco do sistema!"; exit 1; fi
if [ "$(lsblk -dno TRAN "$DISCO")" != "usb" ]; then echo "ERRO: $DISCO não é um disco USB"; exit 1; fi

echo "Vou APAGAR $DISCO ($(lsblk -dno SIZE,MODEL "$DISCO")) em 5 segundos... (Ctrl+C cancela)"
sleep 5

sudo umount "${DISCO}"?* 2>/dev/null || true
sudo wipefs -a "$DISCO"
sudo parted -s "$DISCO" mklabel gpt mkpart fotos ext4 1MiB 100%
sudo partprobe "$DISCO"; sleep 2
PART="$(lsblk -lnpo NAME "$DISCO" | sed -n 2p)"
sudo mkfs.ext4 -F -L JAMES-FOTOS -m 0 "$PART"

mkdir -p "$DESTINO"
UUID="$(sudo blkid -s UUID -o value "$PART")"
sudo sed -i '/JAMES-FOTOS/d' /etc/fstab
# nofail: se o HD não estiver ligado, o Pi liga mesmo assim e guarda as fotos no microSD
echo "UUID=$UUID $DESTINO ext4 defaults,noatime,nofail,x-systemd.device-timeout=10s 0 2 # JAMES-FOTOS" | sudo tee -a /etc/fstab >/dev/null
sudo systemctl daemon-reload
sudo mount "$DESTINO"
sudo chown "$(whoami):$(whoami)" "$DESTINO"
echo; df -h "$DESTINO"
echo "HD pronto: fotos vão para $DESTINO"
