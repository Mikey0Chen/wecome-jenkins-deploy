"""Jenkins REST API 客户端：触发构建、等待出队、等待结果、查询状态。"""
import logging
import time
from typing import Dict, Optional, Tuple
from urllib.parse import quote

import requests

log = logging.getLogger(__name__)


class JenkinsError(Exception):
    pass


class JenkinsClient:
    def __init__(self, url: str, user: str, api_token: str,
                 queue_timeout: int = 300, build_timeout: int = 1800):
        self.base = url.rstrip("/")
        self.queue_timeout = queue_timeout
        self.build_timeout = build_timeout
        self.session = requests.Session()
        self.session.auth = (user, api_token)

    def _crumb_headers(self) -> Dict[str, str]:
        """CSRF crumb；使用 API Token 认证时通常不需要，拿不到也不阻塞。"""
        try:
            r = self.session.get(f"{self.base}/crumbIssuer/api/json", timeout=10)
            if r.status_code == 200:
                d = r.json()
                return {d["crumbRequestField"]: d["crumb"]}
        except requests.RequestException:
            pass
        return {}

    def job_url(self, job: str) -> str:
        # 支持文件夹型 job："team/order-service" -> job/team/job/order-service
        path = "/".join(f"job/{quote(seg, safe='')}" for seg in job.split("/") if seg)
        return f"{self.base}/{path}"

    def trigger(self, job: str, params: Optional[Dict[str, str]] = None) -> str:
        """触发构建，返回队列 item 的 URL。"""
        if params:
            url = f"{self.job_url(job)}/buildWithParameters"
        else:
            url = f"{self.job_url(job)}/build"
        r = self.session.post(url, params=params or {}, headers=self._crumb_headers(), timeout=15)
        if r.status_code == 404:
            raise JenkinsError(f"Jenkins job 不存在: {job}")
        if r.status_code in (401, 403):
            raise JenkinsError(f"Jenkins 认证/权限失败 (HTTP {r.status_code})")
        if r.status_code not in (200, 201):
            raise JenkinsError(f"触发构建失败 (HTTP {r.status_code}): {r.text[:200]}")
        location = r.headers.get("Location")
        if not location:
            raise JenkinsError("Jenkins 未返回队列地址 (Location header)")
        return location.rstrip("/")

    def wait_for_build_start(self, queue_url: str) -> Tuple[int, str]:
        """轮询队列直到构建开始，返回 (build_number, build_url)。"""
        deadline = time.time() + self.queue_timeout
        while time.time() < deadline:
            try:
                r = self.session.get(f"{queue_url}/api/json", timeout=10)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("cancelled"):
                        raise JenkinsError("构建在队列中被取消")
                    exe = data.get("executable")
                    if exe:
                        return exe["number"], exe["url"].rstrip("/")
            except requests.RequestException:
                log.warning("查询队列 %s 失败，重试中", queue_url)
            time.sleep(3)
        raise JenkinsError(f"等待构建出队超时（{self.queue_timeout}s）")

    def wait_for_result(self, build_url: str) -> Dict:
        """轮询构建直到结束，返回构建 api/json 数据。"""
        deadline = time.time() + self.build_timeout
        while time.time() < deadline:
            try:
                r = self.session.get(f"{build_url}/api/json", timeout=10)
                if r.status_code == 200:
                    data = r.json()
                    if not data.get("building") and data.get("result") is not None:
                        return data
            except requests.RequestException:
                log.warning("查询构建 %s 失败，重试中", build_url)
            time.sleep(5)
        raise JenkinsError(f"等待构建完成超时（{self.build_timeout}s）")

    def last_build(self, job: str) -> Optional[Dict]:
        """返回最近一次构建信息；job 从未构建过则返回 None。"""
        r = self.session.get(f"{self.job_url(job)}/lastBuild/api/json", timeout=10)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise JenkinsError(f"查询 job 状态失败 (HTTP {r.status_code})")
        return r.json()
