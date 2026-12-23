#!/bin/bash
# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
set -eu
umask 077
cd "$(dirname "$0")"
base=/opt/qbridge/qq
test -x "$base/bin/node"
install -d -m750 -g qbotagent /etc/qbridge-qq
install -d -m755 "$base/empty"
# 仅让队列验证文件存在，机器人进程不能读取真实登录文件。
test -f /var/lib/qbotagent/.codex/auth.json
install -m644 /dev/null "$base/empty/auth.json"
install -m644 qq.mjs qq-access.mjs qq-guest.mjs qq-config.py "$base/"
install -m644 qq-chat.py "$base/"
test -e /var/lib/qbotagent/lock || install -o qbotagent -m600 /dev/null /var/lib/qbotagent/lock
install -m644 qbridge-chat.socket qbridge-chat@.service /etc/systemd/system/
install -m644 qbridge-qq.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now qbridge-chat.socket
systemctl enable qbridge-qq
