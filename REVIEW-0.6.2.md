# EverThread 0.6.2 审查修复记录（待交叉审查，未发布）

- 分支：`fix/0.6.2-memory-privacy-stability`（从 `main` 的 `db8cc71` 切出）
- 提交：见 `git log --oneline main..HEAD`（本分支上的本地提交；第一节至第六节记录第一批改动，**后续补强与最终数字以第七、八节为准**）
- 状态：仅本地分支提交；**未合并 main、未推送 GitHub、未重装/替换 `~/.everthread/connector-0.6`，未改动真实 `~/.everthread/memory.db`**
- 目标：不引入依赖、不大规模重构，只处理四件事——多步工具调用记忆丢失、独立评测集、隐私过滤误伤、SQLite 并发稳定性。

## 一、修改清单

| 文件 | 改了什么 | 为什么 |
|---|---|---|
| `dsh/index.js` | `agent/pre-step` 按 `turn:最后一条用户消息id` 保存状态；同一 key 复用已有 `context`，只在第一次 `fetched=false` 时调用 `bridge` | DSH 一个轮次可有多个步骤（模型→工具→模型）。bridge 对同一轮只返回一次记忆包，旧插件第二次 pre-step 会拿到空串并把 `state.context` 覆盖成空 |
| `ledger.py` | 未经用户确认的助手回复，只要针对已跟踪字段（主题色/端口等）使用改口词（改成/改为…），即使尾随从句让槽位解析失败，也直接标记为“待核实/助手不能替用户拍板或改口”而不进入记忆包 | 独立评测发现：`回复：主题色改成大红，已经生效。` 曾原样出现在记忆包里，既未标“助手未核”，也未退出投影 |
| `bridge.py` | 把原 `PRIVATE` 拆为 `OPTOUT`（明确别记）+ `SECRET`（疑似真实凭据）；提示词仍用二者合并的 `PRIVATE` 整轮跳过；**助手回复只用 `SECRET`**。`SECRET` 只认：`sk-`/`ghp_`/`github_pat_`/`xox?-`/`AKIA…` 前缀、`-----BEGIN`、`Authorization/Bearer` 后跟真实值、以及“关键词 + 是/为/:/=/改成/设为/换成…”后紧跟的凭据样字符串；排除 `str/int/missing/required/expired…` 等类型名或状态词，以及后面跟 `(`/`[`/`.` 的代码引用 | 原规则只要出现“密码/token/API key/授权/验证码”等词就整轮拦截，正常开发讨论被误伤；助手回复讨论“密码重置流程”也不保存。现只拦凭据值；“这次别记”语义不变 |
| `everthread.py` | 新增 `connect_db()`：`timeout=10`、`PRAGMA busy_timeout=10000`、`PRAGMA journal_mode=WAL`（旧进程占锁失败则沿用当前模式，WAL 是持久设置）、`PRAGMA synchronous=NORMAL`；`run()` 改用它 | 钩子是独立 Python 进程，与面板/其他钩子并发写入；原来的 rollback journal 下读事务会阻塞写入直到锁释放 |
| `test_dsh_plugin.mjs` + `test_plugin.py` | 新增 Node 集成测试：假 ctx 驱动真实 `dsh/index.js`，同一 turn 两次 pre-step（中间插入工具消息），再做新一轮 | 复现并回归多步记忆丢失；需要 Node.js，缺失时会跳过 |
| `independent_eval.py` + `independent_cases.json` | 新增独立评测脚本与 56 条用例（路由 20 / 记忆投影 14 / 隐私 22）；每条用独立临时 `EVERTHREAD_HOME` | 统计本次新写自然说法上的误判、漏判；`--json` 可机读 |
| `test_privacy.py` | 新增 4 个测试（允许的开发讨论 13 句、应拦截的凭据 14 句、正常回复保存、含凭据回复不保存） | 回归隐私过滤的新边界 |
| `test_storage.py` | 新增 4 个测试：WAL/busy_timeout 生效；读事务不阻塞写；并发写短暂等待后成功；旧 rollback 模式数据库原地升级且旧记录仍在 | 回归数据库稳定性与旧数据保留 |
| `test_ledger.py` | 新增 `test_agent_change_claim_with_tail_is_not_kept` | 回归助手带尾随从句的改口声明 |
| `README.md` | 更新隐私说明（正常开发讨论可保存、哪些值会拦截、助手回复规则）；更新升级备份说明（WAL 及 `-wal`/`-shm`） | 文档与实际一致 |
| `BENCHMARK.md` | 顶部新增“0.6.2 开发中”小节，记录修改前后数据；更新当前测试数 | 留档 |
| `REVIEW-0.6.2.md` | 本文件 | 供下一位 AI 交叉审查 |

