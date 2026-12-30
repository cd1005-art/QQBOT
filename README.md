# QQBOT — QQ 官方机器人群管理控制台

<p align="center">
  <a href="https://qm.qq.com/cgi-bin/qm/qr?k=&jump_from=webapi&group_code=556269215">
    <img src="https://img.shields.io/badge/QQ%E7%BE%A4-556269215-12B7F5?style=for-the-badge&logo=tencentqq&logoColor=white" alt="QQ群 556269215"></a>
  <a href="https://github.com/cd1005-art/QQBOT/releases/latest">
    <img src="https://img.shields.io/github/v/release/cd1005-art/QQBOT?style=for-the-badge" alt="Release"></a>
  <a href="https://github.com/cd1005-art/QQBOT/stargazers">
    <img src="https://img.shields.io/github/stars/cd1005-art/QQBOT?style=for-the-badge&logo=github" alt="Stars"></a>
</p>

用 QQ 开放平台的官方能力，把群管理做成一个可自托管的控制台：**收事件、存证据、执行处置、留全痕**。
不接第三方协议端，不模拟客户端。可选接入大模型：看图、对话、文生图，全部按需开关。

```
QQ 平台 --HTTPS POST--> https://你的域名/qqbot/webhook
                              │  nginx（443，TLS）
                              ▼
                     127.0.0.1:18900  webhook 接收端（验签 + 异步落库）
                     127.0.0.1:18901  面板 API
                              │
                              ▼
                     SQLite（群 / 成员 / 消息 / 审计 / 原始事件）
```

面板静态资源由 nginx 直接读站点目录，只有 `/panel/api/` 反代到 Python。

## 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| Docker 方式 | Docker 20.10+（含 compose v2） | **推荐**，不需要装 Python |
| 源码方式 | **Python 3.9 及以上** | 3.6/3.7/3.8 不支持；CentOS 7 自带 3.6，需另装 |
| 系统 | Linux（x86_64）/ macOS | Windows 建议走 Docker 或 WSL |
| 数据库 | 不需要 | SQLite 内嵌，数据就是 `data/qqbot.db` 一个文件 |
| 内存 | 256 MB 起 | 开启对话/审核/生图建议 512 MB 以上 |
| 出网 | 443 可达 QQ 开放平台 | 用模型时另需访问对应 API |

> Docker 方式不依赖宿主机 Python 版本，CentOS 7 这类老系统优先用它。

## 界面

![控制台总览](docs/shots/panel.png)

<p align="center">
  <img src="docs/shots/landing.png" width="49%" alt="落地页">
  <img src="docs/shots/docs.png" width="49%" alt="文档页">
</p>


## 能力

