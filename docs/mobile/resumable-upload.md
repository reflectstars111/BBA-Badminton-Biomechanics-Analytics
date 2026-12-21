# 公网比赛视频上传与断点续传

[网页上传](https://bba-api.reflectstars.dev/api/v1/upload) · [服务能力](https://bba-api.reflectstars.dev/api/v1/health) · [OpenAPI](openapi.json) · [Kotlin](ResumableUpload.kt) · [Python](upload.py) · [标定和任务](README.md)

公网基址为 `https://bba-api.reflectstars.dev/api/v1/`。下文路径相对此地址。新客户端优先为所有比赛视频使用 `transfers`。旧 `POST uploads` 仍支持小文件，整包请求遇到 502 后无法在原请求内续传。

## 怎样立即验证

登录网页，选择 MP4、MOV、MKV 或 AVI，点击开始上传。在显示“已确认”后暂停，刷新页面，再用同一个账号选择原文件。服务端会返回已保存的片号。到达 100% 后进入校验和转码，完成后点击“查看标定预览”。网页不保存密码或令牌，切到后台可能暂停传输。恢复时始终查询服务端。

也可以在 Python 3.10+ 环境中从本目录运行下面的命令。密码通过终端交互输入。按 Ctrl+C 停止调度新片，正在发送的请求可能需要等待返回。再次运行同一命令续传。弱网下可将并发数降到 1 或 2。

```powershell
python -m pip install "requests>=2.31"
python upload.py "D:\比赛\整场.mp4" 你的用户名 --workers 3
```

## Android 迁移清单

1. 在 `AuthApi.kt` 的 `Health` 末尾增加可空字段 `@param:Json(name = "max_resumable_bytes") val maxResumableBytes: Long? = null` 和 `@param:Json(name = "chunk_bytes") val chunkBytes: Int? = null`。只在服务端提供分片能力且客户端已切换到分片调用时使用新上限。同步修改 `ImportScreen.kt` 的提示、选片校验及传入 `LocalVideo.kt` 的 cap。不要用旧 `max_upload_bytes` 拦截分片上传，也不要用新上限向旧接口发送整包。
2. 将 [ResumableUpload.kt](ResumableUpload.kt) 放入 `app.bba.replay.data`。示例复用 `HttpContract.kt` 的 Retrofit、错误解析和 `WorkflowRepository.kt` 的 `UploadInfo`。在真实仓库中传入同一账号的 `connection.base`、`connection.api`。保留现有离线模拟路径。示例接收可随机读取的 File，可在账号私有目录流式缓存 ContentResolver 输入，复制前检查空间和大小。可寻址的持久授权 URI 也可用 FileChannel 按偏移读取，注意资源起始偏移。不要把整场读进内存。
3. 按服务器、用户 ID、文件 SHA-256 和字节数隔离状态，保存原文件引用和 transfer_id。所有大小、累计字节和偏移量均用 Long。工作协程在 IO 线程回调，界面通过 Flow 接收。退后台可采用前台传输任务，网络恢复或进程重启后用同一账号重新调用 upload。切换账号先取消旧协程并隔离缓存。暂停保留分片，明确放弃后才调用 discard 并清理本地临时文件。
4. 进度显示依次为“核对文件、上传中、排队、校验与转码、可标定”。最后一步拿到 UploadInfo 后复用现有 preview → analyses 流程。若后台已经提交 complete，可通过 status(id) 恢复，不必再次读取本地文件。未完成列表用 pending()，已完成且未保存 ID 时可重新选择原文件取回结果。

```kotlin
val sender = ResumableUpload(connection.base, connection.api)
val info = sender.upload(privateFile, video.name, workers = 3) { id, state, sent, total ->
    // 在账号作用域保存 id，向 UI 发布 state、sent、total。
    onProgress(sent, total)
}
// 将 info.id 传给原有标定流程。后台处理期间无需再调用旧的 upload。
```

## 接口约定

使用已有登录令牌，所有分片、进度和媒体请求均携带 `Authorization: Bearer <access_token>`。令牌不得写入 URL、日志或工单。旧接口公网限额 90 MiB，新通道单文件 10 GiB，视频时长上限 3 小时。动态上限以 health 为准。每账号最多 4 个未完成会话。receiving 和 failed 从最后一次有效写入或状态变化起保留 48 小时，查询不延长期限。成功视频执行现有 30 天保留策略。

| 请求 | 处理方式 |
| --- | --- |
| POST transfers | JSON 传 file_name、size_bytes 和 sha256。同一账号、相同字节数和摘要返回同一会话，即使之前已完成。文件名不含目录。返回 200 和 Transfer。 |
| GET transfers | 返回当前账号未完成且未过期的 Transfer 数组。 |
| GET transfers/{key} | 返回最新 Transfer。received 为从 0 开始的已确认片号，允许不连续。 |
| PUT transfers/{key}/parts/{index} | 发送原始字节，Content-Type 为 application/octet-stream，X-Part-SHA256 为本片 64 位小写十六进制摘要。用定长 RequestBody，Content-Length 必须等于本片实际长度。禁止 multipart 包装及 Transfer-Encoding: chunked。 |
| POST transfers/{key}/complete | 全部收齐后提交，推荐发送 JSON `{}`。返回 202 和当前 Transfer。重复调用不会重复入队。 |
| DELETE transfers/{key} | 放弃 receiving、queued 或 failed 会话，成功 204。processing 期间不能删除。完成后走原 DELETE uploads/{upload_id}，会连带删除报告，须二次确认。 |

例如文件共 2,500,000 字节，chunk_bytes 为 1,048,576。三片偏移分别为 0、1,048,576、2,097,152，最后一片长 402,848 字节。若 received 为 [0, 2]，已确认 1,451,424 字节，恢复时只发送第 1 片。SHA-256 均针对文件实际字节，整文件摘要通过流式读取计算。

```text
POST transfers    {"file_name":"match.mp4","size_bytes":2500000,"sha256":"<整文件摘要>"}
PUT  transfers/{transfer_id}/parts/1    → 200 {"index":1,"sha256":"<本片摘要>","duplicate":false}
POST transfers/{transfer_id}/complete   → 202
GET  transfers/{transfer_id}            → state = queued / processing / ready
GET  uploads/{upload.upload_id}/preview?input_kind=uncut&view_kind=overhead
```

`Transfer` 字段及类型以 [OpenAPI](openapi.json) 为准。分片大小使用建会话响应的 chunk_bytes，片数为 parts。每片长度为 `min(chunk_bytes, size_bytes - index * chunk_bytes)`。并行上限建议 3 路。相同内容重传返回 duplicate=true，客户端按片号去重累计，收到回执后核对 index 和 sha256。网络进度以 received_bytes 为准。queued、processing 每 5 秒查询一次。ready 的 verified_sha256 必须等于本地原始摘要，upload 是兼容旧接口的返回对象。转码后的媒体内容会变化，请勿拿其摘要与原视频比较。

## 失败和恢复

| 响应或现象 | 客户端处理 |
| --- | --- |
| 断连、超时、408、425、429、500、502、503、504 | 允许网关返回 HTML 或空响应。对建会话、查询、同片 PUT 和 complete 分别重试，最多 8 次尝试，指数退避加随机抖动，上限约 30 秒。尊重 Retry-After 和 retryable=false。单片读写超时建议 165 秒。耗尽后暂停，保留会话。 |
| 401 | 暂停，重新登录同一账号，重新 POST transfers。令牌与上传进度独立。 |
| 404、410 | 确认账号及环境后重新建会话。跨账号访问一律返回 404。 |
| 409 MISSING_PARTS、状态回到 receiving 且 PART_DAMAGED | GET 最新状态，只发缺失片，再 complete。 |
| 409 PART_CONFLICT、422 PART_HASH 或 PART_LENGTH | 检查选取的源文件、偏移和摘要。不同内容不得覆盖已确认的片。 |
| 411、413、415 | 核对定长二进制请求、分片大小、文件类型与通道。 |
| 429 TRANSFER_LIMIT、507 | 前者先完成或取消未完成上传，后者等待服务器释放空间。 |
| failed | PROCESSING_FAILED 会在后台自动再试两次，最终失败可显式 complete 重试处理。FILE_HASH 需检查原文件并取消出错会话。INVALID_VIDEO 检查解码、时长及尺寸。 |

## 部署与排障

服务端共用 SQLite、视频目录和账号。API 接收短请求。独立的 [upload-worker](bba-mobile-upload.service) 重新校验每片和整文件，用 FFmpeg 转为可定位的 H.264 MP4，登记媒体后清除分片。进程重启会重新领取 processing 记录。GPU 分析仍由原 worker 负责。部署时必须同时更新 API 与上传 worker。公网代理应允许 PUT、DELETE、Authorization、X-Part-SHA256 和 Content-Length。每个数据目录运行一个上传 worker。

```bash
systemctl --user is-active bba-mobile-api bba-mobile-upload bba-mobile-worker bba-mobile-tunnel
journalctl --user -u bba-mobile-upload -u bba-mobile-tunnel --since "10 min ago"
```

当公网发生 502，按时间对照隧道日志与 API 日志。分片防止已经确认的进度丢失，异步转码避免大视频在一次 HTTP 请求里等待处理。旧版 APK 仍需完成上述迁移才能使用续传。浏览器页面使用随包提供的 hash-wasm 4.13.0 SHA-256 模块，许可证见 [MIT](../../badmintondataprocess/src/badminton_data_process/mobile/hash-wasm.LICENSE)。

## 2026 年 12 月 21 日公网验收

实测使用李美妙对山口茜的整场原始 MP4，通过上方 HTTPS 域名从客户端发送。测试过程中保留同一上传会话。下表为该次实测值，不能据此推断其他网络的耗时或成功率。

| 检查项 | 观察结果 |
| --- | --- |
| 原始文件 | 803,655,891 字节，767 片，末片 446,675 字节，1920 × 1080，30 fps，51 分 40 秒。 |
| 断点恢复 | 主动中断后重新登录，恢复 20 片。服务升级前已落库 217 片，重启后逐条核对片号与摘要，全部保留。 |
| 公网波动 | 上传测试日志记录 34 次 HTTP 502、10 次读取超时，含高并发试验和重启窗口。切换到 3 路并发后续传至完成。第 521 号分片重试返回 duplicate=true。 |
| 时间 | 北京时间 21:45:07 开始测试，22:52:52 收齐并排队，22:58:02 客户端读到 ready。传输阶段含中断和压测约 68 分钟，排队及后台处理约 5 分钟。 |
| 完整性 | 本地原视频、服务器合并文件独立复算、verified_sha256 三者一致。转码后 93,000 帧，第 0、46,500、92,999 帧均能解码。 |
| 可用性 | 首尾各取 1,024 字节均返回 206。第 18,600 帧的标定预览 PNG 可读。同账号再次选择原文件无需执行 PUT，重复 complete 复用同一个 upload_id。跨账号访问会话、视频、预览图片均返回 404。 |

原文件 SHA-256 为 `ea929518446c6f95127766674a8662bf256c32ded1146ff6aad29184397d80b9`。本次记录不含凭据与媒体下载地址。现网保留主、备两个隧道连接进程，可用 `systemctl --user is-active bba-mobile-tunnel bba-mobile-tunnel-secondary` 检查。网关偶发 502 时以服务端已确认进度为准。

另在本地以 14 片视频验证网页和 Kotlin 示例。模拟服务端已保存分片、响应被替换为 502，暂停并重建客户端后能继续。Kotlin 使用 Android 分支 `16e8ced` 的 UploadInfo、HTTP 错误处理和对应版本库在 JVM 上运行。该项覆盖传输逻辑，APK 集成、后台存活及真机网络切换需在 Android 分支验收。
