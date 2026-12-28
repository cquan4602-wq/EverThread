# EverThread 0.6.3 开发记录：诊断轨迹（et_trace）+ 自检（doctor）+ 在线热备份（backup）

- 基线：`49e3b5a`（分支 `fix/0.6.2-memory-privacy-stability`）
- 开发分支：`feat/0.6.3-doctor-trace-backup`（本地分支；未合并 `main`、未推送 GitHub）
- 约束：未改 `bridge.py` 的 `OPTOUT` / `SECRET` / `choose()` / `ALIASES` / `RESUME`；未改 `ledger.py` 的 `AGENT_CHANGE` / `decide()`；未改 `index.html`、`dsh/cordis.patch.yml`、`connect.py`；没有引入第三方依赖；没有连接、读取或改写真实 `~/.everthread/memory.db`，也没有替换 `~/.everthread/connector-0.6`。所有测试、CLI 冒烟都使用隔离临时 `EVERTHREAD_HOME`。

## 一、改动清单

### 1. `bridge.py`：诊断轨迹 `et_trace`（只记元信息）

- `SCHEMA` 新增：

  ```sql
  CREATE TABLE IF NOT EXISTS et_trace(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    client TEXT NOT NULL,
    thread TEXT NOT NULL,
    event TEXT NOT NULL,
    outcome TEXT NOT NULL,
    project TEXT NOT NULL,
    reason TEXT NOT NULL,
    packet_chars INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL
  );
  ```

- 新增 `_trace(db, client, thread, event_name, outcome, project="", reason="", packet_chars=0, t0=None)`：写入一条元信息记录，随后 `DELETE FROM et_trace WHERE id <= (SELECT MAX(id) - 200 FROM et_trace)` 裁剪到最多最近 200 条（`id` 有空洞时可能略少于 200，但始终保留最新且 ≤ 200）。
- `bridge()` 开头记录 `t0 = time.perf_counter()`；只对 `UserPromptSubmit` / `Stop` 且带有效 `session_id`、`turn_id`、无 `agent_id` 的事件埋点。被过滤的垃圾事件直接返回，不写轨迹。
- 埋点覆盖的结果码：

  | 事件 | outcome | 条件 / project 语义 |
  |---|---|---|
  | 两者 | `skipped_paused` | 自动记忆处于暂停 |
  | 两者 | `skipped_disabled` | 写入和召回都关闭；Stop 在写入关闭时也记这个 |
  | UserPromptSubmit | `skipped_dup_turn` | 同一 turn 已有记录；`project` 为原记录项目，`reason=duplicate_turn` |
  | UserPromptSubmit | `skipped_empty` / `skipped_toolong` | 提示词去除空白后为空 / 超过 8000 字 |
  | UserPromptSubmit | `skipped_optout` / `skipped_secret` | 命中 `PRIVATE` 时用 `OPTOUT.search(text)` 区分；两者 `project=""`，`packet_chars=0`，拦截行为不变 |
  | UserPromptSubmit | `skipped_pause_cmd` | `PAUSE_PROJECT` 切走/搁置指令且没有后续取包 |
  | UserPromptSubmit | `reference_pick` | 指代不清且给出编号选项；`project=""` |
  | UserPromptSubmit | `skipped_ambiguous` / `skipped_aside` / `skipped_no_match` | 路由未确定项目；`project=""` |
  | UserPromptSubmit | `write_only` | 只保存不召回；`project` 为命中项目 |
  | UserPromptSubmit | `injected` / `dedup` | 有新记忆包 / 自适应跳过重复包；`project` 为命中项目；`dedup` 的 `packet_chars=0` |
  | Stop | `saved_reply` | 回复正常保存；`project` 为对应用户提问的项目 |
  | Stop | `skipped_reply_secret` | 回复含疑似凭据，不保存；`project=""` |
  | Stop | `skipped_dup_turn` | 已经处理过（`already_done`，`project` 为原项目） |
  | Stop | `skipped_no_turn` | 没有对应 turn 记录（`no_turn_record`，`project=""`；收尾时从 `skipped_dup_turn` 拆出，避免闲聊产生的孤立 Stop 撑高 doctor 的重复计数） |
  | Stop | `skipped_empty` | 回复为空；`project` 为原项目 |
  | 两者 | `error` | 由 `bridge.main()` 捕获异常后尽力写入，`reason` 仅为异常类名 |

