# Nori API 版 · 官方 QQBot · WebSocket

本目录可独立部署，沿用根目录的 [MITNC-1.0 许可](../LICENSE)。根目录旧版维持原安装方法。两个仓库的 API 示例使用同一套路径，同一台新主机只安装其中一个。不要在已有实例上直接覆盖，也不要用两个进程同时消费同一账号的消息。

## 先试这几句

| 直接发送的例子 | 预期行为 |
| --- | --- |
| 搜图 蒂法 | 按作品和角色检索，核对画面，尽量随图给出来源 |
| 再来一张 | 在刚才的点图会话内沿用条件，优先没有发过的作品 |
| 《明日方舟：终末地》立绘 | 优先查立绘，必要时通过公开资料核对外文名 |
| 找张成年模特穿风衣的照片 | 分开核对来源、服装与画面，没有匹配时说明原因 |
| 找张卢浮宫馆藏维纳斯雕像的资料图 | 支持的馆藏主题返回馆方资料链接 |
| 当前人设、温柔度调到 7、配置帮助 | 主人或管理员在私聊中查看和调整参数，部分设置限主人 |
| 模型列表、推理强度 低 | 在有权限的群里单独 @ 机器人后操作 |

点图只对主人和管理员开放。群里请用 QQ 选择器直接 @ 机器人，不要混入其他提及、引用或附件。普通点图仅检索非性化插画和正常穿搭实拍。只输入公开作品名、角色名或服饰条件，勿附账号、网址或私人资料。不得用作未经许可的批量转载。插画适配代码的归属见[第三方许可](NORI-ART-LICENSES.md)。

## 群猜图与消息归属

在群里直接 @ Nori 发「你画我猜 动物 简单」。省略主题时可参考该群最近两分钟的分类标签。每轮调用一次文本模型，只传入分类、难度、随机数和最近题名，请它现场设计词语与几何笔画。服务只解析有界折线和椭圆，在内存生成 400×400 的 PNG。没有固定题库、图片模板或失败回退图。结构检查不能保证每幅图都易懂。猜图使用现有文本 API，会产生文本费用，即使独立图片生成已关闭。

也可以直接对 Nori 说「咱们一起玩你画我猜吧，你来出题」。否定、询问玩法或回顾以往游戏不会开局。开局后两分钟内，发起人可以说「主题水果，简单」调整下一题。发「图呢？」可询问进度。约 3 秒仍在等出题或发图结果时，入口会尝试提示一次，提示本身不代表图片已经送达。

图片得到 QQ 的有效受理回执后开始 90 秒计时。群成员可直接回答或发「抢答 答案」，以服务最先核对成功的一人为准。平台若只推送 @ 事件，请 @ 机器人再抢答。发「猜图积分」「下一题」「结束猜图」可查个人分数、开下一轮或由发起人及管理员结束。各群状态独立，最近 16 轮用于避重。最多 128 个房间，每群最多保留 256 人的分数。空闲一小时或重启后失效。每群至少间隔 20 秒，全局同时出题最多 2 次，每日最多 60 次，每次 24 秒网络超时、最多输出 1200 token。

官方群仅沿用原有聊天权限。已关联主人的群内普通对话最多在 600 毫秒内合并 6 条连续文字。其他发送者、提及他人、引用和命令不并入这条消息。私聊与群聊分开。

已关联主人可回看自己的普通文字，其他人仅能回顾自己的游戏请求。直接发「回看最近十条消息并回答我」。在本群最近 10 分钟的有限记录里最多检查 20 项，从中选取本人最近 4 条、每条不超过 300 字的合格文字。仅限入口实际接收的消息，不读取完整群历史，不含私聊。回看不会重放命令、发图或调用搜索，普通问题会另行调用文本模型。发送「清空对话」可清除自己的回看记录。

未单独设置模型时，普通对话沿用低推理强度，部分长文或较复杂的问题会使用中等强度。已保存的选择优先。测试只用模拟回执和本地计时，真实等待还取决于排队、网络和模型。

模型会检查本轮搜索工具是否完成，并过滤部分没有回执的操作声明。仍可能出现不准确回答，涉及最新信息时请核对原始来源。

## 生图与消费保护

单独发送「请用水彩风画一张横版山景」可请求新作品。此功能仅供主人及有效管理员使用，默认关闭。价格、用时等咨询不提交生图。「换一张」只沿用短时搜图条件，不会重复购买生成。描述审核通过后每次只请求一张 JPEG，按要求选择横向、竖向或方形。图片在隔离进程解码压缩，再经视觉审核，确认合格才交给 QQ。生成结果会标明 AI 来源。超时或发送失败不自动重新生成，已发生的上游费用不一定退还。

