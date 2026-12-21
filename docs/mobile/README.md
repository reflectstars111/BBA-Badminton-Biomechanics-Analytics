# BBA 手机端服务 v1

标定完成后请按[整场比赛分析与进度联调](match-analysis.md)提交一次任务，保留 analysis_id，等 report_ready 后读取报告。双卡调度由服务器完成。

**上传后标定**支持[原画重封装和双卡硬件转码](video-preparation.md)。返回 ready 即可进入标定。

**公网视频上传**支持自动选择 12 路加速和 3 路标准通道，部署见 [上传连接进程与边缘网关](edge/README.md)。优先使用 [分片上传与断点续传](resumable-upload.md) · [浏览器上传](https://bba-api.reflectstars.dev/api/v1/upload) · [Kotlin 示例](ResumableUpload.kt) · [Python 客户端](upload.py)

[用户上传视频的选手关联、换边、预判及基线](personal-training.md) · [直接体验](https://bba-api.reflectstars.dev/api/v1/practice/play?mine=1)

Android 0.9.3+ 请先读[真实预判与比赛基线](practice.md)。通用联调请读[新版教练、回放、图表和回合质量说明](android-integration.md)。[电脑端验证脚本](check_api.py)覆盖两个账号的媒体隔离和双向时间定位。

客户端连接 FastAPI。API 校验账号与资源归属，接收视频并生成标定预览，任务和报告写入本机 SQLite。独立 worker 领取任务，调用与 WebUI 相同的 `submit_web_analysis`、`CoachSession` 和技战术模块。停止手机 App 或重启 API 不会取消正在运行的 worker。

[OpenAPI JSON](openapi.json) 可导入客户端生成器。开发环境默认使用 [Swagger UI](http://127.0.0.1:8788/docs) 和 [实时接口定义](http://127.0.0.1:8788/openapi.json)。[原有模拟器](../../tools/mobile_mock.py) 仍在 8787 提供固定样例，不接收视频、不验证账号。真实服务用 8788。

## 启动与检查

在配好环境、CUDA 和模型权重的服务器上，使用与 WebUI 相同的 Python 环境，建议 Python 3.12。未配置的机器先看 [仓库说明](../../README.md) 和 [低机位权重](../../badmintondataprocess/docs/low_angle_weights.md)。以下命令从仓库根目录执行。

```bash
cd badmintondataprocess
python -m pip install -e ".[mobile,biomechanics,dev]"
python -m badminton_data_process.mobile create-user player01
python -m badminton_data_process.mobile serve --port 8788
```

创建账号时在终端输入两次密码。在第二个终端切换到相同的 `badmintondataprocess` 目录，使用相同环境和数据目录，启动常驻计算进程。

```bash
python -m badminton_data_process.mobile worker
```

第三个终端启动分片校验和转码进程，使用同一份 `BBA_MOBILE_HOME`。该进程独立于分析 worker，生产环境可参考 [systemd 单元](bba-mobile-upload.service)。

```bash
python -m badminton_data_process.mobile upload-worker
```

若已有其它工作树的可编辑安装，先在三个终端中设置当前目录的 `PYTHONPATH=src`。PowerShell 用 `$env:PYTHONPATH = "src"`。CLI 另有等价入口 `bba-mobile`。只开 API 能登录和排队，必须有 worker 才会计算。健康检查 `GET /api/v1/health` 反映 API 存活与当前限额，不代表 GPU 已就绪。

- 本地 Android 联调可执行 `adb reverse tcp:8788 tcp:8788`，开发包连 `http://127.0.0.1:8788`。其它真机使用可访问的测试域名。生产将回环端口置于 HTTPS 反向代理后，转发 Authorization、Range 和 Content-Length。限制代理请求体，单片请求超时应覆盖弱网传输。分片完成后后台异步转码，旧接口的超时还需覆盖转码时间。不要把调试页、SQLite 文件或运行目录挂到静态服务器。
- 运行时使用独立低权限账号，限制视频处理进程的 CPU、磁盘、内存和网络访问。仅信任受控代理的客户端地址。生产关闭自助注册，限制 /docs、/openapi.json 访问。媒体播放器及图片组件发送与 API 相同的 Bearer 请求头，禁止在 URL 或日志中放入凭证。
- 当前按单机文件存储和单 worker 串行调度设计。服务管理器分别守护 API、分析 worker 和上传 worker。一个数据目录只允许一个分析 worker，异常退出后下一次启动重新领取中断任务，使用独立运行目录，第二次中断标记 failed。客户端原任务 ID 保持不变。Slurm 继承仓库的集群配置，使用前应确认脚本、分区及所有计算节点的共享输入和输出目录。SQLite 与进程锁需放在可靠的同机文件系统，默认使用本机 GPU。

## 手机端调用顺序

下表路径相对 `/api/v1`。除 health、登录和可选注册以外，均需 `Authorization: Bearer <access_token>`。时间戳 created_at、updated_at 和 expires_at 均为 Unix 秒。错误体固定包含 error.code、message、request_id 和 retryable。业务参数使用 JSON，分片 PUT 发送二进制，兼容接口使用 multipart。每个有内容的请求均须发送 Content-Length，禁用 HTTP Transfer-Encoding: chunked。退出和完成上传允许空 POST。

| 步骤 | 请求与行为 |
| --- | --- |
| 1. 身份 | POST /auth/login，传 username 和 password。用户名为 3 至 48 个英文字母、数字、点、短横线或下划线，忽略大小写。密码 12 至 128 字符。GET /auth/me 查看当前身份。POST /auth/logout 撤销当前会话。401 重新登录。POST /auth/register 默认返回 403。 |
| 2. 录像 | 公网首选 POST /transfers → 有 edge_permit 时 PUT /fast-parts/{key}/{index}，否则 PUT /transfers/{key}/parts/{index} → POST /transfers/{key}/complete → GET /transfers/{key}。ready 后取 upload.upload_id。支持暂停、重传、跨进程恢复，详见[联调说明](resumable-upload.md)。 |
| 兼容旧客户端 | POST /uploads，单一 file 字段。支持 MP4、MOV、MKV、AVI。返回 201、upload_id、media_url 和实际解码参数。上传完成后会同步转码为 H.264 恒帧率 MP4 并清除原始临时文件，最多 3 小时。上传进度到 100% 后应显示“正在准备视频”，等待 201。此接口失败后需整包重传。 |
| 3. 标定 | GET /uploads/{id}/preview?input_kind=clipped&view_kind=overhead，可加 frame 指定帧。image_url 为无叠线原图。reference_points 为空时手动标定，换机位、素材或代表帧后重新取得 preview_id。每次上传最多保存 32 种预览。 |
| 4. 任务 | POST /analyses，发送下方请求体。必传 Idempotency-Key，建议随机 UUID。超时重发时复用，修改参数或主动重算时换新键。同键不同输入返回 409。每个账号最多 5 个未完成任务。 |
| 5. 进度 | GET /analyses/{id}，建议每 2 秒查一次。GET /analyses?limit=20 按新到旧返回，next_cursor 传入下一页的 cursor。任务含文件名、提交参数、阶段和进度。eta_s 只有在观测到实际吞吐量时提供。 |
| 6. 报告 | report_ready 为 true 后 GET /analyses/{id}/report。用 media_url 对齐源时间轴，analysis_video_url 为剪辑分析成片，charts 为图片地址表。所有地址均相对于服务器域名根目录，勿重复拼接 /api/v1。GET 或 HEAD /media/{id}，单段 Range 如 bytes=0-1023 返回 206。 |
| 7. 教练 | POST /analyses/{id}/questions，例如 `{"side":"near","query":"吊球后为什么转为被动？"}`。返回回答、样本数、版本和最多 50 组证据。先查本次返回的 evidence，再查同版本报告。无证据时不渲染跳转按钮。 |
| 8. 复核 | POST /analyses/{id}/review-actions，成功返回重算后的完整报告。提交 revision，遇到 409 保留草稿，拉取新版后人工确认。 |
| 9. 删除 | DELETE /uploads/{id} 会移除该视频、预览、所有关联任务、复核和结果。需要前端明确二次确认。仍有任务进行时返回 409。其他账号访问私有资源统一返回 404。 |

### 提交样例

将 ID 和坐标替换为当前预览的值。角点依次为左上、右上、右下、左下，按正向解码画面宽高归一化，允许画外角，范围为 -2 至 3。低视角用 low，完整录像用 uncut。net_top_points 为可选左右网柱顶点，顺序为左 x、左 y、右 x、右 y。

```json
{
  "upload_id": "u_replace",
  "preview_id": "p_replace",
  "input_kind": "clipped",
  "view_kind": "overhead",
  "reference_points": [0.34, 0.37, 0.66, 0.37, 0.77, 0.89, 0.24, 0.89],
  "enable_shot_speed": true,
  "net_top_points": null
}
```

queued、running 继续轮询。success、partial 显示可用报告。双端观测不足、缺少分析成片或没有可判定连续三拍时，partial 保留可用指标，展示 reason。复核后以最新版本为准。empty 表示没有可用回合，rejected 表示未通过质量检查，failed 表示计算失败。以上三种状态展示原因。再次提交可复用任务的 parameters，换一个幂等键。422 核对输入，429 和 503 退避后重试。

### 时间与统计

- 播放时钟以服务器返回的标准化录像为准。片段范围使用左闭右开原片帧区间。拍次 frame 和 time_ms 相对回合起点，定位到 media_url 的毫秒数是 source_start_ms + time_ms。不能把原片时间应用到剪去非比赛画面的分析成片。
- near 和 far 表示场地角色。scope 可为 dual_side、near_only、far_only 或 unavailable。未确认换边时不要归并成固定选手。不可用指标保留 null 和原因。画面速度单位为 px/s，球员地面速度为 m/s，离拍 km/h 为实验估计。
- 已人工核实的球种计入 confirmed，自动候选和未知分别按球种或空标签计入 pending。initiative 为连续三拍窗口统计，按端拆分见 initiative_by_side，允许重叠，不等于得分。coach_cards 对应训练建议和可定位证据。
- 复核动作 confirm、add 发送 revision、rally_id、frame、side、stroke，球种不确定可选“无法判定”。exclude 排除现有候选。pressure 修改本拍之后的主动权，取值为“未标注、近端主动、均势、远端主动、无法判断”之一。撤销用 `{"op":"undo","revision":2}`。成功后版本递增，刷新所有相关视图。不会覆盖原始模型报告。

## 服务配置与验证

| 环境变量 | 默认行为 |
| --- | --- |
| BBA_MOBILE_HOME | 用户主目录下 .bba/mobile。持久化数据库、视频和报告，API 与 worker 共用。 |
| BBA_PROJECT_ROOT | 使用源码推断 badmintondataprocess 目录。非可编辑安装请显式指定该目录。 |
| BBA_ALLOW_REGISTRATION | 0，设为 1 才开放自助注册。 |
| BBA_SESSION_SECONDS | 86400 秒。每次登录产生独立会话，数据库保存令牌摘要。 |
| BBA_MAX_UPLOAD_MB | 旧接口默认 2048 MiB，公网配置为 90 MiB。分片通道独立上限见 health.max_resumable_bytes。 |
| BBA_RETENTION_DAYS | 30 天。按上传时间或最新关联任务更新时间计算，worker 启动及运行间隙每小时检查，跳过未完成任务。 |
| BBA_SHUTTLE_BACKEND | default 使用原管线，已装对应权重时可用 wfbarnet。 |
| BBA_COACH_AI | 默认 0。设为 1 时，手机端先检索报告证据，再由本机 Qwen 生成训练建议。无证据或不可用时保留检索结果。 |
| BBA_COACH_SOCKET | API 与教练进程共用的 Unix socket 绝对路径。请设在权限 0700 的私有目录内。 |
| BBA_COACH_MODEL_DIR | 仅教练进程使用，指向 Qwen2.5-VL-3B-Instruct 权重目录。 |

密码使用独立盐和 scrypt。上传文件名由服务端生成，业务层按账号查询登记过的媒体对象。设计参考 [OWASP 密码存储指南](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)、[文件上传指南](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) 和 [Starlette 文件响应](https://www.starlette.io/responses/#fileresponse)。

在 badmintondataprocess 目录执行下列命令。第二条使用仓库的 demo.mp4，创建隔离临时目录、两个随机密码账号和一个实际计算进程，完成后移除测试数据。需要可用的分析运行环境。

```bash
python -m pytest tests/test_mobile_api.py
python -m scripts.verify_mobile
```
