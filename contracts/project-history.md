# 项目历史与 Linear 审阅

## 接入与记录

每项目指定一个 Git 维护的 `ledger.jsonl` 和原始证据目录，并指定一位当前 Master 负责汇集与发布。成员各自重建 SQLite。共享的是底账、证据及已核验的 `history-sync.json` 回执，不提交 SQLite 或锁文件。接入时复制或固定框架脚本与 SQL 模板，采用 Python 3.10+（macOS/Linux，SQLite 支持 JSON 函数），并将 `.padf-history.sqlite*`、`.padf-history.lock` 加入项目忽略规则。

原件保留原路径。若原路径会覆盖旧版本，在项目中引用该版本的不可变文件或保存可离线读取的版本化快照，同时记原路径、原始修订或永久链接。Linear 或对话收到决定时，先在项目现有可访问记录留原话、实际回复人、时间、范围、版本及原始引用。材料应按项目权限管理。

只记实质事件。必填：`event_id`（项目内稳定唯一）、`linear_id`、`track`（LITE/FULL）、`kind`、`occurred_at`（带时区）、`actor`、`version`（精准提交或非代码规格版本）、`summary`、`source_path`（项目相对路径）。脚本计算原件摘要。可另记 `feature_id`、`source_url`。接手所需的当前基线引用、阻塞、下一负责人和动作写在原任务记录或本次交付证据中，由查询结果定位。只对团队可见的简短摘要设置 `visibility: linear`，且必须有团队可打开的 HTTPS 来源。默认留本地。原话、日志和内部文件路径不进入文档摘要。

- `OWNER_REQUEST` 保存一个待决事项，额外填写 `decision_kind`、`responsible`；同一任务的 QA 省略和合并是两个请求。
- `OWNER_DECISION` 以 `request_id` 关联唯一请求，填写相同 `decision_kind`、任务和版本、实际 `verdict`（APPROVED/DECLINED/CONDITIONAL/WITHDRAWN）、必要条件及范围。仅在回复明确关联到唯一事项时生效；歧义只澄清该项。更正或撤销时追加一条记录并用 `supersedes` 指向旧记录；给替代决定关联新的请求。
- `DESIGN_REVIEW`、`IMPL_REVIEW`、`VERIFICATION`、`PR_DELIVERY`、`PR_MERGED`、`RELEASE_CHANGELOG` 分开记录原始结论与实际发生的动作。验证摘要区分 EXECUTOR_VERIFIED 与 INDEPENDENT_QA_PASS。多个 PR 各用独立事件，关联同一 Linear ID。

## Master 的一次汇集动作

接入项目创建和共享 `🔔 待 Owner 审阅` 自定义视图，配置项目/工作区的审阅标签 ID。建立一份《审阅与演进中心》项目文档，顶部链接待审视图。在 Team Home 固定同一文档。文档留一个独立、唯一的 `## 近期评审与变更` 标题供脚本结果插入。项目记录配置的文档 ID、标题和标签 ID，授予当前 Master 所需访问权限。见 [项目文档](https://linear.app/docs/documents)、[Team Home](https://linear.app/docs/default-team-pages) 和 [自定义视图](https://linear.app/docs/custom-views)。

1. 当前 Master 开始或恢复任务时收件。同一项目串行运行汇集与 Linear 写入，上一运行完成或明确终止后再接手。核验任务、当前版本和未收件 Issue 回复；实际作者及针对请求的引用必须明确。对话答复本次收件；只在 Linear 回复则在 Master 下次运行收件。接替 Master 先核受影响任务的同步事项。已有本地决定且授权仍有效的工作可继续；缺失决定只暂停依赖部分。
2. 将原件保存到本地，调用 `record DECISIONS.json` 写项目底账并更新 SQLite，再调用 `render` 取得两个待同步列表。接口只输出待同步数据；**Master 在同次动作中调用 Linear MCP 并回写回执**。本地脚本不保存 Linear 凭据，不运行常驻服务。任何本地错误先修复再发布。
3. 每个 labels 项对应一个 Linear ID 的**当前**状态。写入前重新 render 核对待决状态和事件仍为该任务最新，并重新确认发布权、读取 Issue 标签；只有尚有有效待决项时 `save_issue(id, addLabels=[标签 ID])`，全部关闭时用 `removeLabels`。保留负责人和其他标签。核对实际标签后 `ack label EVENT_ID RECEIPT`。
4. 每个 documents 项先 `get_document`，按日期顺序补发。如果唯一事件标识已存在，核对内容后记录回执。若不存在且标题唯一，调用 `save_document(id, patch=[{op:"insert_after",anchor:"## 近期评审与变更",text:...}])` 增量插入事件（插入文本包含换行）。回读验证事件恰好一条及人工正文保留，再 `ack document EVENT_ID RECEIPT`。不全量覆盖，不擅自重建文档。发现标识冲突或找不到唯一标题，保留待同步并报告。
5. 标签与文档各自回写。网络不可用、权限不足或回执丢失时留待同步；下次先回读远端再补缺项。遇到旧运行写入、换 Master 或不确定远端标签是否准确时，用 `render --reconcile-labels` 重新核对受影响任务（含已有回执的标签）；旧标签动作的回执会使最新状态重新待同步。底账是可审计的本地来源，置顶文档和标签是投影；Linear Issue 原评论可作为接收决定的来源，投影不派生授权。重建保留独立的已核验回执。无回执时先回读，已发布摘要由事件标识识别，已正确的标签无需再次修改。主文档只展示近期内容；清理近期区前须保存对应回执，较旧事件不会因重建再次发布。

## 本地命令

从接入项目目录运行（框架另存时用其脚本的真实路径）：

```sh
python3 scripts/project-history.py record events.json
python3 scripts/project-history.py rebuild
python3 scripts/project-history.py query --linear TEAM-123
python3 scripts/project-history.py query --version VERSION
python3 scripts/project-history.py query --pending-owner
python3 scripts/project-history.py render
```

重建先核验原件摘要和记录关联，用临时库生成后替换；SQLite 二进制布局无需相同。离线接手使用任务、版本与待决查询，打开原路径核对当前基线、条件、责任人及下一动作。验证性能时记录数据量、环境及实际查询耗时，分别报告重建和 Linear 同步。
