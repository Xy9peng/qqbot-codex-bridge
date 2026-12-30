# 用 QQ 官方机器人连接 Codex

**新增 [API 版安装与找图示例](api/README.md)**　官方 QQBot · WebSocket。支持角色与服饰检索、核图去重、图文追问、私聊调整人设。下文仍为原版 Codex 安装方法，两种方式任选其一。

许可证为 [MIT + NO CLAUDE（MITNC-1.0）](LICENSE)。符合条款的独立用户可以修改、分发和商用。再分发时须保留版权及许可声明，并遵守第 2 条对 Anthropic 等主体的限制。

在 Linux 服务器上运行一个 QQ 机器人。通过腾讯 QQ 开放平台的 AppID 和 AppSecret 接收消息，主人可在 QQ 里对话、安排任务和查结果。其他成员默认只使用基础指令。

**适用场景**　已有 QQ 开放平台应用，想用 WebSocket 接入，或希望把访客模型与个人对话隔离。无需安装桌面 QQ。本文使用示例名 `Nori`。使用个人 QQ 客户端的方案见 [Linux QQ 版](https://github.com/Xy9peng/linux-qq-codex-bridge)。

## 先了解消息流

```text
QQ 事件 → qq.mjs → qq-access.mjs 识别 OpenID、去重和权限
                 ├─ 主人问答 → Unix socket → qq-chat.py → Codex CLI
                 ├─ 时间 / 计算 / 权限 → 本地处理
                 ├─ 定时任务 → runner.py → SQLite → systemd 每分钟执行
                 └─ 访客问答 → qq-guest.mjs → 独立接口，默认关闭
```

群里先用 QQ 成员选择器 **@机器人**。只有平台实际推送普通群消息时，才支持直接喊 Nori。能收到提及事件不代表能读取全群消息或成员列表。机器人 OpenID 与个人 QQ 号分别处理。

## 1. 先做离线验证

使用带 systemd 的 Linux、系统级 Node.js 24 和 npm、Python 3.11+、Bash、Git、SQLite（Python 标准库），以及已安装的 [Codex CLI](https://developers.openai.com/codex/cli/)。命令示例使用 Debian 系的目录布局。请按发行版调整软件包名称。

```bash
git clone https://github.com/Xy9peng/qqbot-codex-bridge.git
cd qqbot-codex-bridge
node --version
bash check.sh
```

看到 `QQ access checks passed` 表示模拟鉴权、角色隔离和访客上下文测试通过。这一步不需要腾讯凭据，也不会发送消息。

## 2. 安装后台和聊天服务

在专用主机上审阅 [后台安装脚本](install.sh) 和 [QQ 安装脚本](qq-install.sh)。下面命令用 root 在仓库目录执行。确保 node 和 codex 安装在服务账号可访问的系统路径。服务启用了 ProtectHome，请勿引用个人主目录下的安装。

```bash
apt-get install -y python3-requests
install -d -m755 /opt/qbridge/qq/bin
ln -s "$(command -v codex)" /opt/qbridge/codex
ln -s "$(command -v node)" /opt/qbridge/qq/bin/node
bash install.sh
runuser -u qbotagent -- /opt/qbridge/codex login
runuser -u qbotagent -- /opt/qbridge/codex login status
install -m644 package.json /opt/qbridge/qq/
npm install --prefix /opt/qbridge/qq --ignore-scripts --omit=dev
bash qq-install.sh
```

首次安装会创建 `qbotagent`，并开启定时检查。无图形界面时按 `codex login --help` 选择当前版本支持的登录方式。示例依赖该账号的 `/var/lib/qbotagent/.codex/auth.json`，使用其他凭据存储时先调整安装与任务检查。聊天和任务共用一把推理锁。不要把个人账号凭据分发给群成员。

## 3. 设置机器人并绑定主人

1. 在 [QQ 开放平台](https://q.qq.com/) 创建机器人，按应用实际权限启用好友或群聊使用范围，选择 WebSocket。若启用 IP 白名单，请检查服务器实际出口。
2. 在可信终端以 root 执行 `python3 /opt/qbridge/qq/qq-config.py`，按提示输入 AppID 和 AppSecret。密钥输入不回显。验证成功后会重启机器人，并生成一次性绑定码。
3. 用自己的 QQ 在 15 分钟内将该码**单独私聊**机器人，收到绑定成功后发送「帮助」。绑定码能决定初始主人，切勿发到群里。未完成前仅允许本人接触机器人。
4. 私聊「绑定群身份」，按提示在目标群真实 @ 机器人并发送关联口令，再回私聊核对。每个群分别绑定。

Windows 可选用 `pwsh -STA -File ./qq-setup.ps1 -SshHost qq-server`。将 `qq-server` 替换为已校验主机指纹且可执行配置程序的 SSH 别名。两个入口选择其一即可。

## 4. 验证与使用

| 发送位置 | 示例 | 预期 |
| --- | --- | --- |
| 群聊 | @机器人 时间 | 北京时间 |
| 群聊 | @机器人 计算 17×23 | 391 |
| 主人私聊 | 清空对话 | 清除最近四轮临时上下文 |
| 主人私聊 | 模型 default low | 恢复 CLI 默认模型并使用低推理强度 |
| 主人私聊 | 每天 2030-01-01 09:00 @health | 登记每日健康检查，实际使用请换成未来时间 |
| 主人私聊 | 任务 / 结果 / 查看 运行号 / 取消 任务号 | 每次发送其中一条 |
| 已绑定群 | @机器人 我的权限 | 查看本人角色 |

- 主人可用「模型 模型名 low」配置自己有权使用的模型。时间使用 UTC+8。立即聊天走套接字，「提问 内容」进入任务队列。
- 主人在群里发「@机器人 授权 @成员 7天」「@机器人 管理员 @成员」或「@机器人 撤销 @成员」会实际变更本群权限。只使用结构化成员标记或确认过的完整标识。平台不给出目标标识时，不能凭昵称授权。私聊和各群的角色分开管理。
- 管理员仅管理自己的健康检查和备忘。群发起的敏感结果只发到已验证私聊。查询群名单受应用权限限制，接口被拒绝时可查「已识别名单」，结果可能不完整。

## 可选功能

**访客对话**　先看 [guest.example.json](guest.example.json)。在服务器外部配置目录创建 `/etc/qbridge-qq/guest.json`，属主 root、属组 qbotagent、权限 0640。使用自己的 HTTPS Chat Completions 兼容接口，填入地址、单独的密钥和模型名，确认费用与隐私后才设为启用。重启 `qbridge-qq`。每个访客按群与私聊分别保留最近 1024 个字符的历史，重启清空。

**Gmail 结果通知**　先确认允许通过邮件发送任务正文。以 root 将收件人写入 `/etc/qbridge/recipient`，执行 `bash /opt/qbridge/gmail.sh`，在隐藏输入中填写 Google 应用专用密码。发件人和收件人相同。启用后会处理历史积压，失败会重试。无需邮件时使用 `systemctl disable --now qbridge-mail.timer`。

## 维护和排查

```bash
systemctl status qbridge-qq qbridge-chat.socket
systemctl list-timers qbridge.timer qbridge-mail.timer
journalctl -u qbridge-qq -n 30 --no-pager
```

- 没有 `QQ_READY` 时检查应用凭据、接入方式、网络及权限。私聊正常但群聊无响应时，先确认机器人已加入目标群并使用真实 @。
- 查看 [安全与数据说明](SECURITY.md)。配置放在 `/etc/qbridge-qq` 和 `/etc/qbridge`，身份与任务库放在 `/var/lib/qbotagent`。迁移前停服务、备份私有状态，防止两台机器同时响应。
- 停用时先执行 `systemctl disable --now qbridge-qq qbridge-chat.socket qbridge.timer qbridge-mail.timer`，再核对正在执行的任务。停用不会删除数据库或撤销已签发凭据。
