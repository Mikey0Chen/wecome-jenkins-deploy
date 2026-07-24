"""FastAPI 服务入口：企业微信回调接入。

GET  /wecom/callback  用于企业微信后台「接收消息」URL 验证
POST /wecom/callback  接收成员发给应用的消息，解析指令并异步处理
GET  /healthz         健康检查
"""
import logging
import threading
import xml.etree.ElementTree as ET

from fastapi import FastAPI, Query, Request
from fastapi.responses import PlainTextResponse

from .command import CommandHandler
from .config import load_config
from .jenkins_client import JenkinsClient
from .wecom_client import WeComClient
from .wecom_crypto import WeComCrypto, WeComCryptoError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

cfg = load_config()
crypto = WeComCrypto(cfg.wecom.token, cfg.wecom.encoding_aes_key, cfg.wecom.corp_id)
wecom = WeComClient(cfg.wecom.corp_id, cfg.wecom.agent_id,
                    cfg.wecom.secret, cfg.wecom.robot_webhook)
jenkins = JenkinsClient(cfg.jenkins.url, cfg.jenkins.user, cfg.jenkins.api_token,
                        cfg.jenkins.queue_timeout, cfg.jenkins.build_timeout)
handler = CommandHandler(cfg, wecom, jenkins)

app = FastAPI(title="wecom-jenkins-deploy")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/wecom/callback")
def verify_url(
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    echostr: str = Query(...),
):
    try:
        plain = crypto.decrypt_url_echo(msg_signature, timestamp, nonce, echostr)
    except WeComCryptoError as e:
        log.warning("URL 验证失败: %s", e)
        return PlainTextResponse("verify failed", status_code=403)
    return PlainTextResponse(plain)


@app.post("/wecom/callback")
async def receive_message(
    request: Request,
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
):
    body = await request.body()
    try:
        plain_xml = crypto.decrypt_message(msg_signature, timestamp, nonce, body)
    except (WeComCryptoError, ET.ParseError) as e:
        log.warning("回调解密失败: %s", e)
        return PlainTextResponse("decrypt failed", status_code=403)

    root = ET.fromstring(plain_xml)
    msg_type = root.findtext("MsgType", "")
    from_user = root.findtext("FromUserName", "")

    if msg_type == "text" and from_user:
        content = root.findtext("Content", "")
        log.info("收到指令 user=%s content=%r", from_user, content)
        # 企业微信要求 5 秒内响应，Jenkins 操作放后台线程，先回空串（表示不被动回复）
        threading.Thread(
            target=handler.handle, args=(from_user, content), daemon=True).start()
    elif msg_type == "event":
        event = root.findtext("Event", "")
        if event == "enter_agent" and from_user:
            threading.Thread(
                target=handler.handle, args=(from_user, "帮助"), daemon=True).start()

    return PlainTextResponse("")


def main():
    import uvicorn
    uvicorn.run(app, host=cfg.listen_host, port=cfg.listen_port)


if __name__ == "__main__":
    main()
