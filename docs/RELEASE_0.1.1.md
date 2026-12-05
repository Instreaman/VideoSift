# VideoSift 0.1.1 发布说明草案

VideoSift 是 Windows 优先的本地视频笔记工具。0.1.1 增加从桌面笔记的引文时码回放本地原片的功能。Windows x64 安装包按当前用户安装，包含原生桌面、Rust CLI、自包含 .NET 10 运行时和第一方 Python Worker 源文件。正式安装包待签名及最终验收。

## 打开笔记并回到原片

1. 从开始菜单打开 VideoSift，在概览或知识库中选择“打开知识笔记”，打开 Rust CLI 导出的知识 JSON。
2. 点击知识点下方的引文时码。首次播放时，选择生成这份笔记所用的本地原片。
3. 文件内容校验通过后，播放器从引文起点播放。关闭播放窗可回到笔记。在同一会话中再次点击，会复用最近关联的原片。

桌面可以离线搜索笔记、切换均衡工作台和阅读优先两种布局并导出文本。原片回放取决于 Windows 支持的编码。缺少原片内容标识的笔记仍可核对引文和时码。[桌面使用说明](https://github.com/Instreaman/VideoSift/blob/main/docs/DESKTOP.md)

## 处理新视频

生成新笔记需按系统集成说明准备 FFmpeg、FFprobe、Python 环境和所用模式需要的本地模型。通过 CLI 处理获授权的本地媒体，桌面连接兼容的 Rust 服务后可查询、暂停、取消和恢复已有任务。卸载会移除程序，任务库、设置和导出文件由用户保留。[系统集成](https://github.com/Instreaman/VideoSift/blob/main/docs/SYSTEM_INTEGRATION.md) · [Windows 安装与回退](https://github.com/Instreaman/VideoSift/blob/main/docs/WINDOWS_PACKAGE.md)

## 验证范围与已知限制

- 本机使用未签名 0.1.1 修正版验收了三门问题笔记的首次选片和 `06:00.004` 引文跳转。合并提交的八项常规 CI 通过，含 Windows 普通用户断网安装、配置迁移、升级、卸载和离线回退。正式签名包的消费版 Windows 生命周期复验待完成。[原片回放 PR](https://github.com/Instreaman/VideoSift/pull/26) · [Windows 安装验证](https://github.com/Instreaman/VideoSift/actions/runs/47494860056)
- Bilibili 分 P、字幕和音轨回退以 Mock HTTP 响应验证，真实平台兼容性尚未验收。默认知识生成使用 Mock Provider 摘录证据，真实 Codex Provider 暂不可用。[来源适配](https://github.com/Instreaman/VideoSift/blob/main/docs/SOURCE_INTEGRATION.md) · [知识笔记](https://github.com/Instreaman/VideoSift/blob/main/docs/KNOWLEDGE.md)
- 产品使用 CPU 推理。GPU 与 NPU 已测试单一 OCR 识别子图，整条流水线的加速仍待验证。Windows Server 2025 测得桌面和核心空闲工作集合计中位数 267.21 MB，超出 150 MB 初步目标，已作为已知偏差接受。[性能测量](https://github.com/Instreaman/VideoSift/blob/main/docs/PERFORMANCE.md)
