"""企业微信回调消息加解密（WXBizMsgCrypt 的精简实现）。

协议参考：https://developer.work.weixin.qq.com/document/path/90968
明文结构：random(16B) + msg_len(4B, 网络字节序) + msg + receiveid
加密：AES-256-CBC，key = Base64Decode(EncodingAESKey + "=")，iv = key[:16]，PKCS7 填充(块 32)。
"""
import base64
import hashlib
import secrets
import struct
import time
import xml.etree.ElementTree as ET

from Crypto.Cipher import AES


class WeComCryptoError(Exception):
    pass


def _pkcs7_pad(data: bytes, block: int = 32) -> bytes:
    pad = block - len(data) % block
    return data + bytes([pad]) * pad


def _pkcs7_unpad(data: bytes) -> bytes:
    pad = data[-1]
    if pad < 1 or pad > 32:
        raise WeComCryptoError("invalid padding")
    return data[:-pad]


class WeComCrypto:
    def __init__(self, token: str, encoding_aes_key: str, corp_id: str):
        if len(encoding_aes_key) != 43:
            raise WeComCryptoError("EncodingAESKey 长度必须为 43")
        self.token = token
        self.corp_id = corp_id
        self.key = base64.b64decode(encoding_aes_key + "=")

    def signature(self, timestamp: str, nonce: str, encrypt: str) -> str:
        items = sorted([self.token, timestamp, nonce, encrypt])
        return hashlib.sha1("".join(items).encode()).hexdigest()

    def verify(self, msg_signature: str, timestamp: str, nonce: str, encrypt: str) -> None:
        if self.signature(timestamp, nonce, encrypt) != msg_signature:
            raise WeComCryptoError("签名校验失败")

    def decrypt(self, encrypt_b64: str) -> str:
        cipher = AES.new(self.key, AES.MODE_CBC, self.key[:16])
        plain = _pkcs7_unpad(cipher.decrypt(base64.b64decode(encrypt_b64)))
        msg_len = struct.unpack(">I", plain[16:20])[0]
        msg = plain[20:20 + msg_len]
        receive_id = plain[20 + msg_len:].decode()
        if receive_id != self.corp_id:
            raise WeComCryptoError(f"receiveid 不匹配: {receive_id}")
        return msg.decode()

    def encrypt(self, plain_msg: str) -> str:
        msg = plain_msg.encode()
        data = secrets.token_bytes(16) + struct.pack(">I", len(msg)) + msg + self.corp_id.encode()
        cipher = AES.new(self.key, AES.MODE_CBC, self.key[:16])
        return base64.b64encode(cipher.encrypt(_pkcs7_pad(data))).decode()

    def decrypt_url_echo(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> str:
        """回调 URL 验证：校验签名并返回解密后的 echostr 明文。"""
        self.verify(msg_signature, timestamp, nonce, echostr)
        return self.decrypt(echostr)

    def decrypt_message(self, msg_signature: str, timestamp: str, nonce: str, body: bytes) -> str:
        """解密 POST 回调正文，返回明文 XML 字符串。"""
        root = ET.fromstring(body)
        encrypt = root.findtext("Encrypt")
        if not encrypt:
            raise WeComCryptoError("回调正文缺少 Encrypt 字段")
        self.verify(msg_signature, timestamp, nonce, encrypt)
        return self.decrypt(encrypt)

    def encrypt_reply(self, plain_xml: str) -> str:
        """构造被动回复的加密 XML（本工具默认异步回复，此方法备用）。"""
        encrypt = self.encrypt(plain_xml)
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(8)
        sig = self.signature(timestamp, nonce, encrypt)
        return (
            "<xml>"
            f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
            f"<MsgSignature><![CDATA[{sig}]]></MsgSignature>"
            f"<TimeStamp>{timestamp}</TimeStamp>"
            f"<Nonce><![CDATA[{nonce}]]></Nonce>"
            "</xml>"
        )
