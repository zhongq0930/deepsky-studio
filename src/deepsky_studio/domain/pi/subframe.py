"""SubframeSelector 批量脚本参数（纯函数，零 IO）。

纪律（第七期）：
- PJSR API 名称、参数键与 PI 命令行开关随 PixInsight 版本变化，一律放
  `resources/pi/subframe_defaults.yaml`，Python 侧不写死任何未验证的参数名；
- 生成 `subframe.js` 与 `run_subframe.bat` 时只做占位符替换，模板里的
  JS 大括号原样保留（用 {key} 精确替换，不做 str.format）；
- 参数表与模板都由用户可改；`--script` 可整体覆盖为用户自己的筛片脚本。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_REQUIRED_KEYS = ("executable", "arguments", "script_name", "batch_name",
                  "output_csv", "pjscr_template", "batch_script_name",
                  "batch_batch_name", "batch_template")
_TOKEN_RE = re.compile(r"\{([a-z_]+)\}")


class SubframeParamError(ValueError):
    """subframe_defaults.yaml 缺字段或不合法。"""


@dataclass(frozen=True)
class SubframeParams:
    schema_version: int
    executable: str
    arguments: tuple[str, ...]
    script_name: str
    batch_name: str
    output_csv: str
    pjscr_template: str
    batch_script_name: str
    batch_batch_name: str
    batch_template: str
    timeout_s: float = 3600.0
    batch_timeout_s: float = 21600.0
    label: str = ""

    def as_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "executable": self.executable,
            "arguments": list(self.arguments),
            "script_name": self.script_name,
            "batch_name": self.batch_name,
            "output_csv": self.output_csv,
            "batch_script_name": self.batch_script_name,
            "batch_batch_name": self.batch_batch_name,
            "timeout_s": self.timeout_s,
            "batch_timeout_s": self.batch_timeout_s,
            "label": self.label,
        }


def parse_subframe_params(data: dict) -> SubframeParams:
    if not isinstance(data, dict):
        raise SubframeParamError("参数表根节点必须是映射")
    missing = [key for key in _REQUIRED_KEYS if not data.get(key)]
    if missing:
        raise SubframeParamError(f"参数表缺少字段：{', '.join(missing)}")
    arguments = data["arguments"]
    if not isinstance(arguments, (list, tuple)) or not arguments:
        raise SubframeParamError("arguments 必须是非空列表")
    return SubframeParams(
        schema_version=int(data.get("schema_version", 1)),
        executable=str(data["executable"]),
        arguments=tuple(str(a) for a in arguments),
        script_name=str(data["script_name"]),
        batch_name=str(data["batch_name"]),
        output_csv=str(data["output_csv"]),
        pjscr_template=str(data["pjscr_template"]),
        batch_script_name=str(data["batch_script_name"]),
        batch_batch_name=str(data["batch_batch_name"]),
        batch_template=str(data["batch_template"]),
        timeout_s=float(data.get("timeout_s", 3600.0)),
        batch_timeout_s=float(data.get("batch_timeout_s", 21600.0)),
        label=str(data.get("label", "")),
    )


def render_template(template: str, context: dict[str, str]) -> str:
    """只替换 {已知键}；其它大括号（JS 代码）原样保留。"""
    def _replace(match: re.Match) -> str:
        key = match.group(1)
        return context[key] if key in context else match.group(0)

    return _TOKEN_RE.sub(_replace, template)


def script_context(group, group_dir: str, csv_path: str) -> dict[str, str]:
    return {
        "group_dir": group_dir,
        "csv_path": csv_path,
        "target": str(group.target),
        "device": str(group.device),
        "group": str(group.group),
        "filter": str(group.filter),
        "exposure_s": f"{float(group.exposure_s or 0.0):g}",
        "frames": str(group.frames),
        "gain": "" if group.gain is None else f"{group.gain:g}",
        "binning": "" if group.binning is None else str(group.binning),
    }


def build_batch(params: SubframeParams, script_path: str) -> str:
    """生成 Windows 批处理：执行 PI 并加载本组 subframe.js。

    命令行开关来自 YAML（待实机验证），这里只拼装。
    """
    context = {"script": script_path}
    argv = [render_template(params.executable, context)]
    argv.extend(render_template(arg, context) for arg in params.arguments)
    lines = [
        "@echo off",
        "REM 待实机验证：PixInsight 命令行开关以本机版本为准（见 subframe_defaults.yaml）",
        " ".join(f'"{item}"' if " " in item else item for item in argv),
    ]
    return "\r\n".join(lines) + "\r\n"
