"""企业微信主动发消息：应用消息（发给个人）+ 群机器人 webhook（发到群）。"""
import logging
import threading
import time
from typing import Optional

import requests

log = logging.getLogger(__name__)

API_BASE = "https://qyapi.weixin.qq.com/cgi-bin"


class WeComClient:
    def __init__(self, corp_id: str, agent_id: int, secret: str, robot_webhook: str = ""):
        self.corp_id = corp_id
        self.agent_id = agent_id
        self.secret = secret
        self.robot_webhook = robot_webhook
        self._token: Optional[str] = None
        self._token_expire = 0.0
        self._lock = threading.Lock()

    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expire:
                return self._token
            r = requests.get(
                f"{API_BASE}/gettoken",
                params={"corpid": self.corp_id, "corpsecret": self.secret},
                timeout=10,
            )
            data = r.json()
            if data.get("errcode") != 0:
                raise RuntimeError(f"获取 access_token 失败: {data}")
            self._token = data["access_token"]
            # 提前 5 分钟过期，避免边界失效
            self._token_expire = time.time() + data.get("expires_in", 7200) - 300
            return self._token

    def send_markdown(self, to_user: str, content: str) -> None:
        """发应用 markdown 消息给指定成员（userid，多个用 | 分隔）。"""
        payload = {
            "touser": to_user,
            "msgtype": "markdown",
            "agentid": self.agent_id,
            "markdown": {"content": content},
        }
        self._send(payload, to_user)

    def send_text(self, to_user: str, content: str) -> None:
        payload = {
            "touser": to_user,
            "msgtype": "text",
            "agentid": self.agent_id,
            "text": {"content": content},
        }
        self._send(payload, to_user)

    def _send(self, payload: dict, to_user: str) -> None:
        try:
            r = requests.post(
                f"{API_BASE}/message/send",
                params={"access_token": self._access_token()},
                json=payload,
                timeout=10,
            )
            data = r.json()
            if data.get("errcode") == 42001:  # token 过期，强制刷新重试一次
                with self._lock:
                    self._token = None
                r = requests.post(
                    f"{API_BASE}/message/send",
                    params={"access_token": self._access_token()},
                    json=payload,
                    timeout=10,
                )
                data = r.json()
            if data.get("errcode") != 0:
                log.error("发送应用消息给 %s 失败: %s", to_user, data)
        except requests.RequestException:
            log.exception("发送应用消息给 %s 异常", to_user)

    def send_robot_markdown(self, content: str) -> None:
        """通过群机器人 webhook 推送 markdown（未配置则忽略）。"""
        if not self.robot_webhook:
            return
        try:
            r = requests.post(
                self.robot_webhook,
                json={"msgtype": "markdown", "markdown": {"content": content}},
                timeout=10,
            )
            data = r.json()
            if data.get("errcode") != 0:
                log.error("群机器人推送失败: %s", data)
        except requests.RequestException:
            log.exception("群机器人推送异常")