| 能力 | 状态 |
|---|---|
| 全量群消息接收（含非 @ 消息） | 可用 |
| 撤回消息（2 分钟窗口） | 可用 |
| 成员禁言 / 解禁 / 全员禁言 | 可用 |
| 发送消息 / @全体成员（官方标签 + 每日配额） | 可用 |
| 入群申请列表 / 审批（页面人工通过·拒绝，带申请理由与风险提示） | 可用 |
| 入群申请群内按钮审批（群内发「同意 / 拒绝」按钮通知，官方「仅管理员可操作」权限 + 服务端角色校验，点击即审批并 @回执，24 小时有效） | 可用（群管理→策略开关） |
| 群级策略：刷屏/复读检测、图片审核覆盖、进退群播报、入群申请自动审批（低风险直通 / 风险转人工） | 可用（面板群管理→策略） |
| 定时自动解禁（禁言到期由调度器解除，重启恢复） | 可用 |
| 处置误判标记与回滚（含禁言的处置回滚会解禁） | 可用 |
| 官方指令面板 / 单聊自定义菜单（QQ 原生输入框 / 面板） | 可用（面板侧边栏「指令面板」） |
| 插件化事件管线（`plugins/*.py`，声明式权限 + 受控 ctx） | 可用，默认关闭（`[plugins] enabled = true`） |
| 移出成员（成员页与平台成员列表均可操作，走官方批量移除接口） | 可用（2026-12 实测；需机器人有「移除成员」权限，面板成员页与验证超时自动移出均已验证） |
| 群信息 / 机器人群内状态（含 `admin_permissions` 权限回显） | 可用（2026-12 实测） |
| 群公告列表（公告 + 入群须知，游标分页） | 可用（2026-12 实测） |
| 权限 / 状态变更事件（管理员权限 / 角色 / 主动消息 / 消息范围） | 已接入 |
| 入群自动审批策略（白名单增删 / 启停 / 手动全量扫描） | 可用（2026-12 实测） |
| 群黑名单增删（面板操作 / CLI `blacklist-op`） | 已接入（写接口同受平台白名单约束） |
| 群成员列表 / 群黑名单查询 | 已接入，实测返回 11253（需平台内邀）；未获权限时面板成员列表降级为本地活跃成员 |
| 入群验证（数字验证码 / 算式加减法 / 按钮验证，@新成员、仅本人通过、答错次数上限、到期前倒计时提醒、超时或答错用尽移出、按钮失败自动降级数字） | 可用（群管理→策略） |
| 群级策略：刷屏/复读、图片审核覆盖、进退群播报、入群审批（含群内按钮审批通知）、入群验证、文本广告审核覆盖 | 可用（群管理→策略，可一键复制到其他群） |
| 图片审核广告/引流识别（二维码/小程序码、群号、QQ号、微信号、加群链接、网址） | 已内置增强（提示词自动附加） |
| 文本广告 AI 审核（预筛 + 对话模型判定，按群策略撤回/禁言/仅审计） | 可用，默认关闭（规则页启用） |
| 消息链接只读抓取（标题/摘要交模型判断钓鱼/诈骗/色情；内网/回环拦截、重定向逐跳校验、体积超时限制） | 可用，跟随文本广告审核（规则页可开关/设超时） |
| 整窗批量 AI 审核（每 60 秒汇总窗口内新消息一次送模型，批量撤回/禁言，落 2 分钟撤回窗口内；已处置消息自动跳过） | 可用，默认关闭（规则页启用，复用对话模型） |
| 待复核队列（图片「只提示」告警 + 消息人工标记待审 + 群内成员举报）与全部告警 | 可用（侧边栏「待复核」） |
| 群内成员举报：引用消息或用 @ 发送 `/举报 原因`，进入待复核并回执编号（去重、不能举报自己、10 秒防刷） | 可用（复用待复核队列） |
| 违禁词词库：把脏话 / 广告词批量粘进「规则」页词库（单次最多 2000 条，去重忽略大小写），命中即按词库统一动作处置（撤回 / 禁言 / 撤回+禁言 / 警告 / 撤回+警告），可设禁言分钟与适用成员 | 可用（规则→违禁词词库） |
| 处罚申诉：被处置成员在群里 @机器人 发送「/申诉 理由」，进入待复核「申诉」页签；管理员通过即自动撤销处罚（禁言解禁 / 移出黑名单 / 撤回类标记误判），驳回需填理由，审批结果在群内 @ 当事人回执 | **预览（默认关闭）**：平台解禁只能按「群 + 成员」，无法只解某一条，自动解禁还会提前解除后续人工禁言；在成员级锁与唯一禁言模型完成前不对外开放 |
| 群内签到打卡：群友发送「签到」「打卡」完成每日签到（连续签到积分递增、当日重复不重复计分），数据看板展示统计与排行 | 可用（群管理→数据） |
| 不活跃成员清理：按本地成员最近发言时间筛选超过 N 天未活跃的成员，预览勾选后经官方批量接口移出（白名单自动跳过，每批 20 人，执行时复核活跃时间） | 可用（群管理→成员） |
| 成员画像（发言/禁言/警告记录/最近消息/最近处置）、群配额面板（@全体与主动消息） | 可用 |
| 图片归档浏览（缩略图、来源、尺寸、时间、复制链接） | 可用（侧边栏「图片归档」） |
| 规则按成员角色生效（全部 / 仅普通成员 / 仅管理员） | 可用 |
| 规则按时段生效（全天 / 仅指定时段，支持跨零点与常用时区；配置写错按全天处理并报错，不会静默停摆） | 可用（规则页） |
| 规则「试一试」：填文本、选身份，一次看清所有启用规则谁会命中、会做什么、没命中的原因；与线上引擎同源，只读不执行 | 可用（规则页） |
| 多群批量操作（策略复制 / 批量开关自动处置 / 批量发送带配额提示） | 可用 |
| 数据维护（在线备份下载、保留天数自动清理、手动清理预览/执行） | 可用（设置页） |
| 多机器人实例（`[[bots]]` 配置 + 面板只读实例总览） | 可用 |
| 深色 / 浅色主题切换（控制台与初始化引导） | 可用 |
| 浏览器级回归（无头 Chrome + CDP，13 页断言） | `tests/panel_browser.py` |
| Web 控制台（总览 / 群管理 / 待复核 / 图片归档 / 共享名单 / 审批策略 / 指令面板 / 规则 / 定时 / 对话 / 事件 / 审计 / 设置，共 13 页） | 可用 |
| 关键词自动处置（撤回 / 禁言 / 撤回+禁言 / 关键词回复 / 撤回+回复 / 警告 / 撤回+警告） | 可用 |
| 警告（warn）与阶梯处罚：规则警告累计，窗口内达到阈值自动禁言 / 移出，理由存档，成员画像可查警告记录 | 可用（群管理→策略） |
| 定时任务（cron，多群，执行历史） | 可用 |
| 群级自动处置开关 | 可用 |
| 大模型群聊对话（任意 OpenAI 兼容接口） | 可用，需自填 key |
| 回复时 @ 提问者（markdown 消息） | 可用，开关控制 |
| 群图片识别与违规审核（撤回 / 禁言） | 可用，需视觉模型 |
| 网络找图发群（来张二次元图片） | 可用，图源 360 |
| 文生图（画一张…） | 可用，需另配生图模型 |
| 图片归档到图床（审核/识别/生图/找图） | 可用，默认开启 |

> 图片审核提示词会额外附加广告/引流识别要求（二维码/小程序码、群号、QQ号、微信号、加群链接、网址等）；规则页「文本广告 AI 审核」面板对可疑文本（预筛命中广告特征词/链接/长数字）交对话模型判定，并按群策略撤回/禁言；消息含链接时会只读抓取标题/摘要一起交给模型判断钓鱼、诈骗、色情等风险（SSRF 防护、体积/超时限制）。 另有「整窗批量 AI 审核」面板：按间隔把窗口内全部新消息打包一次判定并批量处置（默认 60 秒/回看 90 秒；与实时审核互补，已有处置的消息跳过）。

## 快速开始

### 一键安装（推荐）

```bash
wget https://github.com/cd1005-art/QQBOT/releases/latest/download/qqbot.tar.gz
tar -xzf qqbot.tar.gz -C qqbot && cd qqbot
sudo bash install.sh
```

脚本会完成：检查 Python 3.9+ → 建 venv → 装依赖 → 生成 `config.toml` → 注册并启动 systemd 服务。

常用参数：

```bash
bash install.sh --check                 # 只体检，不改任何文件
bash install.sh --dir ~/qqbot           # 装到自定义目录
bash install.sh --no-service            # 只准备环境，不装服务
bash install.sh --pip-index https://mirrors.aliyun.com/pypi/simple/   # 国内加速
bash install.sh --upgrade               # 升级：自动备份，失败自动回滚
bash install.sh --restore <备份目录>     # 回滚；目录可省略，会从备份路径推断
bash install.sh --service-name qqbot2   # 同机多实例时给服务改名
```

升级前会自动把当前代码、`config.toml`、`data/qqbot.db` 打包到 `<安装目录>/.backup/<时间戳>/`，
依赖安装失败或启动后健康检查不通过，会自动回滚并重启旧版本；只保留最近 5 份备份。

