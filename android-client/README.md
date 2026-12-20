# BBA Android

版本 0.7.1。使用 Kotlin、Compose 和 Media3，最低 Android 8.0（API 26）。支持报告阅读模式、单双端复盘、教练引擎及降级提示、观测完整性、结构化图表归属和已验证的原片/成片时间联动。已通过 Kotlin/JVM 的真实短片上传、标定、同键提交、状态轮询和报告读取联调。本版修复退出登录中的主线程 TLS 清理异常，支持已上传草稿修改参数与换帧失败后继续使用原标定，沿用 0.7.0 的账号和草稿恢复、球场绿浅色主题及现有播放机制。Debug 包名为 `app.bba.replay.debug`，可覆盖安装上一批同签名 Debug 包。

会话过期后，同一环境、服务和账号重新登录可从“比赛”进入“继续上次复盘”，重新获取授权报告并暂停恢复位置。报告版本变更时从当前版本开始；主动退出清理该账号的恢复记录、提交日志及私有缓存。未提交的分析可在首页继续或放弃，恢复已上传素材时会重新获取代表帧并要求确认四角。若存在待确认提交，应先从比赛历史恢复原幂等键；明确的幂等冲突可以在核对历史后确认放弃冲突记录。

已上传草稿可在标定或选片页使用“修改分析参数”，确认后复用原上传素材并重新加载代表帧。取消修改时保留原参数及角点；换帧时保留上一次完整加载的画面及标定，失败后可重试或继续使用有效原帧。新帧成功加载后需再次确认四角。

## 打开和构建

用支持 AGP 9.0 的 Android Studio 打开本目录。使用 JDK 17、SDK Platform 36 和 Build Tools 36.0.0，Wrapper 锁定 Gradle 9.1.0。复制 `local.properties.example` 到 `local.properties` 并填写 SDK 路径，或让 Android Studio 生成。

```powershell
.\gradlew.bat :app:assembleDebug
```

受限 Windows 会话如遇 Kotlin 守护进程连接失败，在命令后加 `-Pkotlin.compiler.execution.strategy=in-process`。Debug APK 位于 `app/build/outputs/apk/debug/app-debug.apk`。契约测试读取仓库的 `docs/mobile/fixtures.json`，请保留工程在团队仓库的 android-client 子目录中。

## 环境和账号

|环境|配置和入口|
|---|---|
|Offline Demo|Debug 默认入口，直接打开双端或单端样例。内置视频、图表和固定解释，无需网络、服务或账号|
|HTTP Mock|在“我的”切换到 HTTP Mock。本机需运行 `tools/mobile_mock.py`，8787 端口可达|
|Test|在“我的”切换到 Test。构建时传入 `-PbbaTestApiUrl=https://<测试域名>/api/v1/`。用后端提供的账号登录|
|Release|构建时传入 `-PbbaReleaseApiUrl=https://<正式域名>/api/v1/`。发布变体只有真实登录入口|

配置样例见 `servers.properties.example`。替换尖括号占位后使用，真实地址需包含尾斜杠。服务地址为空时登录页显示配置提示。登录密码只用于当次请求。会话由 Android Keystore 密钥加密，任务日志以环境和账号为作用域。主动退出会清理当前账号的本地任务快照、私有上传缓存和报告会话；401 后同账号可恢复未确认的任务。

## Debug 演示与 HTTP Mock

独立离线演示默认进入，无需开启 8787 或联网。首页仅提供内置双端与单端报告，远程历史、上传、实际分析、在线问答均需切换环境。内置样例通过 Gradle 引用仓库 `videos/demo.mp4`，统计、教学时间点及固定教练解释为构造数据，仅供项目内演示验证。Release 只提供正式环境，演示素材与图表限 Debug。

### Windows 应用宝运行

通过腾讯应用宝电脑版提供的正常 APK 安装入口安装 Debug APK，打开“BBA 羽毛球复盘”。在比赛首页选择双端或单端示例，可体验内置视频、逐拍定位、报告图表和预置教练讲解。“我的”页面可切换 Offline Demo、HTTP Mock 或 Test。已安装 APK 可以直接用于验收。

若应用宝已提供正常 ADB 调试连接，可使用现有 SDK 的 `adb devices -l` 验证设备并获取安装版本或运行截图。ADB 不可用时直接在应用宝窗口操作，分别记录实际播放、截图和交互结果。电脑 Android 运行环境的验收与实体 Android 手机验收分开记录，Compose 静态预览和 JVM 网络联调亦各自记录。

