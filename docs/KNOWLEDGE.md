# 从转写生成知识笔记

Rust core 的 `LlmProvider` 接收带时间戳的证据快照。默认 Mock 从原文摘录知识点，可在没有账号、模型和网络的环境验证导出、引用和任务恢复。

## 运行与导出

准备一个已存在的私有空目录，以及一个符合共享 Transcript 契约的 UTF-8 JSON 文件。PowerShell 7 示例：

```powershell
Get-Content -LiteralPath transcript.json -Raw -Encoding utf8 | videosift --data-dir ./notes-db knowledge run
videosift --data-dir ./notes-db knowledge status 1
videosift --data-dir ./notes-db knowledge result 1 > notes.json
videosift --data-dir ./notes-db knowledge evidence 1
```

将示例中的 1 换为首次命令返回的任务编号。`result` 输出完整的版本化 JSON；`evidence` 输出本次发送的全部片段，包括来源任务、视频、时间、来源类型、原文与截断标记。目录采用通用 core 库标识，请和 Phase 01 合成流水线的专用 Mock 库分别存放。任务状态和诊断只记录编号、状态、检查点、结果摘要和错误，不输出转写正文。导出的原文与笔记应保存在用户授权的位置。

## 预算与证据

- 输入最多 1 MiB；先验证共享 Transcript 和时间顺序、区间、证据 ID 唯一性。空转写返回输入错误。
- 跨时间轴等间距选择至多 32 段；每段取最多 768 个 UTF-8 字节，保留完整字符并标记截断。整个请求连同指令、标识、JSON 转义和分隔符最多 32 KiB。超出剩余空间的候选片段跳过。比较 `total_segments`、实际证据条数和 `text_truncated` 可了解覆盖范围。
- 指令由 core 固定，外部文本只进入数据字段；Mock 不解释其中的命令。回复上限 256 KiB，每次派发期限 30 秒。预算按字节计，当前没有模型侧 token 统计，CLI 输出 `token_usage: null`。
- [笔记契约](../contracts/knowledge.schema.json) 版本 1.0.0 复用 Summary 和 KnowledgeItem。笔记包括公式、代码、命令、步骤、复习题及答案、术语及全称，通过知识点 ID 继承来源、引用与不确定性。Mock 识别合成文本前缀“公式：”“代码：”“命令：”“步骤：”“术语：缩写=全称”，其余文本生成带原文答案的复习题。
- 对每个回复核对任务、视频、知识点和证据归属。导出的引文必须是当次所选证据的原文子串，起止时间必须吻合；推断与外部知识须标明不确定性。引用验证可以确认出处。对摘要是否忠实概括原意的评估仍需要真实输出和人工判断。

## 失败、限额与重启

同一 core 的独立写连接提交取消后通知活动请求。挂起的 Provider 会提前结束等待；已就绪的回复仍按 SQLite 状态裁决。即使取消和限额同时到达，已观察到的限额仍会关闭后续派发。

SQLite v5 在建任务时一起保存 Provider 和经 BLAKE3 校验的证据快照。成功结果沿用 v4 的事务发布；错误输出不会成为可读结果。限额在同一事务中保存错误、保留检查点并关闭该 Provider 的后续派发。重启和取消等待中的任务均不会开启派发。用户运行 `knowledge resume <id>` 重新开放对应 Provider 并用原证据执行指定任务；其他等待或中断的任务仍须逐一恢复。单次执行没有自动重试。证据快照支持重启后复核原文；它仅包含预算内的片段。

## 真实 Codex Provider

本次核查的 `codex-cli 0.172.0` 提供 `--ignore-user-config`、`--ignore-rules`、`--ephemeral`、只读沙箱和输出 Schema。帮助信息说明忽略用户配置时认证仍取自 Codex 主目录。本次未取得同时隔离凭据、hooks、MCP、工具及模型服务以外网络的执行环境。实现依[安全门禁](SECURITY.md)返回 unavailable，在打开任务库、读取转写和发起子进程前退出。

`--provider codex` 要求显式传入 `--allow-real --call-budget 1`；两项俱备仍须通过隔离门禁，当前构建会拒绝。没有外部请求、费用、账号切换或自动改用 Mock。未来启用须先验证版本与模型能力、无工具和受限凭据/网络的实际隔离，再在单次授权预算内验收真实结果。当前能验证的是 Mock 管道及拒绝路径；真实总结质量、消耗、时延和长视频证据覆盖率尚无测量。