未改：`memory.py`、`context_engine.py`、`index.html`、`connect.py`、数据库表结构、版本号（仍 0.6.1）、已安装 connector 副本、真实记忆库。

## 二、先复现，再修改（修改前后证据）

### 1. 多步工具调用导致记忆丢失（DSH 插件）

- 依据：本机 DSH 0.3.0-rc.4 文档 `docs/agent-lifecycle.zh.md` / `docs/architecture.zh.md`：一个 turn 由零或多个 step 组成；每个 step 都会重新 `system-prompt/assemble` 并触发 `agent/pre-step`；`PromptContext.text` 在每次 assembly 求值（空文本不贡献内容）。
- 复现（`test_dsh_plugin.mjs`，隔离 home）：
  - 修复前：`{"step1_has_memory":true,"step2_has_memory":false,"stop_saved_reply":true,"turn2_has_new_memory":true,"lengths":{"step1":242,"step2":0,"turn2":306}}`，exit 1
  - 修复后：`{"step1_has_memory":true,"step2_has_memory":true,"stop_saved_reply":true,"turn2_has_new_memory":true,"lengths":{"step1":242,"step2":242,"turn2":306}}`，exit 0
- 这是插件 API 层的确定性复现（用真实插件、真实 bridge.py、临时库），**没有**在真实 DSH 客户端里跑一轮带工具调用的模型对话。

### 2. 独立评测（56 例，临时库）

基线（修改前）：

| 类别 | 用例 | 通过 | 误判 | 漏判 |
|---|---:|---:|---:|---:|
| 路由 | 20 | 18 | 0 | 2 |
| 记忆投影 | 14 | 13 | 1 | 0 |
| 隐私过滤 | 22 | 16 | 6 | 0 |
| 合计 | 56 | 47 | 7 | 2 |

修改后：

| 类别 | 用例 | 通过 | 误判 | 漏判 |
|---|---:|---:|---:|---:|
| 路由 | 20 | 18 | 0 | 2 |
| 记忆投影 | 14 | 14 | 0 | 0 |
| 隐私过滤 | 22 | 22 | 0 | 0 |
| 合计 | 56 | 54 | 0 | 2 |

- 修复的隐私误判：`登录页的密码重置流程…`、`token 过期后…`、`API key 应该放在…`、`password 字段…`、`Bearer token 一般放在 Authorization…`、`验证码图片太模糊…`、`密钥轮换之后…` 等正常开发讨论不再被整轮拦截；`私钥是 -----BEGIN…`、`密码 abc`、`验证码是 839201` 等仍被拦截。
- 修复的记忆误判：mem-06（助手在回复里带尾随从句宣称“主题色改成大红，已经生效”）。
- 剩余漏判（未修，避免为两条样本继续堆规则）：
  - route-07 `网站首页的配色再浅一点`（前一个项目是桌面宠物）：项目全名是「个人网站」，简称「网站」不在名称/别名/标签里，未命中。
  - route-11 `吃完饭了，咱们接着做吧`（前一个项目是桌面宠物）：不是现有 `RESUME` 开头词，未沿用上一项目。
- 口径：误判 = 不该发生的发生了；漏判 = 该发生的没发生。隐私类里：误判 = 把正常讨论当敏感，或敏感轮次仍注入上下文；漏判 = 敏感内容被保存。误判/漏判按检查点计数，同一用例可能多条。

### 3. 隐私过滤补充探测

额外用 22 条正常开发讨论 + 23 条凭据样例探测（`password: str`、`def login(password: str)`、`API_KEY=os.getenv("API_KEY")`、`password = getpass()`、`密码改成 8 位以上更安全`、`token 改成自动刷新吧` 等不拦；`数据库密码改成 Hunter2Pass!`、`token 改成 abcd1234efgh`、`SECRET_KEY=…`、`Authorization: Bearer …` 等拦截），全部符合预期。

### 4. 数据库稳定性（隔离临时库）

探针：读连接 `BEGIN` + `SELECT` 持有共享锁 1.2 秒，同时另一线程调用 `et.run("save", …)`。

