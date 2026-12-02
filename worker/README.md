# Python Worker 握手

连接方使用锁定环境的 Python 执行 `python -I worker/main.py DEADLINE_NS`。
启动前取同机 Python `time.monotonic_ns() + 5_000_000_000` 作为唯一绝对截止时间，
以十进制纳秒传参。连接方须独立守护此期限，收到有效握手响应才解除；
子进程未启动完时由连接方终止。Worker 启动后按剩余预算计时，再加载协议依赖。
Worker 通过 stdin 和 stdout 交换 UTF-8 JSONL；字段与错误结构遵循[共享契约](../contracts/README.md)。
Mock core 可以发送共享样例中的握手请求。成功响应回显请求 id，服务名为 worker，
能力列表为空。本项仅交付 Worker 端点，Rust 应用接入和模型推理尚未验证。

从建立管道连接起 5 秒内须完成握手，部分行同样受限。版本不匹配返回 1009 后关闭。
每帧含 LF 最多 1 MiB，每条连接最多记录 4096 个不同请求 id，到达限额后下一条新请求被拒绝并关闭。
握手成功后正常 EOF 退出码为 0；握手前 EOF、未终止帧、超限、超时或版本不匹配退出码为 2。
进程被外部终止时，监管方应检查 OS 退出状态，将尚未收到响应的请求判为失败。
测试使用独立 Python 子进程、合成输入与 Mock core。执行
`uv run --project worker --locked python -m pytest -q worker/tests`。

## Rust 监管握手

core 的 `worker::probe_worker` 接收可信 Python 解释器和入口的绝对路径，使用
ProcessSupervisor 发起一次握手探测。Rust 从派发前计时，五秒内须收到匹配请求的完整响应。
`--supervised` 表示由 Rust 持有连接期限，Python 自身也有启动后的保护计时。
成功后关闭 stdin，等待正常退出；失败则请求清理进程树，确认回收后才返回协议错误。
本项提供短生命周期探测，能力列表为空。集成测试使用锁定的 Worker 环境，先执行
`uv sync --project worker --locked`，再执行 `cargo test -p videosift-core --test worker`。

Rust 以 LF 区分 stdout 帧，每帧含 LF 最多 1 MiB。收到握手响应后关闭 stdin，继续读取至 EOF。
此探测没有关联任务，后续 stdout 仅接受 task_id 为空的 process.exiting 通知；stderr 分块排空。

## 合成转写

Rust 库入口 `worker::mock_transcribe` 为单次请求启动带 `--mock-transcribe` 的受监管 Worker，
核对握手能力后发送 `inference.transcribe`。默认握手探测仍使用空能力列表。
Mock 只识别虚拟引用 `audio/mock.bin`，其内容定义为三个 ASCII 字节 abc，按大小和 BLAKE3 匹配。
Worker 在内存中匹配引用，不打开文件。每次返回固定的合成 ASR 片段，时间为 0 至 1000 毫秒，
置信度未知。Rust 按成员关系核对能力，并用嵌入的共享 Transcript Schema 校验实际结果、关联请求 id、任务与语言，检查证据 ID 唯一及片段时间顺序。转写响应期限为 3 秒。
参数错误返回 -32602，未知虚拟引用返回 1003/source。结果仅在正常退出并完成清理后交付。

## 转写取消与超时

`worker::mock_transcribe_cancellable` 由 Rust 调用方通过 watch 信号请求取消。将信号设为 true 并保持到调用返回。
已取消的调用跳过进程派发。关闭信号发送端表示此后不再发出取消请求。
取消覆盖握手、等待转写响应、输出排空和回收确认，已观测到的取消优先于同一轮就绪的成功结果。
取消或响应超时后，监管器关闭 stdin、丢弃待消费输出，并在 200 毫秒合作期限后终止仍运行的进程树。
仅在监管器确认回收后返回 Cancelled 或 Timeout。回收失败以监管错误返回。成功结果在回收确认后一次性交付。
转写响应期限为 3 秒，握手和回收各有独立期限。

## 可选的离线 CPU 推理

`uv sync --project worker --locked --extra cpu` 安装锁定的 CPU 依赖。常规 Worker 与 CI 仍可使用默认的
Mock 环境。安装和模型文件来源、许可及复现实验见 [CPU Worker](../docs/CPU_WORKER.md)。

Rust `worker::cpu_transcribe` 使用同一监管器和 `inference.transcribe` 契约。调用方提供受信任的模型目录、
单任务私有 artifact 目录和视频标识。Worker 只接受 `audio/input.wav`，验证实际长度和 BLAKE3 后从已校验
字节解码。支持最长 60 秒的 16 kHz 单声道 16 位 PCM WAV。VAD 按采样点输出语音区间，ASR 返回对应的
毫秒半开片段。失败返回结构化 inference 错误或由监管器报告异常退出。响应预算 60 秒，支持原有取消与回收。

同一 Python 引擎实例按需加载、复用匹配的 ASR 会话和 OCR/VAD 会话，`release()` 丢弃会话引用。
当前 Rust 接口为单次受监管调用，以进程退出作为最终资源回收边界。OCR 已实现本地 Python 调用和基准，
后续系统集成可在定义共享 OCR 契约后接入 Rust 调度。
