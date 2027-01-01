# QQBOT 正式版方案（PLAN）

> 状态：**已定稿 2026-11-08 17:48**，按 P0 → P1 → P2 推进。
>
> 已确认：① 前端搬到 `/www/wwwroot/qqbot.oddpp.com/panel/`　② 深色基调　③ P1 先做规则（自动处置）　④ P0 完成即开源
> 参考对象：Diana（产品化形态）、AstrBot（信息架构）、Mutter-Bot（群管交互）。
> 定位差异：Diana / AstrBot 是**AI 对话机器人平台**，本项目是**官方 API 的群管控制台**。（2026-11 初稿时不做对话/大模型；后续已按需求加入可选的兼容 OpenAI 对话、图片审核、文本广告 AI 审核，默认关闭或按群策略开启，见 §10/§12。）

---

## 1. 现状盘点

### 1.1 已经跑通并实测的

| 模块 | 状态 | 证据 |
|---|---|---|
| Webhook 接入 + Ed25519 验签 | 通过 | 官方向量签名一致；公网 op=13 返回 MATCH |
| 全量群消息接收 | 通过 | 收到「大家好」「测试」等真实事件 |
| 撤回 / 禁言 / 解禁 / 发消息 | 通过 | 均 HTTP 200，禁言有状态查询前后对比 |
| @全体成员 | 通过 | 官方标签 `<qqbot-at-everyone />`，第二条返回 40034142 证明配额生效 |
| 事件落库 / 去重 / 审计 | 通过 | raw_events 主键去重，audit 表留痕 |
| 群信息 / bot_state / 入群申请 | 通过 | 均 200 |
| Web 面板（初版） | 上线 | 总览 / 群管理 / 事件 / 审计四页，登录可进 |
| 移动端适配 | 初版 | 窄屏侧栏转顶部横条 |

### 1.2 明确不可用的（2026-11 历史快照；2026-12 起重测：移出成员已可用，成员列表/黑名单查询仍 11253，见 §10/§12）

| 接口 | 返回 | 说明 |
|---|---|---|
| ~~`batch_remove_members` 移出成员~~ | ~~400 / 11253~~ | **已开放**：2026-12 实测可用（需机器人管理员且有移除成员权限） |
| `member_blacklist` 群黑名单 | 400 / 11253 | 同上 |
| `GET members` 成员列表 | 400 / 11253 | 同上 |

结论：成员数据只能靠事件采集，能力缺口不在代码侧，等官方开闸。

### 1.3 关于 `/www/wwwroot/qqbot.oddpp.com` 是空的

这是当前架构的结果，不是漏了东西：

```
/www/wwwroot/qqbot.oddpp.com/    ← 空，只作为 nginx 站点根与 TLS 入口
/opt/qqbot/                      ← 代码、venv、SQLite、前端静态文件都在这里
```

nginx 只做两件事：`/qqbot/webhook` 与 `/panel/` 反代到 Python。站点根本身没有内容。

**本方案会把前端静态文件搬回站点目录**（见 §5），让这个网站"有东西"，也便于宝塔备份与可视化维护。

---

## 2. 差距诊断

### 2.1 产品化差距（这是"成品感"的主要来源）

| 维度 | Diana / AstrBot | 我们现状 | 差距 |
|---|---|---|---|
| 信息架构 | 7~9 个一级页，按"对象"组织（通道/模型/群策略/事件/日志/设置） | 4 个页，按"技术对象"组织 | 大 |
| 首屏 | 状态卡 + 趋势图 + 实时流，一屏看清系统健康度 | 只有数字卡和两张表 | 大 |
| 设置页 | 图形化配置，带连通性测试、保存校验 | 没有，改 `config.toml` | 大 |
| 空/加载/错误态 | 统一组件，有引导文案 | 零散硬编码 | 中 |
| 交互反馈 | Toast、行内校验、二次确认、操作中禁用 | 只有 confirm 和 alert 式 toast | 中 |
| 主题 | 深/浅色切换 | 仅深色 | 小 |
| 文档与演示 | 落地页 + 文档站 + 在线 demo | README | 大 |
| 首次配置 | 引导式四步 | 手写配置 | 中 |

### 2.2 功能差距（群管场景该有而暂时没有的）

| 能力 | 价值 | 依赖 |
|---|---|---|
| 定时任务（公告、清理、统计推送） | 高 | 自有调度器 |
| 关键词自动处置（命中即撤回/禁言） | 高 | 事件流 + 规则表 |
| 群配置（每群独立策略） | 高 | settings 表 |
| 成员画像（发言数、首次出现、最近活跃） | 中 | 现有 members 表扩展 |
| 统计图表（24h 消息量、活跃成员 TOP） | 中 | 聚合查询 + 轻量图表 |
| 消息审核队列（待处理举报/违规） | 中 | 需人工标记流程 |
| 多群批量操作 | 中 | 群列表多选 |
| 操作回滚（禁言撤销、误撤补救） | 低 | 审计 + 反向调用 |

---

## 3. 目标形态

### 3.1 产品定义

> 一个自托管的 QQ 官方机器人群管控制台：收事件、存证据、执行处置、留全痕。
> 不做多平台，不做插件市场。（大模型对话 / 审核为后续按需加入的可选能力，默认关闭或按群策略开启。）

### 3.2 信息架构（一级导航，7 项）

```
总览       系统健康度、今日数据、实时事件流、快捷操作
群管理     群列表 → 群详情（成员/消息/禁言/公告）
规则       关键词与自动处置、@全体与主动消息配额
定时       定时任务列表与执行历史
事件       原始事件检索（按类型/群/时间）
审计       操作留痕与结果
设置       凭证、面板、白名单、dry_run 开关
```

### 3.3 每页模块

**总览**
- 状态条：机器人名称/ID、在线状态、dry_run 徽标、今日事件数
- 6 张统计卡：群 / 成员 / 消息 / 今日事件 / 今日处置 / 失败操作
- 24 小时消息趋势（SVG 折线，无第三方库）
- 实时事件流（最近 20 条，自动刷新可开关）
- 快捷操作：发公告、全员禁言、拉取入群申请

**群管理**
- 群列表：openid、成员数、消息数、最近活跃、状态标签
- 群详情：
  - 头部：群名、人数、机器人角色、消息范围、主动发言开关
  - Tab1 概览：24h 消息量、活跃成员 TOP5
  - Tab2 成员：搜索、禁言/解禁、单成员详情抽屉（发言历史）
  - Tab3 消息：时间范围筛选、关键词搜索、逐条撤回
  - Tab4 处置：最近操作记录

**规则**（P1）
- 关键词规则：匹配方式（包含/正则）、动作（撤回/禁言 N 分钟/告警）、作用群、启用开关
- 配额面板：@全体今日是否已用、主动消息余量估算

**定时**（P1）
- 任务列表：名称、类型（发消息/公告/统计）、Cron、下次执行、状态
- 执行历史与失败原因

**事件**
- 筛选：类型下拉（从库里现有类型动态生成）、群、时间范围、关键词
- 列表 + 详情抽屉（格式化 JSON、复制原文）

**审计**
- 按动作/群/结果过滤，导出 CSV

**设置**
- 凭证：AppID 只读、Secret 掩码显示（改需二次确认）
- 面板：密码修改（写 config.toml）
- 安全：dry_run 开关（改动记审计）、群白名单维护
- 系统：版本、数据库大小、导出备份

### 3.4 视觉规范

| 项 | 取值 |
|---|---|
| 背景 / 面板 / 描边 | `#0f1115` / `#161a22` / `#262c38` |
| 文本 / 次要 | `#e7eaf2` / `#8b93a7` |
| 主色 / 成功 / 警告 / 危险 | `#4f8cff` / `#3fbf7f` / `#f0b429` / `#ff5d5d` |
| 圆角 / 间距 | 10px / 8·12·16·24 |
| 字号 | 标题 19 / 正文 14 / 辅助 12.5 / 等宽 12 |
| 组件 | 卡片、状态徽标、数据表、抽屉、Toast、确认弹层、空状态 |
| 响应式 | ≥1200 三栏，768~1200 两栏，<768 单栏 + 顶部横导航 |
| 动效 | 仅用于抽屉/Toast，150ms，不做装饰动画 |

---

## 4. 数据模型扩展

现有：`groups` / `members` / `messages` / `audit` / `raw_events`

新增：

```sql
settings(key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER)      -- 运行期配置覆盖
rules(id, name, match_type, pattern, action, params, groups, enabled, created_at)
schedules(id, name, kind, cron, payload, groups, enabled, last_run, next_run, last_result)
disposals(id, rule_id, group_openid, member_openid, message_id, action, created_at)  -- 自动处置留痕
metrics_hourly(bucket INTEGER, group_openid, messages, members, PRIMARY KEY(bucket, group_openid))
```

`metrics_hourly` 由定时聚合写入，供趋势图用，避免每次现算全表。

---

## 5. 技术架构调整

### 5.1 前端搬到站点目录

```
/www/wwwroot/qqbot.oddpp.com/
├─ index.html            ← 自动跳转 /panel/
└─ panel/
   ├─ index.html
   ├─ app.css
   └─ app.js
```

nginx 直接吐静态（`root` 指向站点目录），只有 `/panel/api/` 反代到 Python 18901。好处：

1. 静态文件零经过 Python，首屏更快
2. 站点目录有内容，宝塔可备份、可视化维护
3. 前后端彻底解耦，改 UI 不用重启服务

### 5.2 后端保持

- 单进程双端口（18900 webhook / 18901 api）
- API 只返回 JSON，不做模板渲染
- 依赖仍只有 `pynacl` + `tomli`

### 5.3 目录（本地源）

```
D:\AIWork\QQBOT\
├─ qqbot\           后端（现有 + rules/schedules 模块）
├─ web\             前端源码：index.html / app.css / app.js / components.js
├─ deploy\          systemd、nginx 片段、install.sh
├─ tests\           smoke + API 契约测试
├─ PLAN.md          本文件
└─ README.md
```

---

## 6. 分阶段路线

### P0 骨架重构（先解决"看着不像成品"）—— ✅ 2026-11-08 完成

| 事项 | 验收 |
|---|---|
| 前端拆分静态文件，搬到站点目录 | `https://qqbot.oddpp.com/panel/` 由 nginx 直接返回 |
| 7 项导航与路由落地（规则/定时先占位） | 每页可进，无 404，空态有引导 |
| 总览重做：状态条 + 6 卡 + 24h 折线 + 事件流 | 一屏看清健康度，数据来自真实库 |
| 群详情改 Tab 结构 | 概览/成员/消息/处置四 Tab 可切换 |
| 统一组件：Toast / 确认弹层 / 抽屉 / 空态 / 骨架屏 | 全站一致，无 alert |
| 设置页（只读 + 密码修改） | 改密码后旧会话失效 |
| 移动端验收 | 375px 宽度可用，无横向滚动 |

### P1 能力补全 —— ✅ 2026-11-08 完成

| 事项 | 验收 |
|---|---|
| 关键词自动处置 | 规则命中后自动撤回/禁言，disposals 留痕 |
| 定时任务 | 支持"每日固定时间发文本"，执行历史可查 |
| 群级配置 | 每群独立开关与阈值，存 settings |
| 统计聚合 | metrics_hourly 定时写入，趋势图不卡 |
| 审计导出 CSV | 浏览器直接下载 |

### P2 产品化与开源 —— ✅ 2026-11-08 完成

| 事项 | 验收 |
|---|---|
| 首次配置引导 | 无配置时进引导页，填完即可用 |
| 落地页 + 文档（对齐 Diana 形态） | 首页介绍、快速开始、部署、FAQ |
| 去硬编码凭证、示例配置、LICENSE | `git clone` 后按 README 能跑起来 |
| Docker 化 | `docker run` 一条命令起服务 |
| 演示截图与 GIF | README 首屏有图 |

---

## 7. 风险与依赖

| 风险 | 影响 | 应对 |
|---|---|---|
| 成员管理接口 11253 | 群成员列表 / 黑名单查询白名单内测（返回 11253）；**移出成员已开放并实测可用** | 成员列表降级为本地活跃成员；移出成员已用于面板与入群验证超时移出；黑名单查询/成员列表待平台开闸 |
| @全体每群每天 1 次 | 误用即锁当天配额 | UI 显示消耗状态，二次确认 |
| 撤回 2 分钟窗口 | 超时失败 | 消息列表标注剩余可撤回时间 |
| 本地 DNS 解析异常 | 面板打不开 | 文档写明用 114 / flushdns |
| 动态出口 IP | 若平台强制 IP 白名单会 11298 | 当前未启用白名单，配置留空 |
| 前端无框架 | 复杂交互后期维护成本 | 组件化拆文件，不写巨型单文件 |

---

## 8. 待确认的决策

1. **前端位置**：按 §5.1 搬到 `/www/wwwroot/qqbot.oddpp.com/panel/`，还是继续留在 `/opt/qqbot/qqbot/static/`？
2. **视觉基调**：沿用现在的深色（接近 Diana/AstrBot 的暗色控制台），还是做成浅色？
3. **P1 优先级**：规则（自动处置）与定时（定时公告）先做哪个？
4. **开源时间点**：P0 完成就开源，还是等 P2 产品化完成再开源？

---

## 9. 待办：图片归档（等图床项目就绪）

**状态**：已实现（2026-11-13）。图床 `https://img.oddpp.com` 上线，QQBOT 侧接入完成并通过实测。

### 9.1 需求原话

图床网站单独开项目做；做完后再给 QQBOT 加「图片归档」——保存 + 上传到指定图床接口。
期望的行为是**默认开启**（或做成隐藏功能），即任何部署 QQBOT 的人都默认使用该能力。

### 9.2 设计草案

```toml
[storage]
# 留空表示不归档，图片只走内存中转
upload_to = ""          # 例如 https://img.example.com/api/upload
token = ""              # 图床鉴权
enabled = true
keep_local = false      # 是否同时落盘一份
```

- 触发点：①群图片审核下载后 ②图片识别下载后 ③文生图生成后 ④找图选中后
- 流程：拿到图 → 上传图床 → 用图床 URL 交给腾讯转存 → 本地仅记元数据（URL、sha256、大小、来源、群、时间）
- 失败策略：上传失败不影响发图，退回原链路并记审计

### 9.3 必须先解决的两个问题

**（1）默认开启 + 隐藏，等于在用户不知情的情况下把群成员发的图传到第三方服务器。**

这是别人家的群聊内容，涉及：

- 隐私：群友从未同意图片被转存到第三方
- 合规：《个人信息保护法》《网络安全法》下，图片属个人信息载体，收集需告知
- 平台规则：QQ 开放平台对数据外传有约束，被举报可能限制机器人能力
- 开源声誉：默认暗传会被当成后门，star 和信任一次性归零

**决策（2026-11-12，用户确认）**：仍按**默认开启**实现，但不做「隐藏」：

1. 面板「设置」里保留开关，默认开，可一键关闭
2. 首次归档时在审计里留痕，面板可查最近归档记录与总数
3. README 与文档里明确写出「默认会将群图片上传到配置的图床」
4. 未配置 `upload_to` 时功能自动不生效，等于默认不归档

即：默认开启的前提是**用户能看到、能关闭、文档里有说明**，不做静默上传。

**（2）图床本身要能承接这些流量。**

- 存储：按每天 500 张、平均 300 KB 估算，约 150 MB/天，5 GB/月
- 去重：同一张图重复出现要按 sha256 命中，别重复存
- 防盗链与限流：机器人上传走 token，外链访问走 CDN + Referer 白名单
- 审核：上传的图可能本身违规，图床要能立即下架（与 QQBOT 的审核结果联动）

### 9.4 落地顺序

1. 图床项目：上传/读取/删除 API、token 鉴权、sha256 去重、对象存储后端
2. QQBOT：`[storage]` 配置 + 四个触发点接入 + 失败回退
3. 面板：显示已归档数量与最近归档记录，可一键关闭

### 9.5 上线记录（2026-11-13）

- 图床 `https://img.oddpp.com` 就绪，QQBOT 侧四个触发点全部接入并实测
- 图床走 CDN 时下发证书链不完整，新增 `[storage] resolve_ip` 直连源站，TLS 仍按域名校验
- 2026-11-14 00:30 复查：证书续期后 CDN 节点已补全链路，DNS 直连 5/5 通过，
  生产配置移除 `resolve_ip`；该字段保留为应急开关（默认空）

