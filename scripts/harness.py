"""帧号脚本/走查共用的台架：拉起真实后端进程、发 HTTP、记账式断言。

只用标准库。后端用仓库里的 .venv 解释器以 uvicorn 子进程拉起，
数据库指向临时文件（REELRING_DB），跑完即弃。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_PY = ROOT / ".venv" / "bin" / "python"
PY = str(VENV_PY) if VENV_PY.exists() else sys.executable


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def req(port: int, method: str, path: str, body: dict | None = None, timeout: float = 5.0):
    """发一次请求。返回 (status, data)；连接断（进程被掐断）返回 ("DOWN", None)。"""
    url = f"http://127.0.0.1:{port}/api" + urllib.parse.quote(path, safe="/?=&")
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as e:
        text = e.read().decode()
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"raw": text}
    except (urllib.error.URLError, ConnectionError, http.client.HTTPException) as e:
        return "DOWN", str(e)


class Server:
    """一个后端进程。extra_env 用来挂走查断点（如 REELRING_CRASH_AFTER_FRAME_NO）。"""

    def __init__(self, db_path: Path, extra_env: dict | None = None):
        self.db_path = db_path
        self.port = free_port()
        env = dict(os.environ)
        env["REELRING_DB"] = str(db_path)
        env.update(extra_env or {})
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port),
             "--log-level", "warning"],
            cwd=str(ROOT / "backend"),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait_up(self, seconds: float = 20.0) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False
            status, _ = req(self.port, "GET", "/健康", timeout=2.0)
            if status == 200:
                return True
            time.sleep(0.2)
        return False

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


class Book:
    """记账式断言：每条场面一笔，过了画勾，没过画叉，最后结账。"""

    def __init__(self, title: str):
        self.title = title
        self.total = 0
        self.failed = 0

    def check(self, name: str, cond: bool, detail: str = ""):
        self.total += 1
        if cond:
            print(f"  ✓ {name}")
        else:
            self.failed += 1
            print(f"  ✗ {name}" + (f" —— {detail}" if detail else ""))

    def summary(self) -> int:
        mark = "全过" if self.failed == 0 else f"{self.failed} 条没过"
        print(f"\n{self.title}：{self.total} 笔账，{mark}")
        return 1 if self.failed else 0


def new_db_path() -> Path:
    fd, name = tempfile.mkstemp(prefix="reelring_frames_", suffix=".db")
    os.close(fd)
    os.unlink(name)  # 让后端自己建库
    return Path(name)


def find_seg(segments: list, seg_id: int) -> dict | None:
    for s in segments:
        if s.get("id") == seg_id:
            return norm(s)
    return None


def norm(seg: dict | None) -> dict | None:
    """段视图缺帧号账时补 None，让红跑也能把账记完而不是半路炸掉。"""
    if not isinstance(seg, dict):
        return None
    seg = dict(seg)
    seg.setdefault("frame_nos", None)
    seg.setdefault("missing", None)
    return seg


def face_slot(face: dict, seg_id: int) -> dict | None:
    for slot in face.get("slots", []):
        if slot.get("segment_id") == seg_id:
            return norm(slot)
    return None


def latest_index_state(index_rows: list, seg_id: int) -> str | None:
    for row in index_rows:  # 接口按 id DESC 排，先碰到的就是最新一笔
        if row.get("segment_id") == seg_id:
            return row.get("state")
    return None


def check_books_agree(book: Book, port: int, camera_id: int, seg_id: int, label: str):
    """片段帧数、索引、圆盘三本账对上同一笔：/片段、/环面、/索引 必须一致。"""
    _, segs = req(port, "GET", "/片段")
    _, face = req(port, "GET", f"/环面?camera_id={camera_id}")
    _, idx = req(port, "GET", "/索引")
    seg = find_seg(segs or [], seg_id)
    slot = face_slot(face or {}, seg_id)
    idx_state = latest_index_state(idx or [], seg_id)
    ok_join = seg is not None and slot is not None
    book.check(f"{label}：片段册和圆盘都认这段", ok_join,
               f"片段册={seg is not None} 圆盘={slot is not None}")
    if not ok_join:
        return
    nos_a, nos_b = seg["frame_nos"], slot["frame_nos"]
    counted = None if nos_a is None or nos_b is None else (
        seg["frames"] == slot["frames"] == len(nos_a) == len(nos_b))
    book.check(
        f"{label}：帧数三本账一致（片段册 {seg['frames']} / 圆盘 {slot['frames']} / 帧号账 {nos_a}）",
        bool(counted),
        f"片段册帧数={seg['frames']} 圆盘帧数={slot['frames']} 帧号={nos_a}/{nos_b}",
    )
    book.check(
        f"{label}：文件状态一致（{seg['state']}）且索引状态一致（{seg['index_state']}）",
        seg["state"] == slot["state"] and seg["index_state"] == slot["index_state"] == idx_state,
        f"片段册={seg['state']}/{seg['index_state']} 圆盘={slot['state']}/{slot['index_state']} 索引={idx_state}",
    )
    book.check(
        f"{label}：帧号两本账一致 {nos_a}",
        nos_a is not None and nos_a == nos_b,
        f"片段册={nos_a} 圆盘={nos_b}",
    )