- 修改前：`journal_mode=delete`，写入耗时 **1.312 s**（被读事务阻塞到释放）
- 修改后：`journal_mode=wal`，同样写入耗时 **0.010 s**；两条记录都在
- 旧库升级：先用原生 `sqlite3` 建 rollback 模式旧表（`projects`、`notes`，旧记录 id=12），再调用 `et.run("context", …)`：旧记录仍返回 `#12 旧的决定仍然在`，`PRAGMA journal_mode` 变为 `wal`，记录内容未变。

## 三、最终回归结果

运行环境：Windows，Python 3.15.2，Node v22.22.2。本机 DSH 沙箱里 Python 3.15 的 `tempfile.mkdtemp` 目录权限异常（WinError 5），所以这里用了一个仅替换 `tempfile.mkdtemp` 的临时包装来跑测试；**仓库里的测试与代码没有为此改动**，正常环境直接运行即可。

| 检查 | 命令 | 结果 |
|---|---|---|
| unittest | `python -X utf8 -m unittest -q` | **59 项全部通过**（原 47 + 插件 1 + 隐私 4 + 存储 5 + ledger 2；第一批时为 57 项） |
| 独立评测 | `python -X utf8 independent_eval.py` | 54/56，通过项如上；退出码 1（有 2 条已知漏判） |
| 原有审计 | `python -X utf8 audit_memory.py` | 15/15 |
| 闲聊回放 | `python -X utf8 casual_test.py` | Codex 19/19；DeepSeek Harness 19/19 |
| 长对话 | `python -X utf8 long_test.py` | 256/400/800/1200 四档均命中 8/8 个关键字段（398/494/494/494 字符） |
| 对比 | `python -X utf8 compare.py` | adaptive=False 1336 字符 6/6；adaptive=True 416 字符 6/6 |
| 插件集成 | `node test_dsh_plugin.mjs <空目录> <python>` | 通过（step1=step2=242 字符） |

## 四、行为变化与取舍

1. **明确“这次别记/隐私模式/off the record”**：保持原行为，整轮跳过（不召回也不保存，清空当前活动项目）。未拆成“只不写仍召回”。
2. **提示词含疑似真实凭据**：保持原保守行为，整轮跳过。也就是说这种轮次不会注入历史记忆；如果用户希望“带密钥提问时仍能召回旧记忆、只是不保存”，需要后续单独评估。
3. **助手回复**：只有出现疑似凭据值才不保存；以前只要出现“密码/token/API key”等词就不保存，正常开发回复会丢。
4. **凭据识别是启发式**：只覆盖上面列出的格式；中文值（如“密码是我的生日”）、数据库连接串里的密码、任意 base64/自定义格式不在覆盖范围，仍是尽力而为，不是完整脱敏。
5. **WAL + synchronous=NORMAL**：减少 fsync 等待，WAL 下不会因 OS 崩溃/断电损坏数据库，但极端掉电可能丢失最后一次已提交事务；若要求每次提交都落盘可改回 `synchronous=FULL`。
6. **WAL 持久化**：对真实库首次打开就会原地切换到 WAL，不改任何行；若升级瞬间旧进程占锁，本次沿用旧模式，下次再切。备份时目录里可能同时有 `memory.db-wal` / `memory.db-shm`，需一起保留；全部连接正常关闭后会自动合并。
7. **插件生效方式**：本分支未替换已安装的 `~/.everthread/connector-0.6/dsh/index.js`（仍与旧版一致）。要实际生效需用户自行用旧版断开、用本分支连接、重启客户端——本次按要求没有执行。

## 五、给下一位 AI 的交叉审查重点

1. `dsh/index.js` 的状态复用：同一 turn 内若出现 steering / 新的用户消息（`key` 变化）、或 `ask` 失败后重试，逻辑是否始终正确？`agent/pre-step` 被拒/多次进入的边界是否覆盖？
2. `ledger.py` 新增的助手改口拒绝条件：会不会误伤有用的助手回复（包含“改为/决定/确认”但其实是建议或提问）？`any(re.search(pattern,s) for pattern in FIELDS.values())` 是否足够？
3. `bridge.py` 的 `SECRET` 正则：还有哪些常见正常开发句式会被误伤？哪些常见凭据写法仍漏掉？是否应该对“含凭据的轮次”保留只读召回？
4. `everthread.py` 的 `connect_db()`：`PRAGMA journal_mode=WAL` 的异常回退、`synchronous=NORMAL` 取舍、`timeout=10`/`busy_timeout=10000` 参数、WAL 文件备份/清理说明是否合理？其它测试脚本直接 `sqlite3.connect` 是否有遗漏？
5. `independent_cases.json` 的预期标签是否合理、是否存在为现有规则量身定制的偏置；56 例不是盲测，不能外推准确率。
6. 测试：`test_plugin.py` 依赖 Node，`test_storage.py` 有 1.2 秒的读锁与 0.4 秒的写锁，是否会在慢速 CI 上不稳定？

