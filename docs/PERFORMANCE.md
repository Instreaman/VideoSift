# Phase 08 性能实测

基线为已验收的 P7 `dfde64b`，优化版本为 `4f9fa48`。测量日期为 2026-12-04。四帧板书的主要开销来自重复启动 Python 并加载同一套 OCR 模型。Rust 在一个采样窗口内将选中的原帧按顺序分成每组最多四帧，每组复用一个隔离进程和模型会话，完成后释放。Fast 沿用原路径。公共契约、关键帧选择、源时码、OCR 尺度及证据预算沿用 P7 配置。

## 输入和测量口径

- 同一台 Core Ultra 9 185H，Windows 11 x64 build 26300，平衡电源计划。Windows 原生负责硬件、CPU Worker 和 OCR 阶段测试。完整 Rust Release 流水线在此机 Debian 13 / WSL2 中运行，FFmpeg 7.1.5；Windows 生成和解码测试片使用 FFmpeg 9.1。
- 固定 4.000 秒、320×180、4 fps、H.264 合成片。四张英文板书每秒替换一次，16 kHz 单声道普通话音频来自 P3 合成样本。视频 SHA-256 为 `5883c91ba9f026c07c4ecfb78f8071d237b96dbad9fa0b18baa5e2445a479397`，语音 PCM SHA-256 为 `ec03279a1cb7aa2a2e7fb5c028f170ea85a511f7bc057cd22d17d7b12e7766a1`。
- 锁定 sherpa-onnx 2.0.3、SenseVoiceSmall INT8、Silero VAD、RapidOCR 3.8.4、ONNX Runtime 1.24.4。CPU 推理单线程，任务并发 1。工具核对整个视频、各 ONNX 与词表的 SHA-256，Worker 加载时再次校验固定权重。[模型来源、许可和依赖](CPU_WORKER.md)
- 每个版本每模式三次独立任务、新目录和新进程，允许系统文件缓存。用真实 CPU VAD、ASR 和 OCR，沿用 P7 的 Mock Provider 和协议 0.1.0。从启动 `pipeline run` 到进程退出计时，包括读盘、校验、解码、推理及发布；入队和事后读取不计时。每 50 ms 对进程树 RSS 求和，可能重复计共享页、漏掉短峰。p95 取最近秩，三次冷测的 p95 即最大值。

## 端到端对照

| 模式 | 基线 p50 / p95（秒） | 优化 p50 / p95（秒） | 视频小时/墙钟小时，按 p50 | 进程树峰值 MB，三次中最大，前 → 后 | 引文数，前后相同 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fast | 3.059 / 3.418 | 2.962 / 3.256 | 1.308 → 1.351 | 457.9 → 463.7 | 1 |
| Standard | 9.403 / 9.802 | 5.255 / 5.407 | 0.425 → 0.761 | 457.5 → 456.7 | 5 |
| Deep | 9.704 / 10.756 | 6.537 / 6.581 | 0.412 → 0.612 | 457.9 → 465.0 | 9 |

Standard 和 Deep 的中位耗时分别下降 44.1% 和 32.6%。Fast 的差异属于对照波动。Deep 峰值增加 7.1 MB。Windows 原生另用同四帧、同权重单独测 OCR 辅助进程，每组跑三次，Standard 的中位数由 6.376 降至 2.595 秒，Deep 由 7.667 降至 4.161 秒。两侧逐帧输出列表完全相同。

四张板书的参考文本为 `RATE 42` 至 `RATE 45`，起点依次为 0、1000、2000、3000 ms。逐条比较原文、引文关联和毫秒起止；按模式对完整笔记和证据 JSON 做规范化摘要，所有重复及两个版本的摘要一致。Standard 和 Deep 均覆盖四张板书和一句语音（5/5），Fast 覆盖语音（1/5）。Deep 的第二尺度产生四条空格有差异的读数；九条引文覆盖五个知识点。板书文本按去空格评分为 4/4，起点误差 p50/p95 均为 0 ms。语音内容“今天我们测试中文语音识别”的 CER 为 0%，源区间均为 158–2924 ms；语音边界缺少独立人工标注，无法给出其绝对误差。此样本未覆盖长课、复杂公式、手写或新语言，也未重跑 P5 的 41 门课。

下表为上文各模式的完整笔记及证据的 SHA-256，可与本地的 `output_sha256` 核对。

| 模式 | 笔记及证据摘要 |
| --- | --- |
| Fast | `e9abea2390dcd2268e6fec7222ae977afeac9dc7cb66f9c3949d5032584caf14` |
| Standard | `1eadf6a8c31502c5b284ec40996d003bd2e709998fb219556b2201b54249afbf` |
| Deep | `968e566798d310e3919de2e2c2aeb638b66086279b4ed27cc27c78294bbd55c1` |

## Windows CPU、GPU 和 NPU

