# Windows 安装与发布准备

候选包面向 Windows x64，采用 Inno Setup 6.7.4，按当前用户安装 Rust CLI、自包含的 .NET 10 原生桌面和第一方 Python Worker 源文件。安装无需管理员权限。安装包、模型、证书和测试结果正文均不进入 Git。0.1.1 已完成本机试用验收，正式发布包待签名和复验。见 [0.1.1 发布说明草案](RELEASE_0.1.1.md)。

## 使用和卸载

取得正式安装包后，先核对该版本公布的 SHA-256 和 Authenticode 发布者，再运行安装程序。短期 CI 产物供试用和验证。安装完成后从当前用户的开始菜单打开 VideoSift。桌面可以离线打开、搜索和导出既有知识笔记。点击引文时码后，首次需要选择对应的本地原片。文件内容匹配时，播放器从引文起点播放，后续点击会复用当前会话中的原片关联。播放依赖 Windows 对文件编码的支持。[桌面使用说明](DESKTOP.md)

即使尚未安装 Python、FFmpeg 和模型，也可运行 CLI 的内置合成用例。

```powershell
$app = Join-Path $env:LOCALAPPDATA 'Programs/VideoSift/versions/0.1.1'
$config = Join-Path $env:LOCALAPPDATA 'VideoSift/settings.v2.json'
& "$app/videosift.exe" --config $config run
& "$app/videosift.exe" --config $config result 1
```

将示例中的 1 替换为运行返回的任务编号。默认配置指向当前用户的 Mock 任务库。实际媒体任务使用单独创建的私有数据目录，按[系统集成说明](SYSTEM_INTEGRATION.md)提供既有 FFmpeg、FFprobe、本地 Python 和模型路径，Worker 目录指向安装目录中的 `worker`。缺少依赖时仍可阅读已有笔记和读取已提交的结果。安装程序不会下载模型、媒体或凭据，不创建系统服务、自启项或全局 PATH。

升级前关闭正在使用的桌面与核心服务，并备份自己的数据目录。运行新安装包，开始菜单将指向新版本目录。通过 Windows 已安装的应用或当前用户开始菜单中的卸载项移除程序、快捷方式和卸载注册。任务库、配置、备份、自选模型和导出文件由用户保留。只有用户明确要删除其数据时才另行处理。

## 配置迁移与离线回退

首次安装创建 `%LOCALAPPDATA%/VideoSift/tasks` 与 `settings.v2.json`。配置格式 1 用 `{"schema_version":1,"data_dir":"custom store"}`，格式 2 用 `{"schema_version":2,"storage":{"directory":"custom store"}}`。相对数据目录基于配置文件所在目录解析；绝对路径可指向调用方私有的现有目录。运行任务前请创建自选目录。

升级在替换程序前调用 Rust 的 `prepare-config`。已有合法 v2 优先；只有 v1 时生成同级 v2，留存 v1 原文；两者都不存在时使用默认目录。临时文件同步后以禁止覆盖的方式发布，重复执行保留现有 v2。遇到未来版本、非法结构或无法写入，安装中止。迁移不会打开任务库。P8 及更早版本没有本安装器，也没有这两份配置；原先使用 `--data-dir` 的调用继续工作。

离线恢复需要预先保留可信的兼容安装包和备份。卸载当前程序，重新安装旧版，先确认配置指向原目录，再读取既有结果。本次升级和回退用两个不同版本的安装器、相同的应用代码和 SQLite 格式验证。若未来版本改变数据库格式，旧核心会拒绝过新的库；应将备份恢复到独立目录后验证。单凭换回旧程序无法降级数据库。

## 构建与许可核查

在干净 Windows 构建环境中使用固定 Rust 工具链、.NET SDK 10.0.404、Python 3.12 和已核对摘要的 Inno Setup 编译器。从仓库根目录运行，输出必须为空目录：

```powershell
./packaging/windows/build.ps1 -Compiler 'C:/Tools/Inno/ISCC.exe' -Output 'C:/Build/VideoSiftCandidate' -Version 0.1.1
```

编译机可以联网还原依赖。独立 Windows RID 锁文件和运行时包 SHA-512 约束桌面依赖；构建脚本输出安装包 SHA-256。标准用户安装仅使用安装包中的字节。当前 `notices/inventory.json` 列出 195 个目标平台 Rust 依赖（含构建依赖）及桌面实际发布图的 25 个 .NET 包（含运行时）。随包保留原版许可文本、版权与声明。未随 NuGet 提供的原文和两个 SIMD crate 的许可证按上游固定提交补齐，来源和字节摘要见 `packaging/windows/notices.sources.json`。