升级时重跑同一条命令即可，`config.toml` 与 `data/` 不会被覆盖。

### 手动安装

```bash
git clone https://github.com/cd1005-art/QQBOT.git
cd QQBOT
python -m pip install -r requirements.txt
cp config.example.toml config.toml   # 填 app_id / app_secret / panel.password
python tests/smoke.py                # 离线自检
python -m qqbot check                # 本地模拟平台校验与事件推送
python -m qqbot serve                # 同时启动 webhook(18900) 与面板(18901)
python tests/panel_frontend.py          # 前端静态契约：改完 web/panel 的 JS 先跑它
python tests/panel_frontend.py --live   # 部署后线上只读冒烟：登录 + 只读接口 + 静态缓存头
python tests/panel_browser.py           # 浏览器级回归：无头 Chrome 登录 + 13 页断言 + 控制台错误检查
```

打开 `http://127.0.0.1:18901/panel/`。若 `app_id` / `app_secret` / 面板密码任一为空，会直接进入**初始化引导**：

1. 在服务端启动日志中查看**一次性初始化令牌**（同时以 `0600` 权限落盘 `data/panel_setup_token.txt`），填入引导页；
2. 填写 AppID、AppSecret、面板密码并保存，程序写入 `config.toml` 后自动热启动验签器、Webhook 回调与后台服务，无需重启进程。若自动启动失败，页面会提示「配置已保存，请重启服务后生效」；
3. 令牌使用一次即作废，引导文件同时删除。

初始化完成后再调 `/panel/api/setup` 一律返回 403，防止远程改写凭证。

## 宝塔面板部署

宝塔用户有两种方式，区别只在**后端怎么常驻**。

### 方式 A：Docker（推荐，镜像已发布）

**一次搞定，不用下载任何文件。**

1. 建目录（数据就放这里，容器删了也不丢）

   ```bash
   mkdir -p /opt/qqbot/config /opt/qqbot/data
   ```

2. 宝塔「Docker → 容器编排 → 添加容器编排」→ 名称填 `qqbot` → 来源选「编辑」→
   把下面整段粘进 **compose 内容**框 → 确定：

   ```yaml
   services:
     qqbot:
       image: ghcr.io/cd1005-art/qqbot:latest
       container_name: qqbot
       restart: unless-stopped
       environment:
         TZ: Asia/Shanghai
         QQBOT_BIND: 0.0.0.0
         QQBOT_CONFIG: /app/config/config.toml
       ports:
         - "127.0.0.1:18900:18900"
         - "127.0.0.1:18901:18901"
       volumes:
         - /opt/qqbot/config:/app/config
         - /opt/qqbot/data:/app/data
       healthcheck:
         test: ["CMD", "python", "-c", "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:18900/qqbot/webhook',timeout=3).status==200 else 1)"]
         interval: 30s
         timeout: 5s
         retries: 3
         start_period: 10s
   ```

   不要粘贴 `docker run ...` 命令，那个是 shell 命令，compose 解析不了。

3. 站点 nginx 加两条反代（站点设置 → 配置文件，加到 `server {}` 内）

   ```nginx
   location ^~ /qqbot/webhook {
       proxy_pass http://127.0.0.1:18900;
       proxy_set_header Host $host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }

   location ^~ /panel/api/ {
       proxy_pass http://127.0.0.1:18901;
       proxy_set_header Host $host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }
   ```

4. 验证

   ```bash
   curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18901/panel/   # 200
   curl -s -o /dev/null -w "%{http_code}\n" https://你的域名/panel/          # 200
   ```

**数据在哪**：全部在宿主机 `/opt/qqbot/data/qqbot.db` 一个文件里，容器内 `/app/data` 是它的挂载点。
备份就是拷这个文件；升级、删容器都不影响它。

**怎么更新**：镜像用的是 `latest`，有新版本时执行

```bash
docker compose pull && docker compose up -d
```

宝塔容器编排页面也可以点「重新部署」。想固定版本就把 `latest` 换成具体 tag（如 `v1.1.0`）。

### 方式 B：进程守护管理器（不用 Docker）

前提：**Python 3.9 及以上**。CentOS 7 自带 3.6，需先用宝塔「Python 项目管理器」装一个新版本。

1. 代码放到站点目录，建虚拟环境

   ```bash
   cd /www/wwwroot/你的站点
   python3.9 -m venv venv
   ./venv/bin/pip install -r requirements.txt
   ```

2. 宝塔「软件商店 → 进程守护管理器 → 添加守护进程」

   | 项 | 值 |
   |---|---|
   | 名称 | qqbot |
   | 启动用户 | root |
   | 运行目录 | `/www/wwwroot/你的站点` |
   | 启动命令 | `/www/wwwroot/你的站点/venv/bin/python -m qqbot serve` |

   环境变量可留空；如需指定配置路径，加 `QQBOT_CONFIG=/www/wwwroot/你的站点/config.toml`。

3. nginx 反代同上。

> 注意：后端代码放在网站根目录时，务必加拒绝规则，否则 `config.py`、`data/qqbot.db` 可被直接下载：
>
> ```nginx
> location ^~ /qqbot/ { deny all; }   # 放在 webhook 反代之后
> location ~* \.(py|toml|db)$ { deny all; }
> ```
>
> 这也是推荐用 Docker 的原因——容器里跑，源码不进网站目录。

## 主体类型与权限差异

QQ 开放平台把开发者分为个人主体与企业主体，两者在**使用范围**上差异明显，功能代码本身不需要改。

