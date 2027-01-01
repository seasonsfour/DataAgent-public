# v1.1.0 本地交付与验收

[工作台](http://localhost:8080) · [早期模型对照与失败记录](STAGES-5-8.md)

交付范围为本地源码、部署脚本和本机演练。数据均为模拟数据。没有推送仓库、部署公网服务或向外部值班渠道发送告警。保留已有部署的模型配置，新装默认使用 MockProvider。

## 验收结果

| 项目 | 实测 | 证据与适用范围 |
|---|---|---|
| 后端 | 124 项通过 | 含报告和词典权限、凭证绑定变化、审批时效、按组排名、不同粒度对照拒绝 |
| 前端 | 单元 10 项、浏览器 10 项通过 | React 构建、Edge 桌面和窄屏、SSE 中断恢复、词典发布及还原、收藏分享、CSV 和报告对照 |
| [离线业务](../evals/report.json) | 路由 120/120，可执行问题 99/99 | 开发集 50/50、保留集 49/49。AI 起草，人工批准 0/120 |
| [策略回归](../evals/security-report.json) | 90/90 | 含 82 项应阻断情形，未做独立第三方审计 |
| [Docker 故障恢复](../evals/stack-recovery-v2.json) | 11/11 | 独立卷、随机端口和模拟模型，含第三个只读账号的审批、查询和停用 |
| [五用户连续测试](../evals/stack-soak.json) | 265/265，364.66 秒 | 53 轮，模拟模型。提交 P95 79.47 ms，端到端 P95 685.10 ms |
| [五用户真实调用](../evals/stack-live-five.json) | 5/5，5 次模型请求 | 单轮 deepseek-flash，提交 P95 182.54 ms，端到端 P95 4.85 秒，费用估算 0.003205 美元 |
| 部署与恢复 | 两库恢复和本地 HTTPS 通过 | 数据库归档校验、独立临时库恢复、权限和引用检查。自签名 HTTPS 使用回环地址 |
| 告警与 MCP | 回环回调和 stdio 协议均通过 | 回调首次响应 503 后重试、去重、字段筛选。MCP 验证指标检索、本人报告读取和越权拒绝 |

模拟压测使用五个独立登录会话，每轮同步发起五个问题，约七秒一轮。端到端包括提交、排队、事件流与取回结果。记录的是本次开发期间各项独立演练，未将五次真实请求外推到长期生产负载。此前阶段真实调用 409 次，计入本阶段后两批记录合计 414 次，估算 0.162931 美元，以实际账单为准。

## 第九阶段　查询与结果解释

- 处理“6月不统计华东”“2026年前三个月”“各渠道销售额第二名”和“每个地区销量最高的两个品类”。逐组排名只开放已知枚举维度组合，结果上限 200 行。
- “华东和华北销售额差多少”按两个分组计算差额。可加指标可按组展示占比。无法归类的地名要求澄清，无法确定分母时不计算比例。
- 区分数据库 5 秒超时、连接不可用、权限撤回、任务截止和主动取消。运行控制台提供任务阶段、尝试次数和追踪号。

## 第十阶段　报告、词典和断点恢复

1. 在结果卡导出 CSV，只导出可见行，包含单位并防止表格软件执行公式。报告收藏引用原结果，不再次调用模型。
2. 分享限本空间登录成员，隐藏 SQL、参数、对话和追踪号。撤销分享、移除收藏、删除原会话或停用数据源后，服务端拒绝后续读取。已经下载的文件无法收回。
3. 分别收藏“六月各地区销售额”和“六月各地区退款额”，在“我的报告”各勾选一项。系统只对照同一数据集、快照、词典版本、日期、分组和筛选的完整结果。缺失分组显示“无记录”，保留真实零值。单次 SQL 仍只访问一个视图。两列分别按支付日与退款完成日统计，不计算净销售额或订单批次退款率。
4. 管理员可以编辑指标别名、业务备注和同一视图共用的说明。计算公式保持固定。发布时检查版本和活动任务，恢复旧版也会生成新版本。历史结果保留原口径。
5. 应用库保存通过校验的 QueryPlan。Worker 意外退出后由租约接管者复用计划，重新检查权限、编译 SQL 并执行 Guard。成功、失败或取消后清理检查点。该机制只保存已校验计划，不保存任意执行节点的内存状态。

## 第十一阶段　部署、压力与恢复演练

在项目根目录使用 Python 3.11+、Docker Compose v2 和 Node 22。首次安装需要拉取镜像和依赖。部署时项目目录名决定默认 Compose 项目及数据卷名称，升级已有实例请沿用原目录或明确指定相同的 COMPOSE_PROJECT_NAME。不要同时用两个目录操作同一组卷。

```powershell
python -m pip install "httpx>=0.28,<1"
python scripts/release.py --check-only
python scripts/release.py --build
python scripts/backup.py --rehearse
python scripts/alerts.py
```

- 首次启动按配置模板生成缺失的本机 `.env`。已有文件保留。演示账号见 [README](../README.md)，密码取自该文件的 DEMO_PASSWORD。更新已有运行实例可用 `python scripts/release.py --backup-first --build`，会先备份并恢复验证再更新服务。
- 备份保存到 `.local/backups/<时间及随机后缀>`。包含应用和分析库的自定义格式归档与 SHA-256 清单。两库各自使用一致性快照。复查可信历史备份可执行 `python scripts/backup.py --rehearse --existing <备份目录>`。恢复使用同一集群的随机临时库，完成后仅清理本次创建的临时库。跨主机恢复还需先准备角色、授权、密钥和卷。应用库可能包含会话及业务记录，不随源码分发。
- 本地 HTTPS 使用 `python scripts/release.py --tls`，需要 OpenSSL 及支持 `!override` 的 Compose。首次自动签发 7 天 localhost 演示证书，保存在 `.local/tls`。脚本按该证书验证入口与就绪接口，浏览器可能提示自签名证书不受信任。证书到期后先将原证书和私钥移至受保护的备份目录，再重新生成。执行 `python scripts/release.py` 切回 HTTP。两个入口均只监听 127.0.0.1。
- 告警脚本默认只发送合成事件到临时回环接收器。真实回调需要显式配置 HTTPS 目标、传入 `--send` 才会投递过去 24 小时未投递事件，`--watch` 可重复检查。本次未开启。敏感问句、SQL 和凭证不进入消息。
- 故障演练使用独立 Compose 项目。测试在专属卷中创建和清理合成账号，故障注入不会指向用户运行中的项目。宿主机内存不足时建议串行运行。

```powershell
docker compose -p dataagent build
python scripts/verify_stack.py --output .local/recovery.json
python scripts/verify_stack.py --soak-seconds 360 --output .local/soak.json
```

真实五用户模式需显式传入 `--live-five` 及独立输出路径，会消耗模型预算。常规 CI 和以上复现命令均无需模型密钥。

## 第十二阶段　数据接入、检索与本地交付

### 新增受控只读连接

当前适配与 2026 年上半年零售快照相同口径的 PostgreSQL。运维人员在部署环境配置已批准的目标地址和凭证，浏览器没有输入任意连接串的接口。网络出口限制仍需由实际部署环境配置。

1. 例如使用键 `ext_store`，数据库 schema 与键同名，独立角色为 `ext_store_reader`。该账号须默认只读、语句超时不超过五秒，只可读取同名 schema 下的 `v_paid_order_items` 与 `v_completed_refunds`。列与类型参见[分析库定义](../analytics/schema/schema.sql)。
2. 仅在本机私有配置设置 EXTRA_READERS_JSON。以下仅展示格式，示例地址不可用。实际密码中的特殊字符需做 URL 编码。

```dotenv
EXTRA_READERS_JSON='{"ext_store":{"workspace":"workspace-a","dsn":"postgresql://ext_store_reader:REPLACE_ME@approved.invalid:5432/analytics"}}'
```

3. 执行 `docker compose up -d worker` 载入配置，再执行 `docker compose exec -T worker python -m app.sources ext_store --name 门店汇总 --snapshot store-2026h1-v1`。检查账号、授权和规范查询，成功后进入待审。重新检查同一连接时只需传入连接键。
4. 管理员打开“数据源管理”。仅 24 小时内通过检查的连接可以启用。配置绑定变化需要重新检测并审批。停用会阻止新查询与旧结果读取。更换快照或空间须创建新键。页面展示上次检查时间，未部署独立定时探测服务。

### 检索与只读 MCP

- 当前版本的五项指标、别名、定义、备注和视图说明在查询时生成 BM25 与稀疏 TF-IDF 向量排名，发布后立即生效。模型规划只增加候选指标 ID，不拼入用户维护的任意文本。未引入神经嵌入模型或外部向量服务。
- 在独立 Python 环境安装 `python -m pip install -r scripts/requirements-mcp.txt`。执行 `python scripts/check_mcp.py` 使用临时离线应用实测协议，需先构建前端。
- 使用时配置 stdio 命令 `python scripts/mcp_readonly.py`，通过受保护环境传入 DATAAGENT_MCP_EMAIL 和 DATAAGENT_MCP_PASSWORD。默认使用 http://localhost:8080、workspace-a、dataset-a，可用 DATAAGENT_MCP_ORIGIN、DATAAGENT_MCP_WORKSPACE、DATAAGENT_MCP_DATASET 调整本机目标。工具只有 search_metrics、list_reports、read_report。报告限定本人最近 30 份收藏内的当前数据集，不返回分享密钥和 SQL。

### 发布与复现

应用版本为 `v1.1.0`。当前交付包使用文档整理后的 `main` 提交。可在该提交上执行 `git archive --format=zip --prefix=DataAgent-v1.1.0/ --output=DataAgent-v1.1.0.zip HEAD` 复现。原始标签保留了整理前的文档。源码包包含演示视频、截图、脚本和报告，排除运行库、备份、私钥、真实配置和依赖目录。解压后可直接按本文启动，无需 Git 历史。

公开快照省略了自动化工作流。可按本文步骤在本机进行验证。

前端构建后运行 `node frontend/demo.mjs --preview` 生成截图。去掉 `--preview` 后通过 FFmpeg 录制带中文字幕的无声视频，可用环境变量 FFMPEG 指定可执行文件。录制使用独立测试数据，不修改日常工作台。

### 尚待独立验收

- 120 题人工审核保持待审。真实模型首次保留集澄清和拒绝为 6/11，未达到 90% 目标。保留当次失败记录，不用离线成绩替代。
- 公网域名与可信证书、外部值班通知、远程流水线和长时间生产压力测试均未验收。定时报告、多智能体和新数据库方言保留为后续方向。
