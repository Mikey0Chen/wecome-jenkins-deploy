"""聊天指令解析与处理。

支持的指令：
  发版 <项目> [分支]     触发发版（可配置需要 "确认" 二次确认）
  确认                    确认最近一次待确认的发版
  取消                    取消待确认的发版
  状态 <项目>             查询最近一次构建状态
  列表                    列出可发版项目
  帮助                    显示帮助
"""
import logging
import threading
import time
from typing import Dict, Optional, Tuple

from .config import AppConfig, ProjectConfig
from .jenkins_client import JenkinsClient, JenkinsError
from .wecom_client import WeComClient

log = logging.getLogger(__name__)

HELP_TEXT = (
    "**发版机器人指令**\n"
    "> `发版 <项目> [分支]` 触发发版\n"
    "> `确认` / `取消` 确认或取消待确认的发版\n"
    "> `状态 <项目>` 查询最近一次构建\n"
    "> `列表` 查看可发版项目\n"
    "> `帮助` 显示本帮助"
)

RESULT_EMOJI = {
    "SUCCESS": "✅",
    "FAILURE": "❌",
    "UNSTABLE": "⚠️",
    "ABORTED": "🛑",
}


class PendingDeploy:
    def __init__(self, project: ProjectConfig, branch: str, expire_at: float):
        self.project = project
        self.branch = branch
        self.expire_at = expire_at


