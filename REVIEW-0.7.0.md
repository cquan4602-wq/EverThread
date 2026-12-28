# EverThread 0.7.0 开发与审查记录（自适应记忆，第一阶段/第二阶段优先交付）

- 基线：`330d72f667d963737949cd68e01371f92211e7a7`（0.6.4 本地候选版，分支 `fix/0.6.4-privacy-routing`）
- 开发分支：`feat/0.7.0-adaptive-memory`（新建独立 worktree：`C:\Users\Admin（无密码）\Documents\Codex\2026-12-28\co\work\v70`）
- 核心实现提交：`9af6c75`（`Add 0.7.0 adaptive aliases, evidence credibility and failure-solution links`）；本审查文档单独提交
- 边界：未合并 main、未推送 GitHub、未重新安装日用连接器、未读取或修改真实 `~/.everthread/memory.db`、未调用在线模型、未引入第三方依赖；所有测试、基准、CLI 冒烟都使用隔离临时 `EVERTHREAD_HOME` 和虚构文本。

## 一、本次范围与取舍

用户允许“如果任务过大，优先完成第一阶段和第二阶段，保证每个阶段独立可运行、可测试、可回滚”。本次实际交付：

- **第一阶段（自适应项目别名）**：已完成核心机制、SQLite 存储、路由接入、否认/共享处理、查看/删除/重置/开关及测试。
- **第二阶段（记忆可信度与关联）**：已完成来源/证据分类、可信度展示与回执、确认/否定纠正、失败→方案关联与适用条件、项目隔离、旧库回填及测试。
- **第四阶段（隐私）**：完成了新增表数据最小化审计，并修掉 0.6.4 复核中发现的“助手回复含普通代码块/示例 JSON 被误拦”；完整威胁建模与盲测未做。
- **第三阶段（增量上下文）**：**未完成**。仍只有 0.6.4 已有的整包签名去重与自适应精简，没有实现 delta 包、版本状态机、宿主上下文丢失检测。没有用降低字数上限/跳过必要召回刷 Token 成绩。
- **未做**：命令行以外的别名可视化面板、自动别名大规模盲测/准确率统计、多账号隔离、macOS/Linux/其它 Python 版本本轮实测、真实客户端切换与在线模型验证。

## 二、架构设计与选择理由

### 1. 动态别名（`bridge.py` + 三张表）

选择“轻量、可解释的本地证据账本”，而不是模糊匹配/共现统计/向量或额外模型：

- **表**：`et_alias`（每个项目、每个规范别名的分数/状态/首末时间）、`et_alias_evidence`（独立证据行，唯一键 `owner/project/norm/kind/thread/digest`）、`et_alias_usage`（线程最近一次由别名路由到的项目与别名，用于“不是这个项目”的纠正）。
- **证据与评分**：仅从用户 `UserPromptSubmit` 文本中提取；明确声明 `explicit` +2，派生简称 `derived` +1，否认 `deny` -2，总分限制在 0–5；`score<=0` 为 `denied`，`1–2` 为 `candidate`，`>=3` 为 `trusted`，同规范名被多个项目拥有时全部标为 `shared`。置信度仅用于展示与路由可用性，不向外暴露概率。
- **独立证据**：同一线程内同一声明按 `(project,norm,kind,thread,digest)` 唯一去重；不同线程的重复明确声明才算独立新证据。助手回复（Stop 事件）不调用学习；`aliases` 使用计数只作展示，**不参与加分**，避免插件自己的猜测反复强化错误关联。
- **派生简称**：对明确别名做有限的后缀剥离（`插件/项目/工具/软件/应用/系统/功能/助手/程序/代码/工作台/模块` 等），例如“小记忆插件”→“小记忆”得 +1 低可信候选；不生成“插件”“项目”“这个项目”等宽泛词（`ALIAS_BROAD`/`NOISE` 拦截）。
- **路由与暂停**：先匹配项目全名/标签/0.6.4 已有内置别名，再匹配已学习别名；唯一项目返回 `reason="alias"`，多个项目拥有共享别名时 `shared` 状态使其暂停参与。**明确声明过的别名**可冷启动路由；**仅有派生证据（无明确声明）的候选简称**必须当前会话 `et_active` 已是同一项目才可路由，否则连词面相似度也会剔除别名相关词并跳过含该别名的历史记录。说“不是这个项目/不是<alias>/不对”会用 `et_alias_usage` 找到刚用过的别名并写入 `deny` 证据：按证据行顺序（rowid）最新 `deny` 晚于最新 `explicit` 时，**无论分数多高都标记 `denied` 暂停**，需要新的明确声明（同一线程内也刷新 explicit 证据顺序、但不增加证据计数）才恢复。
- **管理**：`everthread.py aliases`（list）、`aliases --action delete --project ... --alias ...`、`aliases --action reset [--project ...]`；`auto` 设置项 `aliases` 默认开启、可关闭自动学习；面板“自动记忆”增加开关。
- **考虑过但未选**：固定同义词表（需人工维护、无法学习）；全语料共现/PMI（易受重复对话污染、难解释、易自我强化）；LLM/向量学习（需模型/依赖、不可控）；完整贝叶斯模型（超出当前项目复杂度与可解释需求）。证据账本能用一条 SQL 说明“为什么信这个称呼”，删除/重置也干净。

