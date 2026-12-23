#!/bin/bash
# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
set -eu
umask 077
cd "$(dirname "$0")"
home=/var/lib/qbotagent
id qbotagent >/dev/null 2>&1 || useradd -r -U -m -d "$home" -s /sbin/nologin qbotagent
test "$(getent passwd qbotagent | cut -d: -f6)" = "$home"
install -d -m700 -o qbotagent -g qbotagent "$home" "$home/.codex"
install -d -m755 /opt/qbridge
install -d -m700 /etc/qbridge
install -m644 runner.py notify.py /opt/qbridge/
install -m755 gmail.sh /opt/qbridge/
# 新机必须先准备 CLI 和独立凭据，更新不会覆盖这些文件。
test -x /opt/qbridge/codex || { echo "请先设置 /opt/qbridge/codex"; exit 1; }
for name in qbridge qbridge-mail; do
  install -m644 "$name.service" /etc/systemd/system/
  install -m644 minute.timer "/etc/systemd/system/$name.timer"
done
systemctl daemon-reload
systemctl enable --now qbridge.timer qbridge-mail.timer
