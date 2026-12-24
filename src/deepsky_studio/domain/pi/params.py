"""WBPP 批次参数与命令生成（纯函数，零 IO）。

纪律（第三期）：
- 可执行文件、参数、输出目录、预期产物、超时与重试次数全部来自 YAML，
  代码里不写死任何 WBPP/PixInsight 参数；
- 型号隔离：每个机身的命令只允许写在 `<data_root>/deliver/pi/<机身>/` 下，
  且命令行里不得出现别的机身 id；
- 预期输出判定与命令生成分离，交给 ledger + service 校验。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

_REQUIRED_DEVICE_KEYS = ("executable", "arguments", "output_dir", "expected_outputs")


class ParamError(ValueError):
    """YAML 参数不完整或不合法。"""


@dataclass(frozen=True)
class DevicePiProfile:
    device: str
    executable: str
    arguments: tuple[str, ...]
    output_dir: str
    expected_outputs: tuple[str, ...]
    timeout_s: float = 3600.0
    max_attempts: int = 2
    label: str = ""


@dataclass(frozen=True)
class PiParams:
    schema_version: int
    devices: dict[str, DevicePiProfile]
    defaults: dict = field(default_factory=dict)

    def profile(self, device: str) -> DevicePiProfile:
        if device not in self.devices:
            raise ParamError(
                f"参数表未定义机身 {device}；已定义：{', '.join(sorted(self.devices)) or '无'}"
            )
        return self.devices[device]

    @property
    def device_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.devices))


@dataclass(frozen=True)
class PiGroup:
    """一个待处理的批次组（来自 deliver/grouped 下的 manifest）。"""

    target: str
    device: str
    group: str
    filter: str = "UNKNOWN"
    binning: int | None = None
    gain: float | None = None
    exposure_s: float = 0.0
    frames: int = 0


@dataclass(frozen=True)
class PiCommand:
    device: str
    target: str
    group: str
    argv: tuple[str, ...]
    output_dir: Path
    device_root: Path
    expected_outputs: tuple[Path, ...]
    device_roots: tuple[Path, ...] = ()

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.device, self.target, self.group)

    def as_dict(self) -> dict:
        return {
            "device": self.device,
            "target": self.target,
            "group": self.group,
            "argv": list(self.argv),
            "output_dir": str(self.output_dir),
            "expected_outputs": [str(p) for p in self.expected_outputs],
        }


def parse_params(data: dict) -> PiParams:
    """把 YAML 字典校验成 PiParams（缺字段立即报错，不猜默认值）。"""
    if not isinstance(data, dict):
        raise ParamError("参数表根节点必须是映射")
    devices_raw = data.get("devices")
    if not isinstance(devices_raw, dict) or not devices_raw:
        raise ParamError("参数表缺少 devices 段")

    defaults = data.get("defaults") or {}
    devices: dict[str, DevicePiProfile] = {}
    for device, raw in devices_raw.items():
        if not isinstance(raw, dict):
            raise ParamError(f"devices.{device} 必须是映射")
        missing = [k for k in _REQUIRED_DEVICE_KEYS if not raw.get(k)]
        if missing:
            raise ParamError(f"devices.{device} 缺少字段：{', '.join(missing)}")

        arguments = raw["arguments"]
        if not isinstance(arguments, (list, tuple)):
            raise ParamError(f"devices.{device}.arguments 必须是列表")
        expected = raw["expected_outputs"]
        if isinstance(expected, str):
            expected = [expected]
        if not isinstance(expected, (list, tuple)) or not expected:
            raise ParamError(f"devices.{device}.expected_outputs 必须是非空列表")

        devices[str(device)] = DevicePiProfile(
            device=str(device),
            executable=str(raw["executable"]),
            arguments=tuple(str(a) for a in arguments),
            output_dir=str(raw["output_dir"]),
            expected_outputs=tuple(str(e) for e in expected),
            timeout_s=float(raw.get("timeout_s", defaults.get("timeout_s", 3600.0))),
            max_attempts=int(raw.get("max_attempts", defaults.get("max_attempts", 2))),
            label=str(raw.get("label", "")),
        )
    return PiParams(
        schema_version=int(data.get("schema_version", 1)),
        devices=devices,
        defaults=dict(defaults),
    )


def _context(group: PiGroup, data_root: Path, output_dir: str) -> dict:
    return {
        "data_root": str(data_root),
        "device": group.device,
        "target": group.target,
        "group": group.group,
        "filter": group.filter,
        "binning": "" if group.binning is None else str(group.binning),
        "gain": "" if group.gain is None else f"{group.gain:g}",
        "exposure_s": f"{group.exposure_s:g}",
        "frames": str(group.frames),
        "output_dir": output_dir,
    }


def format_template(template: str, context: dict, where: str = "模板") -> str:
    try:
        return template.format(**context)
    except KeyError as exc:
        raise ParamError(
            f"{where} 使用了未知占位符 {exc.args[0]!r}；可用：{', '.join(sorted(context))}"
        ) from exc


def build_command(params: PiParams, group: PiGroup, data_root: str | Path) -> PiCommand:
    profile = params.profile(group.device)
    data_root_path = Path(data_root)
    # 第十二期：批次账本留在 deliver/pi，master 直接写 targets/<目标>/stacks/<机身>。
    device_roots = (
        data_root_path / "deliver" / "pi" / group.device,
        data_root_path / "targets" / group.target / "stacks" / group.device,
        data_root_path / "stacks" / group.device,
    )
    raw_output = format_template(profile.output_dir, _context(group, data_root_path, ""),
                                 f"devices.{group.device}.output_dir")
    output_dir = Path(raw_output)
    if not output_dir.is_absolute():
        output_dir = data_root_path / output_dir
    context = _context(group, data_root_path, str(output_dir))
    argv = (profile.executable, *(
        format_template(arg, context, f"devices.{group.device}.arguments")
        for arg in profile.arguments
    ))
    expected = tuple(
        Path(format_template(item, context, f"devices.{group.device}.expected_outputs"))
        for item in profile.expected_outputs
    )
    return PiCommand(
        device=group.device, target=group.target, group=group.group,
        argv=argv, output_dir=output_dir, device_root=device_roots[0],
        device_roots=device_roots, expected_outputs=expected,
    )


def assert_model_isolation(commands: list[PiCommand], params: PiParams) -> None:
    """型号隔离断言：命令归属机身、输出根、参数都不许串型号。"""
    problems: list[str] = []
    known = set(params.device_ids)
    for cmd in commands:
        if cmd.device not in known:
            problems.append(f"{cmd.target}/{cmd.group}: 未定义机身 {cmd.device}")
            continue
        try:
            roots = cmd.device_roots or (cmd.device_root,)
            if not any(_is_within(cmd.output_dir, root) for root in roots):
                problems.append(
                    f"{cmd.target}/{cmd.group}: 输出目录 {cmd.output_dir} 不在机身根 "
                    f"{' 或 '.join(str(r) for r in roots)} 下"
                )
        except OSError:
            problems.append(f"{cmd.target}/{cmd.group}: 无法解析输出目录 {cmd.output_dir}")
        for output in cmd.expected_outputs:
            try:
                output.relative_to(cmd.output_dir)
            except ValueError:
                problems.append(
                    f"{cmd.target}/{cmd.group}: 预期产物 {output} 不在输出目录 {cmd.output_dir} 下"
                )
        joined = " ".join(cmd.argv)
        for other in sorted(known - {cmd.device}):
            if other and other in joined:
                problems.append(
                    f"{cmd.target}/{cmd.group}: 命令行出现其它机身 id {other}（型号隔离失败）"
                )
    if problems:
        raise ParamError("型号隔离断言失败：\n- " + "\n- ".join(problems))


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def build_commands(params: PiParams, groups: list[PiGroup],
                   data_root: str | Path) -> list[PiCommand]:
    commands = [build_command(params, group, data_root)
                for group in sorted(groups, key=lambda g: (g.device, g.target, g.group))]
    assert_model_isolation(commands, params)
    return commands