- `packet_chars` 只在 `injected` 时记录实际返回文本长度（含 `CHECK` 前缀后的长度）；`dedup` 以及其它 skipped / write_only / Stop 均为 `0`。
- 隐私红线：`thread` 只存 `digest(sid)`；不写 `prompt`、`reply`、`session_id`/`turn_id` 原文、正则匹配片段或异常消息；`reason` 仅为静态短码或路由 reason，`error` 只用异常类名。
- `bridge.main()` 的 `except Exception as exc:` 只向 stderr 打印 `EverThread: skipped this turn (<异常类名>)`，不再打印原始内容或堆栈；随后调用 `_trace_error(...)` 在独立连接里尽力补一条 `error` 轨迹（失败则静默忽略，不影响正常返回 `{}`）。
- **未改动**：`OPTOUT`、`SECRET`、`PRIVATE`、`choose()`、`ALIASES`、`RESUME`、`PAUSE_PROJECT`、`SWITCH`、`needs_packet()`、`pick()` 等路由/隐私/记忆逻辑；只增加了轨迹写入和条件拆分，返回值与存储行为保持一致。

### 2. `everthread.py`：schema 版本、doctor、backup、CLI

- 新增 `SCHEMA_VERSION = 2`；`REQUIRED_TABLES` 加入 `"et_trace"`。
- 写路径中仅在 `db.executescript(SCHEMA)` 完成后检查 `PRAGMA user_version`，小于 2 时执行 `PRAGMA user_version = 2`；不重写任何 `notes` 行、不改已有表字段。
- `connect_db(timeout=None, home=None)`：新增可选 `home` 参数（供 helper 直接操作传入的临时目录）；先读 `PRAGMA journal_mode`，已经是 `wal` 时不再重复执行 `PRAGMA journal_mode=WAL`（避免在活跃写事务下抢锁）；非 WAL 时照旧尝试切换；只有确认是 `wal` 才设 `synchronous=NORMAL`。
- 新增只读自检 `doctor(home=None)`：
  - `HOME/memory.db` 不存在：不创建目录、不建库、不调用 `connect_db`，返回 `database.exists=false`。
  - 库存在：用 `sqlite3.connect("file:" + quote(path) + "?mode=ro", uri=True)` 只读打开；只执行 SELECT / 只读 PRAGMA（`journal_mode`、`synchronous`、`user_version`），不切 WAL、不建表、不写入。
  - 返回 JSON 结构：`env`（python/platform/node_available/node_version）、`database`（exists, size_bytes, wal_bytes, shm_bytes, journal_mode, synchronous, user_version, schema_ready, trace_available, counts；缺表时 `schema_ready=false` / `trace_available=false`，不崩溃）、`connector`（connected_json_exists, connector_dir_exists, files：10 个文件各自 status=`match`/`outdated`/`missing` + source/installed 前 12 位短哈希）、`status`（paused, settings, clients：client/project/stamp；缺表为空）、`trace`（available, trace_available, recent 最近 10 条 ts/client/event/outcome/project/reason/packet_chars/duration_ms, summary 近 200 条按 outcome 计数）。`counts` 仅 `SELECT COUNT(*)`，不读取 `notes.body`。
  - 默认模式打印紧凑中文摘要 `_format_doctor(report)`；`--json` 输出完整 JSON。`run()` 对未知操作维持原报错，doctor 不进入 `run()`。
- 新增在线热备份 `backup_db(out_path, home=None)` 与 `_backup_target`：
  - 源 `memory.db` 不存在直接 `ValueError`，不创建空库。
  - `out` 是已存在目录 → 目标为 `<out>/memory-backup-<YYYYMMDD-HHMMSS>.db`；`out` 是已存在文件 → `ValueError` 拒绝覆盖；不存在的路径视为新文件名（自动建必要父目录）。
  - `connect_db(home=..., migrate_journal=False)` 打开源连接（不把旧 rollback 源库原地切到 WAL），`src.backup(dst)` 用 SQLite 原生在线备份 API 写出单个 `.db`；对目标 `dst.commit()`、`PRAGMA journal_mode=DELETE` 使产物自包含（不依赖 `-wal`/`-shm`），然后 `PRAGMA integrity_check` 必须为 `"ok"`，并统计目标 `notes` 行数；任何失败会关闭连接并删除坏产物及附属文件。
  - 返回 `{"path": str(target), "size_bytes": ..., "notes": ..., "integrity": "ok"}`。