开启前请取得预算授权，并核对项目是否支持文本审核、图片生成和视觉核验。先在服务商处设置消费控制，再在模型环境文件中配置型号、计价和以下两种模式之一。仓库示例保持关闭。

| 选项 | 约束 |
| --- | --- |
| `NORI_IMAGE_MODEL` | 默认 `off`，只允许显式选择 `gpt-image-2.5-flare` |
| `NORI_IMAGE_PRICE` | 经核对的标准价格标记 `flare-standard-5-8-30`，每百万文本输入、图片输入、图片输出 token 分别按 5、8、30 美元计算 |
| `NORI_IMAGE_NOTICE_USD` | 留空使用每日预算模式，填 `5` 使用累计提醒模式 |
| `NORI_IMAGE_DAILY_LIMIT` | 北京时间每日最多 1 至 20 次 |
| `NORI_IMAGE_DAILY_USD` | 每日生图预算，美元，最多四位小数 |
| `NORI_IMAGE_RESERVE_USD` | 单次预留金额，大于零且不超过日预算 |

**每日预算模式**需要校准余额并填写上表最后三项。按已知费用和单次预留检查，最后一单可能超过预留。账本缺明细、校准过期或余额不足时暂停。

**累计提醒模式**需要明确设置 `NORI_IMAGE_NOTICE_USD=5` 并将最后三项留空。此模式没有本地每日金额或张数上限，不按估算余额拦截。每累计满 5 美元，网关依次向唯一主人私聊提醒，绝不在群里补发。官方版只发给配置并与本地记录一致的主人 OpenID。请先确认平台允许主动 C2C 私信。金额只计更新后本项目已取得有效计费明细的生图，包含已计费但未投递的作品，也包括每日预算模式下的生图。累计不会因跨日、重启或余额校准清零。缺明细的费用单独计次，实际金额以服务商账单为准。

网关约每 30 秒检查一次，繁忙时可能推迟。明确拒绝后至少等 5 分钟再试该档。超时、空回执或重启时存在待确认记录，会保留该档并暂停后续提醒，须先核对私聊和本地账本。提醒延迟或失败不会自动停止收费。

两种模式均限制生图并发 1 次，同一群或私聊每分钟 1 次。待处理请求或账本记录的额度用尽会阻止新订单。审核、搜索和聊天另行计费。管理员可从模型服务的本机管理入口运行 `nori_model.py image_health` 检查配置字段，结果不能证明上游权限、额度或网络可用。

主人或有效管理员私聊「API余额」或「今日用量」可查看本项目估算。群内不展示金额。群内管理员需要通过原有双向绑定核验私聊身份，过期或撤权后不能查询。仅主人在官方私聊输入「校准额度 剩余美元 YYYY-MM-DD」更新账本。

## 每次检索如何选图

- 「再来一张」可在十分钟内沿用同一会话的短查询条件，每次重新请求图源。指定角色时按最新顺序查 Pixiv 安全模式，最多三页。立绘及部分已知译名可分别另查一页。查不到匹配项时可转网页搜索，依据本轮已完成的搜索和引用核对中英日别名，再用核实的别名查至多两页。别名与原始要求一同送去核图。
- 网页候选只接受能与本轮来源对应的公开 X 原帖、Pixiv 作品或 Wikimedia Commons 插画文件页。另核对作者与帖号或作品 ID 与首图地址。Commons 仅允许许可明确为公有领域或 CC0，复核文件名、大小、类型和下载域。穿搭实拍要求同一条结果附 X 原帖和独立的拍摄时成年依据。引用对应只能证明检索记录一致，来源可信度和画面匹配仍依赖模型判断。
- 人物、服装或画质不符可以继续核对其他候选。没有合格图、来源故障和审核未通过分别说明。明确拒绝、年龄或合意存疑会停止本轮检索，不自动重试或换源。
- 群内共享近期作品记录，私聊按会话隔离。仅存最近 256 条作品 ID 和处理后 JPEG 的 SHA-256 及可用时的灰度梯度指纹，不缓存检索图片。近似指纹会拦截部分转码副本，仍可能误判或漏判。在途标识最多预留四分钟。官方 SDK 返回有效的 `message.id` 后才登记。回执丢失、超时或未受理时不记为已发。图片和文字分别判断。图片已受理后，来源文字发送失败不会撤销登记。发送失败提示不算图片受理。受理不保证收件人可见。
- 下方回归使用合成事件、模拟模型和图源响应，验证协议及回执。测试不会给真实 QQ 发消息，也不能证明部署环境的网络、账号权限或上游服务可用。请一起更新本目录的入口和模型服务。

模型服务最多同时处理 4 个本地请求。官方网关在同一会话处理期间会提示稍后再试，其他会话可并行。

