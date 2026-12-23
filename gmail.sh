#!/bin/bash
# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
set -eu
umask 077
address=$(cat /etc/qbridge/recipient)
[[ "$address" =~ ^[a-zA-Z0-9.+_-]+@gmail\.com$ ]]
read -rs -p "Gmail app password: " secret
echo
secret=${secret// /}
[[ "$secret" =~ ^[a-zA-Z]{16}$ ]] || exit 1
printf 'GMAIL=%s\nAPP_PASSWORD=%s\n' "$address" "$secret" >/etc/qbridge/mail.env.new
mv /etc/qbridge/mail.env.new /etc/qbridge/mail.env
