# wecom-jenkins-deploy 企业微信 Jenkins 发版机器人

在企业微信里给自建应用发一句 `发版 订单服务 release-1.2`，机器人自动触发对应 Jenkins job、跟踪构建进度，并把结果推回给你（可同步推送到群机器人）。

## 功能

- **聊天指令发版**：`发版 <项目> [分支]`，支持二次确认（回复 `确认` / `取消`）
- **构建跟踪**：触发 → 排队 → 开始构建 → 结束，每个阶段都有消息通知，附构建链接
- **状态查询**：`状态 <项目>` 查看最近一次构建结果
- **项目列表 / 帮助**：`列表`、`帮助`
- **权限控制**：`allowed_users` 白名单限制谁能发版
- **群通知**：可选配置群机器人 webhook，发版结果同步到群
- 支持 Jenkins 文件夹型 job、带参构建（分支参数 + 固定参数）、CSRF crumb

## 指令一览

| 指令 | 说明 |
| --- | --- |
| `发版 订单服务` | 用默认分支发版 |
| `发版 订单服务 release-1.2` | 指定分支发版 |
| `确认` / `取消` | 确认或取消待确认的发版 |
| `状态 订单服务` | 查询最近一次构建 |
| `列表` | 列出可发版项目 |
| `帮助` | 显示帮助 |

## 部署步骤

### 1. 企业微信侧

1. 管理后台 → 应用管理 → **创建自建应用**，记下 `AgentId` 和 `Secret`；企业信息页记下 `CorpID`。
2. 应用详情 → 功能 → **接收消息** → 设置 API 接收：
   - URL 填 `https://你的域名/wecom/callback`（需公网可访问、企业微信要求可信域名）
   - 生成 `Token` 和 `EncodingAESKey`
   - **先启动本服务再点保存**，企业微信会立即回调验证 URL。
3. （可选）在目标群里添加**群机器人**，复制 webhook 地址用于群通知。
4. 成员的 `userid` 可在通讯录成员详情中查看，用于 `allowed_users` 白名单。

### 2. Jenkins 侧

1. 建议创建专用账号（如 `deploy-bot`），授予目标 job 的 Build/Read 权限。
2. 该账号 → Security → **API Token** → 生成 token。
3. 确认目标 job 的分支参数名（如 `BRANCH`），与配置中 `branch_param` 一致；无参 job 把 `branch_param` 设为 `""`。

### 3. 启动服务

```bash
cd wecom-jenkins-deploy
cp config.example.yaml config.yaml   # 按注释填写
pip install -r requirements.txt
python -m app.main
# 或指定配置路径：WJD_CONFIG=/etc/wjd/config.yaml python -m app.main
```

Docker 方式：

```bash
docker build -t wecom-jenkins-deploy .
docker run -d --name wjd -p 8000:8000 \
  -v $PWD/config.yaml:/app/config.yaml wecom-jenkins-deploy
```

服务本身监听 HTTP（默认 `:8000`），生产环境请置于 Nginx/网关后并配置 HTTPS，企业微信回调要求 80/443 端口。

## 工作原理

```
成员 ──发消息──▶ 企业微信 ──加密回调──▶ 本服务 /wecom/callback
                                          │ 解密/验签(WXBizMsgCrypt)
                                          │ 解析指令，后台线程执行
                                          ▼
                                     Jenkins REST API
                              (buildWithParameters → queue → build)
                                          │ 轮询进度/结果
                                          ▼
成员/群 ◀──应用消息 & 群机器人 webhook── 本服务
```

回调在 5 秒内返回空响应（企业微信超时要求），所有 Jenkins 操作和进度通知都通过应用消息**异步**推送。

## 配置说明

见 `config.example.yaml` 内注释。要点：

- `projects[].name`：聊天中使用的项目名（中文亦可）
- `projects[].job`：Jenkins job 名，文件夹型写成 `folder/job`
- `require_confirm: true` 时发版需回复「确认」，防手滑
- `allowed_users: []` 表示不限制；生产建议配置白名单

## 本地自测

```bash
python test_local.py   # 覆盖加解密回环、签名、指令解析（Jenkins/企微均为 mock）
```