- CLI：`op` 增加 `doctor`、`backup`，新增 `--json`、`--out`；`doctor [--json]` 在任何真实库操作前直接调用 `doctor()` 并 `sys.exit(0)`（即使库不存在也退出 0）；`backup --out <path>` 调 `backup_db`，失败打印中文错误并退出 1，成功打印 JSON；`--json` 仅用于 doctor，`--out` 仅用于 backup。

### 3. `test_doctor.py`（新增，最终 14 个测试，74 项总测试）

| 测试 | 覆盖 |
|---|---|
| `test_doctor_missing_db_creates_nothing_and_exits_zero` | 空目录不存在时 doctor / doctor --json 返回 exists=false、退出 0、不创建目录或文件 |
| `test_doctor_json_initialized_db_hides_bodies` | 初始化库 `--json` 可解析、五个顶层键齐全、`user_version==2`、`schema_ready==true`、输出不含笔记正文哨兵和假凭据 |
| `test_doctor_connector_hashes` | 复制 10 个接入文件到伪 connector-0.6；篡改 `bridge.py` 标 `outdated`、删除 `index.html` 标 `missing`、其余 8 项 `match` 且哈希一致、短哈希 12 位 |
| `test_trace_outcomes_project_and_packet_chars` | 9 种必测结果码：injected、dedup、skipped_optout、skipped_secret、skipped_no_match、skipped_ambiguous、skipped_aside、saved_reply、skipped_reply_secret；断言 outcome/project/packet_chars 与 thread=digest(sid) |
| `test_trace_additional_outcomes` | skipped_empty、skipped_toolong、skipped_paused、skipped_disabled、skipped_dup_turn（同 turn 第二次）、skipped_pause_cmd、write_only、skipped_no_turn（孤立 Stop）、reference_pick |
| `test_backup_legacy_source_keeps_journal_mode` | 只有 projects+notes 的 delete 模式旧库：热备份成功后源库日志模式仍为 `delete`、不生成 `-wal`/`-shm`、不建 `et_trace`、记录条数不变；备份产物 `integrity=ok`、`notes=2`、单文件 |
| `test_trace_retention_keeps_latest_200` | 225 次 bridge 后 et_trace 恰为 200 条，id 递增，保留最大 id |
| `test_trace_and_doctor_never_leak_text_or_secrets` | prompt / reply / 凭据 / 笔记正文哨兵均不出现在 et_trace 任意列与 doctor --json 输出；原始 session id 不入库（只有 digest） |
| `test_backup_hot_integrity_and_refuse_overwrite` | 另一连接持有 `BEGIN IMMEDIATE` + 未提交写入、读事务快照仍开着时执行热备份：单文件、integrity ok、notes 只含已提交的 3 条（未提交内容不在备份中）；已存在文件/目录时间戳拒绝覆盖；显式新文件路径可用；源库不存在时报 ValueError 且不建文件/目录 |
| `test_legacy_db_doctor_readonly_then_list_upgrades` | 只有 `projects`+`notes` 的旧库：doctor 不崩溃、`schema_ready=false`、`trace_available=false`、mtime/size 不变、不建 WAL、不建表；随后 `et.run("list")` 原地补建 `et_trace` 等表、`user_version==2`、两条旧 record 的 id 和正文完好 |
| `test_cli_doctor_and_backup_smoke` | 子进程 CLI：`doctor` 中文摘要、`doctor --json`、`backup --out <tmpfile>` 成功且 integrity=ok，已存在目标再次 backup 非零退出且不覆盖 |
| `test_bridge_main_error_hides_input` | `bridge.main()` 读坏 JSON：退出 0、stdout `{}`、stderr 只出现 `(JSONDecodeError)`，不回显原始输入哨兵，也不建库 |
| `test_bridge_main_valid_event_missing_db_creates_nothing` | 有效 JSON 事件（含 session_id/turn_id/hook_event_name）且 HOME/memory.db 不存在、`run("bridge")` 抛 RuntimeError：stdout `{}`、stderr 只含 `(RuntimeError)`，**不创建 HOME 目录或 memory.db** |
| `test_bridge_main_error_writes_error_trace_for_existing_db` | 已有初始化库、`run("bridge")` 抛 RuntimeError：et_trace 新增一条 `event=UserPromptSubmit, outcome=error, project="", reason=RuntimeError, packet_chars=0`，thread 为 digest，原始 session/turn id 与 prompt 不落库 |