| 对象 | 处理方式 |
| --- | --- |
| VideoSift 项目代码 | 随包附 Apache-2.0 文本。Rust 标准库单列上游版权及许可目录。具体 crate 以锁定版本的许可声明和原文为准，包括 ring 和多许可 crate；捆绑的 SQLite 另有[公共领域声明](https://www.sqlite.org/copyright.html)。 |
| 自包含 .NET 运行时与原生 CRT | 锁定 win-x64 10.0.15，附 MIT 许可与运行时 THIRD-PARTY-NOTICES。Rust CLI 的 Windows 候选使用静态 C 运行时，构建检查最终 EXE 的导入表，避免依赖开发机预装的 MSVC 运行库。正式分发前复核构建工具许可及[微软再分发条款](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170)。自包含运行时安全更新需要重新构建和测试。 |
| 桌面和原生库 | Avalonia、CommunityToolkit、JsonSchema.Net 等声明 MIT；Markdig 为 BSD-2-Clause。保留 Avalonia 上游 NOTICE、ANGLE 自有声明及 SkiaSharp、HarfBuzzSharp Windows 原生包附带的第三方声明。 |
| Inno Setup | 使用未修改的编译器，保留安装引擎版权与站点标记。构建工具只在构建机安装。[Inno Setup 许可](https://jrsoftware.org/files/is/license.txt) |
| 外部依赖 | 不分发 CPython、第三方 Python wheels、FFmpeg 或模型。FFmpeg 的许可取决于实际构建参数；SenseVoiceSmall INT8 与词表的商业再分发仍须单独确认。[FFmpeg 许可](https://ffmpeg.org/legal.html) · [权重与词表核查](ASR_PREFLIGHT.md) |

正式分发前应复核此次候选包的最终文件清单、原生嵌入组件的声明，以及届时依赖安全修订。第三方项目的许可声明不能替代对具体分发场景的审查。

## 权限与签名

包安装到当前用户可写的 `%LOCALAPPDATA%/Programs/VideoSift`，设置与任务目录位于其外，卸载项位于 HKCU。同一用户可以修改自己的安装，权限边界为 Windows 用户账户。签名用于核实来源和完整性；须通过正常安全策略安装。运行器上隔离测试账户与出站规则属于测量环境，安装器不配置防火墙、防病毒或证书信任。

正式签名需要独立发布授权、受控构建环境和受保护的代码签名密钥。固定最终内容后，用 Windows SDK SignTool 对第一方 EXE 签名，以 Inno 的 SignedUninstaller 与 SignTool 配置签署卸载器，再签外层安装器。使用 SHA-256 文件摘要及 RFC 3161 SHA-256 时间戳。检查 `signtool verify /pa /all /v`、时间戳、预期发布者和受信证书链；重新计算外层 SHA-256，并用最终签名字节复跑完整生命周期。任何核对失败都停止分发。外部贡献 PR 的 CI 仅有仓库只读权限，不能访问密钥。[Microsoft SignTool 文档](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)

### 免费签名渠道评估

截至 2026-12-05，VideoSift 公开仓库采用 Apache-2.0，近期持续维护。SignPath Foundation 为获批项目提供免费 Authenticode 签名，证书发布者为基金会。其条款要求项目已经以拟签名的形式发布，并要求桌面应用具有可验证的声誉。当前只有短期 CI 试用包、暂无公开版本，试用包能否作为已发布证据需由基金会确认。公开条款没有给出固定的 Star 门槛。见 [SignPath Foundation 条款](https://signpath.org/terms.html)。

申请准备包括在项目主页和下载页链接代码签名政策，写清维护、审阅、签名批准角色及隐私行为。获准接入后，相关账号需要启用多因素认证。签名请求必须来自 GitHub 托管运行器生成的可验证产物，并由维护者逐次批准。当前包内 Rust CLI 缺少产品名和产品版本字段，桌面程序的产品名为 `VideoSift.Desktop`，产品版本含提交后缀。正式接入前需统一参与签名的产品名与版本字段，验证 Inno 卸载器和外层安装器的签名流程。上游 DLL 保留其原始签名状态。见 [SignPath GitHub 构建集成](https://docs.signpath.io/trusted-build-systems/github)和 [Inno SignedUninstaller](https://jrsoftware.org/inno-setup/documentation/topic_setup_signeduninstaller.htm)。

## 验收口径

Windows Server 2025 托管运行器每次从新镜像启动，在一个新建的标准用户配置文件中测试，安装与构建账户分开。为测试用户阻止出站流量，限制开发工具 PATH，检查程序实际从安装目录加载 coreclr。覆盖当前版本首次安装、旧配置夹具升级、拒绝未来配置后旧安装可用、重复安装、离线运行、读回原结果、卸载保留数据和兼容版本离线恢复。PR 和手动运行在安装检查通过后将试用包和 SHA-256 保存为三天有效的 Actions 产物。`main` 的 push 工作流完成相同的构建和安装检查，产物仅保存在该运行器。

已在 Windows 11 本机完成未签名试用版的原片回放验收。正式分发前，用最终签名包在干净的目标 Windows 客户端复验完整安装生命周期和首次选片跳转，记录从下载打开时显示的发布者及 SmartScreen 表现。企业应用控制策略的兼容性尚未验证。

构建升级夹具时，从暂存目录生成文件清单。普通用户测试在首次安装和升级两条路径逐项确认文件存在，再验证卸载后每个路径消失。升级路径取两个版本清单的并集。清单包括桌面 DLL、Worker、许可文件、安装器生成的卸载文件以及两条开始菜单快捷方式。用户配置和任务库在安装目录外另行核对，最后重新安装兼容版本并读回原结果。

保留 P8 已接受的内存偏差：Windows 托管机上桌面与核心空闲工作集中位数为 267.21 MB，初步目标为 150 MB。[P8 实测](PERFORMANCE.md)