| 能力 | 个人主体 | 企业主体 | 说明 |
|---|---|---|---|
| 群聊消息接收（全量） | ✅ 仅限自己是群主/管理员的群 | ✅ | 个人主体不能公开被添加，只能由创建者手动加入自己管理的群 |
| 公开使用（可被搜索/他人添加） | ❌ | ✅ | 官方 FAQ：企业主体已开放公开使用，个人暂不支持 |
| 单聊（私聊） | ⚠️ 仅「开发体验用户」 | ✅ 任意用户 | 个人主体需在管理端「开发设置」里逐个添加体验用户号码 |
| 撤回 / 禁言 / 全员禁言 / @全体 | ✅ | ✅ | 与主体无关，取决于机器人是否为该群管理员 |
| 主动消息频控 | 身份证认证 10 qps；未认证 5 qps + 30 qpm | 10 qps | 被动回复：单聊 60 分钟内最多 4 次 |
| 机器人创建名额 | 5 个 | 10 个（同主体累计 50） | |
| 成员管理（移出成员 / 踢人） | ✅ | ✅ | 官方批量移除接口，需机器人为该群管理员且有「移出成员」权限；2026-12 实测可用（面板移出与入群验证超时移出均已验证） |
| 群成员列表 / 群黑名单查询 | ⚠️ 白名单内测 | ⚠️ 白名单内测 | 实测返回 `11253`，需平台内邀；接口已接入，面板成员列表未获权限时降级为本地活跃成员 |

**对本项目的实际影响：**

1. 个人主体可以完整体验 QQBOT 的群管理能力——规则处置、图片审核、文生图、定时公告都可用。
2. 个人主体无法让别人把机器人拉进群，也不能对任意用户私聊，只适合自己群里用或做开发测试。
3. 想对外提供使用，必须企业主体。

