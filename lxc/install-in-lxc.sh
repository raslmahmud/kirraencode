#!/bin/bash
# Install KirraEncode inside a Debian/Ubuntu LXC container.
# Run as root inside the container, from the kirraencode folder:
#   bash lxc/install-in-lxc.sh
set -euo pipefail

apt-get update
apt-get install -y python3 openssh-client

id kirra >/dev/null 2>&1 || useradd -m -s /usr/sbin/nologin kirra
mkdir -p /opt/kirraencode
cp -r app.py config.example.json scripts /opt/kirraencode/
[ -f config.json ] && cp config.json /opt/kirraencode/
[ -f /opt/kirraencode/config.json ] || cp config.example.json /opt/kirraencode/config.json
mkdir -p /home/kirra/.ssh
chown -R kirra:kirra /opt/kirraencode /home/kirra/.ssh
chmod 700 /home/kirra/.ssh

cat > /etc/systemd/system/kirraencode.service <<'UNIT'
[Unit]
Description=KirraEncode dashboard
After=network-online.target

[Service]
User=kirra
WorkingDirectory=/opt/kirraencode
ExecStart=/usr/bin/python3 /opt/kirraencode/app.py --port 8765
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now kirraencode.service
echo "KirraEncode: http://$(hostname -I | awk '{print $1}'):8765/"
echo "Edit /opt/kirraencode/config.json, add an SSH key for user kirra"
echo "(/home/kirra/.ssh/id_ed25519), then: systemctl restart kirraencode"