---

## 10. 2026-12 阶段计划（2026-12-24 制定）

> 前置事实：12-23 已接入 2026-12 官方能力（权限回显 / 群公告 / 4 类权限事件 / 黑名单 / 自动审批策略），
> 12-24 完成分层解耦并修复公网静态文件过期。以下为后续计划，按优先级排序。

### P0（本周可落地，风险低）

| # | 事项 | 说明 | 验收 |
|---|---|---|---|
| 1 | 权限前置校验 | 写操作前查 `bot_state.admin_permissions`（缓存 5 分钟），未授权直接给可读提示而不是等平台报错 | 撤回/移出/@全体 在未授权群给出明确文案 |
| 2 | 入群申请工作台增强 | 现有「入群申请」tab 增加：按关键词/风险提示筛选、批量通过/拒绝、拒绝理由输入 | 面板可完成一次批量审批并留审计 |
| 3 | 成员列表降级策略 | `platform-members` 11253 时，自动展示「近 2 分钟发言成员」作为可操作列表 | 无白名单也能看到活跃成员并操作 |
| 4 | 静态部署一致性 | 已修：deploy_docker.py 同步站点静态；后续发布流程以 `--check` 的静态一致为准 | 公网 `/panel/app.js` 与本地一致 |

### P1（两周内，需小步验证）—— ✅ 2026-12-24 完成（5~9）

| # | 事项 | 状态 | 落地说明 |
|---|---|---|---|
| 5 | 群级策略中心 | ✅ | `group_settings.policy` JSON：flood_* / vision_* / welcome_* / join_approval；`GET/POST /panel/api/groups/{g}/policy`；面板「策略」tab；`join_approval=auto` 由 `joinflow.py` 在 `GROUP_JOIN_REQUEST` 事件生效：低风险自动通过、风险提示/机器人转人工 |
| 6 | 复读 / 刷屏检测 | ✅ | `qqbot/flood.py` FloodEngine：时间窗消息数阈值 + 连续重复条数，mute/recall_mute，冷却窗口防连环 |
| 7 | 进群欢迎 | ✅ | `qqbot/welcome.py` WelcomeEngine：`GROUP_MEMBER_ADD` 触发，`{name}` 占位，dry_run 只记审计 |
| 8 | 处置误判标记 + 回滚 | ✅ | disposals 增 mistaken/reverted 列；`POST /panel/api/disposals/revert`，含禁言的处置回滚会解禁 |
| 9 | 定时解禁 | ✅ | 新表 `mutes`，手动/规则/审核/刷屏禁言都登记到期；`Scheduler._release_mutes` 每 tick 处理，重启不丢 |

### P2（方向性，按需启动）

| # | 事项 | 说明 |
|---|---|---|
| 10 | 插件化事件管线 | ✅ 2026-12-25 完成：`qqbot/plugins.py`（`PLUGIN` 元数据 + `on_event` + `permissions: reply/recall/mute`），`ctx` 受控且继承 dry_run / 白名单守卫；`[plugins] enabled/dir` 默认关闭；示例 `plugins/example_hello.py`；面板设置页展示插件 |
| 11 | 前端模块拆分 | ✅ 2026-12-25 完成：`web/panel/app.js` 仅保留入口（路由/启动/登录），拆出 `js/core.js`（工具/弹层/图表）+ `js/views/{dashboard,groups,joins,chat,events,settings,rules,schedules,panels,approvals}.js`；`index.html` 改 `type="module"`；部署脚本 `sync_static` 支持子目录 |
| 12 | 多机器人实例 | ✅ 2026-12-25 完成：`[[bots]]` 多实例配置（`config.load_all`）；`key` 维度隔离 db（`data/bots/<key>/qqbot.db`）、webhook 路径（`/qqbot/webhook/<key>` 共享监听按路径路由）、面板端口（+序号）与登录 Cookie（`qqbot_sid_<key>`）；CLI `--bot` 选实例，`serve` 启动全部 |
| 13 | 官方指令面板 / 自定义菜单 | ✅ 2026-12-25 完成：`GET/PUT /v2/menu`、`GET/POST/PUT/DELETE /v2/panels` + `/target`；面板「指令面板」页（场景切换、面板 CRUD、关联对象、单聊菜单编辑）；写操作受 dry_run 约束 |

### 面板回归自动化（2026-12-26）

- `tests/panel_frontend.py`：不联网的前端契约检查——`index.html` 与所有 ES module 导入的 `?v=` 版本一致、导入目标存在且具名符号确实导出、全部内联 `onclick/onchange/...` 调用的函数都能在导出里找到（防「ESM 拆分漏导出 → 按钮点不动」）。
- 加 `--live` 后走面板密码登录做线上只读冒烟：静态 Cache-Control 必须 no-cache，18 个只读接口 + 7 个群接口逐个断言 `ok`。
- 改前端流程：`bump_web_version.py` 换版本号 → `python tests/panel_frontend.py` → 提交/打 tag → 部署 → `--live` 复验。

### 安全加固（2026-12-26）

- 面板登录按真实 IP 限流（5 次/5 分钟 → 429 + Retry-After）；Cookie 密钥绑定面板密码（改密即失效）；请求体 2 MB 上限（413）；静态路径穿越改用 `is_relative_to`。
- LLM / Vision 客户端对 429 / 5xx / 网络错误做有限指数退避重试（最多 2 次，尊重 Retry-After，封顶 8s），4xx 不重试。
- 测试：`tests/panel_http.py` 覆盖改密失效 / 登录限流 / 413 / 路径穿越；`tests/smoke.py` 覆盖 LLM/Vision 重试。

### 成员画像（2026-12-26）

- 后端：`Store.member_detail(g, m)` 聚合成员基础信息（发言数 / 首次出现 / 最近活跃）+ 当前有效禁言 + 最近 20 条留存消息（含撤回标记）+ 最近 20 条处置；`GET /panel/api/groups/{g}/member?member=<openid>`（缺参 400，未知成员返回空画像）。
- 前端：成员表 / 平台成员表 / 降级活跃成员表统一加「画像」按钮；抽屉展示四张指标卡、禁言到期提示、快捷操作（禁言/解禁/移出/拉黑，操作前关闭抽屉避免数据陈旧）与最近消息、最近处置两张表。
- 测试：`tests/panel_http.py` 覆盖画像返回结构、未知成员、缺参 400；`tests/panel_frontend.py --live` 自动取首个本地成员校验画像接口。

### 批量下发群策略（2026-12-26）

- 后端：`PanelService.copy_group_policy` + `POST /panel/api/groups/policy/batch`，入参 `{source, targets[], fields[]}`；只复制 `POLICY_DEFAULTS` 字段，可按项目（刷屏检测 / 图片审核覆盖 / 进群欢迎 / 入群审批）取子集；目标去重、源群自己跳过，每个目标群写一条 `group-policy-batch` 审计；非法字段/空目标 400。
- 前端：群管理「策略」tab 新增「复制到其他群…」弹窗：勾选复制项目与目标群（支持全选），应用前二次确认，结果 toast 显示成功/跳过数量。
- 测试：`tests/panel_http.py` 覆盖字段子集复制（未选字段不被改写）、跳过源群与重复目标、非法字段与空目标 400。

### 多群批量自动处置开关（2026-12-26）

- 后端：`PanelService.batch_auto_rules` + `POST /panel/api/groups/auto-rules/batch`（`{groups[], enabled}`），去重后逐群写 `group_settings.auto_rules` 并留 `group-auto-rules-batch` 审计；`GET /panel/api/groups` 增加 `auto_rules` 字段供前端展示当前状态。
- 前端：群管理顶栏新增「批量自动处置」弹窗——选择开启/关闭、群列表显示当前开关徽标、支持全选、二次确认（关闭用危险样式）、应用后刷新群状态。
- 测试：`tests/panel_http.py` 覆盖批量开/关生效、去重、缺参 400、群列表带 `auto_rules`。

### 浅色主题（2026-12-26）

- `app.css` 追加 `html[data-theme="light"]` 变量与硬编码色覆盖（导航、按钮、输入框、表头/悬停、徽标、骨架屏、图表网格、Toast、pre、登录背景、滚动条、弹层阴影）。
- `core.js` 提供 `applyTheme / initTheme / toggleTheme`；`index.html` 首屏前内联脚本读取 `localStorage["qqbot-theme"]` 避免深色闪屏；侧栏底部加 ☾/☀ 切换按钮，默认深色。

### 配额面板（2026-12-26）

- 后端：`Store.group_quota(g, now)` 按自然日聚合 `audit` 成功记录（`at-all` / `send` / `schedule`）；`GET /panel/api/groups/{g}/quota` 返回 `@全体已用/剩余/最近时间`、主动消息今日条数与参考余量（上限 1000，仅统计本服务成功记录）。失败请求不计入。
- 前端：群概览「快捷操作」下方新增配额条：@全体徽标（可用显示剩余 x/1，用完变警告并禁用「发 @全体」按钮）、主动消息今日已发条数（hover 显示面板/定时/@全体分项）、口径说明。
- 测试：`tests/panel_http.py` 覆盖初始配额、成功计数、失败不计、active 汇总；`tests/panel_frontend.py --live` 增加 quota 只读检查。

### 待复核队列（2026-12-26）

- 数据：`disposals` 增加 `reviewed / reviewed_at / review_note` 列（新库建表 + 老库迁移）；图片审核动作 `vision-none`（只提示）视为待复核项。
- 后端：`Store.pending_reviews / mark_reviewed`；`PanelService.pending_reviews / handle_review`；`GET /panel/api/reviews`、`POST /panel/api/reviews/handle`（op = recall / mute / ignore）；撤回与禁言复用 `actions.run_group_action`（受 dry_run / 白名单 / 权限前置校验约束），处理后写 `review` / `review-ignore` 审计，重复处理 / 非复核项 / 非法 op 400。
- 前端：新增一级页面「待复核」（`js/views/reviews.js`）：列出时间 / 群 / 成员 / 告警说明 / 消息状态（含已撤回标记与内容片段）/ 操作（撤回二次确认、禁言时长弹窗含预设、忽略二次确认）。
- 测试：`tests/panel_http.py` 覆盖入队、忽略、撤回、禁言、出队、重复/非法/非复核项 400、dry_run 403 且记录仍待复核；`tests/panel_frontend.py --live` 增加 `/api/reviews` 检查。

### 待复核「全部告警」页签（2026-12-26）

- 后端：`Store.vision_alerts(scope="pending"|"all")` 统一查询（`pending_reviews` 委托给它）；`GET /panel/api/reviews` 新增 `scope` 参数（默认 `pending`，非法值 400）。`scope=all` 返回全部 `vision-*` 告警（`vision-none / vision-recall / vision-mute / vision-recall_mute`），含已复核与自动处置项。
- 前端：待复核页顶部新增页签「待复核 / 全部告警」；全部告警视图新增「处理状态」列（待复核 / 已忽略 / 已撤回 / 已禁言 N 分钟 / 已自动撤回·禁言），仅待复核项显示操作按钮。
- 测试：`tests/panel_http.py` 覆盖 `scope=all` 数量与状态、默认 scope 仍只返回待复核、非法 scope 400；`tests/panel_frontend.py --live` 增加 `scope=all` 检查。

### 数据保留与备份 + 规则按角色生效（2026-12-26）

- 数据维护：`Store.db_info / backup_to / cleanup_preview / cleanup`；`GET /panel/api/backup` 下载 SQLite 在线备份；`POST /panel/api/maintenance/cleanup` 预览/执行；`POST /panel/api/settings/retention` 写回 `[retention] days`；设置页新增「数据维护」面板；调度器 `_auto_cleanup` 每日最多执行一次并写 `auto-cleanup` 审计。清理范围：messages / raw_events / audit / disposals / chat_history。
- 规则按角色：消息事件 `author.member_role` 透传到规则引擎；规则 `params.role_scope = all | member | admin`（member=仅普通成员，跳过 admin/owner）；规则表单新增「适用成员」，列表显示徽章。

### 入群验证（2026-12-26）

- 群策略新增 `verify_mode (none|code|button) / verify_timeout_sec (30~600) / verify_kick / verify_text`；新表 `verifications` 持久化待验证记录（重启不丢）。
- 引擎 `qqbot/verify.py`（异步队列 + 0.5s 超时扫描）：数字验证码发 4 位随机码，待验证成员消息被 bootstrap 拦截只做核验、不进规则/审核/对话；按钮验证发 Markdown + 内联键盘（`api.send_buttons`），收到 `INTERACTION_CREATE type=11` 校验 token 并 `PUT /interactions/{id}` 回应，发送失败（如 304036 无 Markdown 权限）自动降级数字验证；超时按 `verify_kick` 移出群并审计（verify-send / verify-pass / verify-timeout / verify-kick / verify-fallback）。
- 面板：策略 tab 新增「入群验证」区块（方式、时限、超时移出、文案）。

### AI 文本广告审核 + 图片广告识别增强（2026-12-26）

- 配置：`[text_mod] enabled / action / minutes / prompt`（复用 `[llm]` 模型）；群策略 `text_mod_enabled (-1/0/1) / text_mod_action / text_mod_minutes` 覆盖全局。
- `qqbot/moderation.py`：`suspicious_text` 预筛（链接/加群/群号/微信/二维码/兼职/长数字等）、`parse_ad_verdict` 容错解析、`TextAuditEngine` 异步队列（去重、dry_run、命中后 recall/mute/none，登记 mutes 与 disposals `textai-*`、审计 `textai`）。
- 图片审核：无论是否自定义提示词，统一追加「广告引流识别」要求（二维码/群号/QQ号/微信号/加群链接等），内置提示词同步覆盖。
- 面板：规则页新增「文本广告 AI 审核」全局配置面板；群策略新增群级覆盖区块。

### 二批补齐（2026-12-26）

- 人工标记待审：群消息表新增「标记待审」→ `POST /panel/api/messages/flag` 写入 `disposals.action='manual'`，待复核队列（`vision-none` + `manual`）可撤回/禁言/忽略，全部告警页签同步展示。
- 群备注/标签：概览可编辑 `group_settings.note`（≤100 字），`POST /panel/api/groups/note`。
- 多机器人实例只读总览：设置页列出 `config.toml` 中全部实例（名称/AppID 掩码/webhook 路径/面板端口/DB/是否当前），`GET /panel/api/instances`。
- 图片归档浏览：新增一级页「图片归档」`GET /panel/api/images`（缩略图、来源、尺寸、大小、时间、复制链接）。
- 总览快捷入口：拉取入群申请 / 查看群公告 / 成员管理 / 消息与撤回 / 待复核 / 图片归档（发公告无官方写接口）。
- 对话限流兜底：`[llm] fallback_reply` 默认「（AI 有点忙，稍后再问我一次吧）」，对 429/5xx/网络错误在重试耗尽后被动回复兜底，审计记录 fallback=sent/none；对话页可配置。
- 首次初始化页 `setup.html` 支持深浅主题（沿用 `qqbot-theme`）。
- 落地页/文档页：`web/landing.html`、`web/docs.html` 更新功能卡片并通过部署脚本同步到站点根 `/landing.html`、`/docs.html`、`/docs/`（`--check` 计入一致性）。

### 多群批量发送（2026-12-26）

- 后端：`PanelService.broadcast` + `POST /panel/api/broadcast`（groups ≤50、text ≤500 字）；逐群复用 `actions.run_group_action("send")`（dry_run / allowed_groups / 审计齐全），单群失败不影响其他群，另写 `broadcast` 汇总审计。
- 前端：群管理顶栏「批量发送」弹窗：消息内容、目标群复选（支持全选、显示成员数）、主动消息配额提示、危险样式二次确认、结果 toast（成功/失败数）。

### 浏览器级回归（2026-12-26）

- 新增 `tests/panel_browser.py`：零第三方依赖，用本机 Chrome/Chromium 无头模式 + 手写最小 CDP WebSocket 客户端；自动输入面板密码登录，逐页断言标题与关键元素（总览快捷操作、群管理 tab、待复核双页签、图片归档、规则文本审核卡片、对话兜底回复、设置数据维护与多实例），收集 `Runtime.exceptionThrown` / `console.error` / `Log.entryAdded`，并验证深浅主题切换；未装 Chrome 时 SKIP。
- 顺手修复快速切换页面时旧异步回调写空 DOM 的竞态：schedules / rules.loadVision / loadStorage / loadVisionResults / settings / groups.groupOverview 增加判空，浏览器回归 12 页 + 主题切换通过。