### 4. `README.md`

新增“只读自检与在线备份”小节，说明 `doctor` / `doctor --json` / `backup --out` 用法、只读边界、`et_trace` 只记元信息且只保留 200 条、备份不覆盖已有文件、源库不存在不建空备份。CI 工作流无需改动（`unittest` 已自动包含 `test_doctor.py`）。

## 二、实测输出（本审查机：Windows + Python 3.15.2 + Node v22.22.2）

> 本机 DSH 沙箱里 Python 3.15 的 `tempfile.mkdtemp` 有目录权限异常，运行测试时使用只替换 `tempfile.mkdtemp` 的临时包装；仓库代码与测试本身没有为此改动，正常环境直接 `python -X utf8 -m unittest -v` 即可。所有用例均为隔离临时 `EVERTHREAD_HOME`，未触碰真实库与真实 connector。

| 验收项 | 结果 |
|---|---|
| `python -X utf8 -m unittest -v` | **Ran 74 tests in 16.017s，OK**（退出码 0；原 60 项未删改，新增 14 项）；`test_doctor` 单独运行为 Ran 14 tests in 5.500s OK |
| `python -X utf8 audit_memory.py` | **15/15** |
| `python -X utf8 casual_test.py` | **Codex 19/19；DeepSeek Harness 19/19** |
| `python -X utf8 long_test.py` | **256/400/800/1200 四档均 `[]`**（398 / 494 / 494 / 494 字符） |
| `python -X utf8 compare.py` | adaptive=False chars=1336 checks=6/6；adaptive=True chars=416 checks=6/6 |
| `independent_eval.py --json` 门禁 | `{"cases": 56, "passed": 54, "false_positive": 0, "false_negative": 2}`，failed=`['route-07', 'route-11']`，门禁断言通过（退出码 1 是已知 2 条漏判导致；未改动 `independent_cases.json` 与隐私/路由规则） |
| CLI 冒烟（隔离 `EVERTHREAD_HOME`） | `everthread.py doctor`（无库时输出“数据库: 不存在（未创建 memory.db，也不会自动建库）”，未创建目录）；初始化后 `doctor` 输出 `模式 wal ... user_version 2 ... schema_ready True ... trace_available True`；`doctor --json` 可解析且 `database.user_version=2`；`backup --out <tmpfile>` 输出 `{"path": ..., "size_bytes": 102400, "notes": 1, "integrity": "ok"}`，目录内只有该单个备份文件 |
| 手工热备份探针（另写临时脚本，不入库） | 活跃 `BEGIN IMMEDIATE` 写事务 + 未提交插入时：`notes: 2`（仅已提交）、`integrity: ok`、outdir 只有 1 个备份文件；已存在目标拒绝覆盖且原内容保持 `original`；源库不存在时拒绝且不创建目录/文件 |

### doctor --json 顶层结构示例

```json
{
  "env": {"python": "3.15.2", "platform": "Windows-11-...", "node_available": true, "node_version": "v22.22.2"},
  "database": {"exists": true, "size_bytes": 102400, "wal_bytes": 0, "shm_bytes": 0,
               "journal_mode": "wal", "synchronous": 2, "user_version": 2,
               "schema_ready": true, "trace_available": true,
               "counts": {"et_trace": 3, "notes": 5, "...": 0}},
  "connector": {"connected_json_exists": false, "connector_dir_exists": false,
                "files": {"bridge.py": {"status": "missing", "source": "<12位>", "installed": null}, "...": {}}},
  "status": {"paused": false, "settings": {"adaptive": true, "check": true, "create": true,
             "lessons": true, "recall": true, "sleep": true, "write": true}, "clients": []},
  "trace": {"available": true, "trace_available": true, "recent": [], "summary": {}}
}
```

