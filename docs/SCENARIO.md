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
