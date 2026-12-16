# 三人同看查号服务

房主默认在本机运行只监听回环地址的单房间服务器。随包的 cloudflared 2026.11.2（Windows amd64，上游 Cloudflare Apache-2.0）使用临时隧道，仅转发房间协议。插件校验上游发布的 SHA-256，客户端各自拉取直播。关闭房间后撤销登记并关闭隧道；异常中止后，本机房间的登记约三分钟到期。

运营账号部署此 Worker 和 SQLite Durable Objects。每个六位码对应一个对象。本机房间仅登记和查询地址；房主每 45 秒续期。云端房间直接接受成员 WebSocket 并执行指纹匹配。Worker 登录信息仅用于部署；插件只携带公开的 DIRECTORY 地址。生产运营需要可达的 HTTPS 入口。Quick Tunnel 是本机模式的试验传输，重开会分配新地址。

在本目录运行 `wrangler dev --local` 进行本地协议验证，使用 `wrangler deploy` 部署到已授权的运营账号。客户端默认入口在 `plugins/match_sync/watch_room_route.py`。先从目标网络检查 `/health`，再以 `tests/check_watch_hosting.py --directory packaged --mode local` 和 `--mode cloud` 分别复测。前者会真实启动一个测试隧道并使用三个独立进程；两者使用合成指纹，仅作功能回归。

隧道二进制来自 https://github.com/cloudflare/cloudflared/releases/tag/2026.11.2 ，许可证随二进制提供。

## 房间聊天

房主本机服务与云端 Worker 在原有 WebSocket 的 pong 中声明聊天能力。成员发送 chat_ready 并得到确认后才会收到 chat，旧版房间和未协商的客户端沿用原来的画面对齐流程。服务器从当前连接确定座位，补上发送时间，再转给本房间已协商的在线成员。昵称、头像、公开 ID 使用房间成员自报资料，不代表身份认证。每条消息为最多 200 字的单行文本，每个连接 3 秒内最多 4 条。可选的 moment 只含热点类型和房间时钟的毫秒时间点，不接收媒体或链接字段。服务端不归档聊天记录，断线期间的消息不会补发。

在仓库根目录用 `python tests/check_watch_chat.py` 验证回环房间。安装 Miniflare 后运行 `node tests/check_watch_chat.mjs` 可在本机执行相同的 Worker 协议检查，`PYTHON` 可指定 Python 解释器。本机建房由新版插件处理聊天。云端建房需要同步部署此 Worker，Pages 透传层无需更改。

## 通过 DNSPod 接入 Pages

`pages/public/_worker.js` 通过同账号的 `ROOM_SERVICE` 绑定，将原请求和 WebSocket 升级响应透传给房间 Worker。仅在 `pages` 目录运行 `wrangler pages deploy --branch main` 部署入口。在 Pages 项目关联专用子域名后，DNSPod 只需新增该主机名的 CNAME，目标以 Pages 项目返回的域名为准。用新域名的 HTTPS 和 WebSocket 实测通过后再更新插件入口。

`node tests/check_watch_pages.mjs` 在仓库根目录检查 HTTP 和 WebSocket 的透传契约。

当前公网入口为 `https://watch.ddmonitor.top`，DNSPod 的 `watch` CNAME 指向 `ddm-watch-gateway-ff03034.pages.dev`。房间查号、隧道健康检查和 WebSocket 遵循系统 HTTP／HTTPS 代理及绕过规则，房主回环连接直连。本机入口首次建立失败时，插件在分配房间码前清理该次隧道并重试一次。

## 官方房间服务部署

只有 `main` 的 `tools/watch_cloud/worker.js`、`match.js` 或 `wrangler.toml` 有变化才触发正式部署。插件、说明和 Pages 独立维护。涉及服务端、工作流或相关测试的 PR 只运行无密钥预检。预检校验 Pages 转发、Wrangler 打包、临时房间的头像与昵称、聊天与旧端隔离、回看时间点及对齐复核。

GitHub 环境 `watch-cloud` 仅允许 `main` 分支部署。环境密钥为 `CLOUDFLARE_ACCOUNT_ID` 和 `CLOUDFLARE_API_TOKEN`，后者使用专用于 `ddm-watch-rooms-ff03034` 的 Worker 编辑权限。部署保留线上变量，使用同一 ROOMS 绑定。凭据只注入发布步骤。流水线拒绝重新发布与当前主分支不同的旧服务代码。

发布后从正式入口创建临时云端房间，使用测试资料验证协议。已有长连接可能继续使用旧版本，复核时新建房间。若上线检查失败，先核对 Actions 的发布记录与错误，再从本目录用 `wrangler deployments list` 确认上一可用版本。确认兼容当前存储后可用 `wrangler rollback <版本 ID>` 恢复，再通过修复 PR 同步主分支。部署步骤失败时，修正凭据后可在当前提交上重新运行失败的任务。