## 六、复现命令（在项目目录）

```bash
python -X utf8 -m unittest -q
python -X utf8 independent_eval.py            # 期望退出码 1（2 条已知漏判）
python -X utf8 audit_memory.py
python -X utf8 casual_test.py
python -X utf8 long_test.py
python -X utf8 compare.py
node test_dsh_plugin.mjs <一个空目录> <python 可执行文件>
```

所有脚本只使用临时/隔离的 `EVERTHREAD_HOME`；不要对真实 `~/.everthread` 运行诊断脚本。

## 七、后续补强（针对完整测试失败与交叉复核，未提交前的工作区改动）

第一批提交（`51e9263`）之后，对插件并发、历史污染、超时、WAL 回退、助手改口判定和隐私边界继续收紧；改动仍在同一工作区/同一分支，最终测试数为 59。

### 1. `dsh/index.js`：并发重入、历史污染、失败锁死、超时

- **并发 pre-step**：`state.pending` 让同一 key 的并发调用共用同一个 in-flight `ask`，不再双发后被 bridge 去重返回的空串覆盖上下文。
- **失败不锁死**：`ask()` 返回 `{ok, context}`；只有 `ok: true` 才置 `fetched = true`。超时/崩溃等失败只清空 `context`，保留重试机会。
- **只传最新用户消息**：payload 的 `prompt` 改为 `textOf(lastUser)`；要求 `lastUser.id != null && turn != null`。旧的“这次别记”或累计超过 8000 字的历史不再让后续轮次永远跳过/不保存。
- **超时**：`execFile` 超时从 2500ms 提到 4500ms，高于 bridge 内的数据库等待上限 3s。
- 新增检查（`test_dsh_plugin.mjs`，全部通过）：`concurrent_keeps_memory`、`history_not_poisoned`、`steer_drops_old_project`；Stop 回复由固定 `setTimeout(1500)` 改为最长 6s 轮询，减少慢机抖动。

### 2. `everthread.py` + `bridge.py`：超时与 WAL 回退

- 新增 `DB_TIMEOUT = 10` 与 `connect_db(timeout=None)`；`busy_timeout = int(wait * 1000)`。
- `bridge.main()` 内把 `everthread.DB_TIMEOUT` 设为 **3** 秒，低于 Codex hook 的 4s 和 DSH 的 4.5s，避免钩子等待超过外层超时而被杀。
- `PRAGMA journal_mode=WAL` 的返回值现在显式检查：只有确认为 `wal` 才执行 `PRAGMA synchronous=NORMAL`；若被锁或未切成功（旧库仍是 `delete`）保持默认 `synchronous=FULL`。任何异常都会关闭连接再抛出。
- 对应回归：`test_storage.test_locked_legacy_db_keeps_safe_synchronous_mode`（锁定旧库时 `synchronous=2`、模式 `delete`），以及原有 `test_reader_does_not_block_writer` 改用 `threading.Event` 确认写入完成时读事务仍未释放（WAL 不阻塞）。

### 3. `ledger.py`：助手改口判定收窄并补新句式

- 旧条件 `REVISION.search(s) and any(FIELDS …)` 过宽，会误杀“连接池不再复用……数据库句柄”“端口冲突，改为自动检测空闲端口”等工程说明。
- 新 `AGENT_CHANGE`：只拦截“字段词（含 `配色`）紧邻（中间无标点）修改动词（改成/改为/改用/换成/设为/设成/设置为/调整为/调成/定为/切换为等，可带少量修饰和 `从旧值`）”，或“字段词 + 现在是/目前是/当前是/已经是/已是 + …… + 生效/更新/应用/启用”。
- `【助手未核】` 前缀条件补充 `已生效|已切换|已更新`。
- 回归 `test_agent_change_variants_blocked_without_dropping_engineering_notes`：4 条漏放句式（`主题色已设为大红，生效了。`、`主题色现在是大红色，已生效。`、`我把主题色设成了大红，已经生效。`、`配色改成大红，已经生效。`）被拦截；6 条工程回复（备份、只读账号、数据库句柄、端口冲突改为自动检测、缺少索引、异步加载）保留且带 `【助手未核】`。