在同一固定张量 `[1,3,48,320]` 上运行 PP-OCRv4 mobile 识别子图。模型 SHA-256 为 `48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b`，张量 SHA-256 为 `dc3210246a4650adcc72e8fe835b32700221157b50a7d8ef84dfa83f1fc13043`。独立环境使用 OpenVINO 2026.5.0、NumPy 2.5.5，显式编译每个设备并核对实际执行设备，延迟优先，设备默认计算精度。每台设备运行三个冷进程，各做一次首次推理、五次热推理；计时含同步取得结果，不含 CTC 解码。

| 实际设备 | 读图、编译及创建请求 p50 / p95（ms） | 首次推理 p50 / p95（ms） | 热推理 p50 / p95（ms） | 与 CPU 参考文本一致 |
| --- | ---: | ---: | ---: | ---: |
| CPU，单线程 | 296.8 / 325.2 | 16.35 / 16.36 | 14.040 / 17.009 | 18/18 |
| Arc GPU.0，32.0.101.9175 | 701.9 / 2775.2 | 3.51 / 4.01 | 1.686 / 2.168 | 18/18 |
| AI Boost NPU.0，32.0.100.5600 | 138.3 / 1618.2 | 411.37 / 431.84 | 4.616 / 5.582 | 18/18 |

三台设备都实际输出 `RATE 42`。GPU 热推理最快，但初始化成本和有限样本尚不足以决定整条流水线的设备路由。OpenVINO 仅供显式运行的测量脚本使用。产品沿用 CPU；GPU/NPU 上的 ASR、检测、方向分类、完整 OCR 与整课质量均待测。

同一机器另复跑 P3 的 Windows CPU 基准（三次冷进程，每次五次热推理）。3.585 秒普通话的热 ASR RTF p50/p95 为 0.076/0.099；独立 P3 图像的 OCR CER 为 7.69%。首次 OCR 中位 2.001 秒，热推理中位约 0.68 秒。这个独立图像与四张板书的评分分开计算。

## 缓存、成本与复验

Windows Server 2025 托管运行器另启动 Release 原生桌面窗口与 Rust 服务，空任务库，未加载 Worker。窗口稳定 60 秒后每秒采样一次，共 60 次；以下为十进制 MB。core 工作集 p50/p95 为 9.30/9.30，private bytes 为 2.01/2.01，达到 50 MB 初步目标。GUI 工作集为 257.95/257.95，private bytes 为 144.22/144.22。两个工作集合计 p50/p95 为 **267.21/267.26 MB**，超过 150 MB 初步目标。共享页可能重复计入，private bytes 和工作集是不同指标。空闲 CPU 按单个逻辑核归一，均值 0.18%，p95 1.56%。这次样本无法定位 GUI 内存属于渲染器、框架还是页面内容；进一步缩减需要在目标 Windows 客户端拆分测量并复验窗口显示与无障碍。[原始测量日志](https://github.com/Instreaman/VideoSift/actions/runs/47345657943/job/145084548636)

用同一临时数据库连续执行三次 P1 Mock CLI。Worker 和 Provider 冷缓存命中 0/2，第二次命中 2/2，破坏两个临时缓存正文后为 0/2，三次最终结果引用一致。P7 媒体流水线没有跨任务的 OCR 阶段缓存，此处不能推导该路径的命中率。外部 Provider 调用和费用均为 0；Mock 未返回 token 使用量，token/视频小时未知。

在应用受控目录中准备 P3 合成 WAV 和经 Worker 校验的模型。两个版本各自从对应提交构建 Release CLI，传入该版本的 Worker 目录。测量命令使用显式路径，生成物留在忽略目录：

```text
python scripts/prepare_performance_sample.py --ffmpeg FFMPEG --audio WAV --output OUT
python scripts/benchmark_pipeline.py --cli BASE_CLI --video OUT/boards.mkv --ffmpeg FFMPEG --ffprobe FFPROBE --worker-dir BASE_WORKER --worker-python CPU_PYTHON --models MODELS --output OUT/base.json
python scripts/benchmark_pipeline.py --cli NEW_CLI --video OUT/boards.mkv --ffmpeg FFMPEG --ffprobe FFPROBE --worker-dir NEW_WORKER --worker-python CPU_PYTHON --models MODELS --output OUT/new.json --compare OUT/base.json
CPU_PYTHON scripts/benchmark_ocr_batch.py --video OUT/boards.mkv --ffmpeg FFMPEG --models MODELS --baseline-worker BASE_WORKER --worker-dir NEW_WORKER --output OUT/pair.json
PROBE_PYTHON scripts/benchmark_devices.py MODELS/ch_PP-OCRv4_rec_mobile.onnx OUT/line.npy OUT/devices.json
```

样本生成使用 CPU Worker 环境的 OpenCV 和 NumPy。流水线测量端另需 psutil 7.2.2；设备脚本需要独立环境中的 OpenVINO、NumPy 和 ONNX Runtime。模型、样本、驱动日志均留在本地。Windows、Ubuntu 常规 CI 使用合成视频验证跨批次的原片时码；设备与真实模型测量单独执行。