### 入群验证绑定与 @（2026-12-26）

- 验证对象绑定：数字验证按发消息者 openid 匹配待验证记录；按钮验证按点击者 `group_member_openid` 匹配待验证记录，他人点击不通过、不移出、回应 `code=4` 并在 30 秒内最多发一次「仅限新成员本人点击」提醒，写 `verify-wrong-member` 审计；失效/过期按钮回应 `code=3`。
- 按钮 `visited_label` 从「已验证」改为「已点击」：该文案由平台点击后无条件展示，原写法会误导其他点击者。
- 验证消息 @ 新成员：数字验证码消息优先 `send_message_at`（Markdown `<qqbot-at-user>`），失败退回纯文本并加「【新成员验证】」前缀；按钮消息 Markdown 顶部加 `<qqbot-at-user id="新成员" />`。

### 入群验证通过/提醒消息修复（2026-12-27，v1.20.3）

- 数字验证与按钮验证通过后都发送「验证通过，欢迎加入本群！」并用 Markdown @新成员本人。
- 按钮模式通过消息不再依赖 `INTERACTION_CREATE` 的 `event_id` 被动回复（平台实测失败被静默吞掉），改为主动消息 `send_message_at` @新成员，失败退回纯文本主动消息；每次发送结果写 `verify-notice` 审计（via/HTTP 码）。
- 非新成员本人点击按钮的提醒同样改为主动 @点击者消息，不再依赖 event_id；相同 token 30 秒内最多提醒一次，另写 `verify-wrong-member` 审计。

### 明确不做

- 不接第三方协议端（NapCat 等）——合规与封号风险，见 PLAN §1.2。
- 不做多平台适配（微信/飞书等）——定位是 QQ 官方 API 群管控制台。
- 不做插件市场 / 模型路由平台。

---

## 11. GitHub 同类项目可借鉴清单（2026-12-24 调研）

调研对象：AstrBot 生态群管插件（QQGroup-admin、astrbot_plugin_group_guardian、astrbot_plugin_my_group_manager、astrbot_plugin_QQAdmin）、QQ 官方 botpy 生态项目。

| 可借鉴点 | 来源 | 我们现状 | 建议 |
|---|---|---|---|
| 全局默认 + 单群覆盖的配置模型 | astrbot_plugin_QQAdmin / QQGroup-admin | 只有全局开关与 allowed_groups | 做「群级策略中心」（P1 #5） |
| 违规记录误判标记 + 复盘候选 | group_guardian | 只有 disposals 流水 | 审计加「误判」标记与回滚（P1 #8） |
| 刷屏/复读检测（时间窗 + 阈值 + 随机禁言） | group_guardian / QQGroup-admin | 只有关键词规则 | 规则引擎加 message-rate 规则类型（P1 #6） |
| 入群审批：关键词/风险/机器人号转人工 | astrbot_plugin_my_group_manager | 只有官方自动审批策略接口 | 在本地面板做「可疑申请转人工」策略（P1 #2） |
| 进群欢迎 + 按钮验证（失败移除） | astrbot_plugin_my_group_manager | 无 | P1 #7，注意官方移除权限需群主授权 |
| 定时自动解禁（重启恢复） | group_guardian | 无 | P1 #9 |
| 群内指令面板 / 自定义菜单 | QQGroup-admin | 无 | P2 #13，用官方 panels 接口 |
| 权限按角色分层（群主/管理员/普通成员） | QQAdmin | 仅机器人管理员身份 | 与官方 openid 角色字段结合（P1） |
| 配置面板复用主 WebUI 而非独立端口 | group_guardian（AstrBot 插件） | 已有独立面板 | 不适用：我们是独立产品 |
| 权限声明式注册 + 事件钩子 | AstrBot 核心 | 引擎硬编码 | P2 #10 参考，不急于做 |
| 事件去重 / 失败重试退避 | 官方 API 指南 + 各 SDK | raw_events 主键去重，无重试 | 给 OpenAPI 客户端加 5xx 指数退避重试（P0 顺手） |

> 说明：以上均为公开仓库 README 与文档层面的功能/设计调研，未逐一审计其源码实现细节；
> 具体落地前先评估官方 API 是否支持对应能力（尤其移出成员/成员列表仍受 11253 白名单限制）。

---

## 12. 完成度总览（2026-12-27）

- **路线图**：§6 P0/P1/P2（2026-11-08）全部 ✅；§9 图片归档已上线；§10 2026-12 阶段计划 P0 #1~#4、P1 #5~#9、P2 #10~#13 全部 ✅；后续补项（join_approval=auto、安全加固、成员画像、待复核与全部告警、配额面板、批量策略下发、批量自动处置、数据保留与备份、规则按角色、多群批量发送、图片归档页、人工标记待审、群备注、实例总览、总览快捷入口、对话兜底回复、初始化页主题、落地页/文档页同步、浏览器级回归）全部 ✅。
- **明确不做**（§10 末）：不接第三方协议端；不做多平台适配；不做插件市场 / 模型路由平台。
- **平台能力边界（非代码缺口）**：移出成员（踢人）经线上实测可用（需群管理员与移除成员权限，已用于面板移出与入群验证超时移出）；成员列表 / 群黑名单查询仍受 11253 白名单限制（已做本地活跃成员降级）；平台没有举报事件推送，无法自动采集用户举报（已有图片「只提示」告警 + 群消息人工标记待审）；没有官方「发公告」写接口（仅支持查看群公告）；在线 demo 站点未搭建（有落地页与文档页）。
- **已知可选增强**：对话排队可视化（已有每日次数/tokens 统计与兜底回复）；按钮验证通过消息与代点提醒已改为主动消息并在 `verify-notice` 审计留痕。

---

## 13. 同类项目复研与可做清单（2026-12-27）