### 4. `bridge.py`：隐私边界进一步收紧

- **OPTOUT**：
  - `不要记录`、`不记录` 排除后 8 字内出现“日志/耗时/指标/流水/审计/明文”的设计说明；
  - `不要记` 拆为 `不要记(?!录)` 并同样排除日志类语境（修复 `不要记录` 的回溯误伤）；
  - `别记` 增加左边界排除 `特别记录/分别记录/识别记录/类别记录` 等常见词，并排除后 8 字内的日志类语境（`别记日志` 属于正常设计要求，不再整轮跳过）；
  - 保留 `这次别记`、`别记录这段对话`、`不要记我的密码`、`不记录这次对话`、`不保存这个会话` 等明确 opt-out。
- **SECRET**：
  - `_CRED_VALUE` 支持括号内含值的凭据样字符串（`My(Pass)1`），仍排除 `getpass()`、`os.getenv("...")`、`request.form[...]`、`password: str` 等代码/类型表达式；
  - `_NOT_PLAIN_WORD` 改为前瞻边界，补大量状态/类型/加密/认证词（`authentication`、`hashed`、`encrypted`、`jwt`、`bcrypt`、`sha-256`、`unknown` 等），并覆盖句号等常见句末标点（`token is expired.`、`password: required.` 不再误判）；
  - `_OPEN_QUOTE` 支持中文弯引号与反引号（`密码：“Hunter2Pass!”`、``password=`Hunter2Pass!` ``）；
  - 中文关键词补 `秘钥|令牌`，并同样排除普通词（`秘钥是 Abc123xyz` 仍拦截，`秘钥 AES 加密方案` 不拦）；
  - 英文关键词加左边界，补 `npm_token`；凭据前缀补 `glpat-`、`hf_`、`AIza…`；
  - 支持 `Bearer: <值>` 与 `Authorization: Bearer/Basic …`，并排除 `Bearer authentication` 等正常英文搭配；
  - 新增数据库 URI 口令识别（postgres/mysql/mariadb/mongodb/redis/rediss/amqp/amqps/mssql/oracle），显式放行 `password`、`pass`、`pwd`、`secret`、`<...>`、`${...}`、`...`、`xxx+`、`***` 等占位符写法（`postgres://user:password@localhost/db 示例文档` 不拦，`postgres://admin:S3cr3tPass@localhost:5432/app` 拦截）。
- 回归：`test_privacy.py` 扩展到允许 42 条、应拦截 45 条正常/异常句式（含 `password: My(Pass)1`、弯引号、反引号、`Bearer:`、数据库 URI、`AIza/glpat-/hf_/npm_token`、`秘钥/令牌`、`别记日志`、`特别记录`、`分别记录`、`Bearer authentication`、`token is expired.`、`不要记我的密码` 等），全部通过。
- 额外探针（`.tmp-review/privacy_probe2.py`，不随仓库提交）：20 条正常句式全部放行；11 条凭据样例全部拦截（数据库占位 URI 按设计放行，在正常句式一侧验证）。

#### 6. 7256ec7 之后的第三次修正（交叉复核发现的新绕过）

复核 `7256ec7` 时发现两处由上一批收紧动作引入的新绕过，实测 14 条全部漏判（`OPTOUT` 6 条、`SECRET` 8 条），本轮已修复：

- **OPTOUT 跨分句吞掉明确“别记”**：`(?!.{0,8}(?:日志|…))` 会跨过逗号/句号，导致“这次别记，顺便把日志关掉”“不要记录这轮对话，日志保留”等明确指令失效。改为 `_NOT_CLAUSE = [^，,。；;！？!?\n]{0,8}`，只在同一分句内排除日志/审计类设计语境；“别记日志 / 不要记录接口耗时日志 / 不要记录用户的密码明文”仍照常放行，`别记录` 的 `(?!录)` 逻辑和“特别/分别记录”左边界保留。
- **普通词终止符放过带 `./ / / +` 的凭据**：`_NOT_PLAIN_WORD` 的边界字符类去掉 `.`、`/`、`+`；句末英文句号改成单独的 `\.(?=$|[\s,，。;；!?！？])`，所以 `token is expired.`、`password: required.` 仍放行，而 `password = my/secret123`、`password = old.pass123`、`token = new+xyz987`、`token = auto.123456`、`Authorization: Bearer my.secret.token`、`Bearer local/abcdefgh`、`password = set.12345`、`密码是 my.secret123` 全部重新拦截。`_CRED_SEG` 同时补入 `/`，否则 `my/secret123` 在值匹配阶段仍会漏掉。
- 在 `test_privacy.py` 的应拦截列表补入以上 6 条 opt-out 绕过 + 8 条凭据绕过；`unittest` 仍为 59 项（新增的是已有测试方法里的 subTest），全部通过；`independent_eval.py` 保持 54/56（隐私 22/22）。

