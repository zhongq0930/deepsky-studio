#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
local.py —— 本地磁盘文件去重 Provider（deepsky cloud）

子命令：
  scan  递归扫描本地目录，计算文件 md5 写入本地 SQLite
  plan  基于本地索引生成去重计划 CSV（只生成报告，不动文件）
  apply 读 plan CSV，把重复文件移动到回收目录（软删除）或直接删除
  check 只读体检：数据根/扫描根是否重叠、回收目录里是否混入工具状态文件

工具状态文件（index.db / staging.db / 计划 CSV / .env 等，见 cloud/state_files.py）
不参与扫描、判重和搬运；数据根必须放在扫描范围之外，否则 scan 直接拒绝。

与网盘 Provider 的差异：
  - 无需 auth/init，纯本地操作
  - 文件系统不提供 md5，scan 阶段逐文件计算（大文件会慢）
  - 默认 move 到扫描根目录下的 _dedupe_trash，可随时手动搬回还原
  - delete 是真删除（Windows 下不进回收站），请优先用 move

用法示例：
  deepsky cloud local scan D:\\photos
  deepsky cloud local plan
  deepsky cloud local apply <数据根>/cloud/local/dedupe_plan.csv --mode move
  deepsky cloud local apply <数据根>/cloud/local/dedupe_plan.csv --mode move --dry-run