class CommandHandler:
    def __init__(self, cfg: AppConfig, wecom: WeComClient, jenkins: JenkinsClient):
        self.cfg = cfg
        self.wecom = wecom
        self.jenkins = jenkins
        self._pending: Dict[str, PendingDeploy] = {}  # userid -> 待确认发版
        self._lock = threading.Lock()

    # ---------- 入口 ----------

    def handle(self, user: str, text: str) -> None:
        """处理一条用户消息，异步回复（应用消息）。"""
        try:
            reply = self._dispatch(user, text.strip())
        except Exception:
            log.exception("处理指令异常: user=%s text=%r", user, text)
            reply = "内部错误，请查看服务日志。"
        if reply:
            self.wecom.send_markdown(user, reply)

    def _dispatch(self, user: str, text: str) -> Optional[str]:
        if not text:
            return HELP_TEXT
        parts = text.split()
        cmd = parts[0].lower()

        if cmd in ("帮助", "help", "?", "？"):
            return HELP_TEXT
        if cmd in ("列表", "projects", "list"):
            return self._list_projects()
        if cmd in ("状态", "status") and len(parts) >= 2:
            return self._status(parts[1])
        if cmd in ("发版", "部署", "deploy"):
            if len(parts) < 2:
                return "用法：`发版 <项目> [分支]`，发送 `列表` 查看项目。"
            return self._deploy(user, parts[1], parts[2] if len(parts) > 2 else None)
        if cmd in ("确认", "confirm", "yes", "y"):
            return self._confirm(user)
        if cmd in ("取消", "cancel", "no", "n"):
            return self._cancel(user)
        return f"无法识别的指令：{text}\n\n{HELP_TEXT}"

    # ---------- 各指令实现 ----------

    def _check_permission(self, user: str) -> bool:
        return not self.cfg.allowed_users or user in self.cfg.allowed_users

    def _list_projects(self) -> str:
        if not self.cfg.projects:
            return "尚未配置任何项目，请在 config.yaml 的 projects 中添加。"
        lines = ["**可发版项目**"]
        for p in self.cfg.projects.values():
            desc = f"（{p.desc}）" if p.desc else ""
            lines.append(f"> `{p.name}` → {p.job}，默认分支 {p.default_branch}{desc}")
        return "\n".join(lines)

    def _status(self, name: str) -> str:
        project = self.cfg.projects.get(name)
        if not project:
            return f"未找到项目 `{name}`，发送 `列表` 查看项目。"
        try:
            info = self.jenkins.last_build(project.job)
        except JenkinsError as e:
            return f"查询失败：{e}"
        if not info:
            return f"`{name}` 还没有任何构建记录。"
        if info.get("building"):
            return f"`{name}` 第 {info['number']} 次构建进行中…\n> [查看构建]({info['url']})"
        result = info.get("result", "UNKNOWN")
        emoji = RESULT_EMOJI.get(result, "❓")
        dur = int(info.get("duration", 0) / 1000)
        return (
            f"`{name}` 最近一次构建 #{info['number']}：{emoji} {result}，耗时 {dur}s\n"
            f"> [查看构建]({info['url']})"
        )

    def _deploy(self, user: str, name: str, branch: Optional[str]) -> str:
        if not self._check_permission(user):
            return "你没有发版权限，请联系管理员将你的 userid 加入 allowed_users。"
        project = self.cfg.projects.get(name)
        if not project:
            return f"未找到项目 `{name}`，发送 `列表` 查看项目。"
        branch = branch or project.default_branch

        if self.cfg.require_confirm:
            with self._lock:
                self._pending[user] = PendingDeploy(
                    project, branch, time.time() + self.cfg.confirm_ttl)
            return (
                f"即将发版：`{project.name}`，分支 `{branch}`\n"
                f"回复 **确认** 执行，回复 **取消** 放弃"
                f"（{self.cfg.confirm_ttl}s 内有效）。"
            )
        self._start_deploy(user, project, branch)
        return None  # _start_deploy 内部自行发送消息

    def _confirm(self, user: str) -> Optional[str]:
        with self._lock:
            pending = self._pending.pop(user, None)
        if not pending:
            return "当前没有待确认的发版。"
        if time.time() > pending.expire_at:
            return "确认已超时，请重新发起 `发版` 指令。"
        self._start_deploy(user, pending.project, pending.branch)
        return None

    def _cancel(self, user: str) -> str:
        with self._lock:
            pending = self._pending.pop(user, None)
        return "已取消。" if pending else "当前没有待确认的发版。"

    # ---------- 发版执行（后台线程） ----------

    def _build_params(self, project: ProjectConfig, branch: str) -> Optional[Dict[str, str]]:
        params = dict(project.params)
        if project.branch_param:
            params[project.branch_param] = branch
        return params or None

    def _start_deploy(self, user: str, project: ProjectConfig, branch: str) -> None:
        t = threading.Thread(
            target=self._run_deploy, args=(user, project, branch), daemon=True)
        t.start()

    def _run_deploy(self, user: str, project: ProjectConfig, branch: str) -> None:
        tag = f"`{project.name}`（分支 `{branch}`）"
        try:
            queue_url = self.jenkins.trigger(project.job, self._build_params(project, branch))
        except JenkinsError as e:
            self.wecom.send_markdown(user, f"❌ 触发 {tag} 发版失败：{e}")
            return

        self.wecom.send_markdown(user, f"🚀 已触发 {tag} 发版，排队中…")
        try:
            number, build_url = self.jenkins.wait_for_build_start(queue_url)
            self.wecom.send_markdown(
                user, f"🔨 {tag} 开始构建 #{number}\n> [查看构建]({build_url})")
            info = self.jenkins.wait_for_result(build_url)
        except JenkinsError as e:
            self.wecom.send_markdown(user, f"❌ {tag} 发版异常：{e}")
            self.wecom.send_robot_markdown(f"❌ {tag} 发版异常：{e}（发起人：{user}）")
            return

        result = info.get("result", "UNKNOWN")
        emoji = RESULT_EMOJI.get(result, "❓")
        dur = int(info.get("duration", 0) / 1000)
        msg = (
            f"{emoji} {tag} 构建 #{info['number']} 结束：**{result}**，耗时 {dur}s\n"
            f"> [查看构建]({info['url']})"
        )
        self.wecom.send_markdown(user, msg)
        self.wecom.send_robot_markdown(msg + f"\n> 发起人：{user}")