### 5. 后续补强的最终实测（本次由主审查重新执行）

- `python -X utf8 -m unittest -q`：**Ran 59 tests，OK**（沙箱包装绕过 tempfile 权限问题；退出码 0）。
- `node test_dsh_plugin.mjs <tmp> <python>`：退出码 0；
  `{"step1_has_memory":true,"step2_has_memory":true,"stop_saved_reply":true,"turn2_has_new_memory":true,"concurrent_keeps_memory":true,"history_not_poisoned":true,"steer_drops_old_project":true,"lengths":{"step1":242,"step2":242,"turn2":306,"concurrent":306,"history":318,"steer1":333,"steer2":50}}`
- `python -X utf8 independent_eval.py`：56 例仍为 **54/56**（路由 18/20，2 条漏判仍是 route-07/route-11；记忆投影 14/14；隐私 22/22；误判 0）。用例快照未改动。
- `audit_memory.py` 15/15；`casual_test.py` Codex 19/19、DeepSeek Harness 19/19；`long_test.py` 256/400/800/1200 四档 `[]`（398/494/494/494 字符）；`compare.py` adaptive 1336→416 字符、6/6。
- 额外隐私探针：20 条正常句式全部放行，11 条应拦截凭据全部拦截（数据库占位 URI 按设计放行）。

## 八、最终剩余风险（以本节为准）

1. **路由漏判未修**：route-07 `网站首页……` 简称、route-11 `吃完饭了，咱们接着做吧` 回来说法；独立评测 56 例是审查者新写但非盲测，规模小。
2. **隐私仍是启发式**：不拦无括号的变量赋值（`password = form_data`）、纯中文口语秘密（`密码是我的生日19980102` 若不是 ASCII 值；注意现规则对 ASCII 值会拦）、未收录的 token 前缀（如自定义格式、部分云厂商 key）、部分英文正常搭配（如 `Bearer <8位以上的纯字母非词典词>` 仍可能拦）；“不要记录用户输入/不要把密码写日志”等设计句式和明确 opt-out 的边界本质上有歧义，无法两全；含疑似凭据的提示词仍整轮不召回；助手回复只用 SECRET 过滤。数据库 URI 只覆盖常见 scheme，占位符列表外仍可能误拦。
3. **助手改口拦截仍是启发式**：字段词和修改动词之间若有标点/插入语可能漏；不含字段词但语义上改口的句子依赖原 `【助手未核】` 条件；被拦截的助手声明整条不进入记忆包（只剩回执），可能丢失工程上下文。
4. **DSH 插件**：并发/历史/steering 都是用假 ctx 驱动真实插件与真实 bridge 的测试；**未在真实 DSH 桌面端进行带工具调用的多步模型实聊**；`ask` 超时 4500ms 与 `bridge` 数据库等待 3s 是最坏值估算，实际慢机可能需要再调；同一 key 的失败重试若 bridge 已记录 turn 但返回失败，重试可能拿到空串（fail-open，不丢已有数据但该轮不再取包）。
5. **数据库**：`connect_db` 的超时 10s / 钩子 3s 是经验值；`run()` 的 list/context/recall 仍用 `BEGIN IMMEDIATE`，面板刷新和钩子仍会串行等待（钩子最多等 3s）；WAL 在非本地文件系统/只读库/首次切换被锁时会回退旧模式并保持 `synchronous=FULL`（这是有意的保守行为），但回退模式下仍可能被读事务阻塞；`synchronous=NORMAL` 在 WAL 下的掉电丢最后事务风险仍在；备份需携带 `-wal`/`-shm`。
6. **只在 Windows + Python 3.15.2 + Node v22.22.2 实测**，未跑其它 Python 版本、macOS/Linux 或真实客户端；测试包装 `tempfile.mkdtemp` 仅是本机沙箱权宜。
7. **未生效于已安装环境**：本分支没有替换 `~/.everthread/connector-0.6`（`dsh/index.js` 哈希仍是旧版），真实 `~/.everthread/memory.db` 未被本次测试触碰；需要用户确认后再断开旧连接器、用本分支重装并重启客户端。尚未合并 main、未推送。