HTTP Mock 需要在仓库根另开终端启动模拟服务。

```powershell
python tools/mobile_mock.py --scenario success
```

连接授权后的测试手机。使用 SDK 的 adb 在本工程目录执行：

```powershell
adb devices -l
adb reverse tcp:8787 tcp:8787
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

打开 App → 我的 → 切换 HTTP Mock → 比赛 → 新建分析 → 选片及本机预览 → 选择素材与机位 → 使用演示素材进行标定 → 移动四角并确认 → 提交 → 等待任务完成 → 查看报告。模拟分析使用固定 demo.mp4 和代表帧，相册文件只用于本机预览。回到比赛首页可从“比赛历史”打开任务。也可直接进“查看示例报告”验证教练的三拍入口。

HTTP 模拟服务支持 `partial`、`empty`、`rejected`、`failed` 场景，真实上传、转码、换代表帧、权限隔离、分页和服务端幂等需用 Test 验证。若报告场景没有可用报告，详情页展示后端状态和原因。

## 报告与复盘

- Offline Demo 首页“进入双端复盘”或“查看单端样例”；HTTP Mock 的“查看示例报告”保留模拟服务完整报告及问答。
- “数据概览”可查看双方移动指标、确认与候选球种次数和占比、回合时长及运动图表。点统计条查看明细，点图表后完整适应视口，支持双指缩放、放大后拖动和按钮缩放、重置。右上关闭或系统返回可退出图表。
- “回合复盘”支持按场地端查看单拍与动作数据。进入“攻防转折”可筛起手端、球种和第三拍结果，回放整组证据或指定拍次。
- “AI 教练”按可用端展示问题、发现、关联证据与练习。本地样例展示固定解释，真实单端提供明确标注的报告字段摘要。网络图表缺少端别归属时，单端报告说明原因。
- 播放器默认完整显示，点“收起视频”进入阅读模式（暂停播放），点“展开视频”或定位回合/拍次/证据恢复画面。真报告提供分析成片时可在播放器切换。两条视频分别保留位置。点回合、单拍或整组证据会切到原片。媒体访问复用该账号的同源 HTTPS 会话。
- 当前轨道识别后显示无音轨提示，已选择音轨时可静音和恢复声音。Debug 报告信息中的播放诊断可展开或刷新，记录首次出画、累计缓冲、掉帧、当前编码/分辨率、音轨和定位就绪等待。诊断只记录时间与媒体格式，不包含账号或媒体地址。
## 电脑 Compose 预览

使用与当前 AGP 9.0.1 兼容的 Compose Preview Screenshot Testing 插件 0.0.1-alpha16，按需启用。无需模拟器或手机，首次运行需要下载官方渲染依赖（包含 Layoutlib）。

```powershell
.\gradlew.bat "-Pandroid.experimental.enableScreenshotTest=true" :app:updateDebugScreenshotTest
```

预览入口位于 `app/src/screenshotTestDebug/kotlin/app/bba/replay/preview/PagePreviews.kt`，保留 17 个原场景并增加在线问答、三拍回答、热力图、小屏标定和横屏复盘 5 个场景，调用生产 Compose 页面组件。重点尺寸为 393 × 852 dp、360 × 800 dp 及横屏 852 × 393 dp。播放器表面及球场标定代表帧使用明确标记的静态预览状态，其余内容通过真实页面组件呈现。结果默认生成在 `app/src/screenshotTestDebug/reference/`，该目录不纳入版本控制。此任务仅进行布局静态渲染，交互、视频解码和网络行为由真实设备验收。常规 APK 构建无需启用截图插件。

## 真实端到端流程

### 已有任务只读联调（Debug JVM）

收到团队的私发凭据 Markdown 和联调 ZIP 后，设置以下两个本机文件路径，再手动运行指定测试。常规构建及其他测试无需这些输入。

```powershell
$env:BBA_INTEGRATION_CREDENTIALS = '<本机凭据 Markdown 路径>'
$env:BBA_INTEGRATION_ARCHIVE = '<本机联调 ZIP 路径>'
.\gradlew.bat :app:testDebugUnitTest --tests '*ExistingReportIntegrationTest'
Remove-Item Env:BBA_INTEGRATION_CREDENTIALS, Env:BBA_INTEGRATION_ARCHIVE
```

入口使用生产 Kotlin 网络层和 Moshi，先解析随包基准样例，随后访问已有任务、验证媒体分段及身份隔离、对 A 的近端报告提问一次并撤销本次会话。测试输出仅记录脱敏步骤和统计结果。务必使用已获授权的团队测试环境。文件、凭据及真实报告始终保留在仓库之外。

0.5.1 新字段验收使用同样的两个路径变量，单独运行
` .\gradlew.bat :app:testDebugUnitTest --tests '*NewReportFieldsIntegrationTest' `。
该用例仅登录 A，读取一次原有报告，在时间片段已验证时抽查两个方向的 seek，发送一次近端训练问题并退出。普通单元测试无需联网。

0.6.0 新增需单独授权的短片上传联调入口 `NewTaskIntegrationTest`。在已有两个私密路径变量之外设置 `BBA_UPLOAD_RUN_DIR` 为仓库外的本次私有恢复目录，使用 Gradle Wrapper 执行 `:app:testDebugUnitTest --tests '*NewTaskIntegrationTest'`。入口使用 ZIP 根目录的获准短片、B 账号、生产上传流和 SubmissionCoordinator。代表帧及叠线图生成后等待人工查看；确认推荐四角时在本次私有目录写入 `calibration-confirmation.txt`，内容为 `recommended`，或写入经确认的八个归一化坐标（逗号分隔）。恢复时继续使用同一目录和已保存的请求，使用一次相同幂等键核对，不重复上传。会话退出后私有目录保留恢复数据，须由授权人员保管。

新版报告在回合复盘中显示服务端观测完整性、原因及覆盖率；回合专属图表位于对应回合。教练回答按服务器 engine 显示规则检索或模型辅助，并保留降级原因。原片与成片存在 verified 时间片段时，轨道切换使用当前报告的本地片段表，空档提示保留当前位置，可手动独立切换；旧报告继续按各轨保存的独立位置播放。证据定位始终使用原片。

进入“我的”切换测试环境并登录。选取一段已授权的单打 MP4、MOV、MKV 或 AVI，确认素材类型、机位和上传说明。上传进度走实际文件字节，100% 后等待服务器转码。检查代表帧和拍摄质量、必要时换帧，用画布或数值修正四角，确认后提交。可关闭 App，再以原账号登录，从首页恢复尚未确认的提交或直接打开已保存任务。后台停止详情轮询，返回后查询实际进度。

恢复请求复用原幂等键。服务器首次接收请求后发生断网，使用“恢复未确认的提交”。存在任务 ID 时只查询该任务。上传取消只能结束当前客户端等待，已传数据是否被处理取决于服务端。新选片和上传中的草稿仅在当前客户端流程保留，提交参数、幂等键和任务 ID 已有持久化。标定失败且原上传和参数可用时，可从拒绝任务返回标定，按原素材参数取代表帧，重新确认后提交。原上传失效时可更换录像。

设备操作、线上测试地址和账号由团队提供。Debug 和 Release 只配置 HTTPS 的真实接口，Debug 对本机模拟地址保留明文例外。

App 界面已有报告联调（已构建包含许可 Test 基址的 Debug APK）

1. 如需构建，用 `-PbbaTestApiUrl=https://<测试域名>/api/v1/` 注入团队许可测试基址，保留尾斜杠。Release 使用独立的 `-PbbaReleaseApiUrl=https://<正式域名>/api/v1/`。
2. 打开 App → 我的 → Test，使用团队私发的授权账号登录，再进入比赛历史，打开已有的成功任务及报告。
3. 检查鉴权原片、分析成片、两轨联动、数据概览、回合质量、图表、证据定位和教练建议。关闭并重新打开 App 后检查会话恢复，主动退出后检查账号及私有页面清理。
4. 通过“新建分析”选择获准的本地视频，检查选片和本地预览。实际上传、任务创建及在线教练问答按照当次联调授权执行。凭据、真实报告、媒体地址和设备截图保存在仓库外。

需要后端配合提供测试 HTTPS 地址、部署版本、两个隔离账号（凭据私发）、已有报告和关联媒体、额度及 worker、30/50 fps 短片；确认拒绝标定的阶段/原因和素材保留期限、回合质量、图表与动作阶段归属、模型可用性、证据与练习的明确关联，以及原片与成片时间映射。
