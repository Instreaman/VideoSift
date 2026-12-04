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
- 转写不超过 32 段且完整请求能装入 32 KiB 时保留全部原文。其余输入跨时间轴等间距选择至多 32 段，每段取最多 768 个 UTF-8 字节，保留完整字符并标记截断。预算包括指令、任务标识预留、JSON 转义和分隔符。超出剩余空间的候选片段跳过。比较 `total_segments`、实际证据条数和 `text_truncated` 可了解覆盖范围。
- 指令由 core 固定，外部文本只进入数据字段；Mock 不解释其中的命令。回复上限 256 KiB，每次派发期限 30 秒。预算按字节计，当前没有模型侧 token 统计，CLI 输出 `token_usage: null`。
- [笔记契约](../contracts/knowledge.schema.json) 版本 1.0.0 复用 Summary 和 KnowledgeItem。笔记包括公式、代码、命令、步骤、复习题及答案、术语及全称，通过知识点 ID 继承来源、引用与不确定性。Mock 识别合成文本前缀“公式：”“代码：”“命令：”“步骤：”“术语：缩写=全称”，其余文本生成带原文答案的复习题。
- 对每个回复核对任务、视频、知识点和证据归属。导出的引文必须是当次所选证据的原文子串，起止时间必须吻合；推断与外部知识须标明不确定性。引用验证可以确认出处。对摘要是否忠实概括原意的评估仍需要真实输出和人工判断。

## 本地图文笔记

`knowledge illustrate` 从调用方指定的原片和配对的英文 WebVTT 生成静态 HTML。
该导出使用本地 CPU 观测和 Mock Provider。Rust 照常保存并校验任务的知识结果，
另从同一份原片快照核对图文笔记的引文、源时间区间和配图。
现有 `knowledge result` 命令和共享 Schema 保持兼容。

```text
videosift --data-dir STORE knowledge illustrate --root INPUT --video lesson.mp4 --captions lesson.vtt --video-stream 0 --audio-stream 1 --ffmpeg FFMPEG --ffprobe FFPROBE --worker-python PYTHON --worker-dir WORKER --models MODELS --formula-paddle-python PADDLE_PYTHON --output OUTPUT.html
```

大写参数代表本机路径或摘要。媒体工具、隔离的 Python 解释器、可信 Worker 代码、
模型和缓存使用绝对路径。输入目录由调用方授权；视频和字幕采用相对于它的路径。
多轨文件需要选择 FFprobe 报告的绝对轨道编号。字幕须有有序时间轴，且位于视频时长内。
当前 CPU 配置处理英语普通文本字幕，最长两小时。