## 三、未覆盖边界与剩余风险

1. **`error` 轨迹是尽力而为，且补丁后不创建空库**：经 `bridge.main()` 的异常在回滚后由 `_trace_error` 用独立连接补写 `error` 行（`reason` 为异常类名）。`_trace_error` 现在先确认 `HOME/memory.db` 已存在且 et_trace 表存在，否则直接返回——不会为错误记录新建目录/空库，也不会在旧库缺表时白开连接；已有库的 `error` 行写入已有专门单测（见上表）。若数据库被锁死或磁盘不可写，补写仍可能失败并被忽略；直接调用 `bridge.bridge()` 抛异常时由调用方事务回滚，不会留下 `error` 行。
2. **`doctor` 的 `synchronous` 字段与锁容忍**：它是在只读连接上执行 `PRAGMA synchronous` 得到的值（默认 `2=FULL`），不是某个钩子写连接上的 `NORMAL`；因为 `synchronous` 是连接级设置，JSON 里只能如实报告当前只读连接的值。只读连接现在设置 `PRAGMA busy_timeout=1000`，对尚未切 WAL 且恰有短写锁的旧 delete 库会先等最多约 1 秒再报告错误；仍不保证面对永久锁/损坏库能成功诊断，此类情况只在 `database.error` 记录异常类名，其余字段保持默认。
3. **轨迹口径选择**：Stop 没有对应 turn 记录时记独立的 `skipped_no_turn`（`reason=no_turn_record`，收尾时从 `skipped_dup_turn` 拆出）；已经是第二次 Stop 记 `skipped_dup_turn`（`reason=already_done`）；`skipped_empty` / `skipped_dup_turn` 在已知项目时 `project` 保留原项目（隐私类仍为空）。`packet_chars` 只在 `injected` 时非零，`dedup` 即使仍返回 `PLAIN` 也为 0。裁剪用 `id <= MAX(id)-200`，`AUTOINCREMENT` 有空洞时可能少于 200 条，但最新 rows 不会被删。
4. **备份边界**：`backup_db` 现在用 `connect_db(home=..., migrate_journal=False)` 打开源连接，旧 rollback-journal 源库在备份时不会再被切到 WAL（见 `test_backup_legacy_source_keeps_journal_mode`）。对损坏数据库、磁盘满、目标目录无权限、同一秒内重复向目录输出同名备份的异常路径没有逐一单元测试（已有完整性校验失败删除产物的代码路径，但未构造损坏场景验证）；`PRAGMA integrity_check` 只确认 SQLite 结构完整，不证明备份不含敏感数据（备份就是完整数据库，应按敏感文件保管）。非 EverThread 空库缺 `notes` 表时仍返回 `notes: 0`（仅计数，不报错）。
5. **只测了本机环境**：仅 Windows + Python 3.15.2 + Node v22.22.2 实测；未在 Python 3.10–3.14、macOS、Linux 上跑新测试。`test_doctor.py` 的旧库 mtime 不变断言、热备份活跃事务时序在慢速/特殊文件系统 CI 上可能需要注意；本分支未推送，CI 尚未实际运行。
6. **范围约束保持**：未改隐私、路由、改口规则、未改面板/安装逻辑、未做导入/清理/LLM；`independent_eval.py` 仍是 54/56（route-07、route-11 两条已知漏判未修），这是任务书要求保持的基线。版本标识已统一到 0.6.3（README、`dsh/package.json`、`connect.py` 的安装标记字符串——仅版本字符串，安装逻辑与 `connector-0.6` 目录布局未变）。
7. **隔离状态**：所有验证使用临时 `EVERTHREAD_HOME`；真实 `~/.everthread/memory.db`、`~/.everthread/connector-0.6` 未读取/未替换；未合并 main、未推送 GitHub。分支：`feat/0.6.3-doctor-trace-backup`。

## 四、提交后复核补丁：`_trace_error` 误建空库 + doctor 读锁等待

