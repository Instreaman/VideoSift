# 原生桌面端

VideoSift Desktop 使用 .NET 10 与 Avalonia 12。桌面程序可以独立启动，直接打开 Rust CLI 导出的知识笔记。默认界面为简体中文，首次进入知识库使用均衡工作台。

## 启动与阅读

安装 .NET 10 SDK，在仓库根目录运行以下命令。持续集成使用 SDK 10.0.404。

```text
dotnet restore desktop/VideoSift.slnx --locked-mode
dotnet run --project desktop/VideoSift.Desktop
```

在概览或知识库选择“打开知识笔记”，选取 [knowledge result 导出](KNOWLEDGE.md)的 UTF-8 JSON。桌面端直接使用仓库内的知识与领域 Schema 校验输入，检查知识点、结构化字段和引文的归属。原句是否出现在原始证据快照中，由 Rust 在生成时校验。导入上限为 1 MiB。

- **A 均衡工作台**。左列列出本次打开的笔记，右侧显示可滚动正文。搜索范围包括标题、正文、结构化笔记和引文。
- **B 阅读优先**。正文居中，目录位于右侧，顶部可切换课程。用工具栏中的布局选择器切换 A、B 时保留笔记、搜索词和选中的引文。窄窗口通过下拉框选择笔记。
- 在知识点的时码按钮上按 Enter 可核对被引用的原文和毫秒区间。现有知识 JSON 提供内容来源、置信度和引用，未携带原片或逐条字幕、ASR、OCR 的来源类型。需要回放板书时可使用 [Rust 图文导出](KNOWLEDGE.md)。
- 段落、标题、列表、强调和代码由原生控件呈现。代码可手动复制，链接显示为文本。导出文本包含正文、结构化字段、不确定性和引文时码。保存通过系统文件选择器确认目标，同目录临时文件写完后替换。

## 页面和核心边界

| 页面 | 可执行的操作 |
| --- | --- |
| 概览 | 打开笔记、继续本次会话的最近条目、查看所选本地视频文件名。视频任务提交等待 core 提供对应方法。 |
| 任务 | 按编号查询本地核心。协商能力和最近一次返回的任务状态共同决定暂停、恢复、取消操作。取消需要确认，接受取消时显示正在取消。 |
| 知识库 | 搜索与原生阅读、A/B 切换、引文定位及文本导出。读取者可以检查推断和不确定性标记。 |
| 性能 | 手动采样桌面进程工作集和采样时间。核心、Worker 和 GPU 读数须由对应接口提供。 |
| 设置 | 跟随系统、浅色、深色，简体中文、英语，大尺寸控件。本次会话的选择即时生效。跨会话偏好、缓存、模型与 Provider 预算的持久化归 Rust 核心。 |

任务页实现已声明的 [JSONL 客户端协议](../contracts/README.md)。Windows 使用本机当前用户的 `VideoSift.Core` 命名管道，Linux 使用 `$XDG_RUNTIME_DIR/videosift/core.sock`，要求目录权限 0700、套接字权限 0600，并校验对端 UID。每次操作重新握手，连接及握手共用 5 秒期限，控制请求限时 10 秒。先核对版本、声明的能力与响应 ID，再显示核心返回的任务。只有请求所属任务的进度有效，连接断开或超时后可重新查询。

用 CLI 登记任务并启动 Rust 服务后，在任务页输入返回的编号即可控制实际执行。全库检索、桌面提交任务及持久化设置仍待后续实现。核心离线时可阅读和导出已有笔记。[启动服务与导出结果](SYSTEM_INTEGRATION.md)

笔记时码、任务尝试次数和进度按共享契约读取整数，`100`、`100.0`、`1e2` 表示同一数值，小数部分非零或超过字段上限时拒绝。任务页收到与请求匹配的 RPC 错误时显示 VS-D06、错误码及适用的手动恢复提示，保留最近确认的任务状态和本次握手协商的能力。连接中断显示 VS-D01，需要重新查询。查询、暂停、恢复与取消的往返均使用本地测试服务验证。

## 验证与依赖

Windows、Ubuntu 工作流分别执行锁定还原、格式检查、Release 构建、测试和原生窗口启动。桌面测试涵盖两种布局、窄窗口、1×/1.5×/2× 显示缩放、键盘焦点、语言、主题、长列表虚拟化、引用拒绝与本地测试服务的管道或套接字往返。Windows 原生窗口检查使用 UI Automation，Ubuntu 在隔离的 X 显示上启动程序。自动化结果与具体读屏软件的人工听读体验分别评估。

```text
dotnet format desktop/VideoSift.slnx --verify-no-changes --no-restore
dotnet build desktop/VideoSift.slnx -c Release --no-restore
dotnet test desktop/VideoSift.slnx -c Release --no-build
```

直接运行时依赖为 Avalonia Desktop / Fluent 12.2.1（MIT）、CommunityToolkit.Mvvm 8.4.2（MIT）、Markdig 1.6.0（BSD-2-Clause）与 JsonSchema.Net 8.0.5（该 NuGet 版本声明 MIT）。后者直接读取嵌入的共享 Schema，避免另外维护一份域契约。全部解析版本及内容摘要见各项目的 `packages.lock.json`。导航图标由项目自绘。
