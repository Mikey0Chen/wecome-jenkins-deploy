"""配置加载：从 YAML 文件读取企业微信、Jenkins、项目映射等配置。"""
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml


@dataclass
class WeComConfig:
    corp_id: str
    agent_id: int
    secret: str
    token: str
    encoding_aes_key: str
    # 可选：群机器人 webhook，发版结果会同时推送到群
    robot_webhook: str = ""


@dataclass
class JenkinsConfig:
    url: str
    user: str
    api_token: str
    # 等待构建出队 / 构建完成的超时（秒）
    queue_timeout: int = 300
    build_timeout: int = 1800


@dataclass
class ProjectConfig:
    name: str                     # 聊天中使用的项目名，如 "订单服务"
    job: str                      # Jenkins job 名，支持文件夹形式 "folder/job"
    branch_param: str = "BRANCH"  # 分支对应的构建参数名；为空表示无参构建
    default_branch: str = "master"
    params: Dict[str, str] = field(default_factory=dict)  # 其他固定构建参数
    desc: str = ""


@dataclass
class AppConfig:
    wecom: WeComConfig
    jenkins: JenkinsConfig
    projects: Dict[str, ProjectConfig]
    # 允许发版的企业微信 userid 列表；为空表示所有人可用
    allowed_users: List[str] = field(default_factory=list)
    # 发版是否需要二次确认（回复 "确认" 才真正触发）
    require_confirm: bool = True
    confirm_ttl: int = 120  # 确认有效期（秒）
    listen_host: str = "0.0.0.0"
    listen_port: int = 8000


def load_config(path: Optional[str] = None) -> AppConfig:
    path = path or os.environ.get("WJD_CONFIG", "config.yaml")
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    wecom = WeComConfig(**raw["wecom"])
    jenkins = JenkinsConfig(**raw["jenkins"])

    projects: Dict[str, ProjectConfig] = {}
    for item in raw.get("projects", []):
        p = ProjectConfig(**item)
        projects[p.name] = p

    return AppConfig(
        wecom=wecom,
        jenkins=jenkins,
        projects=projects,
        allowed_users=raw.get("allowed_users", []) or [],
        require_confirm=raw.get("require_confirm", True),
        confirm_ttl=raw.get("confirm_ttl", 120),
        listen_host=raw.get("listen_host", "0.0.0.0"),
        listen_port=raw.get("listen_port", 8000),
    )