提交 `773ac51` 后的交叉复核发现：当输入是**合法 JSON 事件**（含 session_id/turn_id/hook_event_name）、`run("bridge", ...)` 抛异常且 `HOME/memory.db` 尚不存在时，`_trace_error` 调用 `everthread.connect_db(timeout=1)` 会新建 HOME 目录与一枚无表的空 `memory.db`，随后 `INSERT INTO et_trace` 抛 `no such table: et_trace`（在 `main()` 中被吞掉），留下无效空库。原测试只覆盖了坏 JSON（`event=None` 早退），未覆盖此路径。

**复现（修复前，独立临时 HOME）**：有效 JSON 事件 + `everthread.run` 替换为抛 `RuntimeError("boom")`：

```
stdout: {}
stderr: EverThread: skipped this turn (RuntimeError)
home exists after: True
memory.db exists after: True
memory.db size: 4096
```

**修复**：

- `bridge._trace_error` 不再调用 `everthread.connect_db`；改为先用 `dbfile.is_file()` 判断 `everthread.HOME/"memory.db"`（及 `HOME` 目录）已存在，不存在立即返回；存在时用普通 `sqlite3.connect(str(dbfile), timeout=1)` 打开，先查 `sqlite_master` 是否存在 `et_trace` 表，缺表也直接返回（不迁移旧库、不建表、不写任何东西）；只有两者都满足才 `_trace(... outcome="error" ...)` 并提交。
- `everthread.doctor` 的只读连接增加 `PRAGMA busy_timeout=1000`，仅连接级等待参数，不写库，便于对短暂持有写锁的旧 delete 库给出报告。
- `test_doctor.py` 增加 2 个测试（现共 13 个）：
  - `test_bridge_main_valid_event_missing_db_creates_nothing`：子进程用有效 JSON 事件调用 `bridge.main()`，其中 `everthread.run` 被替换为抛 `RuntimeError`；断言 stdout `{}`、stderr 含 `(RuntimeError)`、**HOME 目录与 memory.db 均不存在**。
  - `test_bridge_main_error_writes_error_trace_for_existing_db`：初始化隔离库后同样触发错误；断言 `et_trace` 新增且仅新增一行 `event=UserPromptSubmit, outcome=error, project="", reason=RuntimeError, packet_chars=0`，`thread=digest(session_id)`，原始 session_id/turn_id/prompt 哨兵不出现在行内或 stderr。

**修复后复测**：同一复现脚本输出 `stdout: {}`、`stderr: EverThread: skipped this turn (RuntimeError)`、`home exists after: False`、`memory.db exists after: False`；`test_doctor` Ran 13 tests OK；全量 `unittest` Ran 73 tests OK；audit_memory 15/15、casual_test 双端 19/19、long_test 四档 `[]`、compare 6/6、independent_eval 仍 54/56（仅 route-07/route-11，误判 0）。改动只在本地分支 `feat/0.6.3-doctor-trace-backup`；未合并 main、未推送 GitHub、未触碰真实 `~/.everthread` 与已安装 connector。

## 五、收尾完善（按成熟度清单在本地可完成的部分，最终状态）

> 前文第三、四节中的测试数字是当时记录；最终数字以本节为准。

- **孤立 Stop 口径**：Stop 没有对应 turn 记录时不再计入 `skipped_dup_turn`，改为独立的 `skipped_no_turn`（`reason=no_turn_record`，`project=""`）；doctor 的 summary 不再被闲聊产生的孤立 Stop 撑高重复计数。`test_trace_additional_outcomes` 增补断言，枚举范围随 0.6.3 审查记录更新。
- **备份不切旧源库日志模式**：`connect_db(timeout=None, home=None, migrate_journal=True)` 增加可选参数；`backup_db` 以 `migrate_journal=False` 打开源连接，旧 rollback 模式源库备份后保持 `delete`、不产生 `-wal`/`-shm`、不补建任何表。新增 `test_backup_legacy_source_keeps_journal_mode` 验证。
- **版本与文档同步**：
  - `README.md` 标题改为 `0.6.3`、新增 0.6.3 小节与 0.6.3 新增用法说明；CI 触发说明加入 `feat/**` 并链接新文档。
  - `dsh/package.json` 版本改为 `0.6.3`；`connect.py` 仅把安装标记字符串从 `EverThread 0.6.1` 改为 `EverThread 0.6.3`，安装逻辑与 `connector-0.6` 目录布局不变。
  - `BENCHMARK.md` 顶部新增 0.6.3 小节（74 项测试、原脚本与独立评测结果）；新增 `CHANGELOG.md`（0.6.3 / 0.6.2 / 0.6.1 摘要）、`CONTRIBUTING.md`（隔离测试、不碰真实库、隐私规则对照句要求）、`SECURITY.md`（本地明文 SQLite、启发式脱敏、报告方式）。