### 2. 记忆可信度（`ledger.py` + `et_evidence`）

- 每条新保存在 `ledger.save` 时计算并写入 `et_evidence(note,project,kind,credibility,reason,updated)`；`sync_evidence(db)` 为旧库回填缺失行（0.7.0 升级时执行一次，标记 `et_options.evidence_07`）。
- 证据分类（基值，后续状态可封顶/调整）：
  - 用户确认 `user_confirmed` 92；用户明确决定/限制 `user_decision` 85；已验证/实测事实 `verified_fact` 82；有效做法/已修复 `resolution` 76；用户偏好 `user_preference` 72；失败经验 `failure` 70；手动记录 66；普通用户陈述 60；历史记录 56；临时设想/待确认 `user_idea` 35；助手未经确认 `assistant_speculation` 25；敏感/不记录 `private` 0；用户否定 `user_denied` 0。
  - `decide` 最终按状态调整并写入回执：`已替代`→`obsolete_decision`≤15；`待确认`→`pending_conflict`≤35；`待核实`→`unverified`≤30；`助手转述`→`assistant_speculation`≤25；`已休眠`≤45；`当前决定/已确认`≥85；`仅本机`/`已否定`/`已忽略`→0。回执新增 `credibility`、`evidence_kind`、`evidence_reason`。
- 回复/召回不会写证据，重复召回不会提高可信度；助手一句“已经完成/已验证”始终归为低可信 `assistant_speculation`，除非用户用 `review action=confirm` 明确确认。
- `context_engine.compact` 仅对可信度 ≥90 的句子做正向加权（`important=max(important,2)`）；**没有**对低可信降权——尝试降权会导致 0.6.4 长对话紧预算下 `CPU 串行` 关键经验被挤掉（既有 `test_long_dialogue` 失败），因此保留 0.6.4 原有重要度规则，只叠加高可信正向信号。
- 新增 `review action=deny`（面板“否定这条”）：`已否定` 记录不进入自动上下文/冲突/路由，但 `notes` 原文、手动召回、`auto` 恢复都保留；`mute` 原有“遮蔽旧说法、不让旧决定复活”的语义不变。

### 3. 失败→解决方案关联（`ledger.py` + `et_link` + `memory.py`）

- `et_link(project, source, target, relation='failure_solution', condition, status, updated)`，唯一键包含 condition；只连接**同一项目**内同错误码（`E731`/`E888` 等）的失败记录与其后的有效做法；目标为未确认助手回复时**不建链**（助手自称“已修复/已验证”不算已验证方案）。
- `condition` 仅由静态环境词表（驱动/GPU/CPU/并发/串行/离线/平台等）从失败记录中提取，例如 `旧驱动、GPU、并发、离线`；不保存原始提示词。`memory.recall` 配对时在做法前加 `【适用条件：…】`（若已有条件）和原有 `【后续做法，先核对条件】`。
- 统一资格函数 `link_role(body, role, action)`：`deny/mute`、隐私/opt-out、未确认助手均不具备端点资格（只有 `confirm` 的助手回复可作有效做法）；`link_note` 直接调用同一个 `sync_links` 全项目线性重建，增量保存与显式重建结果按构造一致；`save/review/move` 均调用它，`review` 的 confirm/deny/mute/auto 都会即时撤销或恢复关联，`delete`/正文或项目更新由触发器清理。没有 400 条截断，没有引入图数据库/向量库/额外依赖；代价是每次保存/审查需扫描该项目记录（规模风险见下）。
- 兼容处理：`mute` 记录仍按 0.6.4 参与冲突遮蔽（`test_mute_does_not_resurrect` 要求旧黄色不复活），但最终不进入上下文；`deny` 同样遮蔽并最终隐藏，原文可恢复。

