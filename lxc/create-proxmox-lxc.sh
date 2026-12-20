#!/bin/bash
# Create a KirraEncode LXC on a Proxmox host. Run ON the Proxmox host
# as root, from the kirraencode folder:
#   bash lxc/create-proxmox-lxc.sh [CTID] [TEMPLATE] [STORAGE]
# Defaults: CTID 120, first debian-12 template found, local-lvm.
set -euo pipefail

CTID="${1:-120}"
TEMPLATE="${2:-$(pveam list local | awk '/debian-12.*\.tar\./{print $1; exit}')}"
STORAGE="${3:-local-lvm}"

[ -n "$TEMPLATE" ] || { echo "No debian-12 template found. Run: pveam update && pveam download local debian-12-standard_12.7-1_amd64.tar.zst"; exit 1; }
pct status "$CTID" >/dev/null 2>&1 && { echo "CT $CTID already exists"; exit 1; }

pct create "$CTID" "$TEMPLATE" \
  --hostname kirraencode \
  --cores 1 --memory 512 --swap 512 \
  --rootfs "$STORAGE:4" \
  --net0 name=eth0,bridge=vmbr0,ip=dhcp \
  --unprivileged 1 \
  --onboot 1 \
  --features nesting=0

pct start "$CTID"
for i in $(seq 1 30); do
  pct exec "$CTID" -- hostname -I 2>/dev/null | grep -q . && break
  sleep 2
done

pct push "$CTID" app.py /root/app.py
pct push "$CTID" config.example.json /root/config.example.json
[ -f config.json ] && pct push "$CTID" config.json /root/config.json
pct exec "$CTID" -- mkdir -p /root/scripts /root/lxc
for f in scripts/*.sh; do pct push "$CTID" "$f" "/root/$f"; done
pct push "$CTID" lxc/install-in-lxc.sh /root/lxc/install-in-lxc.sh
pct exec "$CTID" -- bash -c 'cd /root && bash lxc/install-in-lxc.sh'

IP=$(pct exec "$CTID" -- hostname -I | awk '{print $1}')
echo "KirraEncode LXC $CTID ready: http://$IP:8765/"
