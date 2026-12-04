# 桌面与核心服务联调

## 运行一个任务

准备调用方授权的本地媒体目录、私有任务目录、FFmpeg 和 ffprobe。[CPU Worker](CPU_WORKER.md) 说明 Python 环境、模型目录与许可。CLI、服务和桌面端可独立启动。下例使用 PowerShell；路径替换为本机的可信位置。

```powershell
$store = 'D:\VideoSiftData'
$tools = @('--ffmpeg','D:\Tools\ffmpeg.exe','--ffprobe','D:\Tools\ffprobe.exe',
           '--worker-python','D:\WorkerEnv\Scripts\python.exe','--worker-dir',(Resolve-Path worker).Path,
           '--models','D:\VideoSiftModels')
videosift --data-dir $store pipeline enqueue --root D:\Lessons --video course.mkv --mode standard --paused
videosift --data-dir $store pipeline serve @tools
```

在服务启动前可登记多个文件。使用返回的 `task_id` 打开桌面任务页。查询、暂停、恢复及确认取消都通过当前用户的本地连接执行。Rust 在 SQLite 提交后返回状态。任务运行时请求暂停会先显示 `pause_requested`，到达下一个阶段边界后变为 `paused`；取消会通知活动子进程并等待回收。服务一次处理一个任务。Unix 需要设置仅当前用户可访问的 `XDG_RUNTIME_DIR`。

成功后停止服务，用 `videosift --data-dir $store knowledge result ID` 导出 UTF-8 JSON，使用桌面知识库打开。对应的 `knowledge evidence ID` 可核对原句和毫秒区间。单任务也可在服务停止时执行 `pipeline run ID @tools`。重启后活动任务标记为中断，显式恢复后重新打开授权来源、复核内容摘要、重新计算；保留以前的尝试次数。证据、结果与成功状态在同一事务中发布。

Windows 服务把命名管道所有者与访问权限设置为当前用户 SID。桌面连接后、发送握手前，从管道句柄读取所有者并与登录用户 SID 比对。提升权限时令牌的默认所有者可能是管理员组，检查仍以具体用户为准。

## 三种模式

| 模式 | 使用的证据 | 处理边界 |
| --- | --- | --- |
| Fast | 显式配对的 WebVTT，或唯一内置字幕；没有字幕时进行 CPU 转写 | ASR 每段最多 60 秒，再映射到源时间。多字幕轨、损坏的字幕或越界时码需要调用方修正 |
| Standard | Fast 加关键帧 OCR | 全片分布采样，最多 32 帧；按检测结果提取文字 |
| Deep | Standard 加更密集的采样和整帧放大识别 | 最多 64 帧；同帧相同文本去重。数学表达式可能识别错误，引用支持回查 |

使用 `--captions` 指定授权目录内的配套字幕。有多个音频或视频轨时，可用 `--audio-stream`、`--video-stream` 指定探测到的流编号。视频上限 512 MiB，已知时长上限两小时。结果经过共享 Schema、任务归属、证据编号、原句和时码校验。源路径只保存在任务目录内，公开任务标识使用内容摘要。

## 验证范围

Windows、Ubuntu 的集成驱动用 FFmpeg 生成短片与字幕，通过实际 CLI、SQLite、系统管道或套接字、桌面任务页按钮和 Python 子进程。桌面读取 Rust 导出的笔记并核对导出的原句和时码。CI 使用可控的合成识别结果，覆盖各模式、字幕优先、无字幕转写、处理中暂停与取消、强制中断、显式恢复和来源变化。macOS 检查核心启动、握手和持久化任务控制。

CPU 模型精度和硬件吞吐须另行实测。默认知识生成使用 Mock Provider。Bilibili 的分 P、字幕与音轨继续使用 Phase 02 的离线传输测试；此服务入口接收本地文件。当前桌面协议支持四个任务控制方法，登记任务与导出原始证据使用 CLI。

验收时逐条对照合成样本的已知原句和毫秒时码。四份 Rust 结果分别来自 Fast 字幕、Fast 音频、Standard 和 Deep。桌面导入每份结果并写出文本，测试从磁盘读回引文。另以 61 秒合成音频核对第二段的本地 ASR 时码映射至原片 60000–60500 毫秒。运行中取消的任务还需核对数据库中无已发布结果或知识证据。