### 4. 回复隐私守卫（`privacy.py` + `bridge.py`）

- 用户提示词继续用严格 `privacy.sensitive()`：JSON 结构、自由文本中文赋值、嵌套敏感字段等都拦截，`audit_boundaries` 37/37 不变。
- 新增 `privacy.sensitive_reply()` 仅用于 Stop 的助手回复：仍检查 `SECRET` 强模式与 `_literal` 中文赋值，并用**无片段数量上限**的统一键值扫描覆盖合法 JSON、畸形/截断 JSON、单/双引号 Python 字典与混合文本；对 `example/sample/demo/dummy/mock/fake/placeholder/xxx/***/...` 等明确占位词、类型词和普通代码引用/调用放行。普通含 13 个 `{a}` 的代码回复和示例 JSON 可以保存；超过 24 个片段后的真实凭据、畸形 JSON、Python 字典中的真实值仍被拦截；提示词仍使用严格 `privacy.sensitive`。
- 新增别名/证据/关联表不保存原始提示词或回复；`et_alias_evidence` 仅存 kind、线程摘要、证据摘要与时间；`et_alias_usage` 存别名文本（学习到的称呼本身）与项目名；`et_evidence.reason`/`et_link.condition` 均为静态短码/静态词；未知/损坏数据不会作为正文写入。

## 三、修改文件清单

