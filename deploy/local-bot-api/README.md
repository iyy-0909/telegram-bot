# 分发任务的大文件服务

新加坡服务使用独立的 Compose 项目。固定镜像版本见同目录 compose.yaml。应用凭据由主机管理，目录 keys/id 和 keys/hash 下的文件只允许容器用户 101 读取。state 及 state/tmp 需要该用户可写。不要把凭据、状态、缓存或真实 Bot 请求地址打包进镜像、日志或代码仓库。

后台部署需保留以下配置，开发环境默认关闭。把下面配置合并到现有 backend 和顶层 networks 中，保留原来的环境变量、网络、数据卷和其他服务。

```yaml
services:
  backend:
    environment:
      TG_LOCAL_TASK_API: "1"
    networks: [default, task_api]
networks:
  task_api:
    external: true
    name: tg-dispatch-private
```

- 先启动独立服务。仅后台和 tg-task-api 接入该网络，禁止向公网映射 8081。可用容器健康检查和内网根路径返回的 404 验证连通性。
- 后台 data/downloads 与 data/local-api/outbox 必须位于同一文件系统。后台生成的任务文件应可供容器用户读取。outbox 对 API 只读，头像缓存 data/local-api/cache 由用户 101 独占。源视频下载的内外层反向代理均需关闭响应缓冲并保留 8500 秒的读取超时。
- 单文件最多 2000 MB。单次上传文件合计超过 50 MB 时，按 Bot 首次迁移。外部 Webhook 会阻断迁移。data/local-api/routes 下按数字 Bot ID 保存路由，后续该 Bot 的小文件和文字也走本地服务。切换结果不明会保留 pending 并阻止重试。需人工核实后再处理，勿删除标记或盲目重发。
- 发布前备份应用配置、源文件和数据库并确认任务空闲。已有迁移的 Bot 在后续更新时必须保留内网服务、网络、路由文件和本地状态。回退应用前核实各 Bot 的路由。Telegram 云端 logOut 成功后至少 10 分钟内不能重新登录云端，请按 [Telegram 迁移说明](https://core.telegram.org/bots/api#logout) 操作。
- 定期关注磁盘剩余空间和服务健康。文件大小限额不改变 Telegram 对媒体类型和相册组合的限制，也不改变视频处理的时长与分辨率保护。