调研对象（GitHub，2026-12 仍在更新、面向 QQ 官方机器人的群管项目）：
- [Canoe16type/astrbot_plugin_qq_group_manager](https://github.com/Canoe16type/astrbot_plugin_qq_group_manager)：举报 + Web 双核心，群内引用消息举报 → 面板待办/撤销
- [Zxin-Pro/astrbot_plugin_qq_group_guard](https://github.com/Zxin-Pro/astrbot_plugin_qq_group_guard)：定时整窗 LLM 审核（全媒体 + 链接检测）、警告模板、LLM 工具
- [CyreneLian/astrbot_plugin_qq_group_admin](https://github.com/CyreneLian/astrbot_plugin_qq_group_admin)：LLM 工具集、人机验证（算式/次数/拉黑）、跨群共享黑名单、潜水清理
- [yun474/astrbot_plugin_qq_group_admin](https://github.com/yun474/astrbot_plugin_qq_group_admin)：按钮/引用审批、关键词计次踢人、进退群通知、分群配置
- [PhiLia011/astrbot_plugin_yenai_group_admin](https://github.com/PhiLia011/astrbot_plugin_yenai_group_admin)：算式/字母验证、定时禁言、投票处罚、白名单豁免
- [WolfeOvO/astrbot_plugin_groupmaster](https://github.com/WolfeOvO/astrbot_plugin_groupmaster)：warn 阶梯处罚、理由存档、跨群批量、超长禁言续期（多数命令依赖 OneBot，仅借鉴机制）

> 说明：以上仅基于公开 README 的功能级调研；其中不少实现依赖 OneBot / NapCat 协议端扩展（如发/删群公告、设精华、改名片/头衔、查完整成员列表、人机验证踢人等），**我们只采用 QQ 官方 OpenAPI 能落地的部分**。

| 建议 | 价值 | 可行性（官方 API） | 现状 | 来源 |
|---|---|---|---|---|
| **群内成员举报 → 待复核队列**：群友引用消息发「举报」/关键词触发，写入待复核（已有 manual/vision-none 队列），管理员撤回/禁言/忽略，可撤销并留理由 | 高 | 高：纯本地指令 + 已有待复核与 actions | 无（待复核仅有图片只提示与人工标记） | Canoe16type、group_guard |
| **链接检测**：消息含 URL 时只读抓取标题/摘要交本地/模型判断钓鱼/色情/诈骗；限制体积/超时/重定向并拦截内网与回环地址（SSRF 防护） | 高 | 中高：标准库 urllib + 文本审核模型 | 仅正则预筛可疑文本，不抓取链接内容 | group_guard 1.0.11 |
| **定时整窗批量 AI 审核**：每 60 秒汇总窗口内新消息/图片/文件统一送模型判定，落在 2 分钟撤回窗口内批量处置，省 token 且覆盖文件类 | 中高 | 中：需消息窗口查询 + 批量任务与去重 | 现有逐条实时审核（图片/文本广告） | group_guard |
| **入群验证增强**：算式题（随机加减法）、答错机会次数、最后一分钟提醒、失败 N 次拉黑阈值 | 中高 | 高：扩展现有 `verify.py` 与 `verifications` 表 | 已有 4 位数字码 + 按钮 + 超时移出 + 同 token 提醒 | CyreneLian、yenai |
| **警告（warn）与阶梯处罚**：累计违规次数 1 次提醒 → 2 次禁言 → 3 次踢出，理由存档、成员画像可查历史警告 | 中高 | 高：新增 warnings 表 + 规则/审核引擎接入 | 处置记录有，但无累计次数/阶梯策略 | groupmaster、group_guard |
| **LLM 自然语言群管工具**：@机器人说「把 xxx 禁言 10 分钟 / 撤回刚才」，模型调用受控工具（仅管理员可用、dry_run、白名单、审计） | 中高 | 中：OpenAI tools/function calling + 现有 actions 守卫 | 对话仅问答，不执行群管动作 | CyreneLian、groupmaster、group_guard |
| **入群申请按钮/引用审批**：审批通知带「同意/拒绝（可填理由）」按钮或引用回复审批，管理员点按钮即处理 | 中 | 中高：已有 INTERACTION_CREATE / 引用解析 | ✅ 已做（2026-12-27，v1.27.0：群内按钮审批通知，同意/拒绝） | yun474 |
| **多群共享黑名单 / 白名单豁免**：黑名单用户跨群自动拒绝/进群即踢；白名单成员豁免规则与验证 | 中 | 中：本地表 + joinflow/verify/rules 联动；平台黑名单 API 仍 11253 | ✅ 已做（2026-12-27，v1.28.0：`shared_lists` 表 + 面板「共享名单」） | CyreneLian、yenai |
| **退群播报 / 进退群通知** | 低中 | 高：已有 GROUP_MEMBER_REMOVE 事件 | ✅ 已做（2026-12-27，v1.29.0：群策略 leave_enabled/leave_text + 面板「退群播报」） | yun474、groupmaster |
| **不活跃成员清理** | 低中 | 低：完整成员列表需 11253，只能基于本地活跃成员 | ✅ 已做（2026-12-27，v1.31.0：群管理→成员「不活跃成员清理」预览勾选移出） | CyreneLian、yenai |
| **词云 / 发言榜 / 签到打卡** | 低 | 高（本地消息聚合） | ✅ 已做（2026-12-27，v1.30.0：群管理「数据」页签 + 签到指令引擎） | zhenxun_bot 生态 |

**建议优先级**：① 群内举报 → 待复核队列（直接复用现成队列，闭环最快） → ② 链接检测（补广告审核短板） → ③ 入群验证增强（算式/次数/提醒）与警告阶梯 → ④ LLM 群管工具 / 窗口批量审核。

### 落地记录（2026-12-27）
- ✅ ① 群内成员举报 → 待复核队列：新增 `qqbot/report.py` ReportEngine（引用消息 / `<@!openid>` 提及 / mentions 解析，引用优先、@成员取最近一条消息为证据）；写入 `disposals(action='report')` 进入待复核（与图片只提示、人工标记同队列），回执举报人编号，同目标待处理期间去重、不能举报自己、同一举报人 10 秒防刷；`/举报` 指令不再进入规则/审核/对话；`tests/smoke.py check_report` 覆盖。
- ✅ ② 链接检测：新增 `qqbot/linkpeek.py`（`extract_urls`、`host_is_blocked` SSRF 防护、`fetch_preview` 只读 GET/逐跳校验重定向/256KB 体积/超时/HTML 标题描述正文摘要/不可信数据标记、`format_previews`）；`TextAuditEngine` 在调用模型前抓取消息中最多 2 个链接摘要交给模型判断钓鱼/诈骗/色情等；配置 `[text_mod] link_check/link_timeout/link_max/preview_chars`；规则页文本审核面板加「检测消息中的链接」与超时；`tests/smoke.py check_linkpeek` 覆盖提取/私网拦截/重定向/解析/接入审核。
- ✅ ③（验证部分）入群验证增强：新增算式验证 `verify_mode=math`（随机加减法，回复数字答案）；`verify_max_attempts`（默认 3，0=不限）答错计次并提示剩余次数、达到上限按 `verify_kick` 移出并写 `verify-kick` 审计；`verify_remind_sec`（默认 60，0=关）到期前倒计时提醒一次（`verify-remind` 审计，提前量超过时限时按半程提醒）；`verifications` 表新增 `attempts/reminded/remind_at` 列（老库自动迁移）；策略页新增算式选项与两个输入框。
- ✅ ③（警告阶梯）警告与阶梯处罚：新表 `warnings`；`qqbot/warnings.py` WarningService（记一次警告 → 窗口内计数 → 达到 `warn_mute_at` 自动禁言 `warn_mute_minutes`、达到 `warn_kick_at` 自动移出，写 `warn-mute/warn-kick` 处置与审计，警告消息 @本人失败退回纯文本）；规则新增动作 `warn` / `recall_warn`；群策略新增 `warn_mute_at/warn_mute_minutes/warn_kick_at/warn_window_days/warn_text`；成员画像新增近 7 天警告次数卡片与最近警告表；`tests/smoke.py check_warnings`、`panel_http.py` 覆盖。
- ✅ ④ LLM 自然语言群管工具：新增 `qqbot/group_tools.py`（`TOOL_SYSTEM_PROMPT`、`parse_tool_call` 从模型回复提取受控 JSON、`resolve_target` @openid 优先/昵称唯一匹配、`execute_tool` 执行 mute/unmute/recall/warn）；仅群主/管理员（`author.member_role`）可触发，复用 `actions.run_group_action` 的 dry_run/白名单/权限/审计与 `WarningService`，写 `llm-tool` 审计；`[llm] tools_enabled` 默认关闭，对话页可开；`tests/smoke.py check_group_tools` 覆盖。
- ✅ ④（整窗批量审核）新增 `qqbot/batchaudit.py` BatchAuditEngine：每 interval 秒汇总窗口内新消息打包一次送模型，`parse_batch_verdict` 容错解析并只保留合法 id；命中按 recall/mute/recall_mute/none 处置（超出 115s 撤回窗口跳过撤回，同批同成员只禁言一次，已有 disposals 的消息跳过，失败下轮可重试）；配置 `[batch_audit] enabled/interval/window_seconds/action/minutes/max_messages/prompt`；规则页「整窗批量 AI 审核」面板（/panel/api/batchaudit）；`tests/smoke.py check_batchaudit`、`panel_http.py` 覆盖。
- 控制台版本号：`/api/me` 与 `settings()` 返回 `version`，侧栏底部与「设置 → 运行信息」显示 `QQBOT v1.25.0`。
- ✅ ⑥ 退群播报（2026-12-27，v1.29.0）：`qqbot/welcome.py` 复用欢迎引擎（新增 `submit_leave` 队列分支与 `handle_member_remove`），GROUP_MEMBER_REMOVE 事件按群策略 `leave_enabled`/`leave_text` 在群内播报，`{name}` 优先取事件昵称、次取本地成员表、都没有用「某位成员」（不把 openid 发进群）；机器人跳过；dry_run 只记审计；`bootstrap.py` 派发 GROUP_MEMBER_REMOVE；策略页新增「退群播报」开关与文案（≤400 字），批量下发并入「进退群播报」；`tests/smoke.py check_leave_notice`、`panel_http.py` 覆盖。
- ✅ ⑦ 词云 / 发言榜 / 签到打卡（2026-12-27，v1.30.0）：新增 `qqbot/wordcloud.py`（近似分词：URL/@/表情剥离、2~6 字中文整段成词、长段 3 字窗口切分、停用字与停用词过滤）；`qqbot/checkin.py` CheckinEngine（「签到」「打卡」指令单独受理不进规则/审核/对话；当天重复签到只提示；连续天数按日期间隔 1 天递推、断签重置；积分 = min(连续天数,7)；回执优先 @ 本人失败退回纯文本；dry_run 不落库只记审计）；`store.py` 新增 `checkins` 表与 `add_checkin/checkin_stats/member_checkin/checkin_rank/members_rank/message_texts`；面板群管理新增「数据」页签（发言榜条形、词云、签到统计与排名）与 `GET /panel/api/groups/{g}/insights?days=&limit=`；`tests/smoke.py check_insights_and_checkin`、`panel_http.py`、`panel_frontend.py`（live 群接口）、`panel_browser.py` 覆盖。
- ✅ ⑤ 入群申请群内按钮审批（2026-12-27，v1.27.0）：`store.py` 新增 `join_approvals` 表（token/group/member/join_request_id/risk_tips/is_bot/status/acted_by/created_at/done_at）与 `join_approve_notify`/`join_approve_text` 群策略键；`joinflow.py` JoinEngine 在 `join_approve_notify=1` 时为需人工处理的申请（manual 全部；auto 仅转人工的）发带「同意 / 拒绝」按钮的 Markdown 通知，按钮 `action.permission.type=1`（官方枚举：仅管理员可操作），data 为 `ja:<token>:approve|decline`；`handle_interaction` 校验 token 归属/有效期（24h）/点击者角色（`group_member` 可用时校验，接口 11253 不可用时 fail-open 依赖平台按钮权限），复用 `actions.run_group_action("approve")`（dry_run / allowed_groups / 审计一致），回应码 0/3（重复或过期）/5（非管理员）/1（失败），@点击管理员回执，写 `join-notify`/`join-approve`/`join-approve-denied` 审计；无按钮权限退回纯文本提示；事件重投按同群同申请人去重；`bootstrap.py` 把 INTERACTION_CREATE 同时派发 joinflow（`vf:`/`ja:` 前缀各自忽略）；策略页加入「群内按钮审批通知」开关与文案；`tests/smoke.py check_join_button`、`panel_http.py` 覆盖。

- ✅ ⑧ 不活跃成员清理（2026-12-27，v1.31.0）：基于本地 `members.last_seen` 实现「预览 + 勾选执行」两段式清理。`store.py` 新增 `count_members/inactive_members/count_inactive_members`（按 `last_seen < now - days*86400` 升序）；`panel/service.py` 新增 `inactive_members(g, days)`（候选与白名单跳过分列，days 1~3650）与 `inactive_cleanup(body)`（服务端重新校验候选资格，按 `MAX_KICK_BATCH=20` 分批走 `actions.run_group_action("kick")` 复用 dry_run/allowed_groups/权限/审计，`fail_openids` 计入 failed，写 `inactive-cleanup` 审计）；`panel/http.py` 新增 `GET /panel/api/groups/{g}/inactive?days=` 与 `POST /panel/api/groups/inactive/cleanup`；`groups.js` 成员页签新增「不活跃成员清理」区块（天数输入、预览、全选/勾选、确认框二次确认并重新预览）；`tests/panel_http.py` 覆盖预览过滤/白名单/参数校验/dry_run 403/移出与平台失败成员，`panel_frontend.py` live 群接口 +1（共 11），`panel_browser.py` 群页探测 `#inactiveDays`。限制：平台完整成员列表受 11253 约束，仅覆盖曾在本群发言的本地成员。

---

## 14. 独立审核记录（2026-12-27 建立）

机制：`docs/独立审核/README.md`（边界/模板/门禁）+ `tools/codex_review.py`（只读快照 → Codex CLI → 报告原样落档）。规则：中等及以上功能部署前送审；BLOCK 或含高危暂停部署，修复后送 `-r2` 复核，直到 0 阻断 / 0 高危；建议项记入本表或对应章节待办；纯文案/文档轮次可跳过并注明原因。用户已授权自动送审，无需逐次询问。

| 轮次 | 日期 | 版本 / 主题 | 审核方 | 结论 | 摘要 |
|---|---|---|---|---|---|
| R-20261227-01 | 2026-12-27 | v1.31.0 不活跃成员清理（补审，已上线） | Codex CLI（0.179.0，只读快照，16 分钟） | **PASS WITH WARNINGS** | 0 阻断 / 0 高危 / 4 建议（R-01 执行接口未校验 body 必须为对象，非对象 JSON 会 AttributeError→500；R-02 面板写接口沿用 Cookie+SameSite=Lax，无显式 CSRF Token；R-03 清理按钮提交期间未禁用、无幂等键；R-04 候选资格只在批处理循环前重算一次，200 人分批期间成员状态变化不复查）；UX 中 1（清理区文案出现 member_openid / 11253 / dry_run 等术语）；UX 低 1（失败 toast 只有人数、无逐成员原因，接口已返回 failed 明细）；覆盖表 13 项全部「已实现」；审核方实跑 py_compile / panel_http / panel_frontend / layers / smoke / node --check 全通过；报告 `docs/独立审核/报告/R-20261227-01-codex.md` |

**R-20261227-01 遗留建议（待随后续版本处理，不阻塞上线）**：
- R-01：`POST /panel/api/groups/inactive/cleanup` 对非对象 JSON body（`[]`/`null`/字符串）应返回 400 而非 500；可在 `inactive_cleanup` 入口加 `isinstance(body, dict)` 校验（或 `_body()` 统一收敛）。
- R-03：前端「移出所选成员」提交期间禁用按钮并防重复点击。
- R-04：分批执行前逐批复核候选资格，或在接口层明示采用统一快照。
- UX 中：新增面板区块文案避免暴露 `member_openid` / `11253` / `dry_run` 等术语（`web/panel/js/views/groups.js` 清理区与提示语）。
- UX 低：失败 toast 补充逐成员原因（或提示到审计查看）。
- R-02（面板全局写接口 CSRF 加固）为既有架构议题，单列评估，不随本轮处理。

**R-20261227-01-r1 修复（v1.31.1）**：已修复 R-01（`inactive_cleanup` 入口 `isinstance(body, dict)` 校验 → 非对象 JSON 返回 400）、R-03（`#inactCleanupBtn` 提交期间禁用并改文案，防止重复点击）、R-04（每批执行前重新读取候选资格，批次间重新活跃/加白名单者转入 ignored 且不再调用平台）、UX 中（清理区文案改为面向使用者的叙述，表头「成员编号」替代 `member_openid`，去掉 11253/dry_run/接口说明）、UX 低（失败 toast 带原因摘要）；测试补非对象 body → 400 与 21 人两批中途重新活跃场景；静态版本 `20261227e → 20261227f`。R-02（面板全局 CSRF Token/Origin 校验）为既有架构议题，暂不随本轮处理。提交 `R-20261227-01-r2` 复核报告待补。

**R-20261227-01-r2 复核（v1.31.1，Codex CLI 只读快照，7.5 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 2 建议；UX 中 1 低 1）：R-01/R-03/R-04/文案/静态版本均「已实现」；残余 R2-01（确认弹窗阶段仍可连点导致并发 POST，需前端 in-flight 闸门 + 服务端幂等/互斥）、R2-02（fetch 网络异常未 toast）；R-02 全局 CSRF 仍保留为既有议题。报告 `docs/独立审核/报告/R-20261227-01-r2-codex.md`。

**R-20261227-01-r2 修复（v1.31.2）**：R2-01（前端 `_inactiveBusy` 模块级闸门覆盖确认弹窗阶段；服务端 `PanelService._inactive_busy` 按群互斥，并发请求返回 400「该群正在执行不活跃清理，请稍后再试」）、R2-02（`inactiveCleanup` 内 `api()` 加 try/catch，网络异常 toast「网络异常，请稍后重试」）；测试补同群并发互斥（阻塞首个请求期间第二个 400，平台只调用一次）；静态版本 `20261227f → 20261227g`。提交 `R-20261227-01-r3` 复核。

**R-20261227-01-r3 复核（v1.31.2，Codex CLI 只读快照，6.8 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 2 建议；UX 低 1）：R2-01 前端闸门/服务端按群互斥/异常释放、R2-02 网络异常提示与按钮恢复均「已实现」；`_inactive_cleanup_do` 拆分未改变分批/资格复核/审计；残余 R3-01（群成员页其它区域仍显示 `11253` / `member_openid`，属旧有文案，纳入待办）、R3-02（并发测试未显式断言平台 kick 调用次数，纳入待办）；报告 `docs/独立审核/报告/R-20261227-01-r3-codex.md`。**门禁通过，v1.31.2 已部署上线**（容器 healthy、静态 21/21 一致、缓存 no-cache、`panel_frontend --live` 24+11 通过、`panel_browser` 13 页通过）。

**R-20261227-01-r4 修复（v1.31.3，待复核/未部署）**：
- R3-01：`web/panel/js/views/groups.js` 平台成员/降级活跃成员/黑名单/本地成员表表头 `member_openid` →「成员编号」；搜索框与拉黑输入框占位符同步；「白名单能力（11253）」文案改为「平台成员列表权限未开放」「平台黑名单接口权限未开放」；`next_cursor` 提示改为「还有下一页成员未显示」；`qqbot/panel/service.py::platform_members()` 降级 reason 改为「平台成员列表权限未开放，已改为显示最近 24 小时活跃成员」。
- R3-02：`tests/panel_http.py` 并发互斥测试新增 `lock_calls` 计数并断言 `lock_calls == [("INACT-LOCK",)]`（被拒的第二个请求不触达平台）。
- R-02（面板全局写接口 CSRF）：`PanelService.csrf_for(token)` 由会话 Cookie 派生 `HMAC-SHA256(key, b"csrf|" + token)[:32]`（无状态，随会话过期/改密码失效）；`GET /panel/api/me` 与登录响应下发 `csrf`；`http.py` 新增 `_origin_ok()`（所有 POST 入口先校验：`Sec-Fetch-Site: cross-site` 拒绝；`Origin`/`Referer` 主机名须与 `Host` 一致，`Host` 带端口时端口也须一致；`Origin: null`/缺 Host 拒绝）与 `_csrf_ok()`（已登录 POST 必须带 `X-CSRF-Token`，常量时间比较，失败 403「CSRF 校验失败，请刷新页面后重试」）；`/panel/api/prompt/star/dismiss` 从鉴权前移到鉴权+CSRF 之后；`web/panel/js/core.js` 的 `api()` 对非 GET 请求附带 `X-CSRF-Token`，从成功响应 `data.csrf` 更新，`showLogin()` 清空。测试：`call()` 自动附带 Token；新增无 Token/错 Token/跨站 Origin/`Sec-Fetch-Site: cross-site` 均 403、`/me` 返回 Token 一致、同源+正确 Token 200、login 跨站 Origin 403。
- 送 `R-20261227-01-r4` 复核。

**R-20261227-01-r4 复核（v1.31.3，Codex CLI 只读快照，22 分钟）→ BLOCK**（0 阻断 / 1 高危 / 6 建议；UX 中 3 低 1）：R3-01 部分、R3-02 与 R-02 登录后 CSRF 主链路已实现；高危 R4-01（未初始化实例的 `/panel/api/setup` 仅靠 Origin 校验，远程普通 HTTP 客户端可抢先初始化接管，且检查与写入无互斥）；建议 R4-02（Origin 仅比主机名、未比协议/端口，非法端口抛异常）、R4-03（`/star/check` 强制检测无冷却）、R4-04（黑名单等报错仍暴露 11253）、R4-05（拉黑/移出确认框不含成员编号、空输入先弹确认）、R4-06（平台成员表不参与搜索且无下一页入口）、R4-07（黑名单分页仍显示 next_cursor、复制提示仍写 openid）；报告 `docs/独立审核/报告/R-20261227-01-r4-codex.md`。按门禁暂停部署，修复后送 r5。

**R-20261227-01-r4 修复（v1.31.4，待复核）**：
- R4-01（高危）：`PanelService` 在未初始化时生成一次性引导令牌（`secrets.token_urlsafe(18)`），落盘 `data/panel_setup_token.txt`（0600）并在启动日志打印；`do_setup()` 校验令牌（`hmac.compare_digest`）且整段在 `_setup_lock` 内执行，成功后令牌清空并删除令牌文件；`setup.html` 增加「初始化令牌」输入框；测试补：无 Origin 无令牌 403、错令牌 403、跨站 403、并发两请求持同一令牌仅一个 200 一个 403、成功后令牌文件删除且再调 403「已完成初始化」。
- R4-02：`_origin_ok()` 改为按同源定义比较协议+主机+端口（`X-Forwarded-Proto` 决定代理后协议与默认端口），`urlsplit/port` 异常兜底返回 False；测试补异端口、异协议、`Origin: null`、代理 Host 去端口 + X-Forwarded-Proto、非法 Host 端口返回 403 不抛异常。
- R4-03：`/star/check` 加全局 5 秒冷却 + `star_lock` 单飞锁，冷却内降级为非强制读取。
- R4-04：`friendly_error()` 对 11253 改为「当前机器人暂未获得该功能的平台权限，请联系管理员在 QQ 开放平台开通后重试」，界面不再出现 11253；`tests/panel_http.py` 与 `tests/smoke.py` 断言同步为含「权限」且不含「11253」。
- R4-05：`act()` 对移出/禁言/拉黑/移出黑名单先 `splitList` 校验成员编号非空（空则 toast「请填写成员编号」不再弹确认），确认框列出操作人数与前 5 个编号并注明不可撤销；`actions.py` 缺参提示改为「请填写成员编号」。
- R4-06：`filterMembers()` 同时过滤本地成员表与平台成员表；`platTable` 下一页改为「加载下一页」按钮，`loadPlatMembers(cursor)` 携带 `cursor` 请求并合并结果，加载中禁用按钮、失败恢复并 toast。
- R4-07：黑名单/公告分页文案去 `next_cursor`；`copyText` 提示改为「已复制成员编号」；其余页面（总览/审批策略/指令面板/共享名单/群信息）面向用户的 `openid` 字样统一改为「成员编号 / 群编号」。静态版本 `20261227h → 20261227i`。
- 送 `R-20261227-01-r5` 复核。

**R-20261227-01-r5 复核（v1.31.4，Codex CLI 只读快照，24.8 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 7 建议；UX 中 3 低 2）：R4-01 初始化接管高危已闭环，R4-02/R4-03/R4-04/R4-05 已实现，R4-06/R4-07 部分实现；残余建议：R5-01（加载下一页时 `box.querySelector("button.btn")` 命中首行「画像」按钮而非分页按钮，且可连点重复追加）、R5-02（加载后重渲染未重新应用搜索过滤）、R5-03（「解除全员」确认标题仍为全员禁言、禁言无时长、所有确认都带不可撤销）、R5-04（空状态/群主信息等仍有 group_openid/union/USER_OPENID 字样，setup 页写「三项信息」实为四项）、R5-05（`/star/check` 阻塞锁等待可堆积线程）、R5-06（令牌文件先写后 chmod、失败静默，/setup 未捕获 OSError）、R5-07（缺冷却/文件权限/前端 DOM 自动化测试）；报告 `docs/独立审核/报告/R-20261227-01-r5-codex.md`。**门禁通过，v1.31.4 已部署上线**（容器 healthy、静态 21/21 一致、缓存 no-cache、`panel_frontend --live` 24+11 通过、`panel_browser` 13 页 + 主题切换通过，静态 v=20261227i）。

**R-20261227-01-r6 修复（v1.31.5，待复核）**：
- R5-01：平台成员分页按钮固定 `id="platMoreBtn"`，`loadPlatMembers` 精确选择该按钮；新增 `_platLoading` 重入闸门（连点/并发直接返回）；合并结果按 `member_openid` 去重；
- R5-02：`renderPlatMembers()` 重渲染后调用 `filterMembers()`，加载成功/失败/重渲染均保持当前搜索过滤；
- R5-03：`act()` 按动作与参数生成确认标题与后果——`mute-all` 依 `params.enable` 显示「全员禁言 / 解除全员禁言」，`mute` 附「禁言时长：N 分钟」，仅移出/拉黑/移出黑名单提示不可撤销，其余操作不再误带；
- R5-04：清除成员页 `group_openid`/`union：`/「平台成员接口」「平台黑名单接口」等措辞，指令面板占位符改「输入用户编号 / 输入群编号」，初始化页说明改为「初始化令牌与三项配置信息」；
- R5-05：`StarService.cached_status()` 返回缓存或不触发网络检查的占位状态；`/star/check` 改为 `star_lock.acquire(blocking=False)` 非阻塞单飞，已有检测进行中立即返回 `checking` 占位，冷却内不重复检测；
- R5-06：初始化令牌文件改用 `tempfile.mkstemp`（POSIX 0600）写入后 `os.replace` 原子替换，失败记录 `setup_token_written()` 并在启动日志如实说明；`/panel/api/setup` 捕获 `OSError` 返回 500「无法保存配置…」且保留令牌供重试；
- R5-07：`tests/panel_http.py` 新增守卫用例——POSIX 令牌文件 0600、令牌落盘失败不崩溃且标记未落盘、配置 OSError→500 保留令牌后重试成功、`/star/check` 冷却与并发单飞（并发只触发一次真实检测且另一请求立即返回 checking）；`tests/panel_frontend.py` 新增 R5-01~R5-04 静态契约断言。静态版本 `20261227i → 20261227j`。
- 送 `R-20261227-01-r6` 复核。

**R-20261227-01 遗留待办（r5，已在 v1.31.5 处理并送 r6）**：R5-01 分页按钮精确定位 + 防重入 + 按 member_openid 去重；R5-02 重渲染后恢复搜索过滤；R5-03 按 action/参数生成确认标题与后果说明（解除全员、禁言时长）；R5-04 清除 group_openid/USER_OPENID/union 等界面术语并修正 setup 文案；R5-05 `/star/check` 改非阻塞/共享进行中结果；R5-06 令牌文件安全创建（0600）+ 落盘状态如实返回 + `/setup` 捕获 OSError 返回可读错误；R5-07 补冷却/权限/前端 DOM 测试。

**R-20261227-01-r6 复核（v1.31.5，Codex CLI 只读快照，19.9 分钟）→ BLOCK**（0 阻断 / 1 高危 / 5 建议；UX 高 1 中 2 低 3）：R5-01/R5-03/R5-04 已实现，R5-02/R5-05/R5-06/R5-07 部分实现；高危 R6-01（首次无凭证启动时 `BotRuntime` 构造即把 pipeline 回调置 `None`、跳过引擎启动、webhook signer 为 `None`，`/panel/api/setup` 仅改配置与令牌，初始化完成后机器人不处理消息且 webhook 返回 503，页面却提示「保存后立即生效，无需重启」）；建议 R6-02（`cached_status()` 占位同时返回 `starred:true` 与 `checking:true`，前端误报「验证通过」）、R6-03（单飞锁只在 POST `/star/check`，GET `/star` 与软提示 `checked()` 绕过锁与冷却）、R6-04（`PermissionError` 被令牌校验分支截获返回 403 原始错误）、R6-05（平台成员请求无 catch，网络异常后按钮卡在加载中）、R6-06（前端契约仅源码子串检查，缺行为测试）；报告 `docs/独立审核/报告/R-20261227-01-r6-codex.md`。按门禁暂停部署，修复后送 r7。

**R-20261227-01-r7 修复（v1.31.6，待复核）**：
- R6-01：`BotRuntime` 抽出 `_start_services()` 与幂等 `activate()`（加 `_start_lock`/`_started`）；`activate()` 补建 `Signer` 并回写 `webhook_httpd.routes[webhook_path]["signer"]` 与 `httpd.signer`，热绑定 `pipeline.on_message/on_event`，启动各引擎与调度器；`run_server` 与多实例 `run_all` 启动前把 webhook server 挂到 runtime；`build_panel(..., on_initialized=self.activate)` → `PanelService.on_initialized`，`do_setup` 成功后调用并返回 `activated`/`restart_required`；初始化页仅在 `restart_required=false` 时跳转，失败如实提示「配置已保存，请重启服务后生效」；
- R6-02：`StarService.cached_status()` 占位改为 `starred: False, checking: True`；前端 `starGate()` 对 `checking` 单独提示「尚未完成检测，请点击重新检测」，`recheckStar()` 仅 `starred && !d.checking` 才算通过；
- R6-03：冷却（5 秒）+ 非阻塞单飞锁下沉到 `StarService.refresh()`，12 小时缓存保留；`status(force=False)`（GET `/star`、软提示）只读缓存/占位不触网；`checked()` 改为仅读缓存；POST `/star/check` 直接调 `star_status(force=True)`，移除 `_Server` 侧第二套锁；
- R6-04：`PanelService.do_setup` 捕获配置写入 `OSError`（含 `PermissionError`）包装为 `SetupWriteError`，HTTP 层先捕 `SetupWriteError` → 500 可读提示、保留令牌，`PermissionError` 分支只用于令牌/状态校验 → 403；
- R6-05：`loadPlatMembers()` 增加 `catch`：翻页失败恢复原列表并 toast「网络请求失败，请重试」，首次加载失败显示可重试空态，`finally` 释放重入闸门；
- R6-06：`tests/panel_http.py` 增加 R6-02/R6-03（GET 不触网、占位 `starred=False`、GET/POST 混合并发只检测一次）、R6-04（`PermissionError` → 500 保留令牌）、R6-01（真实 `BotRuntime` 首启 → setup → 回调/验签/引擎/op=13 校验、重复 activate 幂等）；`tests/panel_frontend.py` 增加 checking 分支、平台成员异常兜底、不可逆文案、setup 去内部路径 4 条契约；
- UX：初始化页不再暴露 `data/panel_setup_token.txt`、`config.toml`，令牌错误文案改为「请查看服务端启动日志获取一次性令牌」；「移出黑名单」确认改为「移出后仍可再次拉黑」，仅移出/拉黑提示不可撤销。静态版本 `20261227j → 20261227k`。
- 送 `R-20261227-01-r7` 复核。

**R-20261227-01 遗留待办（r6，已在 v1.31.6 处理并送 r7）**：R6-01 初始化后热启动（webhook 验签/回调/引擎/调度器）+ 页面如实提示；R6-02 占位不得满足星标门槛；R6-03 星标守卫下沉覆盖所有入口；R6-04 配置写入权限错误不再误判 403；R6-05 平台成员请求异常兜底；R6-06 补行为性测试（首启热启动、混合并发、PermissionError、前端契约）。

**R-20261227-01-r7 复核（v1.31.6，Codex CLI 只读快照，12.6 分钟）→ BLOCK**（0 阻断 / 2 高危 / 4 建议；UX 高 1 中 1 低 1）：R6-01/R6-02/R6-04/R6-05/R6-06/UX 项已实现，R6-03 部分；高危 R7-01（`refresh()` 无论 force 均先命中 12 小时缓存，失败结果 12 小时内无法通过「重新检测」刷新）、R7-02（`cached_status()`/`checked()` 不校验 12 小时 TTL，过期 `starred=True` 缓存永久放行）；建议 R7-03（`activate()` 先开放 signer 再绑定回调/启动服务，存在验签通过但被吞事件窗口与失败不回滚）、R7-04（`recheckStar()` 无 try/catch，断网停在「检测中…」）、R7-05（初始化页仍绝对承诺「无需重启」）、R7-06（测试缺失败重测/TTL 过期/签名事件回调/调度器线程存活/失败回滚）；报告 `docs/独立审核/报告/R-20261227-01-r7-codex.md`。按门禁暂停部署，修复后送 r8。

**R-20261227-01-r8 修复（v1.31.7，待复核）**：
- R7-01：`StarService.refresh(force=False)`——`status(force=True)`（POST `/star/check`）传 `force=True` 跳过 12 小时缓存，仅保留 5 秒冷却与非阻塞单飞；失败结果不再挡住用户点 Star 后的重新检测；
- R7-02：抽出 `_fresh_cache(now)` 统一校验 12 小时 TTL；`cached_status()` 与 `checked()` 仅使用未过期缓存，过期返回 `starred=False, checking=True` 占位/`None`，公开 GET 不再被过期成功缓存长期放行；
- R7-03：`activate()` 调整顺序——先热绑定 `pipeline.on_message/on_event` 并 `_start_services()`，成功后才发布 `signer` 与回写路由；启动异常时回滚回调、不发布 signer、不置 `_started`；
- R7-04：`recheckStar()` 增加 `try/catch`，请求 reject 时提示「网络请求失败，请重试」；
- R7-05：初始化页副标题改为「保存后会自动生效；若自动启动失败，将提示您重启服务」；
- R7-06：`tests/panel_http.py` 增加失败→冷却→重测成功（`False → 冷却内不触网 → 冷却后可刷新为 True`）、13 小时过期缓存 GET 返回占位且 `checked() is None`、真实签名事件 POST 进入 pipeline 并触达热绑定 `on_message`、调度器/引擎线程存活、显式 `routes` 多实例回写、`_start_services` 失败回滚断言；`tests/panel_frontend.py` 增加 `recheckStar` 兜底与初始化页无「无需重启」契约。静态版本 `20261227k → 20261227l`。
- 送 `R-20261227-01-r8` 复核。

**R-20261227-01 遗留待办（r7，已在 v1.31.7 处理并送 r8）**：R7-01 强制重测跳过缓存；R7-02 缓存 TTL 校验；R7-03 热启动顺序与失败回滚；R7-04 重测异常兜底；R7-05 初始化页文案一致性；R7-06 失败重测/TTL/签名事件/线程/回滚测试。

**R-20261227-01-r8 复核（v1.31.7，Codex CLI 只读快照，9.5 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 2 建议；UX 中 1）：R7-01~R7-06 全部已实现，离线测试通过，未发现阻断/高危；建议 R8-S1（`activate()` 热启动中途失败只回滚回调，已启动线程未回收）、R8-S2（`recheckStar()` 对 500/502 等 `{ok:false}` 回落成「还没检测到 Star」，应提示服务错误）；报告 `docs/独立审核/报告/R-20261227-01-r8-codex.md`。门禁已通过，按惯例先处理建议后送 r9 复核再部署。

**R-20261227-01-r9 修复（v1.31.8，待复核）**：
- R8-S1：`BotRuntime._start_services()` 记录本轮已启动服务列表 `_started_services`；新增 `_rollback_services()` 在 `activate()` 启动失败时逆序 `stop()` 已启动线程并清空 `scheduler`，随后回滚 pipeline 回调、不发布 signer；
- R8-S2：`recheckStar()` 在 catch 后增加 `if (!j.ok)` 分支，显示 `j.error` 或「检测服务请求失败，请稍后重试」，不再误报为未点 Star；
- 测试：`tests/panel_http.py` 增加 R8-S1 部分启动失败场景（`verify.start` 抛错 → 已启动的 engine/flood 线程被回收、`scheduler is None`、回调/signer 回滚）；`tests/panel_frontend.py` 增加 recheckStar 服务端错误分支契约。静态版本 `20261227l → 20261227m`。
- 送 `R-20261227-01-r9` 复核（通过即部署 v1.31.8）。

**R-20261227-01 遗留待办（r8，已在 v1.31.8 处理并送 r9）**：R8-S1 部分启动失败线程回收；R8-S2 重新检测服务端/网关错误提示。

**R-20261227-01-r9 复核（v1.31.8，Codex CLI 只读快照，11.8 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 3 建议；UX 低 1）：R8-S1、R8-S2 均已实现，未发现阻断/高危；残余建议（低优先，记入待办）：R9-S1（部分启动失败测试未覆盖全部已启动服务与逆序 stop、未覆盖 scheduler 启动后失败）、R9-S2（前端错误分支仅字符串契约，建议用 Node 模拟三态返回做行为测试）、R9-S3（`j.error` 直接展示，非 JSON 的 500/502 HTML 片段可能原样显示，应清洗为统一提示）；报告 `docs/独立审核/报告/R-20261227-01-r9-codex.md`。**门禁通过（0 阻断 / 0 高危），v1.31.8 已部署上线**：容器 running/healthy、面板与回调 HTTP 200、静态 21/21 一致、`index v=20261227m`、实测 `Cache-Control: no-cache, must-revalidate`（部署脚本 --check 的服务端回环 curl 偶发超时显示「(无)」，直连公网与 `panel_frontend --live` 均确认正确）、`panel_frontend --live`（24 只读 + 11 群接口）通过、`panel_browser`（13 页 + 主题切换）通过。

**R-20261227-01 遗留待办（r9 低优先，未阻塞上线）**：R9-S1 用可记录调用顺序的假服务补全回滚测试（含 scheduler 启动后失败）；R9-S2 用 Node 对 `recheckStar` 的 `{ok:false}`/空 error/reject 三态做行为测试；R9-S3 前端展示错误前过滤 HTML/超长文本，统一为「检测服务请求失败，请稍后重试」。

**R-20261227-01-r10 修复（v1.31.9，待复核）**：
- R9-S1：`tests/panel_http.py` 0h 改为假服务记录 `start/stop` 调用顺序——覆盖 engine/flood/welcome/verify/report/checkin/joinflow/scheduler 全部启动项，`chat` 启动失败时断言逆序 `stop`、`_started_services` 清空、`scheduler is None`、回调/signer 回滚；另增 `scheduler` 自身启动失败场景断言此前服务全部回收且 scheduler 不入列；
- R9-S2：新增纯函数模块 `web/panel/js/starmsg.js`（`starRecheckOutcome(j, rejected)` / `safeStarError(err)`），`recheckStar()` 改用该模块；`tests/panel_frontend.py` 用 Node `--input-type=module` 直接执行行为测试（`{ok:false,error}` 正常提示、HTML/空 error/超长/异常前缀/HTTP 状态清洗、reject、`checking` 占位、成功通过、未点 Star 文案）；
- R9-S3：`safeStarError()` 对 HTML、异常类型前缀、`HTTP 5xx`、超长文本统一返回「检测服务请求失败，请稍后重试」；原始 `j.error` 仅 `console.warn` 写日志。静态版本 `20261227m → 20261227n`，前端模块 16 个。
- 送 `R-20261227-01-r10` 复核（通过即部署 v1.31.9）。

**R-20261227-01 遗留待办（r9 三条低优先建议，已在 v1.31.9 处理并送 r10）**：R9-S1 全量回滚顺序测试；R9-S2 前端三态行为测试；R9-S3 错误文本清洗。

**R-20261227-01-r10 复核（v1.31.9，Codex CLI 只读快照，15.1 分钟）→ PASS WITH WARNINGS**（0 阻断 / 0 高危 / 2 建议；UX 中 1 低 1）：R9-S1、R9-S2 已完整实现，R9-S3 部分实现；建议 R10-S1（`safeStarError` 正则要求前置 ASCII 字符，纯 `Error:`/`Exception:` 未清洗，测试被 200 字符长度条件掩盖）、R10-U1（未配置 GitHub 用户名时显示「未配置 GitHub 用户名（[about] star_user）」，暴露内部配置项）；报告 `docs/独立审核/报告/R-20261227-01-r10-codex.md`。门禁通过（0 阻断 / 0 高危），按惯例处理建议后送 r11。

**R-20261227-01-r11 修复（v1.31.10，待复核）**：
- R10-S1：`web/panel/js/starmsg.js` 正则改为 `(?:[A-Za-z_$][\w$.]*)?(?:Error|Exception)\b`（允许空前缀）；`tests/panel_frontend.py` Node 行为测试拆分 `Error:`、`Exception:`、`RuntimeError:`、`HTTP 404/502`、`<!doctype`、`<?xml`、80/81 字符边界与正常中文/配置缺失提示断言；
- R10-U1：`qqbot/star.py` 与 `web/panel/app.js` 未配置用户名文案改为「尚未配置 GitHub 用户名，请联系部署者完成配置」，不暴露 `[about]`/`star_user`；`tests/panel_http.py` 增加 `StarService.cached_status()` 断言不含内部标识。静态版本 `20261227n → 20261227o`。
- 送 `R-20261227-01-r11` 复核（通过即部署 v1.31.10）。

**R-20261227-01 遗留待办（r10 两项建议，已在 v1.31.10 处理并送 r11）**：R10-S1 异常前缀正则与边界测试；R10-U1 未配置用户名文案去内部标识。

**R-20261227-01-r11 复核（v1.31.10，Codex CLI 只读快照，16.0 分钟）→ PASS**（0 阻断 / 0 高危 / 0 建议；UX 高 0 中 0 低 0）：R10-S1、R10-U1 均完整实现，独立边界矩阵 9/9 通过，无残留问题；报告 `docs/独立审核/报告/R-20261227-01-r11-codex.md`。**门禁通过，v1.31.10 已部署上线**：容器 running/healthy、面板与回调 HTTP 200、静态 22/22 一致、`index v=20261227o`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）通过、`panel_browser`（13 页 + 主题切换）通过。

---

## 15. 同类项目复研（2026-12-29）与可做清单

调研对象（GitHub，QQ 官方机器人 / 群管方向，2026-12 仍在维护）：

| 项目 | 形态 | 规模 | 与本项目的关系 |
|---|---|---|---|
| [muyangplus/qq-group-ops](https://github.com/muyangplus/qq-group-ops) | TS / Node，官方 API，Apache-2.0 | 890+ 提交，功能最全 | 最直接同类（同为官方 API 自托管平台，非插件） |
| [zcj-ui/astrbot_plugin_group_guardian](https://github.com/zcj-ui/astrbot_plugin_group_guardian) | Python，AstrBot 插件，MIT | 38★，28 项群管 + AI 审核 | 审核与权限分层设计参考 |
| [Canoe16type/astrbot_plugin_qq_group_manager](https://github.com/Canoe16type/astrbot_plugin_qq_group_manager) | Python，AstrBot 插件，MIT | 3★ | 举报/审核/群规模板参考 |
| [ZomebieMask/astrbot_plugin_zm_qqgroupmgr](https://github.com/ZomebieMask/astrbot_plugin_zm_qqgroupmgr) | Python，AstrBot 插件，MIT | 2★ | 禁言续期、抽奖、工单参考 |
| [Zxin-Pro/astrbot_plugin_qq_group_guard](https://github.com/Zxin-Pro/astrbot_plugin_qq_group_guard) | Python，AstrBot 插件，MIT | 0★ | 整窗 LLM 审核、阶梯处罚、消息模板参考 |
| [CyreneLian/astrbot_plugin_qq_group_admin](https://github.com/CyreneLian/astrbot_plugin_qq_group_admin) | Python，AstrBot 插件 | 4★ | LLM 工具权限矩阵、二段确认参考 |
| [zaofan-make/dsh-qqbot](https://github.com/zaofan-make/dsh-qqbot) | TS，DSH 插件增强 | 295★ | 表情包库、远程审批卡、群友记忆参考 |

> 说明：以上仅基于公开 README 的功能级调研，未审计源码。AstrBot / NapCat 系插件的多数指令（改名片、设头衔、删群公告、设精华、群文件、完整成员列表、加群方式）依赖 OneBot 协议端扩展，**QQ 官方 OpenAPI 不提供**，本项目只采纳官方能力范围内可落地的部分。

### 15.1 可做清单（按性价比排序）

| # | 建议 | 价值 | 官方 API 可行性 | 现状 |
|---|---|---|---|---|
| 1 | **处罚申诉与复核闭环**：处置记录支持当事人申诉（群内指令或按钮），管理员在面板「待复核」审批，可撤销处罚/解除禁言/移出黑名单 | 高 | 高：纯本地流程 + 已有 disposals/待复核/actions 回滚 | 无（仅有管理员侧误判标记与回滚） |
| 2 | **违禁词词库管理**：面板维护脏话/广告词库，支持批量导入、启停、即时生效（无需重启），规则命中来源可追溯到词条 | 高 | 高：本地表 + 现有 rules 引擎 5 秒缓存 | 无（规则需逐条手建） |
| 3 | **举报/反馈工单**：群友 `/反馈` 或私信提交，进入面板工单列表，支持指派、状态流转、回复与导出 | 中高 | 高：私信需平台私聊权限（个人主体仅体验用户） | 部分（`/举报` 仅进待复核，无状态流转） |
| 4 | **规则「试一试」与按时段生效**：编辑规则时用样例文本预演命中与动作；规则可设生效时段（如仅夜间严管） | 中高 | 高：纯本地 | 部分（有命中测试，无时段） |
| 5 | **消息模板与群规模板**：欢迎/警告/处罚/验证等文案统一模板管理，支持占位符 `{name}/{reason}/{action}`；一套群规模板（基础/严格/宽松）一键应用到多群 | 中高 | 高：本地模板表 + 现有群策略 | 部分（各策略分散写文案，无模板体系） |
| 6 | **禁言列表与续期**：面板查看当前禁言中成员与剩余时长；对超长禁言按平台 30 天上限自动分段续期 | 中 | 高：本地禁言表 + scheduler | 部分（有自动解禁，无列表与续期） |
| 7 | **群投票 / 活动报名 / 信息收集表**：群内按钮投票到点公布；活动报名（名额/候补）；表单在私信填写、面板导出 | 中 | 中高：按钮交互已有基建；私信受主体限制 | 无 |
| 8 | **抽奖**：管理员发起，成员点按钮参与，到点开奖并公示 | 中 | 中高：按钮 + 本地表 | 无 |
| 9 | **通知中心 / 日报周报**：按话题订阅（入群申请/处罚/举报）推送到管理员私信；每日/每周汇总群数据 | 中 | 中：私信权限受限，可先做面板内收件箱 | 无 |
| 10 | **成员档案增强**：进/退群次数、首次出现时间、备注与标签、导出 CSV | 中 | 高：本地成员表扩展 | 部分（有画像，无进出群统计与导出） |
| 11 | **新版本提醒**：面板检测 GitHub 最新 Release，提示更新内容与升级命令 | 低中 | 高：GitHub API（需出网） | 无 |
| 12 | **表情包库**：群内图片自动打标入库，按关键词/语义检索发图 | 低中 | 高：本地 + 视觉模型，复用图片归档 | 无（图片归档仅浏览） |
| 13 | **WebSocket 长连接接收**：无需公网回调，本地/内网部署可用 | 低中 | 中：需官方长连接通道与重连/心跳实现 | 无（仅 Webhook） |
| 14 | **敏感词变体与伪装检测**：零宽字符、同形字、逐字空格、带圈字符伪装的链接与广告词 | 中 | 高：纯本地归一化 + 现有审核预筛 | 部分（有正则与链接检测，无变体归一化） |

### 15.2 明确不做（与同类保持一致）

- 不接第三方协议端（NapCat / OneBot），改名片、设头衔、删群公告、设精华、群文件等官方未开放能力不做假动作。
- 不做插件市场 / 多平台适配 / 模型路由平台。

### 15.3 建议下一轮优先级

① 处罚申诉与复核闭环 → ② 违禁词词库管理 → ③ 规则试一试 + 时段 → ④ 消息/群规模板 → ⑤ 禁言列表与续期。前四项均为纯本地能力，不依赖平台新增权限，可立即开工；⑤~⑭ 需按官方能力与主体权限逐项评估。

### 15.4 排期登记（2026-12-30）

14 项全部登记在案，按批次推进；每批完成后在本节追加落地记录，未开工项保留原文以便追溯。

| 批次 | 项目 | 状态 | 版本 |
|---|---|---|---|
| 第 1 批 | ① 处罚申诉与复核闭环 | ⚠️ 已降级为预览、默认关闭（5 轮审核未通过，详见 §15.6） | v1.32.5 关闭态 |
| 第 2 批 | ② 违禁词词库管理 | ✅ 已完成，随 v1.32.5 上线 | v1.32.1 |
| 第 2 批 | ③ 规则「试一试」与按时段生效 | ✅ 已上线（审核 PASS WITH WARNINGS） | v1.33.0 |
| 第 3 批 | ④ 消息模板与群规模板 | 待开工 | — |
| 第 3 批 | ⑤ 禁言列表与续期 | 待开工 | — |
| 第 4 批 | ⑥ 群投票 / 活动报名 / 信息收集表 | 待评估 | — |
| 第 4 批 | ⑦ 抽奖 | 待评估 | — |
| 第 4 批 | ⑧ 通知中心 / 日报周报 | 待评估 | — |
| 第 5 批 | ⑨ 成员档案增强（进出群次数 + CSV 导出） | 待评估 | — |
| 第 5 批 | ⑩ 新版本提醒 | 待评估 | — |
| 第 6 批 | ⑪ 表情包库 | 待评估 | — |
| 第 6 批 | ⑫ WebSocket 长连接接收 | 待评估（依赖官方长连接通道） | — |
| 第 6 批 | ⑬ 敏感词变体与伪装检测 | 待评估 | — |
| 第 7 批 | ⑭ 举报/反馈工单（含状态流转与指派） | 待评估（私信受主体权限限制） | — |

> 编号与 §15.1 一致（§15.1 按性价比排序，本节按推进批次重排）。批次划分原则：先做纯本地、零平台依赖、能立即闭环的项；涉及按钮交互或私信的项放后，需先确认平台权限。

### 15.5 第 1 批落地：处罚申诉与复核闭环（v1.32.0）

**目标**：被处置的当事人可以在群里发起申诉，管理员在面板统一审批；通过后自动撤销处罚（解禁 / 移出黑名单 / 标记误判回滚）。

**范围**：
- 群内指令：`/申诉 理由`（引用被处罚消息或直接说明），进入 `appeals` 表与待复核队列的「申诉」页签。
- 面板：待复核页新增「申诉」页签，展示申诉原因、原处置动作与时间、当事人、证据消息；支持「通过（撤销处罚）」「驳回（附理由）」「忽略」。
- 撤销动作按原处置类型分派：`mute` → 解禁；`blacklist-add` → 移出黑名单；`recall`/`warn` → 标记误判；`report` 类不适用。
- 回执：受理与结果都在群内 @ 当事人；dry_run 下只留审计不发消息。
- 防刷与去重：同一处置记录只能申诉一次，同一成员 10 秒防刷。

**不做**：不开放普通成员查看他人处置记录；不做申诉升级到多级审批。

**落地记录（2026-12-30，v1.32.0）**：
- `qqbot/appeal.py` AppealEngine：`parse_appeal_command()`（`/申诉`、`／申诉`、`申诉 …`，单独「申诉」返回空理由）、`appealable()`（mute/recall/warn/kick/blacklist 语义放行，report/approve/join-* 排除）、异步队列受理、群内回执。
- 防刷设计修正：冷却只对「已受理」计次——首版把格式提示与「无可申诉记录」也计入 10 秒冷却，导致用户按提示改正后立刻提交被静默丢弃；测试用例已固化该回归。
- `qqbot/store.py`：新增 `appeals` 表（`UNIQUE(disposal_id)` 并发兜底）、`latest_appealable_disposal()`（7 天窗期 + 排除已回滚与非处罚类）、`add_appeal()/get_appeal()/list_appeals()/set_appeal_status()`（`WHERE status='open'` 保证只流转一次）、`count_open_appeals()`；`vision_alerts()` 的 pending/all 白名单加入 `appeal`。
- `qqbot/bootstrap.py`：AppealEngine 接入分发（排在 checkin 之后，命中即 `return`，避免「申诉」二字被关键词规则处置）、`_start_services()`/`stop()` 成对注册。
- `qqbot/panel/service.py`：`list_appeals()`（status 白名单校验）、`handle_appeal()`（accept 复用 `disposal_revert()`，撤销失败保持 open；reject 强制填理由；ignore 只标记）；`handle_review()` 拒绝处理申诉记录并提示到「申诉」页签；`disposal_revert()` 补 `blacklist-add` → `update_member_blacklist(del)`。
- `qqbot/panel/http.py`：`GET /panel/api/appeals`、`POST /panel/api/appeals/handle`（403 dry_run / 400 参数 / 400 平台错误）。
- 前端 `web/panel/js/views/reviews.js`：`RV_TABS` 增至 3 个（待复核 / 全部告警 / 申诉），新增 `loadAppeals()`、`appealAccept()`、`appealReject()`（弹窗填理由）、`appealIgnore()`、`appealActionLabel()`；`panel_browser` 页签断言改为 3 个且含 `appeals`。
- 测试：`smoke.check_appeal`（解析 8 例 / 可申诉判定 15 例 / 入库 / 去重 / 7 天窗期 / 空理由提示 / 防刷只计受理 / 未受理不占配额 / dry_run 不回执）；`panel_http` 新增 12 组断言（列表、黑名单撤销、禁言解禁、重复处理 400、驳回必填理由、非法 op、不存在 id、status 校验、dry_run 403 且申诉保持 open、申诉不经普通复核）；`layers` 登记 `appeal` 为 L3（此前未登记会被静默跳过，契约形同虚设）。
- 并发修复（提交 `9a7797b`）：通过申诉改为「原子认领 → 撤销 → 结案」（`claim_appeal` / `finish_claimed_appeal` / `release_appeal`），两人同时点「通过」只执行一次撤销；原处置已回滚时直接结案；`kick` 类通过时明确提示不可恢复；修 accept 分支残留变量名 `status` 的 NameError。
- 版本 1.31.10 → 1.32.0，资源版本 `20261230a`。

**v1.32.0 部署记录（2026-12-30）**：独立审核 `R-20261230-01` 连续 3 次被上游模型服务打断（`hollowapi: last user message is empty`、`duck.ai ERR_BN_LIMIT`，备用模型 Cloudflare 403，单条 `reply OK` 探活同样重连 5 次耗时 4m56s），确认非代码问题；经用户明确「允许部署」先行上线，**遗留待补审**（上游恢复后补跑 R-20261230-01）。

**R-20261230-01 独立审核结果（2026-12-30，报告 `docs/独立审核/报告/R-20261230-01-codex.md`）→ BLOCK**（阻断 1 / 高危 6 / 建议 10，UX 高 2 中 3 低 4）。根因：工作区内有未提交的违禁词词库改动，快照混入了未送审内容（M10），且模型 `capy/zai/glm-5.3-flash-ads` 曾把工具调用以 JSON 形式写进报告文件，需用 `marvis/auto` 重跑；已给 `tools/codex_review.py` 加 `--model` 覆盖参数。

- B1（阻断）：`disposal_revert` 直调 `api.unmute_member` / `update_member_blacklist`，未过 `actions._guard_group`，`allowed_groups` 白名单不生效。
- H1（高危）：`handle_appeal` 全程不往群里回执，承诺的「结果回执」未实现，驳回理由传不出去。
- H2（高危）：可申诉口径是「最近一条 `ok=1` 且未回滚的处置」，未用 `appealable()`（生产路径死代码），`vision-none` / `textai-none` 等只提示类也被当成处罚。
- H3（高危）：申诉痕迹 `action='appeal'` 长期堆积在待复核队列，且无任何操作按钮。
- H4（高危）：`@机器人 /申诉` 解析失败（`^\s*` 无法容忍 `<@!openid>` 前导标记），且命中申诉即 `return`，申诉理由里的链接/广告完全绕过审核。
- H5（高危）：测试断言取错对象（`recent_disposals(1)[0]` 恰为 `recall_mute`，删掉拦截仍绿），属假通过。
- H6（高危）：`kick` 类后端只返回「已标记误判」，前端却统一 toast「处罚已撤销」。
- M1-M10：`appealable()` 未接入、只取最近 1 条、文档口径与实现不符、`processing` 无自愈、处理人由请求体自填、清理未覆盖 `appeals` 表、版本/资源版本漂移等。

**v1.32.2 修复记录（2026-12-30）**：上述 B1、H1-H6、M1-M10 全部处理：`strip_mentions()` 剥离前导 @ 标记；`recent_disposals_for_member()` 取最近 5 条候选逐条按 `appealable()` 过滤且 SQL 排除 `*-none`/`*-record`/`*-only`；新增 `notify_appeal_result()`（通过/驳回均 @ 当事人回执，dry_run 只审计）；`vision_alerts` 的 pending 队列排除 `appeal`；`actions.guard_group_action()` 抽出共用守卫，`disposal_revert` 先过守卫；`handled_by` 改为服务端固定标记；`recover_stale_appeals()` 启动回收 + `_CLEANUP_TABLES` 加入 `appeals`；申诉消息并行送 `textaudit` 预筛；前端按 `done` 区分「不可恢复」文案；测试全部改为真实对象断言。版本 1.32.1 → 1.32.2，资源版本 `20261230c`，送 `R-20261230-01-r2` 复核。
服务器已重装（CentOS Stream 9，Docker 29.10.2 / Compose v5.8.1，数据与配置随站点目录保留）。部署链：push main（经 ssh.github.com:443，22 端口被环境拦截）→ CI 构建 `sha-2b48dc8` / `latest` → 首次 `docker compose pull` 经 IPv6 被 reset，重试成功 → 容器重建。验证：容器 healthy、面板与回调 HTTP 200、静态 23/23、`index v=20261230a`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）通过、`panel_browser` 13 页 + 主题切换通过（首次冷启动 1 次偶发 FAIL，复跑通过）、`/panel/js/views/reviews.js` 已含申诉页签逻辑。

### 15.6 第 2 批落地：违禁词词库管理（v1.32.1）

**目标**：管理员把几十上百个脏话 / 广告词一次粘进面板，命中任意一个就按词库统一动作处置，不必为每个词各建一条规则。

**范围**：
- 面板「规则」页新增「违禁词词库」面板：批量导入（换行 / 逗号 / 顿号 / 分号分隔，单次最多 2000 条，导入时去重并忽略大小写）、词条列表（词条 / 类别 / 命中次数 / 最近命中 / 启停 / 删除）、词库统一配置（总开关、命中动作、禁言分钟、适用成员）。
- 词库作为「规则的快车道」接入规则引擎：命中后按词库统一动作处置，同一条消息只处置第一个命中的词；受群白名单、`auto_rules` 开关、dry_run 与角色范围约束。
- 词条类别：脏话 / 广告 / 自定义。

**不做**：不做变体与伪装检测（拆字、谐音、火星文），那是第 6 批 ⑬ 的范围；不做按群分别设定词库。

**落地记录（2026-12-30，v1.32.1）**：
- 新增 `qqbot/lexicon.py`（L0 纯函数）：`normalize_word()`（去首尾空白 / 压缩内部空白 / 截断 40 字）、`parse_import()`（多分隔符拆分、按小写去重、上限 2000 条）、`match_word()`（包含匹配，忽略大小写）、`CATEGORIES`。
- `qqbot/store.py`：新增 `lexicon` 表（`word` 唯一 NOCASE 索引，含 `category`/`note`/`enabled`/`hits`/`last_hit_at`/`created_at`）与 `list_lexicon()`、`add_lexicon_words()`（INSERT OR IGNORE，返回新增 / 跳过数）、`set_lexicon_enabled()`、`delete_lexicon()`、`bump_lexicon()`、`lexicon_stats()`。
- `qqbot/rules.py`：`Engine._load_lexicon()`（与规则同 TTL 的配置 + 词条缓存，动作 / 时长 / 角色范围白名单校验）、`_eval_lexicon()`（命中即 `_apply`，按 `lexicon_id` 走 `bump_lexicon`）、`invalidate()` 同时清词库缓存；`_apply` 兼容无规则 id 的词库处置（处置记录 `rule_id` 为 NULL）。
- `qqbot/panel/service.py` / `http.py`：`GET /panel/api/lexicon`（配置 + 统计 + 词条）、`POST /panel/api/lexicon/import`、`/lexicon/settings`、`/lexicon/toggle`、`/lexicon/delete`；参数非法一律 400，写操作进审计。
- 前端 `web/panel/js/views/rules.js`：词库面板 + `loadLexicon()` / `saveLexicon()` / `importLexicon()` / `toggleLexicon()` / `delLexicon()`。
- 测试：`smoke.check_lexicon`（解析去重 / 2000 上限 / 大小写不敏感入库 / 命中处置与计数 / 停用与总开关 / 角色范围 / 删除）；`panel_http` 新增 8 组断言（导入去重、列表顺序、启停统计、配置保存与非法动作 400、空导入 400、删除）；`layers` 登记 `lexicon` 为 L0。
- 版本 1.32.0 → 1.32.1，资源版本 `20261230b`。

### 15.6 处罚申诉：降级为预览（2026-12-30）

`R-20261230-01` 经 r1~r5 五轮独立审核仍未达到可上线标准，剩余问题不是实现疏漏，而是平台语义与并发模型：

| 问题 | 性质 | 说明 |
|---|---|---|
| 解禁粒度 | **平台限制** | QQ 解禁只能按「群 + 成员」，无法只解除某一条禁言 |
| 自动解禁误伤 | **旧缺陷** | `scheduler._release_mutes` 按单条记录到期解禁，短禁言到期会提前解除之后的人工禁言（早于本功能存在） |
| 并发竞态 | 设计缺失 | 禁言先调平台后落库，回滚的「检查后、落库前」窗口会被新禁言穿透 |
| 阶梯处罚部分撤销 | 设计缺失 | 警告升级禁言/移出与外层 warn 是两条处置，部分失败会留下不可见副作用 |

**当前处置**：`kv.appeal_enabled` 默认 `0`，群内 `/申诉` 不响应、面板审批接口返回「尚未启用」，代码全部保留。

**重新启用的前置条件（缺一不可）**：
1. 成员级串行锁：同一「群 + 成员」的禁言、解禁、回滚共用一把锁，覆盖平台调用与本地落库。
2. 每成员唯一有效禁言模型：不再按单条记录各自到期，改为按成员维护最新到期时间；旧记录到期时若存在更晚记录，只更新旧记录不解禁。
3. `warn-mute` / `warn-kick` 与外层 `warn` 合并为单一处罚实体，撤销要么全成要么全不成。
4. 回归覆盖：调度器多禁言、并发屏障、阶梯处罚完整撤销、`kick` 不可恢复的独立状态表达。
5. 重新送独立审核并达到 PASS。

### 15.7 v1.32.5 部署记录（2026-12-31）

- **审核**：`R-20261230-01`（r1~r5）五轮 BLOCK，结论与未闭环项已在 §15.6 登记；上线批次 `R-20261230-02` 结论 **PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 4），报告 `docs/独立审核/报告/R-20261230-02-codex.md`。
- **警告处理（提交 `2928bc9`）**：新增 `appeal.feature_on()` 统一开关判定（引擎与面板审批共用）；修「设置 → 功能」死链文案；`/panel/api/appeals` 返回 `enabled`，前端区分「未启用」与「暂无申诉」；`handle()` 补开关守卫（此前被直接调用仍会入库，「默认关闭」不彻底）。
- **部署**：服务器 192.168.5.17（CentOS Stream 9，Docker 29.10.2）。推送 main → CI 构建 `sha-2928bc9` / `latest` → 容器重建。验证：容器 healthy、容器内 `__version__ == 1.32.5`、面板与回调 200、静态 23/23 一致、`index v=20261230g`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）、`panel_browser` 13 页 + 主题切换通过。
- **发版**：tag `v1.32.5` 已推送，Release 附件 `qqbot-1.32.5.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `deb6f935…7a691` 与 `SHA256SUMS` 一致，包内 148 文件、含 CHANGELOG/lexicon/appeal、已排除 config.toml 与 data/。GHCR 另有 `v1.32.5` 标签。
- **申诉开关**：线上 `appeal_enabled` 未设置 → 默认关闭，群内 `/申诉` 不响应。重构满足 §15.6 前置条件后再启用。

### 15.8 第 2 批落地：规则「试一试」与按时段生效（v1.33.0）

**目标**：改规则前先能看清影响面（哪些规则会命中、会做什么、为什么没命中），并让规则只在指定时段生效（如夜间严管）。

**实现要点**：

- `qqbot/matching.py`（L0 纯函数）新增 `normalize_hours()` / `active_in_window()` / `tz_offset()`：
  - 时段配置 `{"start":"23:00","end":"07:00","days":[0-6],"tz":"Asia/Shanghai"}`，空或非法一律降级为「全天」。
  - **宁可多生效也不静默停摆**：只填一端、JSON 损坏、起止相同都按全天处理（`normalize_hours().valid` 标记供前端提示），避免管理员写错配置后规则永不生效却无人察觉。
  - 支持跨零点（`23:00~07:00` 覆盖夜间到次日清晨）；`end` 为开区间（07:00 恰好不命中）。
  - 时区只列常用区间，未知时区回落 +08:00，绝不抛错。
- `rules` 表新增 `active_hours`（老库自动补列）；`_evaluate` 在群范围之后、角色判定之前插入时段判定。
- `PanelService.preview_rules()`：与引擎同源的判定顺序（群范围 → 时段 → 角色 → 匹配），逐条返回 `matched` / `skip_reason` / 动作 / 时长；只读，不执行动作、不写处置记录。`/panel/api/rules/test` 在保留原 `hit` 字段的同时附带完整预演（`hit` 只针对表单当前 pattern，与预演的「全部规则」语义不同）。
- 角色判定复用 `RuleEngine.role_allowed()`，避免面板预演与线上引擎口径分叉。
- 前端：规则表单新增「生效时段」（全天 / 自定义 + 起止时间 + 跨零点提示）、「试一试」升级为预演面板（可选测试身份、显示命中与跳过原因、dry_run 提示）；规则列表显示时段标记。

**顺带修复**：`update_rule` 的动作白名单漏了 `warn` / `recall_warn`（创建能存、编辑不能存），已补齐并有回归断言。

**测试**：`smoke.check_rule_hours`（跨零点 / 边界 / 工作日 / 非法降级 / 时区）、`smoke.check_rule_preview`（命中 / 时段 / 角色 / 群范围 / 入参校验 / warn 可编辑）、`panel_http` 预演接口断言（含「预演不产生平台写调用」）。

**版本**：1.32.5 → 1.33.0，资源版本 `20261231a`。

**R-20261231-01 审核后补修（日志推理还原，未落盘报告）**：审核进程在写报告前被中断（`final.md` 0 字节），从其日志中的核对与探测发现并修复：
- 预演与线上口径不一致：`preview_rules` 未感知群级 `auto_rules` 关闭与共享白名单 → 已补齐（返回 `group_auto_rules` / `whitelisted`，可传 `member`）。
- `update_rule` 不传 `active_hours` 会静默清空已有时段 → 改为保留原值（显式 `{"all": true}` 才清空）。
- 「试一试」在已有启用规则时不显示草稿命中结果 → 前端始终显示当前填写内容的命中结果。
- `days` 含非法元素（`9` / `"x"` / `True`）静默变全周 → 显式报错。
- 规则启停 / 删除不校验存在性、改规则后引擎要等 2 秒 TTL → 迁入 `PanelService.toggle_rule/delete_rule` 并加 `on_rules_changed` 缓存失效回调（`bootstrap` 注入 `engine.invalidate`）。
- `docs/ARCHITECTURE.md` 分层清单补齐 `appeal / checkin / lexicon / rules` 等；`web/landing.html` 规则卡片补时段与试一试；`docs.html` 补群开关与白名单说明。

**R-20261231-01-r2 复核结论（2026-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 5，报告 `docs/独立审核/报告/R-20261231-01-r2-codex.md`）。r1 问题全部确认落地；建议项记入待办、不阻塞上线：
1. 预演只覆盖关键词规则、不含违禁词词库通道（S-01，UX 中）：启用词库时预演可能报「没有规则会命中」而线上仍经词库处置 → 后续把词库命中纳入预演或文案明确说明。
2. `normalize_hours` 在 `start`/`end` 两端都非法时 `valid=True` 会静默存为全天（S-02）→ 应判 `valid=False` 并报错。
3. 保存路径 `days` 只收 int，读取路径 `int()` 宽松（S-03）→ 统一口径或写文档。
4. 面板「试一试」无成员输入，白名单豁免提示仅 API 可触发（S-04）→ 可加可选成员输入。
5. 规则勾选作用群且预演未选群时 `skip_reason=""`，前端不显示（S-05）→ 补「未指定测试群，按全部群预演」。
6. 词库 `toggle`/`delete` 路由仍直连 store，未触发缓存失效回调（审核已指出，与规则通道不对称）。

**v1.33.1 建议清理（2027-01-01）**：上述 6 项全部处理，送 `R-20270101-01` 审核：

1. S-01：新增 `PanelService._lexicon_preview()`，与 `rules.Engine._eval_lexicon` 同源，预演返回 `lexicon` 字段（命中词 / 统一动作 / 时长与跳过原因），前端展示词库命中与跳过说明，保持只读。
2. S-02：`normalize_hours` 在 `start`/`end` 两端皆非法或只填一端时一律 `valid=False`，`_active_hours_json` 显式报错，不再静默存成全天。
3. S-03：`days` 保存路径与读取路径统一按 `int()` 归一（字符串数字可保存），非数字 / bool / 越界仍报错。
4. S-04：规则表单新增「成员编号（可选）」输入 `rTestMember`，`testRule()` 传 `member` 预演共享白名单豁免，取消编辑时清空。
5. S-05：未选测试群时，作用群规则给出顶层 `scope_note` 与未命中原因「未指定测试群，按全部群预演；文本未命中匹配内容」，不再隐身。
6. 词库 `toggle`/`delete` 迁入 `PanelService.toggle_lexicon/delete_lexicon`，存在性校验 + `on_rules_changed` 缓存失效 + 审计，路由不再直连 store。

版本 `1.33.0 → 1.33.1`，资源版本 `20261231a → 20270101a`。

**R-20270101-01 审核结论（2027-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 2，报告 `docs/独立审核/报告/R-20270101-01-codex.md`，耗时 12 分 46 秒）。6 项 S-01…S-05 + 词库缓存失效均确认落地且与线上引擎口径一致、预演只读性成立、全部只读检查通过。残余建议记入待办、不阻塞上线：

1. S-A（建议）：`lexicon/toggle`、`lexicon/delete` 的 `int(body.get("id"))` 对非数字/列表型 id 会把 Python `invalid literal for int()` 文本回给前端（`http.py:551/559`）；`rules/toggle` 仅捕 `ValueError` 口径不一致。属既有模式，后续统一在路由层安全解析 id。
2. S-B（建议）：`store.get_kv` 在 key 存在但 `value` 为 NULL 时返回 `None` 而非 `default`（`store.py:884`）；预演与引擎同调该函数，不产生口径分叉，可后续稳态化。
3. UX 中：`#rTestMember` 仅在「恰好勾选 1 个作用群」时才带 `body.group`，勾 0 个或多个群时填成员编号静默无效；应给提示或说明生效条件。
4. UX 低：启用规则数为 0 且词库关闭时，同时渲染「违禁词词库未命中」与「词库未启用」，措辞并排易读成矛盾；群关闭自动处置时同一原因在三处重复。

**v1.33.2 残余建议清理（2027-01-01）**：上述 2 条健壮性 + 3 条 UX 建议全部处理，送 `R-20270101-02` 审核：

1. S-A：`http.py` 新增 `_parse_id()`，rules 与 lexicon 的 toggle/delete 四路由统一安全解析，非数字 / 列表 / 布尔 / 非正数归 0，由业务层返回固定中文 400；补五类非法 id 断言。
2. S-B：`store.get_kv` 对 `value IS NULL` 回落 `default`；补 `kv_null_probe` 回归断言。
3. UX 中：`#rTestMember` 标签 / 占位 / title 明示单群生效条件；未勾或多群时结果区提示「白名单豁免按单个群判定，请仅勾选一个作用群后再测成员豁免」，不再静默无效。
4. UX 低①：词库未启用时只显示「违禁词词库未启用」跳过原因，不再叠加「未命中」badge。
5. UX 低②：群关闭自动处置时以 `dupAutoOff` 过滤每条规则与词库跳过行中的重复原因，顶层提示保留一次。

版本 `1.33.1 → 1.33.2`，资源版本 `20270101a → 20270101b`。

**R-20270101-02 审核结论（2027-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 4；UX 高 0 / 中 0 / 低 1，报告 `docs/独立审核/报告/R-20270101-02-codex.md`，耗时 12 分 31 秒）。5 项开工范围全部确认落地且四套检查全绿。残余均为请求外历史残留与边缘加固，记入待办、不阻塞上线：

1. R2-S1：`_parse_id` 未捕获 `OverflowError`，手工构造原始 JSON `{"id": Infinity}` 时 `int(inf)` 抛错；浏览器 `JSON.stringify` 只会发 `null`（已归 0），基线同样未覆盖。下轮补 `except OverflowError: return 0`。
2. R2-S2：GET 路由 `limit` / `days` 的 `int()` 仍把 `invalid literal for int()` 文本回给前端，后续与 S-A 统一固定中文 400。
3. R2-S3：`/panel/api/schedules/toggle|delete` 仍用裸 `int(body.get("id") or 0)`，非法 id 无 JSON 响应；后续与 rules / lexicon 同口径改造。
4. R2-S4（历史架构、UX 低）：多页内联 `onclick="delRule(${id},'${esc(name)}')"` 的类字符串拼参存在特殊字符闭合引号风险，需单独工单改 `data-*` + 事件委托。

**v1.33.3 清理 R2-S1~S3（2027-01-01）**：按用户确认处理的 3 条小型一致性加固，送 `R-20270101-03` 审核：

1. R2-S1：`_parse_id` 的 `except` 补 `OverflowError`，`inf` / `-inf` / `nan` / 非数字 / 列表 / bool / 非正数一律归 0；补边界单元测试。
2. R2-S2：新增 `_query_int(qs, key, default)`，GET 的 16 处 `limit` / `days` 参数全部改走它，非法值返回「参数 xxx 无效」400；补四类 URL 断言。
3. R2-S3：`/panel/api/schedules/toggle|delete` 改用 `_parse_id` + 任务存在性校验 + 写审计 + `(ValueError, TypeError) → 400`；补六类非法 id 与正常启停删除断言。

版本 `1.33.2 → 1.33.3`，资源版本 `20270101b → 20270101c`。R2-S4（内联 onclick 引号拼参）作为历史架构问题保留单独工单，不在本轮范围。

**R-20270101-03 审核结论（2027-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 7；UX 高 0 / 中 3 / 低 3，报告 `docs/独立审核/报告/R-20270101-03-codex.md`，耗时 12 分 30 秒）。R2-S1~S3 均已落地，但审核用独立只读探针发现 `_query_int` / `_parse_id` 的边界未收口：

- S-1（中）：400 位超大 `limit` 穿过 `min()` 到 SQLite 触发 `OverflowError` 500 并回显异常文本（审计页唯一数据源，可白屏）。
- S-2（中）：负数 / 0 放行，`LIMIT -N` 等价于不限制，绕过所有上限。
- S-3（中）：超大 id 在 `rules/toggle|delete` 走 `get_rule()` 抛 `OverflowError`，连接断开无任何 HTTP 响应。
- S-4（低）：新增断言未覆盖上述三类输入；S-5（低）：500 兜底回显异常类名与原文；S-6（中 UX）：审计页动作列显示英文 `schedule-toggle`；S-7（低 UX）：`schedules.js` 无网络异常兜底（全站视图既有模式）。

**v1.33.4 r2 补修（2027-01-01，送 `R-20270101-03-r2`）**：

1. `_query_int` 拒绝 `n <= 0`（固定中文「参数 xxx 无效」400），正值夹到 `MAX_QUERY_INT=10000`（远高于业务上限 200，消除 SQLite `OverflowError`）。
2. `_parse_id` 超过 `2**53` 归 0；rules / lexicon / schedules 路由 `except` 补 `OverflowError`，超大 id 统一 400「不存在」。
3. `do_GET` / `do_POST` 的 500 与预演兜底改固定中文，异常细节仅服务端打印留痕。
4. `web/panel/js/views/events.js` 新增 `AUDIT_ACTION_TEXT` / `auditAction()`，审计表与 CSV 导出统一中文动作名，未知回落原串。
5. `tests/panel_http.py` 补超大整数 / 负数 / 0 / 500 文案兜底断言；`tests/panel_frontend.py` 补审计动作中文化契约。

版本 `1.33.3 → 1.33.4`，资源版本 `20270101c → 20270101d`。S-7（全站前端网络异常兜底）与 R2-S4（内联 onclick 拼参）留作历史架构工单。

**R-20270101-03-r2 审核结论（2027-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 4；UX 高 0 / 中 2 / 低 3，报告 `docs/独立审核/报告/R-20270101-03-r2-codex.md`，耗时 6 分 15 秒）。S-1~S-5 实测全部闭合，残余 A-1~A-4 与 U-1~U-4：

- A-1：词库与定时任务四处 `except` 未补 `OverflowError`（当前靠 `_parse_id` 归 0 前置挡住，纵深防御不一致）。
- A-2（中 UX）：审计动作映射穷举后仍缺 9 类高频动作（`unmute` / `mute` / `blacklist-add|del` / `panel-create|update` / `welcome` / `leave` / `plugin:*`）。
- A-3：CSV 导出未清洗换行；A-4：`days` 参数静默夹到 10000（低优先）。
- U-2：审计页固定拉最近 200 条、无筛选与截断提示；双视角一致性：处置表仍直显英文动作（范围外，留后续统一）。

**v1.33.5 r3 补修（2027-01-01，送 `R-20270101-03-r3`）**：

1. 词库 `toggle/delete`、定时任务 `toggle/delete` 四处 `except` 补 `OverflowError`；四路由超大 id 回归断言齐全。
2. `AUDIT_ACTION_TEXT` 补齐 9 类高频动作，`auditAction()` 对 `plugin:*` 按前缀兜底「插件操作 · 插件名 · 动作」。
3. `exportAudit()` 对导出字段清洗 `[\r\n]+`。
4. 版本 `1.33.4 → 1.33.5`，资源版本 `20270101d → 20270101e`。

A-4（days 静默夹取）、U-2（审计页筛选/截断提示）、处置表中文化、S-7（前端网络异常兜底）与 R2-S4（内联 onclick 拼参）保留为后续工单。

**R-20270101-03-r3 审核结论（2027-01-01）**：**PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 5；UX 高 0 / 中 0 / 低 4，报告 `docs/独立审核/报告/R-20270101-03-r3-codex.md`，耗时 7 分 6 秒）。A-1~A-3 全部实测闭合，审计动作映射穷举 100 键、后端字面量动作差集为空，6 路由超大 id 统一 400，CSV 转义符合 RFC 4180；余下均为范围外历史项：测试脚本裸 `opener.open` 在 Windows 偶发 `ConnectionResetError`（6 跑 5 过，业务断言全过）、`plugin:a:b:c` 极端多冒号边界、处置表英文动作跨页统一、U-2 审计页筛选/截断提示。门禁通过，v1.33.5 可部署。

**v1.33.0 部署记录（2026-01-01）**：

- 审核：`R-20261231-01`（r1 被中断，从日志还原问题并修，提交 `1c292ea`）→ `R-20261231-01-r2` **PASS WITH WARNINGS**（0 阻断 / 0 高危 / 5 建议，报告 `docs/独立审核/报告/R-20261231-01-r2-codex.md`）；建议项记入 §15.8 待办。
- 部署：推送 main（`a7c8eba`）→ CI 构建 `sha-a7c8eba` / `latest` → 容器重建。验证：容器 healthy、容器内 `__version__ == 1.33.0`、面板与回调 200、静态 23/23 一致、`index v=20261231a`、`Cache-Control: no-cache, must-revalidate`；既有数据库 `rules.active_hours` 自动补列成功；`panel_frontend --live`（24 只读 + 11 群接口）通过；`panel_browser` 13 页 + 主题切换通过（部署后首跑 groups 页偶发 FAIL，连跑两次均通过，属已知首载偶发）。
- 发版：tag `v1.33.0` 已推送；Release 附件 `qqbot-1.33.0.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `40ad8cca…c7de` 与 `SHA256SUMS` 一致，包内 151 文件、已排除 config.toml 与 data/；GHCR 有 `v1.33.0` 标签。

**v1.33.1 部署记录（2027-01-01）**：

- 审核：`R-20270101-01` **PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 2，报告 `docs/独立审核/报告/R-20270101-01-codex.md`，耗时 12 分 46 秒）。v1.33.0 的 6 项建议全部确认落地；残余 2 条代码健壮性建议 + 3 条 UX 建议已登记待办。代码提交 `3a6a3d0`，文档同步 `60af0c7`（纯文档轮次，按既有规则未重新送审）。
- 部署：推送 main → CI docker #145 构建 `sha-60af0c7` / `latest` → 部署 192.168.5.17（首次拉取遇 IPv6 connection reset，重试成功）。验证：容器 healthy、容器内 `__version__ == 1.33.1`、面板与回调 200、静态 23/23 一致、`index v=20270101a`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）、`panel_browser` 13 页 + 主题切换全通过。
- 发版：tag `v1.33.1` 已推送；Release 附件 `qqbot-1.33.1.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `b4b867a7…9dd24` 与 `SHA256SUMS` 一致，包内 153 文件、含 `matching.py`、已排除 config.toml / data/ / .github；GHCR 有 `v1.33.1` 与 `latest` 标签。

**v1.33.2 部署记录（2027-01-01）**：

- 审核：`R-20270101-02` **PASS WITH WARNINGS**（阻断 0 / 高危 0 / 建议 4，报告 `docs/独立审核/报告/R-20270101-02-codex.md`，耗时 12 分 31 秒）。2 条健壮性 + 3 条 UX 建议全部确认落地；残余 R2-S1~S4 均为请求外历史残留 / 边缘加固，已登记待办。代码提交 `10e3a69`，审核归档 `1a1d24b`。
- 部署：推送 main → CI 构建 `sha-1a1d24b` / `latest` → 部署 192.168.5.17（本轮一次拉取成功）。验证：容器 healthy、容器内 `__version__ == 1.33.2`、面板与回调 200、静态 23/23 一致、`index v=20270101b`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）、`panel_browser` 13 页 + 主题切换全通过。
- 发版：tag `v1.33.2` 已推送；Release 附件 `qqbot-1.33.2.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `56fc6bdd…e41` 与 `SHA256SUMS` 一致，包内 154 文件、已排除 config.toml / data/ / .github；GHCR 有 `v1.33.2` 与 `latest` 标签。

**v1.33.3~v1.33.5 部署记录（2027-01-01）**：

- 审核链：`R-20270101-03`（PASS WITH WARNINGS，0/0/7，报告 `R-20270101-03-codex.md`，12m30s）→ r1 独立探针发现超大 / 负数边界缺口 → `R-20270101-03-r2`（0/0/4，6m15s，S-1~S-5 实测闭合；A-1 四处 except 与 A-2 九类审计动作未完全收口）→ `R-20270101-03-r3`（0/0/5，7m6s，A-1~A-3 全部闭合、审计动作映射穷举 100 键差集为空）。三轮均 0 阻断 / 0 高危。
- 版本：`1.33.2 → 1.33.3 → 1.33.4 → 1.33.5`，资源版本 `20270101b → 20270101c → 20270101d → 20270101e`。代码提交 `9a2a077`（r1）、`bec4890`（r2）、`d48aa2a`（r3）、`fce42ec`（报告归档）。
- 部署：main `fce42ec` → CI `sha-fce42ec` → 192.168.5.17 一次拉取成功。验证：容器 healthy、容器内 `__version__ == 1.33.5`、面板与回调 200、静态 23/23、`index v=20270101e`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）、`panel_browser` 13 页 + 主题切换全通过。
- 发版：tag `v1.33.5` 已推送；Release 附件 `qqbot-1.33.5.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `0d488815…6a81` 与 `SHA256SUMS` 一致，包内 161 文件、已排除 config.toml / data/ / .github；GHCR 有 `v1.33.5` 与 `latest` 标签。
- 残余待办（范围外）：R2-S4 内联 onclick 拼参、S-7 全站前端网络异常兜底、U-2 审计页筛选/截断提示、处置表英文动作中文化、A-4 `days` 静默夹取、测试脚本裸 `opener.open` 偶发 `ConnectionResetError`。

**v1.33.6 历史技术债清理（2027-01-01，送 `R-20270101-04`）**：

1. R2-S4 内联事件改造收口：审批 / 图床 / 入群 / 面板 / 规则 / 词库 / 定时任务 / 群成员 / 复核 / 共享名单约 60 处字符串拼参全部改为 `data-*` + `this.dataset`；剩余内联插值仅纯数字 / 布尔（服务端 `_parse_id` / `_query_int` 已收口），`sharedlists.js` 的 `JSON.stringify` 单引号注入面一并消除。
2. S-7：`core.js api()` 捕获 fetch 断网 / 断连，返回 `{ok:false, network:true}` 并 toast 提示。
3. 处置表动作中文化：`groups.js disposalAction()` 前缀×后缀组合映射，未知回落原串。
4. A-4：`days` 上限明确（inactive_members / cleanup 1~3650、group_insights 1~30），固定中文 400。
5. 测试脚本裸 `opener.open` 统一 `_retry_open`（封禁期 429 用例）。
6. 版本 `1.33.5 → 1.33.6`，资源版本 `20270101e → 20270101f`。离线全量通过：layers / smoke / panel_http / panel_frontend / node --check 全绿。

**v1.33.6 r1 审核与补修（2027-01-01，送 `R-20270101-04-r2`）**：

- r1（`R-20270101-04`，PASS WITH WARNINGS，0 阻断 / 0 高危 / 建议 11，报告 `R-20270101-04-codex.md`，19m12s）：R2-S4 / S-7 / 处置表 / A-4 主线全部确认落地，data-* ↔ dataset 签名逐一比对一致、内联插值残留 13 处均为数字 / 布尔、43 处资源版本一致。
- 补修 S-1~S-9：S-3 `_body()` `parse_constant` 拒 `Infinity`/`NaN`（400，覆盖全部 POST）；S-2 `group_insights` days 越界显式 400；S-4 处置表补 `manual`/`appeal`；S-5 `panelDrawer` 负下标兜底；S-6 测试 6 处裸 open 统一 `_retry_open`；S-7 群下拉 option 补 `esc()`；S-9 面板表头中文化；S-1/S-8 前端契约（data-* ↔ dataset 一致性弱断言、断言不绑死实现）。
- S-10（数字 id 内联）按报告口径登记备查；S-11（请求文档改动混列）已在本轮请求分列修正。
- 提交链：`b6cf453`（主体）→ `13371e1`（文档）→ `b5e6f9d`（请求）→ `d9c1b42`（S-1~S-9 补修）→ `5afbd8b`（untrack changes.diff）。

**v1.33.6 部署记录（2027-01-01）**：

- 审核：`R-20270101-04` r1（PASS WITH WARNINGS，0 阻断 / 0 高危 / 建议 11，19m12s）→ 补修 S-1~S-9 → `R-20270101-04-r2`（PASS WITH WARNINGS，0/0/6 + UX 低 4，12m7s，S-1~S-9 全部实测闭合、S-10/S-11 认可、报告明确不阻塞部署）。快修 A-1/A-3/A-6（提交 `5d3f130`）。
- 版本：`1.33.5 → 1.33.6`，资源版本 `20270101e → 20270101f`。提交链：`b6cf453`（主体）→ `13371e1` → `b5e6f9d` → `d9c1b42`（r1 补修）→ `5afbd8b` → `6cc5d46` → `528da82`（文档收尾）→ `5d3f130`（r2 快修）→ tag `v1.33.6`。
- 部署：推送 main `5d3f130`（SSH 22 超时改走 ssh.github.com:443）→ CI `sha-528da82` / `latest` → 部署 192.168.5.17（首次拉取 GHCR blob IPv6 connection reset，重试成功，与 v1.33.1 同类）。验证：容器 running/healthy、容器内 `__version__ == 1.33.6`（paramiko 实测）、面板与回调 200、静态 23/23 一致、`index v=20270101f`、`Cache-Control: no-cache, must-revalidate`、`panel_frontend --live`（24 只读 + 11 群接口）、`panel_browser` 13 页 + 主题切换全通过。
- 发版：tag `v1.33.6` 已推送；CI 自动 Release 附件 `qqbot-1.33.6.tar.gz` / `qqbot.tar.gz` / `SHA256SUMS`；实测 sha256 `d6dcb25b…f404` 与 `SHA256SUMS` 一致（双包同哈希），包内 163 文件、已排除 config.toml / data/ / .github；GHCR 有 `v1.33.6` / `latest` / `sha-528da82` 标签（注意：GHCR manifest 匿名查询必须带 Accept 头，否则 404 误判）。
- 残余待办（r2 登记）：A-2 data-* 契约弱断言收紧、A-4 webhook `json.loads` 同口径 parse_constant、A-5 401 会话过期 `api()` 返回语义调整（需全站调用面评估，单独工单）。
