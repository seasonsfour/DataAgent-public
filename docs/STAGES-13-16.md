# 第十三至第十六阶段 · 本地使用与验证

[返回项目](../README.md) · [工作台](http://localhost:8080) · [检索记录](../evals/retrieval-report.json) · [集成演练](../evals/stack-recovery-v3.json)

本机测试通过后端 137 项、前端单元 10 项、浏览器 13 项、Docker 集成与恢复 12 项。[离线业务回归](../evals/report.json)路由 120/120，结果 99/99。[安全策略回归](../evals/security-report.json)通过 90/90。隔离 MySQL 8.4.5 验证了 5 个指标、日期分组、参数绑定和排序，增加额外建表权限后连接检查按预期拒绝。未使用真实业务数据库。

## 第十三阶段　澄清、日期与边界

- 解析、模型提示、计划校验、摘要和连接检查共用当前数据集的起止日。相对日期以快照末日为锚点。切换任务会重置日期上下文。演示数据本身仍是 2026 年上半年。
- 可判定为缺少指标、日期、维度或不支持的问题在请求模型前返回。系统可建议词典中的指标，用户确认后才能使用。这个选择能减少模型猜测，也可能让罕见表达需要多问一轮。
- 表格限制为 200 行，单个文本单元格最多 256 个字符，结果 JSON 上限 256 KiB。截断后按可见行重新计算摘要。
- 本轮未调用付费模型。以前真实模型首次保留集澄清与拒答为 6/11，尚无新版独立评审结果。120 道业务题按要求保持待审。

## 第十四阶段　知识库与检索

管理员在“数据字典 → 业务知识库”中选定关联指标，填写标题和正文。每次发布、同名更新或移除均生成新词典版本，可从历史版本恢复。每个版本最多 30 篇，每篇不超过 3000 字。文档对能访问该数据集的成员可见，请勿放入凭证或个人资料。

搜索按当前版本计算，结合 BM25、TF-IDF 余弦相似度和本地训练的 16 维双编码器。后者只学习五个零售指标的同义词。检索内容供人阅读，模型只接收候选指标 ID。自定义说明不会被当成 SQL 或模型指令。

[检索评测](../evals/retrieval-report.json)中，与训练词汇重合的 20 个问法首选命中 20 个。另写的 15 个改述中，关键词基线命中 4 个，混合检索命中 10 个。该组包含“商店收了多少钱”等 5 个失败例，未据此调参。合成小样本不代表真实用户的总体准确率。重新训练用 `python evals/fit_embeddings.py`，仅这一步需要 NumPy。运行应用不需要下载模型。

## 第十五阶段　恢复与数据接入

Alembic 0006 增加图状态表和简报订阅表。应用库按任务和租约存储结构化解释、校验计划、编译结果、已完成查询返回值、可视化结果或简报节点输出。接管任务重查权限、数据源绑定和快照，普通查询重新执行计划校验及 SQL Guard。提交终态时清除检查点。节点完成但检查点尚未提交时，接管者仍可能重复执行该节点。仅支持项目的固定工作流。

部署人员将允许连接的主机与端口写入私有配置的 `READER_HOSTS`，多项用逗号分隔。默认只允许内置分析库地址。下面仅演示格式。新增外部连接必须使用部署方批准的受保护网络，主机名单不能替代防火墙或传输加密。

```dotenv
READER_HOSTS=analytics-postgres:5432,store.invalid:3306
EXTRA_READERS_JSON='{"ext_store":{"workspace":"workspace-a","dsn":"mysql://ext_store_reader:REPLACE_ME@store.invalid:3306/ext_store"}}'
```

```powershell
docker compose up -d worker
docker compose exec -T worker python -m app.sources ext_store --name 门店 --snapshot store-2027-01 --start 2027-01-01 --end 2027-01-31 --description "门店销售与完成退款"
```

首次注册时明确快照日期。省略起止日将采用演示范围。变更快照使用新键。MySQL 8 数据库名须等于连接键，账号名为键加 `_reader`。仅允许两个规范视图的 SELECT 权限和 USAGE，禁用额外角色和授权选项。列定义参见 [PostgreSQL 视图](../analytics/schema/schema.sql)。MySQL 使用只读事务、参数绑定和五秒执行上限。PostgreSQL 仍按原角色规则检查。管理员审批后才可查询。对账服务每 15 分钟投递健康检查任务。已启用的额外连接检查失败会暂停，恢复后需重新审批。

## 第十六阶段　简报与图表

在“我的报告 → 销售与退款简报”中选择数据集、周期和分组，可立即生成，也可勾选定时生成，按北京时间每天、每周一或每月 1 日的指定整点执行。首次订阅会立即生成一份。提交前核验成员、数据集、并发与速率限制。对账服务在同一事务内入队并更新下次运行时间。离线期间错过多个周期时只补一次。取消订阅不会删除历史结果。

销售和退款分析各自生成单视图计划，审查步骤检查维度、日期、快照、重复分组和截断，再合并两组结果。任务详情分别展示三个节点。这里是固定角色的确定性协作，不会额外调用多个模型。支付日和退款完成日是两种事实口径，结果保留缺失值，不计算同批订单退款率或净销售额。每期报告统计截至快照末日的当日、本周至今或本月至今。固定快照会重复生成相同数据。简报仅在工作空间内保存，不外发。

一维趋势可以改用面积图。分组不超过十个、未截断、非负且可相加的单指标可切换环形图。客单价和跨品类订单数不提供环形图。

## 复测命令

```powershell
python -m pytest backend/tests -q
python evals/run.py --strict --output .local/offline16.json
python evals/security_eval.py --output .local/sec16.json
python evals/retrieval_eval.py
npm --prefix frontend run build
npm --prefix frontend test
npm --prefix frontend run test:e2e
docker compose -p dataagent build
python scripts/verify_stack.py --output .local/stack16.json
python scripts/verify_mysql.py
```

MySQL 演练使用已缓存的 `mysql:8.4.5` 镜像，临时容器没有主机端口映射，测试结束后停止。浏览器按报告与工作台分别创建临时实例，避免两组测试共用一个登录限流窗口。