| 文件 | 改动 |
|---|---|
| `bridge.py` | 别名 schema（3 表）、别名提取/学习/否认/共享/管理、`choose` 接入、`et_alias_usage`、`sensitive_reply` 调用；既有路由/隐私/轨迹逻辑保留 |
| `ledger.py` | `et_evidence`/`et_link` schema 与触发器、`ACTION` 增加 `deny`、证据分类/回填、`link_note`/`sync_links`、`decide` 可信度与回执、`save`/`review` 维护 |
| `memory.py` | `recall` 读取项目内 active `failure_solution` 的 `condition` 并加 `【适用条件：…】` |
| `context_engine.py` | 可信度 ≥90 的正向重要度加权 |
| `privacy.py` | 新增 `sensitive_reply`：统一键值/占位值判定、代码引用例外与严格提示词路径分离 |
| `everthread.py` | `SCHEMA_VERSION=3`、`REQUIRED_TABLES` 新增 5 张表、`aliases` op/CLI、升级时 `sync_evidence` 一次、move 后重建证据/链接 |
| `index.html` | 增加 `aliases` 开关、`已否定` 状态筛选、`否定这条` 按钮与复制提示 |
| `connect.py`、`dsh/package.json`、`README.md`、`BENCHMARK.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`SECURITY.md` | 版本到 0.7.0（安装逻辑与 `connector-0.6` 布局未变）、文档/安全说明/更新记录 |
| `test_doctor.py` | 既有 schema 版本断言 2→3（测试逻辑未弱化，连接器仍 11 文件） |
| `test_adaptive.py`（新增） | 13 项：别名、共享/否认/高分别名暂停与恢复/派生候选冷启动限制/CLI、证据/确认/否定/不漂移、失败关联/隔离、助手声明不算验证、链接生命周期/移动/删除/重建一致性、回复隐私守卫（含畸形 JSON/Python 字典/超 24 片段/真假混合）、0.6.4 旧库升级 |
| `bench_scale.py`（新增，非 unittest） | 100/1000/10000 条合成记忆规模基准 |
| `REVIEW-0.7.0.md`（本文件） | 设计、迁移、实测、风险、回滚、交叉审查重点 |

未改动 `connect.py` 安装逻辑（仅版本字符串）、`dsh/index.js`、`ledger` 旧字段规则/用户既有原文、既有独立评测样本与既有测试断言（仅 `test_doctor` 的 schema 版本期望值随迁移更新；`test_adaptive` 的断言在上文列明）。

## 四、数据库变化与迁移策略

- `PRAGMA user_version`：2 → **3**（`everthread.SCHEMA_VERSION=3`）。仅当写路径检测到 schema 不完整并执行 `db.executescript(SCHEMA)` 后设置；只读路径不写入。
- 新增表（全部 `IF NOT EXISTS`，只追加）：
  - `et_alias(owner,project,alias,norm,score,state,explicit_count,derived,first_seen,last_seen)` PK `(owner,project,norm)`；
  - `et_alias_evidence(owner,project,norm,kind,thread,digest,ts)` PK `(owner,project,norm,kind,thread,digest)`；
  - `et_alias_usage(thread,turn,owner,project,alias,ts)` PK `(thread,turn)`；
  - `et_evidence(note PK,project,kind,credibility,reason,updated)`；
  - `et_link(id PK,project,source,target,relation,condition,status,updated)` + UNIQUE `(project,source,target,relation,condition)` + `et_link_project` 索引；
  - 新增 `et_evidence_clean/reset` 触发器清理证据/关联；与原有 `et_review_*` 触发器并存。
- 旧 notes 原文、置顶、确认、忽略、用户偏好、`et_labels`、`et_trace` 等全部保留，不重写已有行；升级时一次 `ledger.sync_evidence(db)` 为旧 notes 回填 `et_evidence` 并为含错误码的项目重建 `et_link`（标记 `et_options.evidence_07`，重复执行跳过）。已实测旧库只有 `projects+notes` 时 `et.run("list")` 能升级并把旧“决定”记录回填为 `user_decision`。
- 迁移失败恢复：全部是 `CREATE TABLE IF NOT EXISTS`/索引/触发器追加，失败不会删除旧表旧数据；先备份 `memory.db`，修复后重复执行可继续。没有自动降级脚本；回滚代码后旧版可照常忽略多余表，数据库 `user_version` 可能保留 3（旧版不会报错）。旧库升级测试见 `test_adaptive.test_upgrade_from_064_schema_backfills_evidence` 与原有 `test_doctor.test_legacy_db_doctor_readonly_then_list_upgrades`。

## 五、新旧版本对比与实测结果

基线（0.6.4）测试 83 项；0.7.0 新增 `test_adaptive.py` 13 项 → **96 项**。

命令均在隔离临时 `EVERTHREAD_HOME`（Windows 11、Python 3.15.2、Node v22.22.2；DSH 沙箱仅用临时包装替换 `tempfile.mkdtemp`，仓库测试未改）：

| 命令 | 结果 |
|---|---|
| `python -X utf8 -m unittest -q` | **Ran 96 tests in 28.014s，OK**（退出码 0） |
| `python -X utf8 audit_memory.py` | 15/15 |
| `python -X utf8 audit_boundaries.py` | 37/37（隐私 10/10、正常开发 8/8、回流 4/4、路由 9/9、自定义约定 3/3、备份 3/3） |
| `python -X utf8 casual_test.py` | Codex 19/19、DeepSeek Harness 19/19 |
| `python -X utf8 long_test.py` | 256/400/800/1200 四档均 `[]`（332/336/336/336 字符），退出 0 |
| `python -X utf8 compare.py` | adaptive=False 1283 字符、adaptive=True 246 字符，各 6/6 |
| `python -X utf8 independent_eval.py --json` | 56/56，false_positive 0、false_negative 0，退出 0 |
| `python -X utf8 bench_scale.py` | 见下表（退出 0） |

### 规模基准（`bench_scale.py`，最终一轮）

固定“关键项目”与诱饵项目，20 次回顾提问，写回关闭，仅测桥接/上下文组装（不含在线模型与真实网络）：

| 虚构记忆条数 | DB 大小 | 平均 | P95 | 关键记忆命中 | 诱饵泄漏 | 最近轨迹 |
|---:|---:|---:|---:|---|---|---|
| 100 | 168.0 KB | 11.1 ms | 12.46 ms | 是 | 否 | injected / 关键项目 / 430 字符 |
| 1,000 | 372.0 KB | 23.49 ms | 26.21 ms | 是 | 否 | injected / 关键项目 / 1322 字符 |
| 10,000 | 2372.0 KB | 133.84 ms | 140.30 ms | 是 | 否 | injected / 关键项目 / 1320 字符 |

### Token 对比及统计口径

本轮**没有重新运行** `o200k_base` 分词器，因此不报告新的 Token 数值；可比的字符数与 0.6.4 相同（`long_test` 332/336/336/336；`compare.py` 1283/246）。0.6.4 上一轮同口径的 o200k_base 对照为：80 轮回顾 372→255 Token、三项目 30 轮 4346→2699 Token（只统计插件额外带入模型的文本，不含用户问题/宿主历史/工具/模型回复；不是整个客户端账单）。0.7.0 的新别名/证据机制没有改变默认注入包装结构，也不会自动减少重复整包（增量上下文未实现），因此不应把 0.6.4 的节省归到 0.7.0 新功能上。

## 六、失败样本、边界与剩余风险

1. **动态别名仍是指定句式学习，不是通用语义理解**：目前提取 `EverThread，就那个小记忆插件`、`也叫做小记`、`就是...`、括号注释、`别名是/简称...` 等有限句式；Codex 之前的“做菜/晨练”两条口语漏判没有用模型解决，也未增加训练语料。没有独立盲测集衡量自动别名准确率/错误强化率；本轮只在 `test_adaptive.py` 用合成样例验证行为。
2. **否认/纠正范围有限**：`不是这个项目/不是它/不对/不是<alias>` 会依据 `et_alias_usage` 暂停刚用过的别名；如果用户从未通过别名路由（例如直接打全名）后说“不是这个项目”，没有可撤销的别名记录；复杂纠正（“是另一个项目那个小记”等）可能不识别。共享别名只是暂停使用并展示 `shared`，没有自动衰减分数；删除主别名不会级联删除其派生的短简称（需单独删或 reset），这是已知交互缺口。派生候选只在当前会话已在该项目上下文时路由，冷启动会更多漏判（有意的安全取舍）。
3. **用户/项目隔离边界**：项目维度有 `project` 键；`owner` 固定为 `local`，没有账号/客户端级身份认证；本地数据库本来就只适合单用户。别名文本、项目名、证据计数会存进本机 DB；`privacy.sensitive` 校验拒绝含敏感模式的项目名/别名，但不能保证所有私人称呼都不落盘（它们是项目的本地元数据）。线程只存摘要（`digest(sid)`），没有原始 session/turn id 或原始提示词进入别名/证据/关联表。
4. **可信度是静态规则的相对排序，不是统计概率**：数值（92/85/76/70/…）是人工设定的可解释权重，未做真实用户标定；`context_engine` 只对 ≥90 正向加权、不对低可信降权（为了不破坏 0.6.4 紧预算下已有关键经验保留测试），所以低可信内容仍受原有 `kind/pinned/recall` 规则保护；用户确认可把一个助手声明变为已验证，这是用户主动授权，不是插件自行升级。重复召回不改变可信度；没有实现“多次矛盾证据的置信区间”。
5. **关联适用范围有限**：`et_link` 仅处理同项目同错误码的 `failure_solution`；`condition` 来自静态环境词表，可能漏掉“旧版固件/特定存档/某台机器”等自然语言前提；`link_note` 现在复用 `sync_links` 全项目扫描以保证与重建一致，代价是每次保存/审查在项目记录很多时是 O(项目记录数) 的工作量，大规模真实写入的延迟尚未压测；未按时间顺序判断 fix 是否真的在 failure 之后（同项目同码都会关联，状态均 active）。`confirm/deny/mute/auto` 会即时重建，直接 SQL 改正文/项目后需显式调用 `sync_links` 重建（触发器会先清掉旧证据/链接）；如以后需要展示关联图要再处理状态。
6. **隐私守卫是启发式，非完整脱敏**：`sensitive_reply` 用统一键值扫描（不再有 24 片段上限），覆盖畸形/截断 JSON、Python 字典和超长混合片段，并对明确占位词、类型词、普通代码引用/调用放行；但藏在极不常见编码、分片拆开的关键词、或多层转义里的真实凭据仍可能漏拦，仍应按 SECURITY.md 处理敏感资料前暂停或说“这次别记”。`_literal` 仍可能误伤“密码是某个中文说明”之类正常技术回复；`_structured` 的严格提示词路径仍把碎片 >12 的花括号文本判敏感。没有做密码学/秘密扫描器级保证。
7. **Phase 3 增量上下文未实现**：`et_sent` 仍是整包签名去重，`needs_packet`/`context_engine` 的预算/自适应逻辑沿用 0.6.4；没有 per-memory delta、指纹版本表、宿主上下文状态恢复。因此 0.7.0 不声称 Token 进一步下降；这是下一步最大的设计空白。
8. **Phase 4 仅部分完成**：别名/证据/关联/回复守卫已审计，但没有覆盖所有诊断日志、导入导出、密钥轮换、恶意 DB 内容的威胁建模，也没有用真实凭据样本做盲测。
9. **未在真实客户端/多平台验证**：未重启/替换日常 DSH/Codex，未在真实对话中验证别名学习或 UI“否定这条”按钮；`bench_scale.py` 只测单项目正确全名、无并发，延迟包含 Python 进程内桥接耗时（本机负载相关），不代表线上模型或所有设备；Python 3.15.2 本机实测，3.13.9 仅在 0.6.4 阶段测过，0.7.0 新代码未在 CI/macOS/Linux 实跑（本地分支未推送）。
10. **其他既有边界**：独立评测 56/56 是固定测试集，不是所有口语的准确率；`route` 仍为本地规则；真实记忆库完全未由本开发过程读取/修改（日用环境仍是 0.6.3/0.6.4 候选的本地状态，由用户决定何时安装）。

## 七、回滚办法

1. 代码回滚：本分支只有本地提交；`git revert 9af6c75`（或直接切回 `330d72f`/`fix/0.6.4-privacy-routing`）即可回到 0.6.4 源码；本文件文档提交可一并 revert。
2. 数据库：0.7.0 只追加表/索引/触发器，不改写旧 notes 原文；旧版忽略新增表即可打开。若在任何真实/试运行库上升级前需回滚到升级前状态，请先 `python -X utf8 everthread.py backup --out <备份目录>`，回滚时关闭客户端后用备份替换 `memory.db`（本开发过程未对真实库执行升级、未产生真实备份替换）。
3. 别名/证据操作回滚：`python everthread.py aliases --action reset` 清空别名并重置学习，`auto` 设置 `aliases=false` 关闭自动学习；`review action=auto` 可恢复被 `deny/mute` 的记录；没有删除原始 notes。
4. 安装回滚（若以后替换日用连接器）：按 README 的 Disconnect/Connect 流程先备份 `memory.db*`，旧版连接器目录保持 `connector-0.6` 布局，不改变本分支的本地文件回滚边界。

## 八、尚未验证的客户端行为

- 未在真实 DSH 桌面端或 Codex 窗口验证动态别名触发、否定按钮、`deny` 状态筛选与 `aliases` 面板开关（仅测试了 Python API、CLI、Node 插件测试所需路径）。
- 未验证真实客户端在多步工具调用中同时使用 0.7.0 新证据/条件前缀的行为；现有 DSH 插件测试（含锁恢复）在 83→96 测试中通过。
- 未验证 macOS/Linux 上的文件系统/时序/编码行为（CI 配置未在本分支运行）。
- 未验证在线模型是否能更好利用 `【适用条件：…】` 或可信度排序；本轮没有调用在线模型。

## 九、给下一位 AI 交叉审查的重点

1. 审查 `bridge.py` 的别名提取/否认状态机：是否存在错误学习、同义嵌套别名冲突、删除后派生残留、跨项目共享别名在删除/重置后恢复状态的遗漏；用更多自然口语做盲测，重点观察误路由与漏路由。
2. 审查 `ledger.py` 的 `et_evidence`/`et_link`：确认触发器和 `sync_evidence` 在项目移动、编辑、删除、旧库升级、并发写入下不会留下错误证据/悬空链接；验证 `mute/deny` 遮蔽语义和恢复语义。
3. 审查 `privacy.sensitive_reply` 是否引入了凭据漏拦（畸形 JSON、深嵌套、代码片段内的真实密钥）或误拦正常回复；补盲测样本，不只依赖现有 37 项。
4. 评估是否真的需要 Phase 3 的增量上下文；若实现，必须有宿主上下文丢失后的保守恢复，并保证同一个 turn 多步调用一致，不能通过降低重要记忆预算刷 Token。
5. 验证跨平台与规模性能：把 `bench_scale.py` 扩展到 1000/10000 多项目切换与并发，测量 P95/数据库索引/写入放大；在 CI 实际跑 96 项。注意当前 `link_note` 每次保存全项目重算链接，真实大规模写入放大要单独测。
6. 检查文档/版本/安装一致性：连接器仍 11 文件，`connector-0.6` 布局不变，`user_version` 升级只应在写路径执行，真实日用连接器与数据库未动。

## 十、Git 分支与提交

- 分支：`feat/0.7.0-adaptive-memory`（独立 worktree `co/work/v70`，基线 `330d72f`；未推送、未合并）。
- 核心实现提交：`9af6c75`（`Add 0.7.0 adaptive aliases, evidence credibility and failure-solution links`）。
- 本文档随后单独提交，附于分支头部；`REVIEW-0.6.3.md`/`REVIEW-0.6.2.md` 及原有 0.6.4 交付物未被本分支改写。

## 十一、第一轮 Codex 交叉审查与修复（第二轮提交前）

DeepSeek 通过已打开的 Codex 桌面「codex」对话发送交付摘要，请 Codex 只读静态审查 `d91950f`/核心改动（不运行测试、不改文件）。Codex 第一轮结论：**暂不通过，建议再进行一轮针对性修复**，理由如下及对应修复：

1. **P0 隐私过滤退化（`privacy.sensitive_reply`）**：旧实现最多解析 24 个 JSON 片段、超过即放行，解析失败也缺少字段检查，畸形 JSON/Python 字典凭据可写入原文库。**修复**：改为无片段数量上限的 `_REPLY_KV` 键值扫描器（覆盖合法/畸形 JSON、Python 字典、混合片段），保留明确占位词/类型词/普通代码引用例外，`_literal` 与 `SECRET` 仍先检查；新增畸形 JSON、Python 字典、30+ 片段后真实凭据、30 个假凭据后真实凭据的回归测试，均被拦截且不写原文库；普通代码与占位示例仍可保存。
2. **P1 别名可信度未真正约束路由（`bridge.alias_matches`）**：旧实现接受所有 `score>0` 非共享别名，一次派生简称（1 分）就能冷启动切项目；高分别名被否认一次后仍可能继续生效。**修复**：明确学过的别名（`explicit_count>=1`）才可冷启动路由；仅派生候选必须 `previous==project`（当前会话已在同项目上下文）才可路由，否则剔除别名词并使含该别名的旧提示不参与相似度路由。否认后按证据行顺序判断：最新 `deny` 晚于最新 `explicit` 时无论分数多高都 `state=denied` 暂停；重新明确声明（同一线程可刷新 explicit 证据顺序但不增加计数）才恢复。新增高分别名否认、重复纠正、同线程恢复、派生候选冷启动限制测试。
3. **P1 失败关联失效残留（`ledger.review/link_note/sync_links`）**：旧实现未完整处理 deny/mute/auto 导致的失效，撤销确认后旧链接可能保持 active；增量与全量重建口径不一致。**修复**：抽出统一 `link_role(body, role, action)` 资格判断（deny/mute、隐私/opt-out、未确认助手都不是有效端点，仅 confirm 的助手回复可作有效做法；失败与方案用同一资格），`link_note` 直接复用 `sync_links` 全项目重建，`review` 的 confirm/deny/mute/auto 与 `move`（新旧两个项目）都同步重建，`delete`/编辑触发器清理；新增助手声明 confirm→deny/mute/auto 生命周期、失败/方案 mute 撤销/恢复、移动/删除、全量重建与当前链接一致测试。

**修复后复测**（同一隔离环境）：unittest **96 项全部通过（27.750s）**；audit_memory 15/15；audit_boundaries 37/37；casual_test 双端 19/19；long_test 四档 `[]`；compare 6/6；independent_eval 56/56；bench_scale 100/1000/10000 条：平均 11.42/24.15/133.11 ms、P95 12.73/29.36/140.38 ms，关键命中、无诱饵泄漏、DB 168/372/2372 KB。新增恢复逻辑和完整重建的代价（每项目全量扫描）已记入风险；本轮未扩 Phase 3 或新功能，符合 Codex「以收敛为目标」。

## 十二、第二轮 Codex 复核与修复（最终收敛轮）

第二轮 Codex 只读审查 `80837f1` 的结论：**暂缓候选验收，仅剩两项阻断问题；失败关联生命周期修复基本认可，全量重建性能列为后续优化、不阻塞本轮；要求不扩功能、不启动 Phase 3，修完后提交最终收敛。**

1. **P0 隐私字段识别不一致（`privacy.py → sensitive_reply()`）**：`_REPLY_KEYWORDS` 未覆盖原 `_KEYS` 中的 `idtoken` / `privatekey`；正则替代 JSON 解析后也可能漏掉 Unicode 转义字段名（如 `\u0074oken`）。**修复**：`_REPLY_KEYWORDS` 改为从与结构化解析器相同的 `_KEYS` 集合自动派生（并为 `apikey/accesstoken/refreshtoken/secretkey/clientsecret/npmtoken/idtoken/privatekey` 提供分隔符/驼峰变体）；恢复 `_REPLY_DECODER`/`_reply_pairs` 结构化解析，对原始文本与 NFKC 文本都运行 `_reply_structured`（最多尝试 256 个对象，超限保守判敏感）；JSON 解码前会还原 `\u0074oken` 这类转义键名及转义值。新增遍历全部 `_KEYS` 的 JSON 测试、常见驼峰/下划线键测试、转义键名与转义值测试，全部拦截且不写原文库；普通代码/占位示例测试仍通过。
2. **P1 别名重复纠正可能失效（`bridge.py → _alias_add_deny()`）**：旧实现用固定摘要 `INSERT OR IGNORE`，同线程「否认→重新声明→再次否认」时第二次否认可能因证据去重不刷新顺序，导致错误别名仍生效。**修复**：`_alias_add_deny` 对称于明确声明的恢复逻辑：先删除本线程同摘要的旧 `deny` 证据行再插入新行，刷新 rowid/顺序但**不增加证据计数**；高分别名测试追加同线程两轮「路由→否认→恢复」循环（共三次否认/恢复）验证每次都能重新暂停并恢复，证据计数不膨胀。

**第二轮修复后最终复测**（隔离临时库）：unittest **96 项全部通过（28.014s）**；audit_memory 15/15；audit_boundaries 37/37；casual_test 双端 19/19；long_test 四档 `[]`（332/336/336/336 字符）；compare 6/6（1283/246 字符）；independent_eval 56/56（误判 0、漏判 0）；bench_scale 100/1000/10000 条：平均 11.1/23.49/133.84 ms、P95 12.46/26.21/140.30 ms，关键命中、无诱饵泄漏、DB 168/372/2372 KB。本轮修复提交见分支最新提交；修复范围严格限定在 Codex 指出的两项及相应回归测试，未加入新功能。

## 十三、Codex 最终复核结论（候选验收通过）

DeepSeek 通过 Codex 桌面「codex」对话提交最终修复 `1206a23` 后，Codex 只读静态审查（未修改文件、未独立运行测试、未推送）结论：

1. **阻断问题：未发现新的阻断项。** 已静态审查 `1206a23`，确认隐私字段统一、结构化解析恢复及别名否认证据顺序刷新均已落实。
2. **候选验收通过。** 结合提供的 96 项回归测试及其他评测结果，认可 EverThread 0.7.0 进入候选交付阶段；可以通过小鲸鲸 QQ 机器人通知用户验收。停止本轮迭代，暂不扩展功能、不推送、不替换日用连接器。
3. **残余风险**：全项目关联重建的写入性能、低分别名恢复及真实客户端表现留待后续验证。

最终分支状态：`feat/0.7.0-adaptive-memory`，提交链 `9af6c75`（核心）→ `d91950f`（审查记录）→ `80837f1`（第一轮修复）→ `1206a23`（第二轮修复）→ 本次文档记录提交；未合并 main、未推送 GitHub、未替换日用 connector、未读取/修改真实记忆库、未调用在线模型。Phase 3 增量上下文仍未实现，列为下一阶段候选方向；0.7.0 以「阶段 1+2 完成、阶段 4 局部收尾、收敛验收通过」交付。
