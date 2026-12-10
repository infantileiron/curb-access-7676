# 榆径街养·无障碍通行设施联巡组包

榆径街养六人组从市民反馈和日巡表接收路缘坡口、盲道接点、过街按钮复核。纸表按报单时间堆叠会造成重复折返、遗漏离群点、给受限点安排错误时段。系统把同一街区内可同时访问的候查点交给巡检员，并单列零散工单。

## 业务流程

1. 07:50 调度员汇总 yujing-curb-am.csv，保留街区、平面坐标和访问时段。
2. 08:00 导入晨班候查及历史参考点，检查重复编号和时间范围。
3. 08:10 启动半径 85 米的联巡计算。
4. 08:12 查看北苑 YM-01 和 YM-02 是否共享可进场时段。
5. 08:15 核对孤立点 YM-07 及仅晚间可查的 YM-05，保留单点任务。
6. 08:20 复核几何路程和预计到达分钟，签发 CSV 给两个巡检小组。
7. 08:25 汇总两张已签发联巡单和全队唯一坡度仪，按 08:00、08:50 两个整分领仪点生成交接清单；08:40 锁门且不能顺延的校门组优先取得 08:00 仪器，市场组顺延至 08:50，并注明需逐摊约人补查。

对同街区测点取 max(地面欧氏距离/步行邻域米数, 可访问窗口中点差/时间尺度)，按预计算距离执行 OPTICS 密度排序与定阈提簇。历史记录供聚类，只有候查记录进入派班。组包要求真实可访问窗口和逐点到达时间可行，按就近顺序估算步行距离和回站时间。步行时间按完整有序路径的总米数除以 65 米/分钟连续换算，只在输出整分标签时取整；不得对每个短路段分别向上取整，否则直巷上的多点分布会虚增往返时间。不得把折线估算当成现场人行路线。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19546/healthz
```

示例配置启用模拟数据，适用于 localhost。API 文档位于
`http://127.0.0.1:19546/docs`。Python 必须为 **3.11.2**。
五个服务使用同一套 Compose，FastAPI 和计算 worker 共用 Python 镜像，
NGINX 提供本机 HTTP 入口，PostgreSQL 保存数据版本、计算和签审，Redis 提供 worker 唤醒与登录限流。

| 角色 | 演示账号 | 操作 |
|---|---|---|
| analyst | analyst@demo.local | 上传 CSV，提交异步计算 |
| reviewer | reviewer@demo.local | 查看审计，复核签发或退回 |
| viewer | viewer@demo.local | 查看数据、结果及签发清单 |

密码均为 `Yangfan-demo-2026`。通过 `POST /api/auth/login` 取得 JWT，
其余业务请求设置 `Authorization: Bearer <token>`。
`docker compose exec -T backend python -m scripts.seed_demo` 可重复初始化演示账号和快照。
独立部署时更新 `JWT_SECRET`、`DB_PASSWORD`，并将 `SEED_DEMO` 设为 `false`。

## 接口

| 流程 | 请求 |
|---|---|
| 读取字段与业务说明 | `GET /api/profile` |
| 读取样本版本和记录 | `GET /api/datasets`、`GET /api/datasets/{dataset_id}/rows` |
| 导入版本 | `POST /api/datasets`，请求体 UTF-8 CSV，头 `Content-Type: text/csv` 与 `X-Dataset-Name` |
| 提交计算 | `POST /api/runs`，JSON 为 `{"dataset_id":"…","options":{}}` |
| 轮询实算和查阅交接清单 | `GET /api/runs/{run_id}`、`GET /api/plans/{run_id}` |
| 记录复核 | `POST /api/plans/{run_id}/review`，JSON 为 `{"decision":"approved","note":"已核对明细"}`，退回用 `returned`；批准响应附带当前跨单坡度仪交接摘要 |
| 导出已签发的工作清单 | `GET /api/plans/{run_id}/export` |
| 查看两张单的坡度仪交接清单 | `GET /api/handoff?run_ids={run_id_1},{run_id_2}` |
| 原子签发交接与幂等回执 | `POST /api/handoff/issue`（也兼容 `POST /api/handoff`），JSON 为 `{"run_ids":["…","…"],"idempotency_key":"可选回执键"}` |
| 导出交接清单 | `GET /api/handoff/export?run_ids={run_id_1},{run_id_2}` |

数据导入按内容哈希去重。CSV 须包含下列字段和唯一的 `case_id`。
`cohort` 接受 `history`（参考或训练）和 `candidate`（待计算）。

| 字段 | 类型 |
|---|---|
| `district` | category |
| `x_m` | number |
| `y_m` | number |
| `access_from_minute` | number |
| `access_until_minute` | number |
| `asset_kind` | category |

## 坡度仪交接

全队只有一台坡度仪，早班设 `08:00` 与 `08:50` 两个整分领仪点。交接规划器只接受已成功计算且复核为 `approved` 的联巡单：

- 路线耗时按 `查验点数 × 6 分钟 + 完整路径米数 / 65 米每分钟` 连续计算；八处查验加 130 米往返恒为 50 分钟，因此直巷八处无论集中在巷尾还是分布在沿途，`return_minute` 都是 `530`（08:50）。
- `08:50` 边界按包含处理：前一班预计还仪分钟 `<= 530` 时，`08:50` 班即可领用。
- 若校门组四点在 65 米外同一校门且 `08:40` 锁门，顺延到 `08:50` 的路线不可行；规划器把 `08:00` 资格判给校门组，市场组使用 `08:50`，响应中给出 `delay_minutes`、预计还仪时间和“逐摊约人补查”的影响说明。
- `POST /api/handoff/issue` 使用 PostgreSQL 咨询锁和 `(equipment_id, slot_minute)`、`run_id` 唯一约束；两个复核员并发提交时，一个整点只有一张单落库。携带相同 `idempotency_key` 的回执重试返回同一张收据和同一领用人，不会改派。

## 模型参数

- `radius_m` 步行邻域 40 至 200 米，默认 85

计算状态为 `queued`、`running`、`succeeded`、`failed`。
计算失败通过 run 的 `error` 返回，修正输入后可提交新 run。
种子由 `backend/src/business/demo.py` 生成，模型拟合与业务分流位于 `backend/src/business/`。
底层 API、存储和签审在 `backend/src/`，镜像启动与演示数据初始化位于 `backend/`。
本地开发可在 `backend/` 下安装 `requirements.txt`，设置 Compose 中的四个连接及认证变量并运行
`uvicorn src.main:app` 和 `python -m src.worker`。

停止栈用 `docker compose down`。项目采用 [MIT](LICENSE)。
