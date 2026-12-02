# CPU 转写接入前核查

Phase 03 第五项，2026-11-29。现有 Worker 仅提供 Mock 转写。以下选择用于设计首次离线推理实验，本次只读取公开文本与发行元数据。

## 双平台候选

沿用隔离 Python Worker，保持 CPython 3.12（项目范围为 >=3.12、<3.13）。选择 sherpa-onnx 2.0.3 作为可复查的候选版本。其包元数据要求同版本 sherpa-onnx-core。下表给出两个包各自的 wheel 标签，架构均为 x64。

| 目标 | sherpa-onnx 2.0.3 | sherpa-onnx-core 2.0.3 |
| --- | --- | --- |
| Windows 原生 | cp312-cp312-win_amd64 | py3-none-win_amd64 |
| Ubuntu（glibc ≥ 2.17） | cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64 | py3-none-manylinux2014_x86_64 |

上游列出 SenseVoice 离线识别的 Python API、Windows x64 和 Linux x64 支持，并给出 INT8 解码示例。两端均选 CPU provider。发行标签支持安装方案；原生库加载、CPU 指令集兼容性、实际转写和资源用量仍待目标机验证。此次未调整 Worker 锁文件。[Python 绑定发行元数据](https://pypi.org/pypi/sherpa-onnx/2.0.3/json) · [原生核心发行元数据](https://pypi.org/pypi/sherpa-onnx-core/2.0.3/json) · [上游 SenseVoice 文档](https://k2-fsa.github.io/sherpa/onnx/sense-voice/index.html)

选定 2024-07-17 多语言转换版。固定修订的目录同时提供 model.int8.onnx 和配套 tokens.txt。公开 LFS 元数据列出的 INT8 文件为 239233841 字节，SHA-256 为 `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51`。词表为 315894 字节，Git blob ID 为 `2cfc92fc2ff26aaa690b7c01fd96b41109413881`。这些值来自发布端；获准获取文件后须校验实际字节，并记录两份本地 SHA-256。[固定版本文件清单](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)

## 许可与分发决定

| 对象 | 对 VideoSift 的影响 |
| --- | --- |
| sherpa-onnx 源码 | Apache-2.0。分发时随附许可证，保留适用版权、归属和 NOTICE 声明，修改文件须标明变更。若随应用分发原生 wheel，还须按实际随包组件逐项核对许可证和第三方声明。此次未检查二进制包内部清单。[项目许可证](https://github.com/k2-fsa/sherpa-onnx/blob/v2.0.3/LICENSE) |
| SenseVoice 源码 | MIT；若复制或分发其代码，保留版权和许可声明。本方案使用转换后的模型与词表。[源码许可](https://github.com/FunAudioLLM/SenseVoice/blob/main/LICENSE) |
| SenseVoiceSmall 原始权重 | 模型卡指向 FunASR 模型协议 v1.1。第 2 节允许依约使用、复制、修改、分享，要求注明来源和作者、保留模型名称；第 3 节含参考和学习用途表述。商用解释的早期答复已标注待许可方或核心维护者确认。[固定模型卡](https://huggingface.co/FunAudioLLM/SenseVoiceSmall/blob/3847d57b6bdf2dd8875cb1508d2af43d80a16bf7/README.md) · [模型协议](https://github.com/modelscope/FunASR/blob/7703a19839a397054bc8f8b6a7aa7945de357a2d/MODEL_LICENSE) · [上游澄清状态](https://github.com/QwenAudio/SenseVoice/issues/334#issuecomment-5463240506) |
| INT8 转换权重 | 转换仓 LICENSE 仅指向 FunASR 的许可说明。保留 SenseVoiceSmall 名称、原作者 FunAudioLLM/FunASR、转换来源、修订和适用许可。转换权重的商业再分发条件仍待确认。[转换仓许可指针](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/blob/2365baeacb507f821a0c8120fcee3d484dba7a07/LICENSE) |
| 词表 tokens.txt | 文件来自与权重相同的固定转换仓修订。公开材料未明确 FunASR 模型协议是否覆盖词表，或词表是否可随应用再分发。随包交付前须单独核实词表的许可和归属要求。 |

首次实验建议使用调用方依约单独取得的本地文件，展示上述出处与条款。自行取得仍须遵守模型使用条件。模型随安装包、镜像或自动下载渠道交付前，需复核当时条款、权利人对预期用途的说明以及全部随包文件的归属。当前仓库和 CI 继续使用 Mock。

## 首次真实推理的验收方案（待另行授权）

1. 在 Windows x64 和 Ubuntu x86-64 各建隔离的 CPython 3.12 环境，锁定两个 wheel 及哈希。记录系统版本、CPU、线程数、电源模式、代码提交和模型文件指纹。用固定修订的发布端 SHA-256 校验权重，用 Git blob ID 校验词表原始字节（可用 `git hash-object --no-filters -- <词表路径>`）。两项均匹配后才允许加载。验证导入和离线 CPU 加载，按平台记录失败。禁用在线取模。
2. 准备有使用授权的短普通话语音和人工逐字参考文本，含至少一句非空语音。固定 16 kHz 单声道 PCM、输入指纹、时长、语言、ITN（逆文本规范化）开关。两平台使用同一组输入，固定单任务、线程数和缓存状态，关闭 VAD；保留安静片段作单独观察。
3. 通过受监管 Worker 发起 inference.transcribe，核对握手能力、请求 ID、任务归属、语言与共享 Transcript。非空语音须产生可对照文本，每段时间满足媒体内的半开毫秒区间。替换为格式合法但内容不同的词表，验证身份检查在调用原生加载器前拒绝。另在独立测试中让已校验的模型在加载时不可用，验证加载失败能够报告，Worker 在期限内回收且无残留子进程。失败与跳过的平台单列。
4. 每个平台独立冷启至少 3 次，同一 Worker 预热后至少测 5 次。记录进程创建至握手、模型加载、首结果延迟、纯推理耗时、端到端耗时；用单调时钟。纯推理 RTF = 推理秒数 / 音频秒数。每 100 ms 采样进程树，报告峰值 RSS 或 Windows Working Set，并注明共享页重复计数及采样误差。
5. 参考与输出统一做 Unicode NFC、英文小写、去标点和空白，保留汉字及数字，不改同音字。逐条记录替换、删除、插入总数，语料 CER 以总编辑数除以总参考字符数；空参考样本独立报告误识字符数。记录每次实测值及 p50/p95，注明小样本。功能通过需双平台加载成功、语音有效、契约正确、错误可回收。RTF ≤ 0.1 是性能目标；首次 CER 建立基线，暂无质量退化对照。分别报告功能、速度和质量结论。[项目测量规范](BENCHMARK.md)

详细记录存入本地忽略的 .artifacts/benchmarks，仅提交匿名统计。双平台常规 CI 验证现有代码与 Mock 链路；首次真实推理有独立的授权、输入和验收记录。