## 数据与费用

- 使用独立的 OpenAI 项目密钥。默认模型 `gpt-5.4-mini`，可用模型和推理强度取决于项目权限。搜索、识图和核图可能额外计费。模型列表与估价表是静态配置，余额是本地估算，不能作为扣费上限。请自行设置并监控服务商预算。
- 聊天内容、相关图片和检索条件可能发给模型或公开搜索服务，部署前应告知参与者并获得同意。文本会话与短时图片上下文按发送者和会话分开，普通上下文预算约 5K token。重启会丢失内存上下文。数据库会保留授权、偏好、用量与去重记录。私聊改人设可能影响所有群。群内不披露用量金额。
- 不含登录态、实际账号、令牌、固定图库或收藏。默认人设在 [NORI-PERSONA.md](NORI-PERSONA.md)。只在部署目录放入自行获得授权的素材，别把本机数据加入 Git。另见[隐私说明](../SECURITY.md)。

## 在新主机安装

以 Debian 12 系列、systemd、Python 3.11 及以上为例。命令在本目录执行。请先备好 Node.js 24 或更高版本和 npm，确认 `/usr/bin/node` 可用。

```bash
sudo apt-get install python3-venv python3-gi gir1.2-gdkpixbuf-2.0 python3-cairo fonts-noto-cjk
sudo groupadd --system nori-api-link
sudo useradd --system --no-create-home --gid nori-api-link --shell /usr/sbin/nologin noriapi
sudo useradd --system --no-create-home --user-group --shell /usr/sbin/nologin noribot
sudo install -d -m 0755 /opt/nori-api /etc/nori-api
sudo install -m 0644 nori_*.py nori_web.mjs NORI-PERSONA.md /opt/nori-api/
sudo python3 -m venv /opt/nori-api/.venv
sudo /opt/nori-api/.venv/bin/python -m pip install -r requirements.txt
sudo install -m 0600 openai.env.example /etc/nori-api/openai.env
sudoedit /etc/nori-api/openai.env
```

在 `OPENAI_API_KEY=` 后填写项目密钥。模型服务通过 Linux 本地套接字校验入口进程的用户和 systemd 单元名称，别改名直接运行。首次使用普通用户上下文时 tiktoken 需要下载编码表。以下命令在部署前预热缓存，再运行测试。

```bash
sudo install -d -o noriapi -g nori-api-link -m 0700 /var/lib/nori-api-model
sudo -u noriapi env TIKTOKEN_CACHE_DIR=/var/lib/nori-api-model/cache /opt/nori-api/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
/opt/nori-api/.venv/bin/python -B -m unittest discover
```

## 配置官方 QQBot 入口

在 QQ 开放平台使用 WebSocket。`appId` 和 `appSecret` 只填入部署主机，不要在 QQ 发送。先留空 `ownerOpenId`，启动后用主人账号私聊「我的OpenID」。将自己收到的私聊标识写入此字段，重启入口。空值仅用于初始化，首次发言者不会自动获得权限。数据库已有主人时，配置不一致会中止启动。

```bash
node --no-warnings --test art.test.mjs gateway.test.mjs
sudo install -m 0644 *.mjs package.json /opt/nori-api/
sudo npm --prefix /opt/nori-api install --omit=dev --ignore-scripts --no-audit --no-fund
sudo install -d -m 0755 /etc/nori-api-bot
sudo install -o root -g noribot -m 0640 config.example.json /etc/nori-api-bot/config.json
sudoedit /etc/nori-api-bot/config.json
```

群与私聊身份需要通过「绑定群身份」关联。群里能否收到非 @ 消息、目标成员标识或完整名单取决于平台授权。缺少目标标识时不按昵称提权。保留主人看图、联网报告和私聊 CSV 整理，管理员可点图与配置人设，普通账号保留基础指令。文字搜图与图片投递的单元测试使用模拟对象。

## 启动与验证

```bash
sudo install -m 0644 nori-api-model.service nori-api-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nori-api-model.service nori-api-bot.service
sudo systemctl status nori-api-model.service nori-api-bot.service --no-pager
```

先验证「我的权限」，再试上面的点图用例。配置变更后使用 `sudo systemctl restart nori-api-bot.service`。模型密钥或基础人设更新后重启 `nori-api-model.service`。日志只做故障排查，请勿公开原始日志。

可选的战备页面截图依赖 `/usr/bin/node` 和 `/usr/bin/chromium`，使用独立的 systemd 套接字，资源紧张可不启用。浏览器沙箱不可用时保留文字回退。

```bash
sudo install -m 0644 nori-api-web.socket nori-api-web@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nori-api-web.socket
```
