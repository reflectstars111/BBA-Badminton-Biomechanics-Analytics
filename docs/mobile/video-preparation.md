# 上传完成后快速进入球场标定

[网页验收](https://bba-api.reflectstars.dev/api/v1/upload) · [上传协议](resumable-upload.md) · [OpenAPI](openapi.json) · [Kotlin](ResumableUpload.kt) · [服务启动](README.md)

## Android 接入

上传协议和分析任务格式不变。收到全部分片回执后立即调用 `POST transfers/{key}/complete`。收到 202 不要再传视频。前 5 次每次隔 1 秒查询 `GET transfers/{key}`，随后每 5 秒查询一次，避免重叠请求。接入时从 `ready` 立即进入标定，不要加固定等待时间。

| 服务器状态 | 页面与操作 |
| --- | --- |
| receiving | 根据 received 补齐缺片。沿用原会话。 |
| queued / processing | 显示“等待处理”或“正在准备视频”。切后台保留 transfer_id，回来先查状态。 |
| ready | 核对 verified_sha256，取 upload.upload_id。请求 `GET uploads/{id}/preview?input_kind=uncut&view_kind=overhead&image_format=jpeg`。按用户选择切换 clipped、low 或 frame。 |
| failed | 沿用分片协议的错误提示和重试规则。 |

`UploadInfo` 可在末尾增加以下三个可空字段。旧上传可能没有这些值，缺少时不要拦截标定。准备时间是从服务端开始合并到产出验证通过的视频，排队、状态轮询与预览耗时单独计算。

```kotlin
@param:Json(name = "preparation_method") val preparationMethod: String? = null,
@param:Json(name = "gpu_count") val gpuCount: Int? = null,
@param:Json(name = "preparation_ms") val preparationMs: Long? = null,
```

- `remux` 表示复制原 H.264 视频流，重新封装为可定位的 MP4。音频不兼容时单独转为 AAC。
- `nvenc` 表示使用 NVIDIA 硬件转码。gpu_count 为实际参与的显卡数量。客户端无需传设备编号。
- `cpu` 表示软件转码。所有路径都以实际返回的 fps、frame_count、width 和 height 为准。

### 减少预览等待

在 Retrofit 的 `TaskApi.preview` 末尾加入 `@Query("image_format") imageFormat: String = "jpeg"`。媒体请求照常带登录令牌。JPEG 保留原像素尺寸，沿用同一个 preview_id、帧号和角点坐标，标定校验使用服务器保存的 PNG。旧客户端不传此参数时仍返回 PNG。重复查询同一机位和帧可复用已生成的预览。

网页在 remux 且保留了已核验的本地原文件时，优先按服务器返回的零基 frame 读取本地画面，核对时间戳与宽高，不再下载该帧。Android 可以复用相同策略。仅在文件摘要、帧号、尺寸都能验证时采用本地帧。找不到原文件、无法精确定位、回放的是硬件或软件转码结果时，使用服务端 image_url。所有情况下都需保留服务器返回的 preview_id，提交分析仍走原接口。

## 整场视频验收

2026 年 12 月 21 日，重新通过公网从零上传李美妙对山口茜的完整原片。文件 803,655,891 字节，共 767 片，1920 × 1080、30 fps、93,000 帧、51 分 40 秒。原始 SHA-256 为 `ea929518446c6f95127766674a8662bf256c32ded1146ff6aad29184397d80b9`。

| 测试范围 | 结果 |
| --- | --- |
| 上一版 CPU，公网 complete 返回至客户端读到 ready | 305.16 秒，含排队、校验、转码及轮询 |
| 新版自动选择，公网 complete 返回至读到 ready | 3.02 秒，含排队、校验、重封装及轮询 |
| 从客户端发起 complete 起计 | 1.52 秒收到 202，4.54 秒读到 ready，9.21 秒得到标定元数据 |
| 新版 upload.preparation_ms | 2,948 毫秒，含合并、校验、视频准备 |
| 同一原片独立运行自动路径 | 1.41 秒，未计分片合并和网络时间 |
| 同一原片强制走双卡四段 NVDEC + NVENC | 69.30 秒，含时间轴检查、拼接、音频复用和输出验证，未计分片合并和网络时间 |

自动模式跳过了重复视频编码。重封装前后用 FFmpeg 分别对视频和音频有效负载做 SHA-256，两个流都保持一致。输出文件 803,627,143 字节。双卡测试在同一台服务器的独立目录运行同一份处理代码，使用 `BBA_MEDIA_MODE=gpu` 跳过重封装，输出 3,205,298,534 字节。两种输出都验证了全部帧的时间戳。双卡结果在三个拼接点各检查前后共 8 帧，24 帧逐帧与原片匹配，音频流摘要一致。均匀抽取 31 帧对比灰度画面，平均 PSNR 为 50.84 dB。两张卡采样到的解码器峰值均为 100%，编码器峰值均为 91%。

以上为一次完整比赛实测。不同编码、可用显存、GPU 负载、排队和公网状况会影响等待时间。ready 表示可请求标定，图像显示还受选帧与网络耗时影响。

### 前端看到画面需要多久

旧 PNG 预览为 1,520,699 字节，首次公网下载遇到一次重试，从 complete 发起到下载完成用了 97.37 秒。轻量 JPEG 为 206,016 字节，减少约 86.5%，保持 1920 × 1080。另行通过公网实测，从请求 JPEG 预览元数据到图像下载完成共 5.86 秒，其中图片下载为 1.16 秒。PNG 与 JPEG 的 preview_id、帧号、尺寸和建议角点核对一致。

为测首次标定而排除历史预览缓存，另将同一份原片在服务器本机经分片接口写入新的隔离会话。用公网浏览器选回同一文件，从发起 complete 到页面显示 ready 为 5.44 秒，随即点击标定预览，至 18,600 帧在浏览器完成解码共 10.80 秒。页面复用了本地已验证的原画，媒体下载请求为 0 次。这次计时不含文件上传，也不代表 Android 真机耗时。

## 部署与回退

生产配置放在上传 worker 的专用环境文件，参见 [systemd 单元](bba-mobile-upload.service)。不更改 GPU 分析和教练进程原有的设备可见性。系统 PATH 需要可用的 ffmpeg、ffprobe、nvidia-smi，FFmpeg 需启用 NVDEC 和 h264_nvenc。软件回退仍使用项目内的 imageio-ffmpeg。

```bash
# ~/.local/share/bba-mobile/private/preparation.env
BBA_MEDIA_MODE=auto
BBA_MEDIA_GPUS=0,1
```

- 模式可选 auto、remux、gpu、cpu。auto 优先重封装，确需编码时按资源尝试 GPU。remux 不启用 GPU。gpu 跳过重封装，用于硬件验收。cpu 强制软件路径。三个加速模式均保留软件回退。未配置设备白名单不会使用 GPU。未配置模式的进程默认走 CPU。
- 快速路径接受符合条件的 MP4/MOV 单视频轨、8 位 4:2:0、恒帧率 H.264 或 HEVC。检查每个视频包的时间戳和时长，允许 B 帧解码顺序变化。H.264 兼容时复制视频流。变帧率、旋转、非标准时间轴等需要校正的内容使用原软件路径。
- GPU 仅从显式允许的卡中选择。编解码器负载达到 85% 或显存余量不足的卡不接新片。单卡最多两段，总共最多四段。短视频减少并发。各段按原视频半开帧区间编码，按顺序拼接并配上连续音轨。上线前验证文件的帧数、帧率、尺寸、时长、时间戳和拼接点可解码性。分段需要额外临时空间，空间不足时跳过 GPU。
- 变更配置前确认上传队列空闲。更新单元后执行 `systemctl --user daemon-reload` 与 `systemctl --user restart bba-mobile-upload`。检查 `journalctl --user -u bba-mobile-upload` 和 `nvidia-smi --query-gpu=index,memory.free,utilization.encoder,utilization.decoder --format=csv`。需要回退时将专用配置改为 cpu 并重启上传进程。

参考 [NVIDIA FFmpeg 硬件编解码指南](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/ffmpeg-with-nvidia-gpu/index.html) 和 [FFmpeg 容器及分段拼接说明](https://ffmpeg.org/ffmpeg-formats.html)。