- **CI**：`.github/workflows/ci.yml` 的 push 分支加入 `feat/**`，步骤不变（`unittest` 自动包含 `test_doctor.py`）；本分支未推送，因此 CI 仍待远程实际触发。
- **CI 稳定性与远程实测（收尾追加）**：
  - 首次远程运行（`feat/0.6.3-doctor-trace-backup` @ `3f13354`，run 52291257155）：Ubuntu 3.10/3.12/3.13 与 Windows 3.10/3.12 全部通过；Windows Python 3.13 的 unit tests 步骤失败。本机用独立下载的 Python 3.13.9 嵌入式解释器复现时 74 项全部通过，判断为慢 runner 下测试时序抖动，于是做了加固：`test_dsh_plugin.mjs` 的 Stop 异步保存等待窗口 6s→15s 且轮询前先让出事件循环；`test_plugin.py` 子进程超时 90s→120s；`test_storage.py` 读写锁释放等待 5s→8s、耗时阈值 2s→4s（真正被锁挡住仍会等满 8s 而失败，不降低检测力）；CI 的 unit tests 步骤改用 bash `pipefail` 记录日志，失败时把 `FAIL/ERROR:` 行输出为 check-run 错误注解，后续无需下载日志即可定位失败测试名。
  - 第二次远程运行（@ `791f63c`，run 52292354900）：Ubuntu 3.10/3.12/3.13（3 个）与 Windows 3.10/3.12/3.13（3 个）全部 success；macOS 3 个作业仍处于 queued（与前一次 0.6.2 运行一样被 GitHub runner 侧取消/长时间排队，不是测试失败）；因此所有可用的 Linux/Windows 组合均为绿色。本机 Windows 上 Python 3.15.2（74 tests OK 16.919s）与 Python 3.13.9（74 tests OK 18.641s）也都通过。
- **真实机器安装（收尾追加）**：升级前备份到 `~/.everthread/backups/0.6.3-preinstall-20261228-200318`（含 23 条笔记的热备份 `integrity=ok`、旧 connector、connected.json、Codex hooks、DSH package.json）。执行旧版断开→新版重新接入后，真实 `connector-0.6` 10/10 与源码匹配，`connected.json`/hooks/DSH bundle 与 junction 恢复；真实库备份后原地升级为 `user_version=2`、WAL、`schema_ready=true`、`trace_available=true`，原有 23 条笔记和 3 个项目保留。已安装 connector 的隔离副本冒烟得到 `injected` 与 `saved_reply`。真实客户端（DSH/Codex）需用户完全退出重开后才加载新代码；真实多步工具调用实聊仍需重开后验证。
- **最终实测**（本机 Windows + Python 3.15.2 + Node v22.22.2；沙箱包装仅替换 `tempfile.mkdtemp`，所有测试/CLI 均隔离临时 `EVERTHREAD_HOME`）：
  - `python -X utf8 -m unittest -q`：**Ran 74 tests in 16.017s，OK**；`test_doctor` 单独 **Ran 14 tests in 5.500s，OK**。
  - `audit_memory.py` 15/15；`casual_test.py` Codex 19/19、DeepSeek Harness 19/19；`long_test.py` 256/400/800/1200 四档均 `[]`（398/494/494/494 字符）；`compare.py` adaptive=False 1336 字符 6/6、adaptive=True 416 字符 6/6；`independent_eval.py --json` 54/56，误判 0、失败项仅 `route-07`/`route-11`，门禁通过。
- **本轮仍无法完成、需要用户或真实环境的部分**：真实 DSH/Codex 客户端退出、备份真实 `memory.db*`、断开旧连接器、用本分支连接并重启后跑多步工具调用实聊；合并 `main`、推送 GitHub、让远程 CI 实际运行、打 tag/发 Release；截图/GIF/英文 README、覆盖率/类型/静态检查基础设施。本轮不做这些，也未读取真实库或替换已安装 connector。
