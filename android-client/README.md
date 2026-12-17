# BBA Android

版本 0.2.0。使用 Kotlin、Compose 和 Media3，最低 Android 8.0（API 26）。本版增加真实会话、选片上传、球场标定和分析任务恢复。Debug 包名为 `app.bba.replay.debug`，可覆盖安装上一批 Debug 包。

## 打开和构建

用支持 AGP 9.0 的 Android Studio 打开本目录。使用 JDK 17、SDK Platform 36 和 Build Tools 36.0.0，Wrapper 锁定 Gradle 9.1.0。复制 `local.properties.example` 到 `local.properties` 并填写 SDK 路径，或让 Android Studio 生成。

```powershell
.\gradlew.bat :app:assembleDebug
```

受限 Windows 会话如遇 Kotlin 守护进程连接失败，在命令后加 `-Pkotlin.compiler.execution.strategy=in-process`。Debug APK 位于 `app/build/outputs/apk/debug/app-debug.apk`。契约测试读取仓库的 `docs/mobile/fixtures.json`，请保留工程在团队仓库的 android-client 子目录中。

## 环境和账号

|环境|配置和入口|
|---|---|
|Mock|Debug 默认进入，顶部标为“模拟数据”。在“我的”切换到 Test|
|Test|构建时传入 `-PbbaTestApiUrl=https://<测试域名>/api/v1/`。用后端提供的账号登录|
|Release|构建时传入 `-PbbaReleaseApiUrl=https://<正式域名>/api/v1/`。发布变体只有真实登录入口|

配置样例见 `servers.properties.example`。替换尖括号占位后使用，真实地址需包含尾斜杠。服务地址为空时登录页显示配置提示。登录密码只用于当次请求。会话由 Android Keystore 密钥加密，任务日志以环境和账号为作用域。

## 模拟真机流程

在仓库根另开终端启动模拟器服务：

```powershell
python tools/mobile_mock.py --scenario success
```

连接授权后的测试手机。使用 SDK 的 adb 在本工程目录执行：

```powershell
adb devices -l
adb reverse tcp:8787 tcp:8787
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

打开 App → 比赛 → 新建分析 → 选片及本机预览 → 选择素材与机位 → 使用演示素材进行标定 → 移动四角并确认 → 提交 → 等待任务完成 → 查看报告。模拟分析使用固定 demo.mp4 和代表帧，相册文件只用于本机预览。回到比赛首页可从“比赛历史”打开任务。也可直接进“查看示例报告”验证教练的三拍入口。

模拟器支持 `partial`、`empty`、`rejected`、`failed` 场景，真实上传、转码、换代表帧、权限隔离、分页和服务端幂等需用 Test 验证。若报告场景没有可用报告，详情页展示后端状态和原因。

## 真实端到端流程

进入“我的”切换测试环境并登录。选取一段已授权的单打 MP4、MOV、MKV 或 AVI，确认素材类型、机位和上传说明。上传进度走实际文件字节，100% 后等待服务器转码。检查代表帧和拍摄质量、必要时换帧，用画布或数值修正四角，确认后提交。可关闭 App，再以原账号登录，从首页恢复尚未确认的提交或直接打开已保存任务。后台停止详情轮询，返回后查询实际进度。

恢复请求复用原幂等键。服务器首次接收请求后发生断网，使用“恢复未确认的提交”。存在任务 ID 时只查询该任务。上传取消只能结束当前客户端等待，已传数据是否被处理取决于服务端。新选片和上传中的草稿仅在当前客户端流程保留，提交参数、幂等键和任务 ID 已有持久化。

设备操作、线上测试地址和账号由团队提供。Debug 和 Release 只配置 HTTPS 的真实接口，Debug 对本机模拟地址保留明文例外。
