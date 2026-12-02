# Phase 03 离线 CPU Worker

CPython 3.12 和 `worker/uv.lock` 固定依赖。安装时显式选择 `cpu` extra。Windows x64 和 Linux x86-64
使用 CPU 推理。Ubuntu 的 RapidOCR 依赖 OpenCV wheel 所需的 `libGL.so.1`（系统包 `libgl1`）。

## 模型来源和复用

| 用途 | 文件与来源 | 许可与交付 |
| --- | --- | --- |
| ASR | SenseVoiceSmall INT8 和同修订的 `tokens.txt`，见 [ASR 接入前核查](ASR_PREFLIGHT.md) | 按权重协议注明来源和作者，保留模型名称。词表许可和整包商业再分发待核实。 |
| VAD | [Silero v5.1.2 的 ONNX](https://github.com/snakers4/silero-vad/tree/6478567951ae5c9979ad7b234185b5515f4be7a1/src/silero_vad/data) | [Silero MIT 许可](https://github.com/snakers4/silero-vad/blob/6478567951ae5c9979ad7b234185b5515f4be7a1/LICENSE)，再分发保留版权和许可。 |
| OCR | RapidOCR 3.8.4 固定的 [PP-OCRv4 mobile 检测、识别和方向分类文件](https://github.com/RapidAI/RapidOCR/blob/86b48d2c96818f4dd7897627b04cdaf2c1dc1172/python/rapidocr/default_models.yaml) | [RapidOCR 模型声明](https://rapidai.github.io/RapidOCRDocs/latest/en/model_licenses/)列明 Apache-2.0、PaddleOCR 归属及词典等资源的独立条款。[ONNX Runtime 许可](https://github.com/microsoft/onnxruntime/blob/v1.24.4/LICENSE)为 MIT。 |

从上游取得文件后放在应用控制的同一私有模型目录。加载前检查每份文件的大小预算和固定修订的摘要。
模型目录与任务目录必须由受信任的调用方管理，并在 Worker 使用期间保持稳定。原生 API 会按文件名重新打开
已验证的模型，这一实现依赖目录权限阻止其他写入者。识别接口使用已校验的音频字节，避免重开音频路径。
默认仓库与常规 CI 使用合成数据和 Mock。模型和生成音频保存在忽略目录，禁止进入 Git。

## 验证与基准

同一模型目录可用于实验脚本和 Rust 集成测试。输入为获授权的 16 kHz 单声道 PCM WAV 和参考文本。
OCR 样本由脚本内生成。示例中的路径用实际本地路径替换。

2026-12-02 首轮同输入对照使用 Intel Core Ultra 9 185H、CPython 3.12.16、单线程，
以及系统语音合成的 3.585 秒普通话短句。两个平台的 PCM 和生成图像指纹一致。

| 环境 | ASR CER | OCR CER | 热 ASR RTF p50 / p95 | 进程峰值 | 三次冷进程总时长 |
| --- | ---: | ---: | ---: | ---: | --- |
| Windows 11 x64 原生 | 0% | 7.69% | 0.132 / 0.145 | 730 MiB Working Set | 12.76–14.54 s |
| Debian 13 x64（WSL2 测试环境） | 0% | 7.69% | 0.076 / 0.092 | 834 MiB RSS | 11.68–20.97 s |

VAD 在样本中找到语音且在独立的全零音频中未报语音。Windows 热路径的 RTF 高于 0.1 初步目标，
OCR 样本有一字符错误。该基线只覆盖一条合成语音和一张英文图像，不能据此推断自然语音、
中文 OCR、长录音或不同硬件上的精度与速度。峰值包含同进程内三个模型和图像运行时。

```text
uv sync --project worker --locked --extra cpu
uv run --project worker --locked --extra cpu python worker/benchmark_cpu.py MODEL_DIR AUDIO_WAV REFERENCE
```

脚本在三次独立进程中分别计时，冷启动记录模型核验及加载、首次推理和进程总时长。每次冷启动后记录五次
热路径结果，报告 ASR 的字符错误率和实时率、OCR 字符错误率、VAD 区间、进程 RSS 或 Windows Working Set 峰值。
CER 采用 NFC、统一大小写、移除标点和空白。短样本用于验证链路和记录初始结果。

Rust 集成验证设置 `VIDEOSIFT_CPU_PYTHON`、`VIDEOSIFT_CPU_MODELS` 和 `VIDEOSIFT_CPU_AUDIO` 为绝对路径，
执行 `cargo test --locked -p videosift-core --test worker supervised_real_cpu_transcription -- --ignored`。
Ubuntu 可在可信的同仓库 PR 添加 `cpu-worker-benchmark` 标签，或手动触发专用工作流。该工作流从固定上游
取得模型，生成普通话样本，运行真实基准和 Rust 集成验证。常规测试仍独立执行。
