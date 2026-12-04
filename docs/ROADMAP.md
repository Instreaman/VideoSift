# 阶段路线图与验收

每阶段：读取规范 → 检查工作区/远程 → 阶段分支 → 实现 → 实测 → 文档/审查 →
Commit/同步/PR/CI → 等待用户验收。不得未经验收进入下一阶段，不自动合并 main。

Phase 0 和 Phase 01 已验收。Phase 02 的六项来源功能均已验收并合并至 `main`。

1. [Bilibili 离线输入与分 P 校验](BILIBILI_INPUT.md)
2. [本地文件来源校验](LOCAL_INPUT.md)
3. [Bilibili 元数据获取与分 P 校验](BILIBILI_METADATA.md)
4. [Bilibili 字幕发现与获取](BILIBILI_SUBTITLES.md)
5. [Bilibili 无字幕时的音轨回退](BILIBILI_AUDIO.md)
6. [来源适配整合与整体验证](SOURCE_INTEGRATION.md)

来源适配整合复用共享 `VideoSource` 契约和已校验的分 P 目录。协调入口优先返回字幕轨道供调用方选择，
仅在字幕发现成功且明确返回空列表时解析同一分 P 的音轨。获取正文继续使用已有接口。
Windows 和 Ubuntu 均通过 8 项整合测试，用合成文件和 Mock HTTP 响应验证路径授权、来源序列化、分 P 选择、
字幕优先、音轨回退及异常路径。访问真实 Bilibili 平台需要另行授权。
真实平台兼容性、媒体可播放性、音频可解码性和性能仍待验证。

Phase 03 交付受监管的 Python JSONL Worker，包括握手、版本检查、取消与超时回收、可选 VAD/ASR
转写及本地 OCR。CPU 引擎按需加载和复用会话，受监管转写在进程退出后交付结果。
合成输入的基线、依赖许可、模型分发边界和复验方法见 [CPU Worker](CPU_WORKER.md)。

Phase 04 提供本地媒体探测、显式选轨、限长 PCM、源时间映射及局部变化关键帧。
已有 CPU 解码基线及 Windows QSV/D3D11VA 实测。[媒体接口、测试和限制](MEDIA.md)

Phase 05 已验收并合并，交付离线 Mock 知识笔记、证据预算与引用校验、限额暂停与显式恢复，以及固定集验证的独立图文笔记导出。
真实 Codex Provider 受隔离门禁保护，当前返回不可用。[知识笔记与验证范围](KNOWLEDGE.md)

Phase 06 已验收并合并，提供五个原生页面、可切换的均衡工作台与阅读布局、P5 笔记导入和引文定位。[桌面端](DESKTOP.md)

Phase 07 已验收并合并，交付真实核心的桌面任务控制、本地三模式流水线、显式恢复与知识结果导出。[运行方式及验证边界](SYSTEM_INTEGRATION.md)

Phase 08 已验收并合并。Standard 和 Deep 复用有界 OCR 会话；Windows CPU、GPU 和 NPU 已实测同一识别子图。桌面与核心空闲工作集 267.21 MB 超过 150 MB 初步目标，已作为已知偏差接受。[性能、质量与限制](PERFORMANCE.md)

Phase 09 已验收并合并，交付 Windows x64 按用户安装候选、配置迁移、离线回退、依赖声明与签名方案。[安装与复验](WINDOWS_PACKAGE.md)

Phase 10 最终审查进入验收，覆盖任务结果归属、引文时码、文件授权和安装清单回归。[审查范围、验证方式和已知限制](SYSTEM_REVIEW.md)

| Phase | 交付边界 | 进入/验收标准 |
| --- | --- | --- |
| 0 架构与环境 | 环境审计、规范、协议/Schema、校验、README、阶段 PR | 文档/Schema 一致；有效/无效 fixtures 校验；报告限制；用户验收 |
| 1 Rust 核心 | core/cli、有界调度、状态恢复、SQLite 迁移/缓存/FTS5 基线 | Rust/MSVC 可编译；取消/背压/重启/缓存损坏测试；中文短词检索实测；独立 CLI，无 GUI 依赖 |
| 2 Source | local/Bilibili 适配、BV/URL/分 P、字幕优先、合法音轨回退 | 有字幕/无字幕/多 P/超长输入 fixtures；超时、429、认证、结构变化；真实访问显式授权 |
| 3 AI Worker | JSONL Worker、VAD/ASR/OCR、模型复用/释放 | wheels/模型许可核验；崩溃/超时/取消/版本不匹配；CPU ASR/OCR 精度与 RTF/RSS 基线 |
| 4 媒体 | FFmpeg 管道、局部变化关键帧、时间对齐 | 异常媒体、管道背压、子进程树终止；局部代码/公式变化回归；QSV 可用则对照 CPU |
| 5 LLM/知识 | Mock/Codex Provider、上下文预算、结构化摘要/笔记/证据 | 真实调用先过隔离门禁；超时/限额/坏 JSON/Prompt Injection/伪造证据；一次真实调用上限显式启用 |
| 6 Desktop | .NET 10/Avalonia、五页面、MVVM、中文/主题/原生 Markdown | SDK/包兼容；GUI 与 CLI 独立；虚拟化/键盘/屏幕阅读器/对比度/缩放；无 WebView |
| 7 系统集成 | 全模式流水线、契约跨语言往返、导出和恢复 | Windows 全链路合成与授权媒体；所有异常矩阵；Linux/macOS 核心 smoke，失败如实记载 |
| 8 性能优化 | CPU/GPU/NPU 可用性/基准与瓶颈优化 | 基线与优化同条件；RTF/CER/OCR/RSS/吞吐/缓存/token/时间戳/覆盖率；不降质换跑分 |
| 9 发布准备 | 安装/升级/卸载、依赖许可、安全/签名计划 | 干净机器验证、最小权限、配置迁移、离线回退；无授权不建 Release/公开发布 |
| 10 最终审查 | 代码质量、架构一致性、可复现/安全/系统验收 | 全部检查与缺陷关闭或明确接受；真实性能报告，用户决定发布 |

## 横跨阶段的异常矩阵

| 用例 | 首次主要负责阶段 | 后续复验 |
| --- | --- | --- |
| 非法输入、JSON、协议不匹配 | 0 契约；1 运行时 | 3、7 |
| 有字幕/无字幕/多 P/超长视频、网络超时 | 2 | 7 |
| Worker 崩溃、进程退出、任务取消 | 1/3 | 4、7 |
| 缓存失效、数据损坏、磁盘不足、重启恢复 | 1 | 7 |
| LLM 超时/额度/输出错误/注入 | 5 | 7、10 |
| 异常媒体、局部关键帧变化、时间戳漂移 | 4 | 7、8 |
| 凭据和正文泄漏、路径穿越 | 每阶段 | 7、10 |

## 验收报告格式

每阶段报告 Overview、Implementation、Changed Files、Validation、Performance、Security、
GitHub（Branch/Commit Hash/Push Status/PR URL/CI Status）、Known Limitations、Next Phase。
失败和未执行项必须列出，不用“所有测试通过”概括没有执行的项目。性能目标见 BENCHMARK。
