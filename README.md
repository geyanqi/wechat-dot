# Dot 群答

普通微信群里有人 `@` 机器人账号时，程序调用 OpenAI 生成文字，并通过微信桌面客户端发回原群。Dot 作为部署环境使用。工作进程通过 Bowxt 的 HTTP 接口收发消息，默认只预览为指定群生成的回复。

## 运行环境

- 已有在线 Bowxt 实例时，只部署本仓库的 `Dockerfile`。容器持续运行，通过私有网络访问 `BOWXT_BASE_URL`。工作进程不需要公开入站端口。
- 从零部署时，可在常驻的 Linux amd64 云环境运行下方 Compose。Bowxt 在容器中运行官方 Linux 微信，登录数据和消息数据库存放在 `bowxt-home` 卷。Dot 如果提供可访问 Bowxt 的常驻容器，可直接运行工作进程。 [Bowxt 收发验证](https://github.com/hzwzwzw/bowxt/blob/7b61527cc0b3f75a1ea4447f30cc19f1d42de60b/VALIDATION.md) · [Bowxt Agent API](https://github.com/hzwzwzw/bowxt/blob/7b61527cc0b3f75a1ea4447f30cc19f1d42de60b/AGENT_API.md)

已有授权在线的 Bowxt 微信会话可直接复用。新会话在首次接真实群时需要微信账号本人用手机确认登录，账号也需要已经入群。其他微信 MCP 或网关需要实际提供普通群消息、`@` 标记和发群消息的能力，并适配本程序的收发逻辑。

[wechat-selkies](https://github.com/nickrunning/wechat-selkies) 也可以托管已登录的微信桌面。它的 Pelorus API 可操作窗口、读取可见消息及发送，适合按需操作。自动回复这版使用 Bowxt 的群 `@` 事件、持久化进度和发送确认。

## sandbox 不能登录微信时

把 Bowxt 放在能运行并授权微信的环境里，把本仓库的工作进程放在 sandbox。工作进程只需要出站访问 Bowxt 和 `api.openai.com`，微信登录状态留在 Bowxt 的持久卷里。

优先用私网或 SSH 转发连接 Bowxt。如果 sandbox 只能访问 HTTPS，`BOWXT_BASE_URL` 可指向你在 Bowxt 前配置的 HTTPS 鉴权网关，并通过 `BOWXT_PROXY_TOKEN` 注入网关要求的 Bearer 密钥。网关负责验证密钥，只转发工作进程需要的 API。微信桌面和原生 Bowxt 端口保持私有。

将 `OPENAI_API_KEY`、`BOWXT_BASE_URL`、`WECHAT_CHAT_ID` 和 `WECHAT_SEND_ENABLED` 配在 sandbox 的部署环境里，以仓库的 `Dockerfile` 启动常驻进程。已有 Docker 主机也可以执行 `docker build -t wechat-dot .`，再用 `docker run -d --restart unless-stopped --env-file .env wechat-dot` 启动。

## 云端启动

1. 在云环境克隆仓库，用 `cp .env.example .env` 创建本地配置。真实 `OPENAI_API_KEY` 可以通过部署平台的 Secret 注入，或者只在云机器的 `.env` 中填写。`BOWXT_MY_NAMES` 填机器人在测试群里被 `@` 时显示的名字。
2. 先运行 `docker compose up -d --build bowxt`。Compose 将登录页面和 Bowxt API 绑定到云机器的回环地址。通过 SSH 转发访问它们。

   ```sh
   ssh -N -L 6080:127.0.0.1:6080 -L 8787:127.0.0.1:8787 USER@CLOUD_HOST
   ```

3. 做真实群验证时，在 [微信登录页面](http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=scale&reconnect=1&reconnect_delay=1000) 登录；在 [Bowxt 控制台](http://127.0.0.1:8787/) 添加一个经同意的测试群。做离线验证时，在控制台创建一个模拟调试群即可，稍后用“模拟接收”注入一条文本并选中“视为 @ 当前微信账号”。 [Bowxt 操作说明](https://github.com/hzwzwzw/bowxt/blob/7b61527cc0b3f75a1ea4447f30cc19f1d42de60b/README.md)
4. 查询 `curl -fsS http://127.0.0.1:8787/api/chats`，把对应群的数字 `id` 写入 `WECHAT_CHAT_ID`。设好密钥后，可以先单独验证 OpenAI，再启动工作进程。

   ```sh
   docker compose run --rm --no-deps wechat-dot --check-openai
   docker compose up -d --build wechat-dot
   docker compose logs -f wechat-dot
   ```

Bowxt API 和 noVNC 可以读写在线的微信会话，请保留回环或私网访问。只有工作进程接收 OpenAI 密钥。

Compose 使用 Bowxt 验证过的微信 Linux 4.1.1.8。下载地址来自第三方版本归档，构建时使用 Bowxt 锁定的 SHA-256 验证安装包。 [版本归档](https://github.com/trouter-ai/wechat-linux-versions/releases/tag/v4.1.1.8) · [Bowxt 构建参数](https://github.com/hzwzwzw/bowxt/blob/7b61527cc0b3f75a1ea4447f30cc19f1d42de60b/Dockerfile)

## 真群验收

保持 `WECHAT_SEND_ENABLED=false`，先启动工作进程。请另一位群成员用微信的 `@` 菜单给机器人账号发一条辨识度高的文本，确认工作进程处理了这条消息。再将 `WECHAT_SEND_ENABLED` 设为 `true`，执行 `docker compose up -d wechat-dot`。断开 noVNC，让另一位成员再发一条新的 `@` 文本。以**真实群里看到一条发送成功的回复**为准。模拟群可以验证处理流程，真实群收发需要在目标部署和测试账号上验证。

| 环境变量 | 用途 |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI API 密钥 |
| `OPENAI_MODEL` | 模型 ID，默认 `gpt-4.1-mini` |
| `BOWXT_BASE_URL` | 在线 Bowxt 私网地址，原生启动默认 `http://127.0.0.1:8787` |
| `BOWXT_PROXY_TOKEN` | 可选的 HTTPS 网关 Bearer 密钥，由网关校验 |
| `BOWXT_CONSUMER` | Bowxt 消费者名称，默认 `wechat-dot` |
| `WECHAT_CHAT_ID` | 唯一允许处理的群数字 ID |
| `WECHAT_SEND_ENABLED` | 默认 `false` 预览，经测试群授权后可设 `true` |
| `BOWXT_MY_NAMES` | Bowxt 用来识别 `@` 的账号昵称 |

## 本地测试

运行 `python3 -m unittest discover -s tests -v`。测试使用模拟 API，覆盖按群和 `@` 过滤、预览、发回原群、失败重试和避免重复回复。
