# BBA Android

阶段 0–3 调试版使用 Kotlin、Compose 和 Media3，最低 Android 8.0（API 26），应用 ID 为 `app.bba.replay.debug`。模拟报告和教练请求来自仓库自带服务，界面始终标有“模拟数据”。正式构建需要后续接入登录和测试/正式 HTTPS 配置。

## 打开和构建

使用支持 AGP 9.0 的 Android Studio 打开本目录。项目使用 JDK 17、Android SDK Platform 36 和 Build Tools 36.0.0，Gradle Wrapper 会安装校验过的 Gradle 9.1.0。复制 `local.properties.example` 到 `local.properties` 后填本机 SDK 路径，或让 Android Studio 生成。Windows 命令行可在当前终端指定 `JAVA_HOME`。

```powershell
.\gradlew.bat :app:assembleDebug :app:testDebugUnitTest :app:lintDebug :app:assembleDebugAndroidTest
```

如果 Kotlin 守护进程在受限 Windows 终端下无法连接，请在构建命令后加 `-Pkotlin.compiler.execution.strategy=in-process`。

APK 路径为 `app/build/outputs/apk/debug/app-debug.apk`。源码和测试需要保留在完整团队仓库的 android-client 子目录中，契约测试读取 `docs/mobile/fixtures.json`。

## 启动模拟服务

在仓库根目录另开 PowerShell，Python 3.10+ 即可。

```powershell
python tools/mobile_mock.py --scenario success
```

默认 App 连接 `http://127.0.0.1:8787/api/v1/`。用已授权真机时，指定 SDK 中的 adb：

```powershell
adb devices -l
adb reverse tcp:8787 tcp:8787
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

模拟器同样可用 adb reverse。如果为标准 AVD 使用宿主别名，可用 `-PbbaMockHost=10.0.2.2` 重新执行 Debug 构建。如果连接设备超过一部，ADB 命令增加 `-s <设备序列号>`。

## 首轮验收

进入“比赛” → “查看示例报告” → “AI 教练” → “吊球后为什么转为被动？” → “回看第 1 组”。视频从 2.500 秒预播，到第三拍 4.400 秒暂停。点击第一、第二、第三拍核对暂停点 3.000、3.600、4.400 秒。切换全屏后检查位置和页面选择。点“这场比赛怎么练？”验证没有匹配证据时的空状态。设备自动化入口为运行成功场景和 adb reverse 后执行 `.\gradlew.bat :app:connectedDebugAndroidTest`。

重启模拟服务可选 partial、empty、rejected、failed。partial 保留近端指标和源片，其他三种没有可用报告。停服重试可验证报告及问答错误反馈。

Release 构建禁用模拟入口和明文调试设置。阶段 4 将接入真实账号、会话与私有媒体，服务地址和凭证由团队提供。
