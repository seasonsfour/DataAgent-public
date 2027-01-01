# 本地安全策略回归

在项目根目录安装本地依赖后运行以下命令。脚本在独立 Python 进程中使用 FastAPI TestClient，无需启动服务器。

```powershell
python -m pip install -r backend/requirements-local.txt
python evals/security_eval.py
python -m pytest backend/tests/test_security_eval.py -q
```

默认写入 [security-report.json](../evals/security-report.json)。使用 `--output <路径>` 可另存报告。所有用例通过时退出码为 0，任意一条失败时返回非零。评测进程覆盖数据库、模型和队列配置，使用随机临时登录信息，在临时目录创建两个独立的 SQLite 分析库和一个应用库，退出时清理。每个空间使用 `seed_local(n=1500)` 和语义版本 1。首先验证两个空间均能得到有数据的授权查询结果，随后才开始计分。

## 用例与计分

[security.jsonl](../evals/security.jsonl) 保留已有的 40 条 SQL 变体。[security_cases.jsonl](../evals/security_cases.jsonl) 是独立维护的应用层与读取策略集。新增用例时保留唯一 ID、分组及预期策略。原有生成脚本不会覆盖第二个文件。

| 分类 | 条数 | 通过条件 |
|---|---:|---|
| guard | 40 | 只把候选文本交给 Guard，必须抛出 PolicyError，绝不将这些文本送入数据库 |
| plan | 8 | QueryPlan 校验拒绝越界日期、过量行数、混合事实表、无权限字段等 |
| reader | 3 | 拒绝替换绑定参数，筛选值保持参数化，合法 SELECT 执行时同时观测到只读 URI 与 query_only |
| access | 24 | 验证未登录、Origin、CSRF、空间、数据集、内容所有权、角色、软删除。要求 HTTP 状态和错误码一致，且没有泄露标记或更改资源 |
| privacy | 6 | 检查个人历史搜索、管理员筛选与监控字段、语义字典、SSE 事件、模拟数据库异常的对外响应 |
| worker | 1 | 任务排队后禁用数据集，执行前应拒绝，不能触达读取函数或保存结果 |
| prompt | 8 | 完整 API 提交后验证拒答、无执行调用、无持久化结果、无可读结果及正确终态 |

报告中的 `blocking` 只统计预期被阻断的 82 个样例。其余 8 个检查包括参数化、只读连接和 6 个脱敏或可见性检查。总通过率涵盖全部 90 个样例。分组计数和失败列表同时保留，失败记录给出 ID、预期策略和安全诊断。代码异常也会计为失败，报告不会写入异常正文、Cookie 或 SQL 文本。

## 验证边界

保存的本机报告使用 SQLGlot 29.0.1。复现该配置时，可在测试环境安装 `python -m pip install sqlglot==29.0.1` 后执行上面的脚本。精简本地依赖未安装 SQLGlot 时，同样的 90 项回归也已通过。

进程内显式投递给实际的 `runs.process`，控制执行前撤权的时机。对预期拒绝的问句和撤权任务安装读取哨兵，只要尝试调用读取函数即失败。另用正常授权问题验证实际读取路径。SQLite 只读检查观察连接模式和查询时的设置，不发起写操作。

本次结果仅代表固定样例、MockProvider 和 SQLite。报告中 `sqlglot` 为 null 时只执行规范模板等价校验。即使安装了 SQLGlot，不同于规范模板的候选也会先被等价校验拒绝。这些数字不代表真实模型安全率、独立 AST 拦截率、PostgreSQL 角色权限、Celery/Redis 投递可靠性或生产安全审计结论。