默认从音频重算语音观测。固定样本复验也可同时传入 `--observations` 和
`--observations-sha256`，复用同一原片、字幕、轨道和模型配置生成的原始观测。
板书出现候选公式时，使用两套本地 CPU 识别器核对同一裁图。第一套在
Python 3.12 的 [CPU Worker 环境](CPU_WORKER.md) 运行，另需
`tokenizers==0.21.4`、`Pillow==13.0.0`。第二套使用独立的 Python 3.12，
配套 `paddlepaddle==3.0.0`、`numpy==1.26.4`、`opencv-python-headless==4.10.0.84`、
`Pillow==11.3.0`、`PyYAML==6.0.2`、`tokenizers==0.21.4` 和
`paddlex==3.0.0` 的已校验预处理与解码代码（单独安装该包时使用 `--no-deps`）。
模型目录分别为 `MODELS/pix2text-mfr` 和 `MODELS/pp-formulanet-s`，
文件长度与 SHA-256 见[校验清单](../worker/reader_visual/formula_files.py)。
使用的上游修订见 [Pix2Text-MFR](https://huggingface.co/breezedeus/pix2text-mfr/blob/bea257edb2653f2ae413b084f2ac0e8299d08df0/README.md)
和 [PP-FormulaNet-S](https://huggingface.co/PaddlePaddle/PP-FormulaNet-S/blob/0572450e501be9eb1b1cdb7e00fccf4b22fab4df/README.md)。

也可配对传入 `--visual-cache` 和 `--visual-cache-sha256`，复用按模型输入图像绑定的
原始识别结果。Rust 和 Worker 重算取帧、裁图并复核输入摘要。图文导出对原片有依赖；
复现实验还需使用给定模型和解码工具配置。软件仓库仅分发程序和合成测试。

输出写到可信本地目录的新文件。图像嵌入 HTML，来源使用内容标识和原片时间。
增加 `--with-replay-media` 会在该目录写入原片副本，文件名采用原片 SHA-256，
点击对应时间可用本地播放器回看。带此选项的导出需要额外的原片存储空间。
保留任务库后，可带 `--task-id` 和原导出选项在新位置复验。

### 如何复核图文导出

固定集复验使用每门课原片、配对字幕及原始推理观测的 SHA-256。先运行上述命令，
再按原评分表逐项检查成品中的教学文字、板书和回放区间。原评分表和旧笔记均不参与生成。
验收要求每门课的关键点全部覆盖、每个关键点都能回到原片核实，且每门课的普通点覆盖率至少为 90%。
Windows 和 Ubuntu 的持续集成使用合成数据检查导出和拒绝路径。真实课程的覆盖率单独在本地测量。

固定集的 41 门课均由正式 CLI 导出成功。按原评分表逐项核对 354 个要点，
112 个关键点全部命中并可回到原片核实，242 个普通点命中 237 个（97.93%）。
每门课的普通点覆盖率均达到 90%，最低为 90%。这是对既有固定样本的复现；
新课程、其他字幕语言及真实在线 Provider 的精度仍需单独测量。

冷启动会重新识别语音和画面。引力课用同一份音频和固定模型对照后，
两次导出的 45 张卡教学文字以及配图、公式一致。一个语音片段在 Windows 原始观测中
始于 98.360 秒，在 Debian 冷启动中始于 98.120 秒；后者多识别出一个起始词。
复核时应核对真实片段的语义和时码。跨平台重新推理可能产生不同的卡片标识和 HTML 摘要。
原片偶尔含有教师的口误或板书笔误。纠正说明随相应的知识点给出；
另行补充的原始板书截图保留录制内容，单独查看截图时需对照正文。

## 失败、限额与重启

同一 core 的独立写连接提交取消后通知活动请求。挂起的 Provider 会提前结束等待；已就绪的回复仍按 SQLite 状态裁决。即使取消和限额同时到达，已观察到的限额仍会关闭后续派发。

SQLite v5 在建任务时一起保存 Provider 和经 BLAKE3 校验的证据快照。成功结果沿用 v4 的事务发布；错误输出不会成为可读结果。限额在同一事务中保存错误、保留检查点并关闭该 Provider 的后续派发。重启和取消等待中的任务均不会开启派发。用户运行 `knowledge resume <id>` 重新开放对应 Provider 并用原证据执行指定任务；其他等待或中断的任务仍须逐一恢复。单次执行没有自动重试。证据快照支持重启后复核原文；它仅包含预算内的片段。

## 真实 Codex Provider

本次核查的 `codex-cli 0.172.0` 提供 `--ignore-user-config`、`--ignore-rules`、`--ephemeral`、只读沙箱和输出 Schema。帮助信息说明忽略用户配置时认证仍取自 Codex 主目录。本次未取得同时隔离凭据、hooks、MCP、工具及模型服务以外网络的执行环境。实现依[安全门禁](SECURITY.md)返回 unavailable，在打开任务库、读取转写和发起子进程前退出。

`--provider codex` 要求显式传入 `--allow-real --call-budget 1`；两项俱备仍须通过隔离门禁，当前构建会拒绝。没有外部请求、费用、账号切换或自动改用 Mock。未来启用须先验证版本与模型能力、无工具和受限凭据/网络的实际隔离，再在单次授权预算内验收真实结果。当前能验证的是 Mock 管道及拒绝路径；真实总结质量、消耗、时延和长视频证据覆盖率尚无测量。
