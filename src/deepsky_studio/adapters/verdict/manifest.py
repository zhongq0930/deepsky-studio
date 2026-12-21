"""外部筛片结论读取（PI SubframeSelector CSV / AstroStack CSV 报告）。

只输出「通过 / 判废」两种结论；导入层据此把判废帧标为 EXTERNAL_REJECTED，
有效积分只累计通过帧。没有清单时导入层按全部通过并标“未筛”。
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

_FILE_KEYS = (
    "file", "filename", "file name", "file_name", "path", "subframe",
    "文件", "文件名", "图片", "名称",
)
_STATUS_KEYS = (
    "approved", "accepted", "keep", "selected",
    "status", "verdict", "判定", "结果", "状态", "筛片结果", "是否保留", "保留",
)
_REJECTED_KEYS = ("rejected", "reject", "is_rejected", "bad", "判废", "是否判废")
_REASON_KEYS = ("reject_reason", "reason", "原因", "备注", "说明")
_WEIGHT_KEYS = ("weight", "权重")

_ACCEPT_TOKENS = {
    "1", "TRUE", "YES", "Y", "OK", "PASS", "PASSED", "ACCEPTED", "ACCEPT",
    "KEEP", "GOOD", "通过", "保留", "正常", "合格", "是",
}
_REJECT_TOKENS = {
    "0", "FALSE", "NO", "N", "FAIL", "FAILED", "REJECTED", "REJECT", "BAD",
    "NG", "判废", "否", "不合格",
}


def _norm_key(value: object) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _truthy(value: object) -> bool:
    if value is None:
        return False
    text = str(value).strip().upper()
    if not text:
        return False
    if text in _REJECT_TOKENS:
        return False
    if text in _ACCEPT_TOKENS:
        return True
    try:
        return float(text) != 0.0
    except ValueError:
        return True


def _parse_status(value: object) -> bool:
    text = str(value or "").strip().upper()
    if not text:
        return True
    if text in _ACCEPT_TOKENS:
        return True
    if text in _REJECT_TOKENS:
        return False
    try:
        return float(text) != 0.0
    except ValueError:
        # 文本判定（AstroStack 常见：OK / BAD / 拖尾 / 云）——非 OK 一律判废
        return False


@dataclass(frozen=True)
class FrameVerdict:
    accepted: bool
    reason: str | None = None
    source: str = ""


class VerdictManifest:
    def __init__(self, verdicts: dict[str, FrameVerdict], source: str):
        self._by_key = verdicts
        self._unique = list({id(v): v for v in verdicts.values()}.values())
        self.source = source

    @property
    def count(self) -> int:
        return len(self._unique)

    @property
    def rejected_count(self) -> int:
        return sum(1 for v in self._unique if not v.accepted)

    @property
    def accepted_count(self) -> int:
        return self.count - self.rejected_count

    def status_for(self, file_path: str | Path) -> FrameVerdict | None:
        p = Path(file_path)
        keys = [
            str(p).replace("\\", "/").lower(),
            p.name.lower(),
        ]
        for key in keys:
            if key in self._by_key:
                return self._by_key[key]
        return None

    @classmethod
    def load(cls, path: str | Path) -> "VerdictManifest":
        p = Path(path)
        if p.is_dir():
            candidates = sorted([*p.glob("*.csv"), *p.glob("*.txt"), *p.glob("*.tsv")])
            if not candidates:
                raise FileNotFoundError(f"{p} 下没有 CSV/TXT 筛片清单")
            preferred = [c for c in candidates
                         if "筛选" in c.name or "subframe" in c.name.lower()]
            p = (preferred or candidates)[0]
        if not p.is_file():
            raise FileNotFoundError(f"筛片清单不存在：{p}")
        if p.suffix.lower() == ".json":
            return cls._load_json(p)
        return cls._load_csv(p)

    @classmethod
    def _load_csv(cls, path: Path) -> "VerdictManifest":
        text = _read_text(path)
        lines = [ln for ln in text.splitlines()
                 if ln.strip() and not ln.lstrip().startswith("#")]
        if not lines:
            raise ValueError(f"筛片清单为空：{path}")

        sample = "\n".join(lines[:5])
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        except csv.Error:
            dialect = None
        stream = io.StringIO("\n".join(lines))
        reader = csv.DictReader(stream, dialect=dialect) if dialect else csv.DictReader(stream)
        headers = {_norm_key(h): h for h in (reader.fieldnames or [])}
        file_key = _first_header(headers, _FILE_KEYS)
        if file_key is None:
            raise ValueError(f"筛片清单缺少文件列：{path}")
        status_key = _first_header(headers, _STATUS_KEYS)
        rejected_key = _first_header(headers, _REJECTED_KEYS)
        reason_key = _first_header(headers, _REASON_KEYS)
        weight_key = _first_header(headers, _WEIGHT_KEYS)

        source = _detect_source(headers)
        verdicts: dict[str, FrameVerdict] = {}
        for row in reader:
            file_value = str(row.get(headers[file_key]) or "").strip()
            if not file_value:
                continue
            accepted = True
            status_text = ""
            if rejected_key and _truthy(row.get(headers[rejected_key])):
                accepted = False
                status_text = str(row.get(headers[rejected_key])).strip()
            elif status_key:
                status_text = str(row.get(headers[status_key]) or "").strip()
                accepted = _parse_status(status_text)
            elif weight_key:
                accepted = _truthy(row.get(headers[weight_key]))

            reason = None
            if not accepted:
                reason = (str(row.get(headers[reason_key]) or "").strip()
                          if reason_key else "") or None
                if not reason:
                    reason = f"外部筛片判废（{status_text or source}）"
            verdict = FrameVerdict(accepted=accepted, reason=reason, source=source)
            _store(verdicts, file_value, verdict)
        return cls(verdicts, source)

    @classmethod
    def _load_json(cls, path: Path) -> "VerdictManifest":
        import json

        data = json.loads(_read_text(path))
        if isinstance(data, dict):
            rows = data.get("frames") or data.get("results") or data.get("files") or []
        else:
            rows = data
        if not isinstance(rows, list):
            raise ValueError(f"无法识别的 JSON 筛片清单：{path}")

        verdicts: dict[str, FrameVerdict] = {}
        source = "JSON"
        for row in rows:
            if not isinstance(row, dict):
                continue
            normalized = {_norm_key(k): v for k, v in row.items()}
            file_key = _first_header(normalized, _FILE_KEYS)
            if file_key is None:
                continue
            file_value = str(normalized[file_key] or "").strip()
            if not file_value:
                continue
            status_key = _first_header(normalized, _STATUS_KEYS)
            rejected_key = _first_header(normalized, _REJECTED_KEYS)
            if rejected_key:
                accepted = not _truthy(normalized[rejected_key])
            elif status_key:
                accepted = _parse_status(normalized[status_key])
            else:
                accepted = True
            reason = "外部筛片判废" if not accepted else None
            _store(verdicts, file_value, FrameVerdict(accepted, reason, source))
        return cls(verdicts, source)


def _read_text(path: Path) -> str:
    for encoding in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _first_header(headers: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        if key in headers:
            return key
    return None


def _detect_source(headers: dict[str, str]) -> str:
    keys = set(headers)
    if any(k in keys for k in ("判定", "文件", "筛片结果")):
        return "AstroStack"
    if any(k in keys for k in ("approved", "weight", "fwhm", "eccentricity")):
        return "PI SubframeSelector"
    return "CSV"


def _store(verdicts: dict[str, FrameVerdict], file_value: str, verdict: FrameVerdict) -> None:
    full = file_value.replace("\\", "/").lower()
    base = Path(file_value).name.lower()
    verdicts.setdefault(full, verdict)
    verdicts.setdefault(base, verdict)
