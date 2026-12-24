"""整理/入库前置检查（第九期）：把“拒绝访问”拆成可执行的诊断。

检查项：
- 源目录存在、可读；抽样文件可读/可写/未被占用、不是云占位文件；
- vault / workspace 可写（不存在时检查最近父目录，必要时创建）；
- 源与 vault 不重叠（相同或 vault 在源内时阻止默认移动）；
- 路径长度不超过 Windows 安全阈值。

每条问题都带具体路径与建议，GUI 直接展示，不再只弹“拒绝访问”。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_FITS_SUFFIXES = {".fit", ".fits", ".fts"}
_MAX_PATH = 240
_SAMPLE_LIMIT = 50
_FILE_ATTRIBUTE_OFFLINE = 0x1000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000


@dataclass(frozen=True)
class PreflightIssue:
    code: str
    severity: str            # error | warning
    path: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "path": self.path,
                "message": self.message, "hint": self.hint}

    def text(self) -> str:
        line = f"[{self.message}] {self.path}"
        return f"{line}\n  建议：{self.hint}" if self.hint else line


@dataclass
class PreflightReport:
    source: str
    vault: str
    workspace: str
    issues: list[PreflightIssue] = field(default_factory=list)
    checked_files: int = 0
    total_files: int = 0

    @property
    def blocking(self) -> bool:
        return any(issue.severity == "error" for issue in self.issues)

    @property
    def errors(self) -> list[PreflightIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[PreflightIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    def as_dict(self) -> dict:
        return {
            "source": self.source, "vault": self.vault, "workspace": self.workspace,
            "blocking": self.blocking, "checked_files": self.checked_files,
            "total_files": self.total_files,
            "issues": [issue.as_dict() for issue in self.issues],
            "errors_text": self.errors_text(),
        }

    def errors_text(self) -> str:
        return "\n".join(issue.text() for issue in self.issues)


class PreflightError(ValueError):
    """默认移动被前置检查阻止；errors 保留每条问题的路径与建议。"""

    def __init__(self, report: PreflightReport):
        self.report = report
        super().__init__(report.errors_text() or "整理前置检查未通过")


class PreflightService:
    def check(self, source: str | Path, vault: str | Path,
              workspace: str | Path, max_path: int = _MAX_PATH) -> PreflightReport:
        source_path = Path(source).expanduser()
        vault_path = Path(vault).expanduser()
        workspace_path = Path(workspace).expanduser()
        report = PreflightReport(str(source_path), str(vault_path), str(workspace_path))

        self._check_path_length(report, source_path, "源目录", max_path)
        self._check_path_length(report, vault_path, "vault", max_path)
        self._check_path_length(report, workspace_path, "workspace", max_path)

        if len(str(source_path)) > max_path:
            # 路径本身已超限，不再做 stat/遍历，避免 ENAMETOOLONG 掩盖真正的问题。
            pass
        elif not source_path.exists():
            report.issues.append(PreflightIssue(
                "SOURCE_MISSING", "error", str(source_path), "源目录不存在",
                "确认素材已下载，或重新选择源目录。"))
        elif not source_path.is_dir():
            report.issues.append(PreflightIssue(
                "SOURCE_NOT_DIR", "error", str(source_path), "源路径不是目录",
                "选择包含素材的文件夹。"))
        elif not os.access(source_path, os.R_OK | os.X_OK):
            report.issues.append(PreflightIssue(
                "SOURCE_UNREADABLE", "error", str(source_path), "源目录不可读（权限不足）",
                "检查目录权限（Linux: chmod +rX），或先把素材复制到本地可读目录。"))
        else:
            self._check_files(report, source_path, max_path)

        self._check_writable_dir(report, vault_path, "vault", "VAULT_NOT_WRITABLE")
        self._check_writable_dir(report, workspace_path, "workspace",
                                 "WORKSPACE_NOT_WRITABLE")
        self._check_overlap(report, source_path, vault_path, workspace_path)
        return report

    # --- 单目录校验（配置保存时也用） ---
    def validate_root(self, path: str | Path, label: str) -> list[PreflightIssue]:
        target = Path(path).expanduser()
        if str(path).strip():
            try:
                target = target.resolve()
            except OSError:
                pass
        issues: list[PreflightIssue] = []
        if not str(target).strip():
            return [PreflightIssue("PATH_EMPTY", "error", "", f"{label} 路径为空",
                                   f"选择 {label} 所在目录。")]
        if len(str(target)) > _MAX_PATH:
            issues.append(PreflightIssue(
                "PATH_TOO_LONG", "error", str(target),
                f"{label} 路径过长（{len(str(target))} > {_MAX_PATH}）",
                "换一个更短的目录，避免 Windows 移动失败。"))
            return issues
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            issues.append(PreflightIssue(
                "PATH_NOT_CREATABLE", "error", str(target),
                f"{label} 目录无法创建：{exc}", "换一个有写权限的目录。"))
            return issues
        if not os.access(target, os.W_OK):
            issues.append(PreflightIssue(
                "PATH_NOT_WRITABLE", "error", str(target),
                f"{label} 目录不可写（只读或被占用）",
                "取消只读属性/换目录，或关闭占用该目录的同步/杀毒软件后重试。"))
        return issues

    # --- 内部 ---
    @staticmethod
    def _check_path_length(report: PreflightReport, path: Path, label: str,
                           max_path: int) -> None:
        if len(str(path)) > max_path:
            report.issues.append(PreflightIssue(
                "PATH_TOO_LONG", "error", str(path),
                f"{label} 路径过长（{len(str(path))} > {max_path}）",
                "缩短 vault/workspace 路径或改用更短的目标名。"))

    def _check_files(self, report: PreflightReport, source: Path, max_path: int) -> None:
        sampled = 0
        for path in _iter_frames(source):
            report.total_files += 1
            if sampled >= _SAMPLE_LIMIT:
                continue
            sampled += 1
            report.checked_files = sampled
            if len(str(path)) > max_path:
                report.issues.append(PreflightIssue(
                    "PATH_TOO_LONG", "error", str(path),
                    f"文件路径过长（{len(str(path))} > {max_path}）",
                    "缩短目标名或换更浅的源目录。"))
            if not os.access(path, os.R_OK):
                report.issues.append(PreflightIssue(
                    "FILE_UNREADABLE", "error", str(path), "文件不可读",
                    "检查文件权限，或重新从相机/云盘下载。"))
                continue
            if not os.access(path, os.W_OK):
                report.issues.append(PreflightIssue(
                    "FILE_READONLY", "error", str(path), "文件只读，移动会失败",
                    "去掉只读属性；或改用「仅入库/索引」保留原地文件。"))
            if _is_cloud_placeholder(path):
                report.issues.append(PreflightIssue(
                    "FILE_CLOUD_PLACEHOLDER", "error", str(path), "文件仍是云占位，未下载到本地",
                    "先在云盘客户端里“保持本地副本/下载”，再执行整理。"))
                continue
            try:
                with open(path, "rb") as handle:
                    handle.read(1)
            except OSError as exc:
                report.issues.append(PreflightIssue(
                    "FILE_LOCKED", "error", str(path), f"文件被占用或无法读取：{exc}",
                    "关闭正在使用该文件的软件（PI/看图/同步客户端）后重试。"))
        if report.total_files == 0:
            report.issues.append(PreflightIssue(
                "NO_FRAMES", "warning", str(source), "源目录没有 .fit/.fits/.fts 文件",
                "确认素材已下载；如果只需要入库，可先放好文件再试。"))
        for index, path in enumerate(source.rglob("*.icloud")):
            if index >= 5:
                break
            report.issues.append(PreflightIssue(
                "FILE_CLOUD_PLACEHOLDER", "error", str(path),
                "云占位文件（尚未下载到本地）",
                "在云盘客户端里选择“保持本地副本/下载”后再整理。"))

    @staticmethod
    def _check_writable_dir(report: PreflightReport, path: Path, label: str,
                            code: str) -> None:
        try:
            exists = path.exists()
        except OSError as exc:
            report.issues.append(PreflightIssue(
                code, "error", str(path), f"{label} 路径无法访问：{exc}",
                "缩短路径或换一个有写权限的目录。"))
            return
        if exists:
            if not path.is_dir():
                report.issues.append(PreflightIssue(
                    code, "error", str(path), f"{label} 不是目录",
                    "选择一个文件夹。"))
            elif not os.access(path, os.W_OK):
                report.issues.append(PreflightIssue(
                    code, "error", str(path), f"{label} 不可写（只读或被占用）",
                    "关闭只读属性/同步占用，或在配置页换一个有写权限的目录。"))
            return
        parent = path.parent
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if os.access(parent, os.W_OK):
            report.issues.append(PreflightIssue(
                code, "warning", str(path), f"{label} 尚未创建",
                f"执行时会自动创建；父目录 {parent} 可写。"))
        else:
            report.issues.append(PreflightIssue(
                code, "error", str(path), f"{label} 无法创建（父目录不可写）",
                f"换目录，或给 {parent} 写权限。"))

    @staticmethod
    def _check_overlap(report: PreflightReport, source: Path, vault: Path,
                       workspace: Path) -> None:
        try:
            source_r = source.resolve()
            vault_r = vault.resolve()
            workspace_r = workspace.resolve()
        except OSError:
            return
        if source_r == vault_r:
            report.issues.append(PreflightIssue(
                "SOURCE_IS_VAULT", "error", str(source_r),
                "源目录与 vault 相同，默认移动会原地打转/覆盖",
                "改用「仅入库/索引」，或把 vault 指到另一个目录。"))
        elif _is_relative_to(vault_r, source_r):
            report.issues.append(PreflightIssue(
                "VAULT_INSIDE_SOURCE", "error", str(vault_r),
                "vault 位于源目录内，整理会把目标目录当成素材反复扫描",
                "把 vault 指到源目录之外，或改用「仅入库/索引」。"))
        elif _is_relative_to(source_r, vault_r):
            report.issues.append(PreflightIssue(
                "SOURCE_INSIDE_VAULT", "warning", str(source_r),
                "源目录在 vault 内",
                "可以继续整理到 targets/；若素材已就位，用「仅入库/索引」更快。"))
        if _is_relative_to(workspace_r, source_r) or _is_relative_to(source_r, workspace_r):
            report.issues.append(PreflightIssue(
                "WORKSPACE_OVERLAP", "warning", str(workspace_r),
                "workspace 与源目录重叠，工作产物可能被当成素材",
                "把 workspace 放到源目录之外。"))


def _iter_frames(root: Path):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in _FITS_SUFFIXES:
            yield path


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _is_cloud_placeholder(path: Path) -> bool:
    name = path.name.lower()
    if name.startswith(".") and name.endswith(".icloud"):
        return True
    if name.endswith(".fit.icloud") or name.endswith(".fits.icloud"):
        return True
    try:
        stat = path.stat()
    except OSError:
        return False
    attrs = int(getattr(stat, "st_file_attributes", 0))
    return bool(attrs & (_FILE_ATTRIBUTE_OFFLINE | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS))
