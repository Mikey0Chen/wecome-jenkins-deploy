"""本地自测：不依赖真实企业微信/Jenkins。

覆盖：
1. WXBizMsgCrypt 加解密回环 + 签名校验
2. 回调 XML 解密流程
3. 指令解析与发版流程（mock Jenkins / 企微客户端）
"""
import struct
import sys
import time
import base64

from app.wecom_crypto import WeComCrypto, WeComCryptoError
from app.config import AppConfig, WeComConfig, JenkinsConfig, ProjectConfig
from app.command import CommandHandler

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}")


# ---------- 1. 加解密回环 ----------
print("== crypto ==")
aes_key = base64.b64encode(b"\x01" * 32).decode()[:43]
crypto = WeComCrypto("test-token", aes_key, "wwcorpid123")

msg = "<xml><Content><![CDATA[发版 订单服务 dev]]></Content></xml>"
enc = crypto.encrypt(msg)
check("encrypt/decrypt roundtrip", crypto.decrypt(enc) == msg)

sig = crypto.signature("1700000000", "nonce1", enc)
try:
    crypto.verify(sig, "1700000000", "nonce1", enc)
    check("signature verify ok", True)
except WeComCryptoError:
    check("signature verify ok", False)

try:
    crypto.verify("bad" + sig[3:], "1700000000", "nonce1", enc)
    check("bad signature rejected", False)
except WeComCryptoError:
    check("bad signature rejected", True)

# receiveid 不匹配应报错
other = WeComCrypto("test-token", aes_key, "other-corp")
try:
    other.decrypt(enc)
    check("receiveid mismatch rejected", False)
except WeComCryptoError:
    check("receiveid mismatch rejected", True)

# 回调正文解密
plain_inner = (
    "<xml><ToUserName><![CDATA[wwcorpid123]]></ToUserName>"
    "<FromUserName><![CDATA[zhangsan]]></FromUserName>"
    "<MsgType><![CDATA[text]]></MsgType>"
    "<Content><![CDATA[发版 订单服务]]></Content></xml>"
)
enc2 = crypto.encrypt(plain_inner)
body = f"<xml><Encrypt><![CDATA[{enc2}]]></Encrypt></xml>".encode()
sig2 = crypto.signature("1700000001", "nonce2", enc2)
check("decrypt_message",
      crypto.decrypt_message(sig2, "1700000001", "nonce2", body) == plain_inner)

echo = crypto.encrypt("echo-plain-1234")
esig = crypto.signature("1700000002", "nonce3", echo)
check("url echo verify",
      crypto.decrypt_url_echo(esig, "1700000002", "nonce3", echo) == "echo-plain-1234")


# ---------- 2. 指令处理（mock） ----------
print("== command ==")


class FakeWeCom:
    def __init__(self):
        self.msgs = []
        self.robot = []

    def send_markdown(self, user, content):
        self.msgs.append((user, content))

    send_text = send_markdown

    def send_robot_markdown(self, content):
        self.robot.append(content)


class FakeJenkins:
    def __init__(self):
        self.triggered = []

    def trigger(self, job, params=None):
        self.triggered.append((job, params))
        return "http://jenkins/queue/item/1"

    def wait_for_build_start(self, queue_url):
        return 42, "http://jenkins/job/order-service/42"

    def wait_for_result(self, build_url):
        return {"result": "SUCCESS", "number": 42, "duration": 63000,
                "url": build_url, "building": False}

    def last_build(self, job):
        return {"result": "SUCCESS", "number": 41, "duration": 30000,
                "url": "http://jenkins/job/x/41", "building": False}


cfg = AppConfig(
    wecom=WeComConfig("ww", 1, "s", "t", aes_key),
    jenkins=JenkinsConfig("http://jenkins", "u", "tok"),
    projects={
        "订单服务": ProjectConfig(name="订单服务", job="order-service",
                                  branch_param="BRANCH", default_branch="master",
                                  params={"ENV": "prod"}),
    },
    allowed_users=["zhangsan"],
    require_confirm=True,
    confirm_ttl=120,
)
fw, fj = FakeWeCom(), FakeJenkins()
h = CommandHandler(cfg, fw, fj)

h.handle("zhangsan", "帮助")
check("help replied", "发版" in fw.msgs[-1][1])

h.handle("zhangsan", "列表")
check("list shows project", "订单服务" in fw.msgs[-1][1])

h.handle("zhangsan", "状态 订单服务")
check("status shows result", "SUCCESS" in fw.msgs[-1][1])

h.handle("zhangsan", "状态 不存在")
check("status unknown project", "未找到" in fw.msgs[-1][1])

# 白名单拦截
h.handle("hacker", "发版 订单服务")
check("permission denied", "权限" in fw.msgs[-1][1])
check("not triggered yet", len(fj.triggered) == 0)

# 发版 -> 待确认 -> 确认
h.handle("zhangsan", "发版 订单服务 release-1.2")
check("asks confirm", "确认" in fw.msgs[-1][1])
check("still not triggered", len(fj.triggered) == 0)

h.handle("zhangsan", "确认")
time.sleep(0.5)  # 等后台线程
check("triggered once", len(fj.triggered) == 1)
job, params = fj.triggered[0]
check("job name", job == "order-service")
check("branch param", params == {"ENV": "prod", "BRANCH": "release-1.2"})
check("success notified", any("SUCCESS" in m for _, m in fw.msgs))
check("robot notified", any("SUCCESS" in m for m in fw.robot))

# 取消流程
h.handle("zhangsan", "发版 订单服务")
h.handle("zhangsan", "取消")
check("cancelled", "已取消" in fw.msgs[-1][1])
h.handle("zhangsan", "确认")
check("nothing pending after cancel", "没有待确认" in fw.msgs[-1][1])
time.sleep(0.3)
check("no extra trigger", len(fj.triggered) == 1)

# 未知指令
h.handle("zhangsan", "早上好")
check("unknown command help", "无法识别" in fw.msgs[-1][1])

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
