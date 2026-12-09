# 流动触摸展的触察复制件的操作演示

在工程根目录对新库运行 `python3 -m service --db state/demo.sqlite3 demo`。输出逐步列出结构化响应。使用 `python3 -m service actions` 获取其余操作，`recommend-tactile-cargo` 是一个可单独调用的业务入口。按下表准备前置状态后，再执行该动作。

| 步骤 | 动作 | 核对字段或状态 |
| --- | --- | --- |
| 1 | `stage-tactile-replicas` | `accepted` |
| 2 | `publish-tactile-inventory` | `version` |
| 3 | `record-replica-condition` | `event` |
| 4 | `recommend-tactile-cargo` | `status`、`version` |
| 5 | `open-tactile-loan` | `state`、`sequence` |
| 6 | `record-replica-condition` | `event` |
| 7 | `recheck-proposal` | `validity` |
| 8 | `review-tactile-loan` | HTTP 409 |
| 9 | `recommend-tactile-cargo` | `status` |
| 10 | `record-replica-condition` | `event` |
| 11 | `recommend-tactile-cargo` | `status` |
| 12 | `open-tactile-loan` | `state` |
| 13 | `review-tactile-loan` | `state`、`sequence` |
| 14 | `review-tactile-loan` | `state`、`sequence` |
| 15 | `recommend-tactile-cargo` | `status`（晚场独立窗口） |
| 16 | `open-tactile-loan` | `state` |
| 17 | `review-tactile-loan` | `state`、`sequence` |
| 18 | `record-replica-condition` | `event`（晚到同值补录） |
| 19 | `recheck-proposal` | `validity=current` |
| 20 | `adjudicate-tactile-loan` | `conclusion=continue`、`validity` |
| 21 | `adjudicate-tactile-loan` | 同入参重试，结论不变且不新增判定 |
| 22 | `inspect-handoff-decision` | 回读 `conclusion`、审批依据与现场处置 |

第 15 步起使用与早场不重叠的晚场服务窗口，因此早场完结后保留的实际占用不会与晚场
冲突。第 18 步的补录与既有事实同值，第 19 步重审仍为 `current`，已保存托运不被判
失效；第 20 步据此给出唯一的 `continue` 判定并保留占用，第 21 步验证重试只返回同一条
判定。若补录改为停借，判定会变为 `withdraw` 并给出释放占用的现场处置。
