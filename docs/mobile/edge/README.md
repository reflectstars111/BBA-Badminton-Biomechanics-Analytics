# BBA 上传加速部署

网页、Android 和 Python 都从原来的 `POST /api/v1/transfers` 建会话。Cloudflare Worker 只接收同域 `/api/v1/fast-parts/*`。业务 API、上传状态、合并及转码沿用原服务，不迁移视频存储。

## 数据路径

1. FastAPI 登录后确认会话归属，按 transfer_id 和过期时间签发限时通行凭据。只给 receiving 状态签发。旧客户端可忽略新增字段。
2. Worker 检查 PUT 路径、长度、摘要格式、临时凭据和 Authorization 格式。Durable Object 用已连接且空闲的通道转交这一片，按实际返回耗时优先复用响应快的连接。数据在请求期间经过边缘内存，应用不写入边缘持久存储，不打印请求头或视频。
3. GPU 服务器的 `bba-mobile-ingress` 通过 TLS 主动连接边缘，不需要开放新的入站端口。它只能向本机固定的分片 PUT 接口提交数据。原 API 检查登录是否已失效、账号归属、长度、SHA-256 和重复分片，写盘后才返回回执。连接中断或边缘进程重启时，客户端按原片号重试。
4. 加速请求在成功转交后带 `X-BBA-Transport: edge-v1`。Server-Timing 的 input 和 origin 分别表示对象读取请求体、等待源站回执的时间，均为毫秒。它们不包含客户端到边缘的全部耗时。

## 安装与更新

以下适用于当前项目的用户级 systemd 布局。先安装 `badmintondataprocess[mobile]` 依赖。修改域名时同时调整 `wrangler.jsonc` 的路由和 `mobile/edge.py` 的 GATEWAY。网页和客户端只请求所选 API 基址的相对路径。

- 在团队管理的 Cloudflare 账号执行 `npx wrangler deploy`，工作目录为 `docs/mobile/edge`。绑定只使用本目录声明的路由，部署前确认没有其他业务占用该路径。保留 Durable Object 的 v1 迁移。使用量按账号计划计量，留意请求数、运行时长与额度。
- 用安全的随机源生成至少 32 字节的密钥。通过 `npx wrangler secret put BBA_INGRESS_SECRET` 与服务器 `~/.local/share/bba-mobile/private/edge.env` 配置同一份值。文件格式为 `BBA_INGRESS_SECRET=<密钥>`，目录权限 0700，文件 0600。密钥不得写入仓库、命令行参数或客户端。
- 给 `bba-mobile-api.service` 增加一个 drop-in。在 `[Service]` 下配置 `EnvironmentFile=%h/.local/share/bba-mobile/private/edge.env`。安装 [连接服务](../bba-mobile-ingress.service) 到 `~/.config/systemd/user/`。两者共用密钥，转码和 GPU 分析进程无需读取。
- 可选配置文件 `private/edge-network.env`。BBA_INGRESS_LANES 控制连接数，范围 1 到 24。BBA_INGRESS_PROXY 配置该服务器已有的受信任 HTTP CONNECT 出口，未配置时全部直连。BBA_DIRECT_LANES 指定其中走直连的数量。当前实测配置为 24 条连接，8 条直连，其余使用服务器已有的本机代理。单个上传任务默认最多并行 12 片，多个用户共享连接。
- 先确认没有分析或合并任务正在切换版本，再加载配置并检查连接。

```bash
systemctl --user daemon-reload
systemctl --user enable --now bba-mobile-ingress
systemctl --user restart bba-mobile-api
systemctl --user is-active bba-mobile-api bba-mobile-ingress bba-mobile-upload
journalctl --user -u bba-mobile-ingress -n 30 --no-pager
```

部署后用新文件建会话，核对 edge_permit 非空、parallelism 为 12，PUT 回执含正确片号和摘要。访问时不要记录完整请求头。需要回退时先撤掉 API 的 edge.env 引用并重启 API，新会话将自动改用标准 3 路上传。现存会话可以继续用标准通道，停止连接服务不影响分片存储。已过期的凭据由客户端重新查询会话取得。

参阅 [Cloudflare Durable Objects 计费与额度](https://developers.cloudflare.com/durable-objects/platform/pricing/) 和 [WebSocket Hibernation API](https://developers.cloudflare.com/durable-objects/best-practices/websockets/)。
