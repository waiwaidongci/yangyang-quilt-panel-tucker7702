# 拼布保温罩热响应复查

漆桥个体手作社五位保温罩缝制员和拼片检测台的纯后端工作流。成件在均匀低温台上测试不同罩区、时间和压合条件的表面读数。旧表分别看三条均值，漏掉边缝在加压后的局部偏差，复查还要翻找每个罩区的升温段。交接张量因子、低秩重建偏差和按罩件弱点及工位换夹成本分配的局部复测单。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18324/healthz
curl --fail http://127.0.0.1:18324/api/workflow
```

直接访问 API 使用端口 19324，通过网关使用 18324，PostgreSQL 映射至 17824。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `qiqiao-cover-mat-response-b25.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-quilt-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物；只读复测单 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/quilt-cover-thermal-trials` 定位 `qiqiao-cover-mat-response-b25.json`。自有批次通过 `POST /api/quilt-cover-thermal-trials` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 Tucker 张量压缩（截断 HOSVD） 指标 `holdout_reconstruction_rmse_c`。门槛为 ≤ 0.40，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18324/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-quilt-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/quilt-probe-rounds?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

每件罩按 3 个罩区、4 个时间点、3 种夹紧力度形成 36 格热响应，重复或缺格直接退回。各款的最后一件完整罩留作验证。训练件分别沿罩区、时间、夹紧力度展开矩阵并做截断 SVD，分三条轴拟合共同 Tucker 基底。将每件罩投影到三轴小核心，再从小核心重建。留出件不参与拟合因子，重建误差使用整件留出所有格；留出原始格仍参与小核心投影，因此该值衡量压缩损失。核心存储率按每件核心除以原格数统计，共享基底另计。

14:00 质检员提交保温罩测试，14:25 根据 0.42°C 的绝对重建偏差定位需复查格。同件同罩区同夹紧力度上相邻异常时点合并，一组只保留最严重的连续段。排程以一条局部夹具重放为单位，在重复安排同件前覆盖其他有异常的罩件，交接卡给起止分钟和工装条件。

样本为五件罩共 180 格。核对留出件与训练件在三轴基底拟合中的隔离，对人造秩一张量可复原，目标组件数过低时会提高留出误差。检查删格、重复格以及零容量。

## 获批因子复测

评审通过后，分析员用 `POST /api/runs/{id}/retest` 建立复测单，请求体为 `total_clamps`（0–500，即本单剩余夹次）与 `coupon_reference_c`（标准片参考温度）。复测只沿用该获批结果冻结的 Tucker 因子和原重建 `reconstructed_c`，不再拟合；同一运行至多一张复测单，重复提交同样参数返回同一张单。

1. `POST /api/retest/{id}/zeroing` 记一次归零，建立校准单 `sheet_id`（`bias_c` 与 `tolerance_c` 给出零偏上下界），此后开夹都绑定当前校准单。同次归零的读数共用这一零偏区间。
2. `POST /api/retest/{id}/clamps` 开夹，目标为某个复查罩格或 `{"kind":"standard_coupon"}`。开夹即扣减夹次，即使回执晚到也照扣；回执按开夹时的校准单结算，迟到回执因此仍约束当时的零偏，之后的重算从下一夹生效。
3. `POST /api/retest/{id}/receipts` 交回读数。同一 `clamp_id` 重试相同读数不重复记账（台账只记一次）；重试读数不同即视为证据矛盾并停派。标准片回执按 0.02°C 的参考片公差把该校准单零偏收窄，开夹时可另行给出该片的 `reference_c`。
4. `GET /api/retest/{id}` 回读整张单：各格判定（`pending`/`measuring`/`cleared`/`confirmed`/`uncertain`）及其判定范围 `decision_range_c`、估温范围、校准单界、夹次台账。
5. `GET /api/retest/{id}/next-clamp` 给出下一夹建议：在剩余夹次内挑“最坏读数下能定案最多格”的目标；标准片只在能收窄零偏并定案已测格时优先，否则取最坏重建偏差的待测罩格，并在重复安排同件前先覆盖其他罩件。

判定口径为 `读数 - 零偏 - 重建` 的区间：整段越过 ±0.42°C 复测线记 `confirmed`，整段落在复测线内记 `cleared`，跨线则先留疑为 `uncertain`，不提前定案。归零与开夹按入账先后（`sequence`）排序；已开夹在开夹时绑定校准单，之后换零偏不追溯。任一回执或归零与既有证据相悖（例如标准片界落在校准单之外、同一夹次出现两个读数）即停派：`status` 转为 `stopped`，原因写进 `stop_reason`，回读接口继续可用。剩余夹次用尽而仍有罩格未测时为 `exhausted`；全部罩格都有最终判定（含留疑）时为 `completed`。



## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `cover` | 类别字符串 |
| `design` | 类别字符串 |
| `zone` | 0–2 |
| `time_step` | 0–3 |
| `press_level` | 0–2 |
| `rise_c` | 0–25 |

调优字段为 `rank_limit`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛、样本和复测状态机（`retest.py`）。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询；复测台账存于 `retest_campaigns`、`retest_events`。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