"""

from __future__ import annotations
import os, sys, csv, json, time, sqlite3, hashlib, shutil, argparse
from pathlib import Path
from collections import defaultdict
from datetime import datetime

from ..state_files import find_state_files, is_state_file, is_state_path, strip_trash_suffix

def _default_data_dir() -> Path:
    """默认数据目录：<数据根>/cloud/local（CLI 会用 --data-root 覆盖）。"""
    base = os.environ.get("DEEPSKY_DATA_ROOT")
    root = Path(base) if base else Path.cwd() / ".deepsky-studio"
    return root / "cloud" / "local"


DATA = _default_data_dir()
DB_FILE = DATA / "index.db"
JOURNAL_FILE = DATA / "apply_done.jsonl"    # 已成功处理的路径，重跑时跳过（续传）
FAILED_FILE = DATA / "apply_failed.csv"     # 本次执行中失败/已变化的文件
PLAN_FILE = DATA / "dedupe_plan.csv"
TRASH_DIRNAME = "_dedupe_trash"             # 回收目录名，scan/plan 一律忽略其内容

REQUIRES: tuple[str, ...] = ()


def configure(data_dir: str | Path) -> None:
    """切换本地索引/计划文件的位置（CLI 按 <数据根>/cloud/local/ 调用）。"""
    global DATA, DB_FILE, JOURNAL_FILE, FAILED_FILE, PLAN_FILE
    DATA = Path(data_dir)
    DATA.mkdir(parents=True, exist_ok=True)
    DB_FILE = DATA / "index.db"
    JOURNAL_FILE = DATA / "apply_done.jsonl"
    FAILED_FILE = DATA / "apply_failed.csv"
    PLAN_FILE = DATA / "dedupe_plan.csv"

CHUNK = 100       # apply 每批处理条数
HASH_BLOCK = 1 << 20


# --------------------------------------------------------------------------- #
# SQLite 索引
# --------------------------------------------------------------------------- #

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path  TEXT PRIMARY KEY,     -- 本地绝对路径
    size  INTEGER NOT NULL,
    md5   TEXT NOT NULL,
    mtime REAL NOT NULL,        -- os.stat 的 st_mtime（浮点，未变化的文件两次取值一致）
    ts    INTEGER NOT NULL      -- 入库时间
);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE INDEX IF NOT EXISTS idx_files_md5 ON files(md5);
CREATE TABLE IF NOT EXISTS scan_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def db() -> sqlite3.Connection:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_FILE)
    con.executescript(SCHEMA)
    return con


def _set_meta(con: sqlite3.Connection, key: str, value) -> None:
    con.execute("INSERT OR REPLACE INTO scan_meta VALUES (?, ?)", (key, str(value)))
    con.commit()


def _get_meta(key: str):
    con = db()
    row = con.execute("SELECT value FROM scan_meta WHERE key=?", (key,)).fetchone()
    con.close()
    return row[0] if row else None


def _is_trash(path: str) -> bool:
    norm = path.replace("\\", "/")
    return any(part == TRASH_DIRNAME for part in norm.split("/"))


def _path_has_prefix(path: str, prefix: str) -> bool:
    """按路径分量判断前缀（兼容 Windows 反斜杠），避免 /work 命中 /workshop。"""
    p = path.replace("\\", "/").rstrip("/")
    a = prefix.replace("\\", "/").rstrip("/")
    if not a:
        return True
    return p == a or p.startswith(a + "/")


def _overlaps(a: str | Path, b: str | Path) -> bool:
    """两个目录是否相同或互相嵌套（任一方向包含即算重叠）。"""
    pa, pb = Path(a).resolve(), Path(b).resolve()
    return pa == pb or pa.is_relative_to(pb) or pb.is_relative_to(pa)


def _data_root() -> Path:
    """工具数据根（DATA 是 <数据根>/cloud/<网盘>，这里回退到真正的数据根）。"""
    data = Path(DATA).resolve()
    if data.name in ("local", "baidu", "115") and data.parent.name == "cloud":
        return data.parent.parent
    return data


def _check_roots_outside_data(roots: list[str]) -> None:
    """数据根落在扫描根内部（或扫描根落在数据根内部）时拒绝扫描。

    状态文件（index.db / staging.db / 计划 CSV / .env）一旦进入索引，就会被
    size+md5 判重逻辑当成普通文件，重复时搬进 `_dedupe_trash`（0.7.4 修复）。
    """
    data = _data_root()
    for root in roots:
        if _overlaps(root, data):
            raise SystemExit(
                f"[ERROR] 扫描根 {root} 与工具数据根 {data} 重叠\n"
                "[ERROR] 数据根不能放在被扫描目录（含网盘同步目录）内部："
                "否则 index.db / staging.db / 计划 CSV / .env 会被当成普通文件参与去重，"
                "重复时会被搬进 _dedupe_trash。\n"
                "[ERROR] 请把 --data-root 指到扫描范围之外（例如 D:\\deepsky-data），再重跑 scan；"
                "已混入回收目录的状态文件可用 `deepsky cloud local check` 查看恢复提示"
            )


def _trash_state_files(roots: list[str]) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        trash = Path(root) / TRASH_DIRNAME
        if trash.is_dir():
            found.extend(find_state_files(trash))
    return found


def _report_trash_state_files(roots: list[str], limit: int = 5) -> list[Path]:
    """只报告回收目录里的工具状态文件，并给出恢复提示；不动任何文件。"""
    found = _trash_state_files(roots)
    if not found:
        return []
    print(f"[检查] ⚠ 回收目录里发现工具状态文件 {len(found)} 个（疑似历史版本误判为重复文件）：")
    for p in found[:limit]:
        print(f"    {p}")
    if len(found) > limit:
        print(f"    ... 其余 {len(found) - limit} 个省略")
    example = found[0]
    restored = strip_trash_suffix(example.name)
    target = _data_root() / "cloud" / "<网盘>" / restored
    print("[检查] 工具不会自动移动/删除回收目录里的内容；确认后请手动搬回数据根，例如：")
    print(f'    move "{example}" "{target}"')
    print("[检查] 若同名文件仍在数据根使用中，先备份再替换；-wal/-shm 旁路文件需成对恢复。\n")
    return found


def _scan_roots_meta() -> list:
    """读取 scan 记录的多根目录；兼容旧版本只有单个 scan_root 的索引。"""
    raw = _get_meta("scan_roots")
    if raw:
        try:
            v = json.loads(raw)
        except (ValueError, TypeError):
            v = None
        if isinstance(v, list) and v:
            return [str(x) for x in v if x]
    r = _get_meta("scan_root")
    return [r] if r else []


# --------------------------------------------------------------------------- #
# scan：递归扫描 + 计算 md5
# --------------------------------------------------------------------------- #

def _md5_of(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(HASH_BLOCK), b""):
            h.update(block)
    return h.hexdigest()


def cmd_scan(args):
    roots = []
    for raw in (args.root if isinstance(args.root, (list, tuple)) else [args.root]):
        root = str(Path(raw).resolve())
        if not os.path.isdir(root):
            raise SystemExit(f"[ERROR] 目录不存在或不是目录: {root}")
        if root not in roots:
            roots.append(root)
    min_size = args.min_size
    _check_roots_outside_data(roots)

    con = db()
    # 只清理本次扫描根下的旧索引；多个下载目录可以累积在同一个库里
    for root in roots:
        if root == os.sep:                 # 扫描整盘/根目录：匹配所有绝对路径
            prefix = root
        else:
            prefix = root.rstrip(os.sep) + os.sep
        con.execute(
            "DELETE FROM files WHERE path = ? OR substr(path, 1, ?) = ?",
            (root, len(prefix), prefix),
        )
    con.commit()
    _set_meta(con, "scan_status", "running")
    cur = con.cursor()

    print(f"[scan] roots={roots}  最小文件={min_size} 字节（小于此值不参与去重）")
    total, hashed, skipped, errors, state_skipped = 0, 0, 0, 0, 0
    t0 = time.time()

    def walk(root):
        for dirpath, dirnames, filenames in os.walk(root):
            # 剪枝：回收目录（以及任何名为 _dedupe_trash 的子目录）不进索引
            dirnames[:] = [d for d in dirnames if d != TRASH_DIRNAME]
            yield dirpath, filenames

    rows = []
    for root in roots:
        for dirpath, filenames in walk(root):
            for name in filenames:
                total += 1
                p = os.path.join(dirpath, name)
                if is_state_file(name):   # 工具状态文件不参与判重（0.7.4）
                    state_skipped += 1
                    continue
                try:
                    st = os.stat(p)
                except OSError as e:
                    errors += 1
                    print(f"  [跳过] stat 失败 {p}: {e}")
                    continue
                if not os.path.isfile(p):   # 符号链接指向目录等异常情况
                    skipped += 1
                    continue
                if st.st_size < min_size:
                    skipped += 1
                    continue
                try:
                    md5 = _md5_of(p)
                except OSError as e:
                    errors += 1
                    print(f"  [跳过] 读取失败 {p}: {e}")
                    continue
                hashed += 1
                rows.append((p, st.st_size, md5, st.st_mtime, int(time.time())))
                if hashed % 200 == 0:
                    cur.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)", rows)
                    con.commit()
                    rows = []
                    print(f"  已哈希 {hashed} 个文件（跳过 {skipped}，错误 {errors}，"
                          f"用时 {time.time() - t0:.0f}s）")
    if rows:
        cur.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)", rows)
        con.commit()

    _set_meta(con, "scan_status", "done")
    _set_meta(con, "scan_roots", json.dumps(roots, ensure_ascii=False))
    _set_meta(con, "scan_root", roots[0])   # 兼容旧逻辑：默认回收目录仍取第一个根
    _set_meta(con, "scan_finished_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    con.close()
    print(f"[scan 完成] 共 {total} 个文件，参与去重 {hashed}，跳过 {skipped}，错误 {errors}"
          + (f"，忽略工具状态文件 {state_skipped}" if state_skipped else "")
          + f"，用时 {time.time() - t0:.0f}s")
    print(f"[scan 完成] 扫描根 {roots}，索引 → {DB_FILE}\n")
    _report_trash_state_files(roots)


# --------------------------------------------------------------------------- #
# plan：判重 + 报告
# --------------------------------------------------------------------------- #

def _fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.2f}{unit}" if unit != "B" else f"{n}{unit}"
        n /= 1024
    return f"{n:.2f}PB"


def cmd_plan(args):
    min_size = args.min_size
    strategy = args.strategy or "shallow"
    keep_paths = [p.strip() for p in (args.keep_paths or "").split(",") if p.strip()]

    status = _get_meta("scan_status")
    if status == "running" and not args.allow_partial:
        raise SystemExit(
            "[ERROR] 上次 scan 中途中断，索引不完整（保留项可能选错），已拒绝生成计划\n"
            "[ERROR] 请重新运行 scan；确认无碍可加 --allow-partial 强制生成"
        )
    if status is None:
        print("[plan] 提示: 索引未记录扫描状态，无法确认是否完整")

    roots = _scan_roots_meta()
    if roots:
        print(f"[plan] 扫描根: {', '.join(roots)}")
        if any(_overlaps(r, _data_root()) for r in roots):
            print(f"[plan] ⚠ 数据根 {_data_root()} 位于扫描根内部；"
                  "状态文件已排除，但建议把 --data-root 移到网盘/扫描目录之外")

    con = db()
    rows = con.execute("SELECT path, size, md5, mtime FROM files WHERE size>=?", (min_size,)).fetchall()
    con.close()
    rows = [r for r in rows if not _is_trash(r[0])]   # 双保险：忽略回收目录内容
    state_rows = [r for r in rows if is_state_path(r[0])]
    rows = [r for r in rows if not is_state_path(r[0])]   # 双保险：工具状态文件不参与判重
    if state_rows:
        print(f"[plan] 已从索引排除工具状态文件 {len(state_rows)} 个（index.db / staging.db / "
              "计划 CSV / .env 等）")

    # 两段判重：先按大小分组，再在同大小里按 md5 分组
    by_size: dict[int, list] = defaultdict(list)
    for r in rows:
        by_size[r[1]].append(r)

    groups = []
    for bucket in by_size.values():
        if len(bucket) < 2:
            continue
        by_md5: dict[str, list] = defaultdict(list)
        for r in bucket:
            by_md5[r[2]].append(r)
        for g in by_md5.values():
            if len(g) > 1:
                groups.append(g)

    def rank_key(r: tuple):
        path, size, md5, mtime = r
        depth = path.count("\\") + path.count("/")
        if strategy == "by_path" and keep_paths:
            hit = 0 if any(_path_has_prefix(path, p) for p in keep_paths) else 1
            return (hit, depth, mtime, path.replace("\\", "/"))
        if strategy == "oldest":
            return (mtime, depth, path.replace("\\", "/"))
        # shallow 默认：路径越浅越先；同层按 mtime 最早；最后用 path 保证确定性
        return (depth, mtime, path.replace("\\", "/"))

    plan_path = args.out or PLAN_FILE
    total_size = 0
    n_groups = 0

    with open(plan_path, "w", newline="", encoding="utf-8-sig") as fp:
        w = csv.writer(fp)
        w.writerow(["group_id", "action", "path", "size", "md5", "mtime",
                    "keeper_path", "dup_count"])
        for gid, g in enumerate(groups, 1):
            keep = min(g, key=rank_key)
            dup_count = len(g) - 1
            for r in g:
                path, size, md5, mtime = r
                action = "KEEP" if r == keep else "DUPLICATE"
                w.writerow([gid, action, path, size, md5, mtime, keep[0], dup_count])
                if action == "DUPLICATE":
                    total_size += size
            n_groups += 1

    print(f"[plan] 小文件阈值 = {min_size} 字节  保留策略 = {strategy}")
    print(f"[plan] {n_groups} 组重复，可回收 ≈ {_fmt_size(total_size)}")
    print(f"[plan] 报告 → {plan_path}")
    print("[plan] 如果内容 OK，跑 `deepsky cloud local apply <plan.csv> --mode move` 执行\n")


# --------------------------------------------------------------------------- #
# apply：move 或 delete
# --------------------------------------------------------------------------- #

def _load_done() -> set[str]:
    """读取进度：已成功处理的路径集合。"""
    done = set()
    if JOURNAL_FILE.exists():
        for line in JOURNAL_FILE.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["path"])
            except (ValueError, KeyError, TypeError):
                continue
    return done


def _journal(items: list[dict], mode: str) -> None:
    """每批成功后立即落盘，进程被杀也不丢进度。"""
    with open(JOURNAL_FILE, "a", encoding="utf-8") as fp:
        for it in items:
            fp.write(json.dumps({
                "ts": int(time.time()), "mode": mode,
                "path": it["path"], "dest": it.get("dest"),
            }, ensure_ascii=False) + "\n")


def _verify_chunk(items: list[dict], verify_md5: bool):
    """执行前核对：文件仍在原路径，且大小/修改时间（可选 md5）与扫描时一致。

    返回 (仍有效的, [(项, 原因)], 已在回收目录的)。第三类是之前处理过但没有
    进度记录的文件，视为已处理。
    """
    valid, changed, already = [], [], []
    for it in items:
        p = it["path"]
        if _is_trash(p):
            already.append(it)
            continue
        try:
            st = os.stat(p)
        except OSError:
            changed.append((it, "文件已不存在"))
            continue
        if not os.path.isfile(p):
            changed.append((it, "已不是普通文件"))
            continue
        if st.st_size != it["size"]:
            changed.append((it, "大小已变化"))
            continue
        if abs(st.st_mtime - it["mtime"]) > 2:   # 容忍 2 秒：FAT 等文件系统时间精度低
            changed.append((it, "修改时间已变化"))
            continue
        if verify_md5 and _md5_of(p) != it["md5"]:
            changed.append((it, "md5 已变化"))
            continue
        valid.append(it)
    return valid, changed, already


def _dest_path(trash_dir: str, src: str, md5: str) -> str:
    """回收目录内的目标路径：名字后缀 md5 前 8 位避免不同文件重名；仍冲突则加序号。"""
    stem, ext = os.path.splitext(os.path.basename(src))
    cand = os.path.join(trash_dir, f"{stem}__{md5[:8]}{ext}")
    n = 1
    while os.path.exists(cand):
        cand = os.path.join(trash_dir, f"{stem}__{md5[:8]}_{n}{ext}")
        n += 1
    return cand


def _trash_dir_for(path: str, roots: list, fallback: str) -> str:
    """默认回收目录跟随文件所属的扫描根，保证同盘移动是瞬时改名。"""
    best = None
    for r in roots:
        if _path_has_prefix(path, r) and (best is None or len(r) > len(best)):
            best = r
    return os.path.join(best, TRASH_DIRNAME) if best else fallback


def cmd_apply(args):
    plan_path = args.plan
    if not os.path.exists(plan_path):
        raise SystemExit(f"[ERROR] 找不到 plan 文件 {plan_path}")

    # 清理上一轮失败清单，避免残留误导
    if FAILED_FILE.exists():
        try:
            FAILED_FILE.unlink()
        except OSError:
            pass

    with open(plan_path, encoding="utf-8-sig") as fp:
        rows = list(csv.DictReader(fp))
    dups = [r for r in rows if r["action"] == "DUPLICATE"]
    if not dups:
        print("[apply] 没有 DUPLICATE 行，退出。")
        return

    items = [{
        "path": r["path"],
        "size": int(r["size"] or 0),
        "md5": r.get("md5") or "",
        "mtime": float(r["mtime"] or 0),
    } for r in dups]

    # 手工编辑过的旧 plan 可能包含工具状态文件：一律不动（0.7.4）
    state_items = [it for it in items if is_state_path(it["path"])]
    if state_items:
        print(f"[apply] 跳过工具状态文件 {len(state_items)} 个（不搬运/不删除）：")
        for it in state_items[:5]:
            print(f"    {it['path']}")
        if len(state_items) > 5:
            print(f"    ... 其余 {len(state_items) - 5} 个省略")
        print("[apply] 需要清理请先关掉工具，人工确认后处理；工具不自动动这些文件")
        items = [it for it in items if not is_state_path(it["path"])]
    if not items:
        print("[apply] 计划里没有需要处理的用户文件，退出。")
        return

    done = _load_done()
    pending = [it for it in items if it["path"] not in done]

    if args.mode == "move":
        trash_dir_arg = args.move_to
        scan_roots = _scan_roots_meta()
        fallback_trash = os.path.join(str(Path(plan_path).resolve().parent.parent), TRASH_DIRNAME)
        if trash_dir_arg and _overlaps(trash_dir_arg, _data_root()):
            raise SystemExit(
                f"[ERROR] 回收目录 {trash_dir_arg} 与工具数据根 {_data_root()} 重叠\n"
                "[ERROR] 回收目录不能放进数据根，请换一个普通素材目录或去掉 --move-to"
            )
        if trash_dir_arg:
            print(f"[apply] 回收目录 = {trash_dir_arg}（文件只是移动，可随时搬回还原）")
        elif scan_roots:
            print(f"[apply] 回收目录 = 各扫描根下的 {TRASH_DIRNAME}/"
                  f"（扫描根: {', '.join(scan_roots)}）")
        else:
            print(f"[apply] 回收目录 = {fallback_trash}")
    else:
        print("[apply] ⚠ 硬删除！Windows 下 os.remove 不进回收站，删了就找不回来")

    if args.dry_run:
        print(f"[dry-run] mode={args.mode}，计划共 {len(items)} 个重复文件")
        print(f"[dry-run] 其中 {len(items) - len(pending)} 个之前已成功处理（将跳过），本次待处理 {len(pending)} 个")
        print("[dry-run] 正式执行时会逐批核对文件未变化；本次未实际执行")
        return

    print(f"[apply] 计划 {len(items)} 个，已处理过 {len(items) - len(pending)} 个，"
          f"本次待处理 {len(pending)} 个，mode={args.mode}")
    if not pending:
        print("[apply] 没有需要处理的文件。")
        return

    confirm = input("真的执行吗？输入 YES 确认: ").strip()
    if confirm != "YES":
        print("[apply] 已取消。")
        return

    ok_n, failed, changed, already_n = 0, [], [], 0

    def _flush_failed():
        """失败/已变化明细落盘；异常中止前也要调用，否则明细只留在控制台。"""
        if failed or changed:
            with open(FAILED_FILE, "w", newline="", encoding="utf-8-sig") as fp:
                w = csv.writer(fp)
                w.writerow(["reason", "path"])
                for it, reason in failed:
                    w.writerow([reason, it["path"]])
                for it, reason in changed:
                    w.writerow([reason, it["path"]])

    try:
        for i in range(0, len(pending), CHUNK):
            chunk = pending[i:i + CHUNK]
            valid, c, already = _verify_chunk(chunk, args.verify_md5)
            changed += c
            if already:   # 之前已处理过，补记进度，以后不再重复核对
                _journal(already, "already_in_trash")
                already_n += len(already)
            ok_batch = []
            for it in valid:
                try:
                    if args.mode == "move":
                        trash_dir = trash_dir_arg or _trash_dir_for(
                            it["path"], scan_roots, fallback_trash)
                        os.makedirs(trash_dir, exist_ok=True)
                        dest = _dest_path(trash_dir, it["path"], it["md5"])
                        shutil.move(it["path"], dest)
                        it["dest"] = dest
                    else:
                        os.remove(it["path"])
                    ok_batch.append(it)
                except OSError as e:
                    failed.append((it, f"{args.mode} 失败: {e}"))
                    continue
            _journal(ok_batch, args.mode)
            ok_n += len(ok_batch)
            print(f"  [apply] 进度 {min(i + CHUNK, len(pending))}/{len(pending)}  "
                  f"成功={ok_n} 失败={len(failed)} 执行前已变化={len(changed)} "
                  f"已在回收目录={already_n}")
    finally:
        _flush_failed()

    print(f"\n[apply 完成] 成功 {ok_n}，失败 {len(failed)}，执行前核对发现已变化 {len(changed)}（未动），"
          f"之前已在回收目录 {already_n}（视为已处理）")
    if failed or changed:
        print(f"[apply] 失败/已变化明细 → {FAILED_FILE}")
        print("[apply] 失败的修复原因后重跑同一命令即可续传（已成功的不会重复处理）")
    if args.mode == "move":
        target = trash_dir_arg if trash_dir_arg else f"各扫描根下的 {TRASH_DIRNAME}/"
        print(f"提示：确认无误后可手动清空 {target} 释放空间。\n")


# --------------------------------------------------------------------------- #
# check：只读体检（数据根重叠 / 回收目录里的工具状态文件）
# --------------------------------------------------------------------------- #

def cmd_check(_args):
    data = _data_root()
    roots = _scan_roots_meta()
    print(f"[check] 数据根: {data}")
    print(f"[check] 索引: {DB_FILE}")
    if not roots:
        print("[check] 还没有扫描记录（先跑 scan）")
    else:
        print(f"[check] 扫描根: {', '.join(roots)}")
        overlap = [r for r in roots if _overlaps(r, data)]
        if overlap:
            print("[check] ⚠ 数据根与扫描根重叠，scan 会被拒绝：")
            for r in overlap:
                print(f"    {r}  <->  {data}")
            print("[check] 请把 --data-root 移到扫描范围（含网盘同步目录）之外")
        else:
            print("[check] 数据根与扫描根不重叠：OK")
    if not _report_trash_state_files(roots):
        print("[check] 回收目录里没有工具状态文件：OK")
    print("[check] 只读检查，未移动/删除任何文件。\n")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def build_parser():
    p = argparse.ArgumentParser(
        prog="deepsky cloud local",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="本地磁盘文件去重（按 md5）",
        epilog=(
            "示例：\n"
            "  deepsky cloud local scan D:\\photos        # 扫描并计算 md5\n"
            "  deepsky cloud local scan D:\\photos D:\\Downloads  # 多个下载目录进同一索引\n"
            "  deepsky cloud local scan D:\\photos --min-size 10485760\n"
            "  deepsky cloud local plan                   # 生成去重计划\n"
            "  deepsky cloud local apply <数据根>/cloud/local/dedupe_plan.csv --mode move\n"
            "  deepsky cloud local apply <数据根>/cloud/local/dedupe_plan.csv --mode delete --dry-run\n"
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("scan", help="递归扫描本地目录 → SQLite（可一次传多个根目录，自动忽略 _dedupe_trash）")
    sp.add_argument("root", nargs="+", help="要扫描的本地目录，可传多个（索引会累积）")
    sp.add_argument("--min-size", type=int, default=1 << 20,
                    help="小于此字节数的文件不参与去重（默认 1MB）")

    sp = sub.add_parser("plan", help="基于 SQLite 索引生成去重 CSV 计划")
    sp.add_argument("--strategy", choices=["shallow", "oldest", "by_path"], default="shallow",
                    help="保留策略（默认 shallow：路径最浅的优先）")
    sp.add_argument("--keep-paths", default="",
                    help="strategy=by_path 时的优先保留目录前缀，逗号分隔")
    sp.add_argument("--min-size", type=int, default=1 << 20,
                    help="小于此字节数的文件不参与去重（默认 1MB，需与 scan 一致或更小）")
    sp.add_argument("--out", help="输出 CSV 路径")
    sp.add_argument("--allow-partial", action="store_true",
                    help="索引不完整（上次 scan 中断）时仍生成计划")

    sp = sub.add_parser("apply", help="读 plan CSV，执行移动或删除")
    sp.add_argument("plan", help="plan CSV 路径")
    sp.add_argument("--mode", choices=["move", "delete"], default="move",
                    help="move=移动到回收目录（默认，可还原），delete=直接删除")
    sp.add_argument("--move-to", default=None,
                    help="move 模式的回收目录，默认 <plan 所在 data 目录>/../_dedupe_trash")
    sp.add_argument("--verify-md5", action="store_true",
                    help="执行前重新计算 md5 核对（更安全但更慢；默认核对大小+修改时间）")
    sp.add_argument("--dry-run", action="store_true",
                    help="只打印，不真正执行")

    sub.add_parser("check", help="只读检查：数据根/扫描根是否重叠、回收目录里是否混入工具状态文件")

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        {
            "scan":  cmd_scan,
            "plan":  cmd_plan,
            "apply": cmd_apply,
            "check": cmd_check,
        }[args.cmd](args)
    except KeyboardInterrupt:
        print("\n[interrupted] 已中止；已成功的批次已记录，请查看上方输出")
        sys.exit(130)


if __name__ == "__main__":
    main()
