# 贡献指南

## 原则

- 只做记忆和上下文管理；不盲目加功能，不为了技术复杂度牺牲使用体验。
- 不引入第三方运行依赖；新行为必须有回归测试；不要删弱已有测试。
- 保留旧记录和旧库兼容；改动隐私、路由、改口规则时，同时给出“应放行/应拦截”的对照句。
- 数据库、备份、真实对话、凭据、`dsh/local.json` 一律不要提交。

## 本地检查

Python 3.10+；`test_plugin.py` 另需 Node.js（没有时自动跳过）。

```sh
python -X utf8 -m unittest -v
python -X utf8 audit_memory.py
python -X utf8 audit_boundaries.py
python -X utf8 bench_scale.py
python -X utf8 casual_test.py
python -X utf8 long_test.py
python -X utf8 compare.py
python -X utf8 independent_eval.py --json
```

所有测试和手工验证都使用隔离临时目录，例如设置 `EVERTHREAD_HOME` 指向空临时目录，**不要读取或修改真实 `~/.everthread/memory.db`**，也不要对真实 connector 做安装/卸载。

## 提交

- 从 `main` 切小分支，一次提交只解决一件事；说明改了什么、为什么、怎么验证、剩余风险。
- 隐私/路由/助手改口等启发式改动，请附至少一条容易误判的正常说法和一条应拦截/应纠正的反例。
- 修复问题时先复现再改，提交前跑完上面的检查；涉及 UI 或真实客户端集成的改动请写清未验证的部分。
