# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

只读动作（如 `recheck-proposal`、`inspect-handoff`、`inspect-handoff-decision`、
`list-proposals`、事实与来源查询）不开启写事务，直接读取已提交的 WAL 快照，
因此多路只读请求可以并行，也不会写入审计或回执。复核用的组合评估按
（请求、来源版本、可见事实水位、时间窗、占用清单）做内容寻址缓存，任一读路径
命中相同输入即共享一次计算；任何写事务提交后缓存立即清空，不会读到过期状态。

## 复核判定

`adjudicate-tactile-loan` 针对已批准且未出发的交接单，输入 `handoff`、`actor`、
`at`、`note`，返回唯一的 `conclusion`（`continue` 或 `withdraw`）、实时重审的
`validity`、`basis`（审批依据：计划、来源版本、事实事件号、入选证据与占用区间）和
`disposition`（现场处置：保留或释放的资源）。每个交接单至多一条判定：相同入参重试
返回原记录，不同入参返回 409 `decision_conflict`。回读用 `inspect-handoff-decision`，
无判定时返回 404 `decision_unknown`。