来源：[QQ Bot 常见问题答疑](https://bot.qq.com/wiki/bot_FAQ)、[发送单聊消息](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)

## 多机器人实例（可选）

一个进程可以同时跑多台机器人，配置写在 `config.toml` 的 `[[bots]]` 数组里（不写则保持单机器人，行为不变）：

```toml
[[bots]]
key = "alpha"
name = "机器人A"
app_id = "102000001"
app_secret = "..."

[[bots]]
key = "beta"
name = "机器人B"
app_id = "102000002"
app_secret = "..."
panel_port = 18902
panel_password = "独立面板密码"
```

默认按 `key` 隔离：

| 项 | 默认值 |
|---|---|
| 数据库 | `<paths.db 所在目录>/bots/<key>/qqbot.db` |
| webhook 路径 | `<webhook.path>/<key>`（共享同一个监听端口，按路径路由） |
| 面板端口 | `[panel].port + 顺序号`（第一台 18901，第二台 18902 …） |
| 面板登录 | 独立 `panel_password`（未填则沿用全局），Cookie 名 `qqbot_sid_<key>` |

- 平台侧每台机器人的回调地址分别填 `https://你的域名/qqbot/webhook/alpha`、`.../beta`（nginx 现有 `location ^~ /qqbot/webhook` 已覆盖子路径）
- 每台面板都是独立端口，需要给新端口补一条 nginx 反代（或只让主机器人暴露面板）
- CLI 操作其他实例：`python -m qqbot --bot beta groups`（`serve` 不带 `--bot` 时启动全部）

## 平台侧配置

| 项 | 值 |
|---|---|
| 接入方式 | Webhook |
| 回调地址 | `https://你的域名/qqbot/webhook` |
| 接收事件 | 全部接收（代码只解析群事件，其余原样留档） |
| 群聊消息范围 | 手机 QQ 群设置里改为「获取群内全部消息」 |
| 主动发言 | 同上，打开「允许机器人主动在群聊内发言」 |
| 群内身份 | 机器人需设为群管理员 |

保存回调地址时平台会立刻发 `op=13` 校验，服务没起来就保存失败。

## Docker

**直接拉现成镜像（推荐）**

```bash
docker pull ghcr.io/cd1005-art/qqbot:latest

docker run -d --name qqbot \
  -p 127.0.0.1:18900:18900 -p 127.0.0.1:18901:18901 \
  -v ./config:/app/config -v ./data:/app/data \
  -e QQBOT_APP_ID=你的AppID \
  -e QQBOT_APP_SECRET=你的AppSecret \
  -e QQBOT_PANEL_PASSWORD=面板密码 \
  ghcr.io/cd1005-art/qqbot:latest
```

标签：`latest`、版本号（如 `v1.0.0`）、`sha-<短哈希>`。镜像为 linux/amd64，公开无需登录。

**本地构建**

```bash
docker compose up -d
```

等价的手写方式：

```bash
docker build -t qqbot:latest .
docker run -d --name qqbot \
  -p 127.0.0.1:18900:18900 -p 127.0.0.1:18901:18901 \
  -v ./config:/app/config -v ./data:/app/data \
  qqbot:latest
```

容器内监听 `0.0.0.0`（`QQBOT_BIND`），宿主机端口仍绑 `127.0.0.1`，对外统一由 nginx 进来。首次启动会自动从 `config.example.toml` 生成配置。

## 部署

> 维护者备注：GHCR 拉取偶发卡死时，可用 `python tools/deploy_docker.py --local-build`
> 上传当前仓库归档，在服务器上以现有镜像为底增量构建（内容 = 当前 HEAD），再重建容器与同步静态文件。


nginx 参考 `deploy/nginx-qqbot-webhook.conf`：

- `/qqbot/webhook` → `127.0.0.1:18900`
- `/panel/api/` → `127.0.0.1:18901`
- `/panel/` → 站点目录静态文件

> ⚠️ 静态文件由 nginx 直出，不在 Python 进程里。用 Docker 部署时，前端改动必须同步到站点目录
> （`/www/wwwroot/qqbot.oddpp.com/panel/`）。`tools/deploy_docker.py` 会在重建容器后自动同步并备份旧文件，
> `python tools/deploy_docker.py --check` 可查看静态一致性；只重建容器不同步静态，公网会停留在旧版面板。
>
> ⚠️ 宝塔站点默认给 `*.js / *.css` 加 `expires 12h`，会盖住面板的 `no-cache`，导致用户浏览器缓存旧模块。
> 部署脚本会自动写入 nginx 扩展配置（`extension/<域名>/qqbot-panel.conf`）把 `/panel/` 钉成 `no-cache`，
> 并在 `--check` 时探测响应头（显示 `缓存 no-cache, must-revalidate` 才正常）。
> 发版改前端时用 `python tools/bump_web_version.py <日期+序号>` 统一更新 `index.html` 与所有 ES module 导入的 `?v=`，
> 每次发版换一个新的资源版本号，避免新旧模块混用。

```bash
sudo cp deploy/qqbot.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now qqbot
journalctl -u qqbot -f
```

把 `deploy/` 里的路径、域名换成你自己的。

## 命令行

写操作需同时满足 `safety.dry_run = false` 且加 `--apply`。

```bash
python -m qqbot groups                          # 已知群
python -m qqbot members --group <g>             # 成员索引
python -m qqbot types                           # 事件类型统计
python -m qqbot events --limit 10               # 原始事件
python -m qqbot reindex                         # 重放原始事件回填索引
python -m qqbot audit                           # 操作审计

python -m qqbot recall  --group <g> --msg <id> | --last
python -m qqbot mute    --group <g> --member <m> --minutes 60
python -m qqbot unmute  --group <g> --member <m>
python -m qqbot mute-all --group <g> --on | --off
python -m qqbot joins   --group <g>
python -m qqbot approve --group <g> --member <m> --action approve|decline
python -m qqbot send    --group <g> --text "内容"
python -m qqbot at-all  --group <g> --text "内容"

# 2026-12 新能力（只读）
python -m qqbot announces    --group <g> --limit 10        # 群公告 + 入群须知
python -m qqbot plat-members --group <g>                  # 平台成员列表（白名单能力）
python -m qqbot blacklist    --group <g>                  # 群黑名单查询
python -m qqbot strategy                                  # 入群自动审批策略列表

# 2026-12 新能力（写操作，同样受 dry_run + --apply 约束）
python -m qqbot blacklist-op --group <g> --op add|del --member <m>
python -m qqbot strategy --action create --group <g> --remark "备注"
python -m qqbot strategy --action update --id st_xxx --on|--off
python -m qqbot strategy --action whitelist --id st_xxx --op add|del --user 123456
python -m qqbot strategy --action execute --id st_xxx     # 全量扫描，约 10 分钟
python -m qqbot strategy --action delete --id st_xxx
```

## 控制台

| 页面 | 内容 |
|---|---|
| 总览 | 状态条、6 张统计卡、快捷操作（入群申请 / 群公告 / 成员 / 消息 / 待复核 / 图片归档）、24 小时消息趋势、实时事件流（可自动刷新）、事件类型分布 |
| 群管理 | 群切换；顶栏「批量自动处置」「批量发送」可为多群统一开启/关闭规则自动处置；概览（群信息 / 管理员权限徽章 / 群备注标签 / 趋势 / 快捷操作与今日配额条：@全体剩余次数、主动消息今日已发）、成员（成员画像抽屉：发言次数 / 禁言状态 / 最近消息 / 最近处置 / 快捷操作；禁言解禁 / 移出成员 / 从平台拉取；不活跃成员清理：按 N 天未发言筛选 → 预览勾选 → 确认移出，白名单跳过）、消息（剩余撤回时间 + 逐条撤回 + 标记待审）、入群申请（通过/拒绝/风险提示）、策略（群级策略中心：刷屏/图片审核/文本广告审核/进退群播报/入群审批（人工 · 自动通过 · 群内按钮审批通知，可自定义通知文案）/入群验证（数字验证码 / 算式 / 按钮，验证消息 @ 新成员本人、仅本人通过，超时移出），可把已保存策略按项目复制到其他群）、公告、黑名单、处置记录 |
| 审批策略 | 入群自动审批策略列表、新建、启停、白名单增删、手动全量扫描、删除 |
| 待复核 | 「待复核」页签：图片审核「只提示」告警 + 群消息「标记待审」+ 群内成员 `/举报` 的人工队列，人工决定撤回 / 禁言 / 忽略；「全部告警」页签：查看全部图片审核告警、人工标记与举报（含自动处置与已复核项）；「申诉」页签：处罚申诉队列，通过即撤销处罚、驳回需填理由 |
| 图片归档 | 浏览 image_archive 归档图片（缩略图、来源、尺寸、大小、时间、复制链接） |
| 群管理·数据 | 发言榜（时间窗 1/7/30 天）、词云（高频词按频次缩放）、签到打卡统计与排行榜；群友发送「签到」/「打卡」参与，连续签到积分递增 |
| 共享名单 | 多群共享黑名单与白名单豁免：按群或全部群登记 member_openid；黑名单命中者入群申请自动拒绝、已在群内则进群即移出并跳过规则与欢迎；白名单命中者跳过入群验证、规则处置与入群审批 |
| 指令面板 | 场景切换（群聊/单聊/子频道/私信）、面板新建/编辑/删除/关联对象、单聊自定义菜单编辑 |
| 规则 | 新建/**编辑**/启停/删除，包含或正则匹配，撤回/禁言/两者/回复，按群与成员角色生效（全部 / 仅普通成员 / 仅管理员），命中测试 |

| 定时 | 5 段 cron，多群目标，下次执行预览，上次结果 |
| 事件 | 类型筛选、条数控制、原始 JSON 抽屉 |
| 审计 | 全量留痕，前端导出 CSV |
| 设置 | 凭证掩码、dry_run 开关、白名单、改面板密码、多机器人实例只读列表、数据维护（数据库大小 / 下载备份 / 保留天数自动清理 / 手动清理预览与执行）、运行信息 |

侧栏底部显示当前版本号，并提供深色 / 浅色主题切换（☾ / ☀），选择保存在浏览器 localStorage，首屏加载前应用、不闪烁。

### 面板安全（1.8.0 起持续加固，1.31.x 补全）

- **登录防爆破**：同一 IP 5 分钟内失败 5 次返回 429 并带 `Retry-After`，成功登录清零；IP 取 nginx 的 `X-Real-IP`，其次 `X-Forwarded-For` 最后一段，直连取 socket 对端，客户端伪造头无法绕过。
- **改密即失效**：会话签名密钥绑定 `app_secret + panel_password`，改面板密码后旧 Cookie 立即作废。
- **请求体上限** 2 MB（nginx 与 Python 侧双重限制），超限返回 413。
- **静态路径穿越** 用 `Path.is_relative_to` 判定，`/panel/../`、`%2e%2e` 等形式返回 404。
- **写接口 CSRF Token + 同源校验**（1.31.3 / 1.31.4）：登录后服务端下发与会话 Cookie 绑定的 `X-CSRF-Token`，所有写请求必须携带；同时按协议 + 主机 + 端口校验 `Origin` / `Referer`（反代场景读取 `X-Forwarded-Proto`），跨站浏览器请求直接拒绝。
- **初始化一次性令牌 + 原子锁**（1.31.4）：未初始化实例的 `/panel/api/setup` 必须携带启动日志里的随机令牌，令牌使用一次即作废并删除落盘文件；初始化写入全程互斥，防止被远程抢先接管。
- **初始化后自动热启动**（1.31.6 / 1.31.7 / 1.31.8）：保存配置后自动启动验签、回调与后台服务；启动失败按逆序回收已启动线程，不留下半激活状态。
- **大模型 / 视觉接口重试**：对 429、5xx、网络错误做最多 2 次指数退避（尊重 `Retry-After`，封顶 8s），4xx 不重试。
- **错误提示清洗**（1.31.9 / 1.31.10）：星标重测等界面提示会过滤 HTML 页面、异常类型前缀、HTTP 状态行与超长文本，原始错误只进浏览器控制台。

## 自动处置（规则）

命中即处置，规则表 5 秒缓存，改规则不用重启。处置在独立线程执行，不阻塞 Webhook 的 3 秒响应。

```
match_type = contains | regex
action     = recall | mute | recall_mute | reply | recall_reply
params     = {"minutes": 10, "reply": "命中后回复的文本"}
groups     = []                  # 空 = 全部群
```

- `reply` / `recall_reply` 走被动回复（带原 `msg_id`），受 60 分钟 / 5 次窗口限制（2026-11 起）
- 回复类规则优先于模型对话：同一条消息命中回复规则后，不再交给大模型，避免双重回复

- 同一 `(rule_id, message_id)` 只处置一次，平台重推不会重复禁言
- `dry_run = true` 时只记一条「未执行」的处置记录，不调接口
- 群详情页可单独关闭本群的自动处置
- 每次命中写 `disposals` 表，群管理 → 处置 可查

### 违禁词词库

词库是「规则的快车道」：几十上百个词一次粘进面板，命中任意一个就按词库统一动作处置，不必为每个词各建一条规则。

- 规则页「违禁词词库」面板批量导入：每行一个词，也支持逗号 / 顿号 / 分号分隔，单次最多 2000 条，重复词（忽略大小写）自动跳过
- 统一配置：总开关、命中动作（仅撤回 / 仅禁言 / 撤回+禁言 / 警告 / 撤回+警告）、禁言分钟、适用成员（全部 / 仅普通成员 / 仅管理员）
- 词条分类：脏话 / 广告 / 自定义；列表显示命中次数与最近命中时间，可单条停用或删除
- 同一条消息只处置第一个命中的词；群白名单、`auto_rules` 开关与 `dry_run` 对词库同样生效
- 不做变体与伪装检测（拆字 / 谐音 / 火星文）

## 定时任务

标准 5 段 cron：`分 时 日 月 周`

```
0 9 * * *       每天 09:00
*/30 * * * *    每 30 分钟
0 9 * * 1-5     工作日 09:00
```

调度线程每 20 秒扫一次到期任务；`dry_run = true` 时不发送，`last_result` 记为「dry_run 锁定，未发送」。执行结果同时写入审计。

## 对话（大模型）

可选能力，默认关闭。任意 OpenAI 兼容接口都能接：OpenAI、DeepSeek、Moonshot、通义、Ollama、one-api。

```toml
[llm]
enabled = false
base_url = "https://api.deepseek.com/v1"
api_key = ""
model = "deepseek-chat"
trigger = "at"          # at = 仅 @机器人；all = 所有消息（慎用）
keywords = []           # 命中即回，不需要 @
context_turns = 6       # 每群携带的上下文轮数
cooldown = 3            # 每群冷却秒数
daily_limit = 200       # 每群每天最多回复次数
```

- 回复走**被动消息**（带原 `msg_id`），落在平台 60 分钟 / 5 次窗口内（2026-11 起由 5 分钟放宽为 60 分钟）
- 每群独立冷却与日限额，`chat_usage` 表按天累计调用数与 token
- `chat_history` 保留最近对话，既做上下文也做留档，可在面板「对话」页查看
- 每条记录带 `model` 与 `kind`：对话 / 生图 / 找图，面板直接显示是哪个模型答的
- 群聊与私聊都会记录，`scene` 区分；私聊走 `/v2/users/{openid}/messages`，需平台开通私聊权限
- 消息正文入库前会清洗：`<@openid>` → `@昵称`，`<faceType=…>` → `[表情]`
- 面板内可直接改配置、点「发送测试」验证连通性，不用改文件重启
- **管理员自然语言群管**（`[llm] tools_enabled`，默认关闭）：群主/管理员 @机器人 说「把小明禁言 15 分钟」「解禁小明」「撤回小明刚才那条」「警告小明 刷屏」，模型输出受控 JSON，本地校验权限与参数后执行（仅群主/管理员、@openid 或昵称唯一匹配、复用 actions 守卫与审计；支持 mute/unmute/recall/warn，普通成员请求不执行）

## 图片能力：识别 vs 审核

两个独立开关，用途不同：

| 开关 | 作用 | 触发 | 风险 |
|---|---|---|---|
| `chat_enabled` 图片识别 | 让模型看懂图并参与对话 | 只有 @机器人（或触发词）时才送模型 | 消耗 token |
| `enabled` 图片审核 | 判断图片是否违规并处置 | 群里**每张**图片都会送模型 | 误判可能误禁言 |

```toml
[vision]
chat_enabled = false   # 识别：对话用
enabled = false        # 审核：合规用
```

两者共用模型配置与图片下载缓存（同一张图只下載一次）。

## 图片识别与审核

群里发图片时，事件里带 `attachments[].url`（带签名的临时地址）。开启后流程是：

```
下载图片（默认上限 8MB） → 视觉模型判断 → 违规就撤回 / 禁言 / 提示
```

```toml
[vision]
enabled = false
model = ""          # 留空跟随 [llm] 的 model
base_url = ""       # 留空跟随 [llm]
api_key = ""        # 留空跟随 [llm]
action = "recall_mute"   # recall | mute | recall_mute | none
minutes = 10
notice = ""         # 违规后补一句提示，留空则只处置
```

- 模型必须支持图像输入（`/v1/chat/completions` 的 `image_url` 内容块）
- 要求模型只输出 JSON，解析失败按「不违规」处理，宁可漏判不误伤
- 兼容 `violation` / `is_violation`、`summary` / `description` 等字段名差异
- 推理型模型会先消耗 reasoning token，`max_tokens` 默认给到 800
- 同一消息只审一次；结果写 `disposals` 与审计，面板「规则 → 图片审核」可查
- 提示词自动附加广告/引流识别要求（二维码/小程序码、群号、QQ号、微信号、加群链接、网址等）；动作为 `none`（只提示）的告警进入「待复核」队列等待人工撤回/禁言/忽略

## 图片归档

审核、识别、生图、找图拿到的图，都会上传到配置的图床，发送时改用图床直链。

```toml
[storage]
enabled = true                                  # 默认开启；未配 token 时自动不生效
base_url = "https://img.oddpp.com/api/v1"       # Lsky Pro 兼容接口
token = ""
timeout = 30
```

- 协议：`POST {base_url}/upload`，请求头 `X-API-TOKEN`，multipart 字段 `file`
- 默认只填 `base_url` 与 `token`，其余交给 DNS，不需要关心源站 IP
- 若遇到 `unable to get local issuer certificate`，先查图床域名的解析与证书链（常见于域名停放、
  CDN 未同步中间证书），**优先修 DNS/证书**；确有需要时才用隐藏字段 `resolve_ip` 临时直连源站，
  该字段不在 `config.example.toml` 中，代码默认空
- 本地按 sha256 去重，同一张图只传一次；服务端也有秒传复用
- 归档记录写在 `image_archive` 表，面板「图片归档」页可浏览缩略图（来源 / 尺寸 / 大小 / 时间 / 复制链接），「规则 → 图片识别」也显示归档总数与最近记录
- **发送改用图床直链**：腾讯侧转存成功率明显高于原始图源（图源常有防盗链，会报 40093007）
- 上传失败不影响发图，退回原链路

> 默认开启意味着群内图片会上传到配置的图床。README 与面板均有提示，可随时关闭。

## 文生图

和对话模型是**两套接口**，不能互相替代，但可以共存：聊天走 `/chat/completions`，
收到「画一张…」走 `/images/generations`。

```toml
[imagegen]
enabled = false
base_url = ""        # 留空继承 [llm]，同厂商时省事；跨厂商分别填
api_key = ""         # 留空继承 [llm]
model = ""           # 必填，例如 dall-e-3 / flux.1 / wanx-v1
size = "1024x1024"
prefix = ""          # 提示词前缀，例如「动漫风格，高清」
```

- 群里 @机器人 说「画一张赛博朋克城市夜景」即触发，不经过对话模型
- 返回 `url` 就让平台转存；返回 `b64_json` 就走二进制上传
- 需要独立的生图服务：多数对话网关**没有** images 接口，要另接厂商

## 网络找图

群友说「来张二次元图片」「来几张漫画图」「随机来张图片」时，机器人从图源找一张发到群里。
没指定类别时从已勾选的类别里随机挑一个；类别没勾选会直接说明，不交给模型猜。

```toml
[image]
search_enabled = false
max_bytes = 5242880   # 二进制直传平台上限 5MB
```

支持类别：二次元、动漫、漫画、插画、壁纸、头像、表情包、萌图、搞笑、沙雕、恐怖、风景、宠物、猫、狗、游戏、汽车、美食、美女。

`categories` 是**白名单**，只放行列表里的类别，默认只开安全项：

```toml
[image]
categories = ["二次元", "动漫", "漫画", "插画", "壁纸", "搞笑", "风景", "宠物", "游戏", "表情包"]
```

**必须勾选才生效，空数组表示全部禁止**。面板「规则 → 图片识别」用复选框维护，美女/恐怖/沙雕标 ⚠。

用户要了未放行的类别（比如「美女」）时，机器人会直接回「这类图没开，当前能发：…」，
不会把问题丢给大模型去瞎猜。

流程：`360 图片 JSON → 选第一张可用图 → /v2/groups/{g}/files 让平台转存 → msg_type=7 发送`。
URL 转存失败（850026）会自动退回二进制上传。

> ⚠️ 图源是公开搜索，**内容不受控**。平台对低俗、血腥内容审查严格，「美女」「恐怖」这类
> 关键词存在被平台判违规的风险，生产环境建议只保留二次元、搞笑、风景、宠物等安全类别。
> 若同时开启图片审核，机器人会审核自己发出的图。

## 回复时 @ 提问者

`[reply] at_user` 开关，默认关。

群聊里 @ 某人**只支持 markdown 消息**，所以开启后回复会以 `msg_type=2` 发出，内容前缀
`<qqbot-at-user id="member_openid" />`。markdown 发送失败会自动退回纯文本，不会因此丢回复。

```toml
[reply]
at_user = false
```

面板「对话 → 回复行为」可直接切换，改完立即生效。

## 验签实现

```
seed = AppSecret 反复翻倍补到 32 字节
回调校验: hex(Ed25519.sign(event_ts + plain_token))
事件验签: verify(sig, timestamp + raw_body)
```

已用官方测试向量校验（`tests/smoke.py` 内含断言）。

## 平台限制（实测）

| 限制 | 数值 |
|---|---|
| 撤回窗口 | 发出后 2 分钟 |
| 被动回复 | 60 分钟内（2026-11 起，原 5 分钟）、每条消息最多 5 次（群主/管理员 50 次） |
| 主动消息 | Bot 60 qpm，单群 20 qpm、每天 1000 条 |
| @全体成员 | 每群每天 1 次（自然日），超限 `40034142` |
| 禁言 | 上限 30 天，仅普通成员 |
| 成员管理 / 群公告 / 权限状态接口 | 移出成员已实测可用（需机器人管理员且有对应权限）；群成员列表 / 群黑名单查询实测返回 `11253`（白名单内测）；群公告、bot_state 管理员权限、入群自动审批策略、按钮互动已实测可用 |

## 目录

```
qqbot/          后端：配置 / 鉴权 / API / 验签 / 落库 / 事件 / webhook / 面板 / 规则 / 定时 / CLI
web/panel/      控制台：index.html + app.css + setup.html + app.js（入口）+ js/（core + views 原生 ES module，无构建）
web/landing.html 项目落地页
web/docs.html    文档页
docker/         entrypoint.sh
docs/shots/     README 用截图
deploy/         systemd 单元、nginx 片段
Dockerfile / docker-compose.yml
tests/smoke.py  离线测试：官方向量、落库、去重、cron、规则、调度、验证、文本审核、重试
tests/layers.py  分层依赖契约测试（禁止向上依赖/循环依赖）
tests/panel_http.py      面板 HTTP 冒烟（鉴权 / 策略 / 批量 / 备份 / 安全加固）
tests/panel_frontend.py  前端契约（模块版本/导入导出/内联 handler）+ --live 线上只读冒烟
tests/panel_browser.py   浏览器级回归（无头 Chrome + CDP，零第三方依赖）
tools/deploy_docker.py   Docker 部署（静态同步 / nginx 缓存配置 / --check / --local-build）
tools/deploy.py          旧版一键部署（systemd/SSH，可选）
tools/bump_web_version.py 前端资源版本号统一更新
tools/capture_shots.py   README 截图采集（复用 panel_browser 的 Chrome/CDP）
PLAN.md         方案与完成度总览（§12）
CHANGELOG.md    更新日志（v1.31.0 起逐版本记录）
```

## Star 提示

两套机制共存，默认走软提示：

| 机制 | 行为 | 配置 |
|---|---|---|
| 软提示 | 登录后弹窗，点「以后再说」按间隔再弹 | `soft_prompt` / `soft_interval_hours` |
| 硬门槛 | 未点 Star 直接阻断面板 | `require_star` / `star_user` / `github_token` |

```toml
[about]
repo = "cd1005-art/QQBOT"
soft_prompt = true          # 软提示总开关
soft_interval_hours = 24    # 间隔小时；0 = 只弹一次
require_star = false        # 硬门槛，开启后不再弹软提示
```

设置页「开源项目」卡片按身份与状态显示一行：

| 场景 | 显示 |
|---|---|
| 仓库作者本人使用（`star_user` 等于仓库 owner） | 弹窗提示：关闭 · 尊敬的作者您好，祝您身体健康，全家幸福安康 |
| 已点星的其他使用者 | 弹窗提示：关闭 · 感谢您的支持 |
| 未点星 | 弹窗提示：开启 · 间隔：24 小时 |

作者身份通过「`star_user` 是否等于仓库 owner」判断——GitHub 不允许给自己的仓库点星，用 star 数无法区分。
作者本人使用时软提示自动关闭。

## Star 门槛（可选，默认关闭）

```toml
[about]
repo = "cd1005-art/QQBOT"
require_star = false      # 开启后未点 Star 无法进入面板
star_user = ""            # 要校验的 GitHub 用户名
github_token = ""         # 必填，否则无法校验
```

**注意三点：**

1. GitHub 的 `/stargazers` 接口现在**要求鉴权**，不配 `github_token` 会返回 401，程序会 fail-open（放行）。
2. 自托管项目里这层门槛只能算仪式感——fork 后删掉即可绕过，离线部署也连不上 GitHub。
3. 你不能给自己仓库点 Star，所以 `star_user` 填自己的话会把自己锁在外面；改 `config.toml` 把 `require_star` 置 false 即可恢复。

## 更新日志

各版本的用户可见变化见 [CHANGELOG.md](CHANGELOG.md) 与 [GitHub Releases](https://github.com/cd1005-art/QQBOT/releases)。v1.31.x 系列的重点：

- **v1.31.0**：不活跃成员清理（按最近发言筛选 → 预览勾选 → 官方批量移出，白名单豁免）。
- **v1.31.1 ~ v1.31.2**：清理流程的类型校验、逐批资格复核、确认阶段互斥、网络异常提示等加固。
- **v1.31.3 ~ v1.31.4**：面板写接口 CSRF Token + 同源 Origin 校验；初始化一次性令牌与原子锁；术语清理（成员编号 / 群编号）。
- **v1.31.5 ~ v1.31.6**：平台成员列表分页与搜索；初始化完成后自动热启动（验签、回调、引擎），失败有明确提示与回滚。
- **v1.31.7 ~ v1.31.10**：星标重测缓存与冷却规则修正、错误提示清洗、热启动部分失败回收、连续六轮独立审核至零遗留后发布。

## 许可

MIT

## 交流群

有问题、想提需求、想看后续更新，都可以进群：

**QQ 群：556269215**

[点此加群](https://qm.qq.com/cgi-bin/qm/qr?k=&jump_from=webapi&group_code=556269215)
