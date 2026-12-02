"""帧号走查：从采集页那一路（同一套 /api）完整走一遍，含掐断和进程拉起。

本仓库只贯彻一种缺号待法：等补。走查里每个两种待法会分岔的节点，
都断言等补这一边的状态（打空洞那一路会给出相反状态，这里没有实现）：

  门槛先调成每段 5 帧，让“补上缺号”不至于立刻顶到门槛，好看清“这段可以继续”。
  甲、采集页送 1、2、4：送出 4 之后这段仍是写入中（打空洞那路此刻是空洞）；
      片段册的状态和圆盘一致。
  乙、补 3：等补是收下、这段继续写（打空洞那路是拒收、段仍是空洞）；
      帧数 4 还没到门槛 5，不封口、索引未提交。
  丙、帧号 2 再送一次，帧数不加。
  丁、后挡送帧号 1，前挡这段帧数不变。
  戊、前挡再送 5，凑满门槛，封口并提交索引。
  己、不跳号从帧号 1 连送到门槛，仍封口并提交索引。
  庚、跳号这笔在帧号 4 已经入账、段状态还没定时掐断（进程直接死掉）：
      不能只留下 4 而把 1 和 2 弄丢，也不能因此提交索引。
  辛、进程拉起后，帧号还在段上；重启之前封口的段，帧号和状态也都在。

跑法：.venv/bin/python scripts/frame_no_walkthrough.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Book, Server, check_books_agree, find_seg, new_db_path, norm, req  # noqa: E402

QIAN, HOU = 1, 2  # 前挡 / 后挡
FAULT_ENV = {"REELRING_CRASH_AFTER_FRAME_NO": "4"}  # 帧号 4 入账后、段状态定前掐断


def push(port, camera_id, frame_no):
    status, seg = req(port, "POST", "/采集/送帧", {"camera_id": camera_id, "frame_no": frame_no})
    return status, norm(seg)


def main() -> int:
    book = Book("帧号走查")
    db = new_db_path()

    # ---- 甲~己：干净进程，从采集页那一路走 ----
    srv = Server(db)
    if not srv.wait_up():
        print("后端没拉起来")
        return 1
    seg_id = gap_seg = None
    try:
        p = srv.port
        status, rules = req(p, "POST", "/环规", {"frames_per_seg": 5, "full_policy": "覆盖最旧"})
        book.check("门槛调成每段 5 帧", status == 200 and rules["frames_per_seg"] == 5, f"{rules}")
        req(p, "POST", f"/机位/{QIAN}/开录")
        req(p, "POST", f"/机位/{HOU}/开录")

        # 甲、送 1、2、4
        _, s1 = push(p, QIAN, 1)
        _, s2 = push(p, QIAN, 2)
        _, s4 = push(p, QIAN, 4)
        seg_id = s4["id"]
        book.check("甲：送出 4 之后这段仍是写入中（等补；打空洞那路此刻是空洞）",
                   s4["state"] == "写入中", f"state={s4['state']}")
        book.check("甲：帧数只算点过名的号（3），缺号账是 [3]",
                   s4["frames"] == 3 and s4["missing"] == [3], f"{s4}")
        check_books_agree(book, p, QIAN, seg_id, "甲：送出 4 之后")

        # 乙、补 3：收下，这段继续写；帧数 4 没到门槛 5，不封口
        status, s3 = push(p, QIAN, 3)
        book.check("乙：补 3 被收下（等补；打空洞那路是拒收）", status == 200, f"状态={status}")
        book.check("乙：补 3 之后这段继续写、还没封口（帧数 4 < 门槛 5），索引未提交",
                   s3["state"] == "写入中" and s3["frames"] == 4 and s3["index_state"] == "未提交",
                   f"{s3}")

        # 丙、帧号 2 再送一次，帧数不加
        _, dup = push(p, QIAN, 2)
        book.check("丙：帧号 2 再送一次，帧数不加（仍 4）",
                   dup["frames"] == 4 and dup["frame_nos"] == [1, 2, 3, 4],
                   f"frames={dup['frames']} frame_nos={dup['frame_nos']}")

        # 丁、后挡送帧号 1，前挡这段帧数不变
        _, h1 = push(p, HOU, 1)
        _, segs = req(p, "GET", "/片段")
        qian_seg = find_seg(segs, seg_id)
        book.check("丁：后挡送帧号 1，前挡这段帧数不变（仍 4）",
                   qian_seg["frames"] == 4 and h1["id"] != seg_id,
                   f"前挡 frames={qian_seg['frames']}")

        # 戊、前挡再送 5，凑满门槛，封口并提交索引
        _, s5 = push(p, QIAN, 5)
        book.check("戊：凑满门槛（5 帧、无缺号），封口并提交索引",
                   s5["state"] == "已封口" and s5["index_state"] == "已提交"
                   and s5["frame_nos"] == [1, 2, 3, 4, 5],
                   f"state={s5['state']} index_state={s5['index_state']}")
        check_books_agree(book, p, QIAN, seg_id, "戊：凑满门槛封口的这段")

        # 己、不跳号从帧号 1 连送到门槛，仍封口并提交索引
        cur = None
        for n in (1, 2, 3, 4, 5):
            _, cur = push(p, QIAN, n)
        gap_seg = cur["id"]
        book.check("己：不跳号连送 1..5，到门槛即封口并提交索引",
                   cur["state"] == "已封口" and cur["frames"] == 5
                   and cur["index_state"] == "已提交",
                   f"state={cur['state']} frames={cur['frames']} index_state={cur['index_state']}")
    finally:
        srv.stop()

    # ---- 庚：挂上断点重启，跳号这笔写到一半掐断 ----
    srv = Server(db, extra_env=FAULT_ENV)
    if not srv.wait_up():
        print("挂断点的后端没拉起来")
        return 1
    crashed_seg = None
    try:
        p = srv.port
        # 辛（上半）：重启之后，之前封口的段帧号和状态还在
        _, segs = req(p, "GET", "/片段")
        seg_a = find_seg(segs, seg_id)
        book.check("辛：重启之后，封口段的帧号账还在 [1,2,3,4,5]、状态已封口",
                   seg_a["frame_nos"] == [1, 2, 3, 4, 5] and seg_a["state"] == "已封口",
                   f"{seg_a}")

        _, w1 = push(p, QIAN, 1)
        _, w2 = push(p, QIAN, 2)
        crashed_seg = w2["id"]
        book.check("庚：新一段收下 1、2，写入中，帧数 2",
                   w2["state"] == "写入中" and w2["frames"] == 2, f"{w2}")
        status, _ = push(p, QIAN, 4)  # 帧号 4 入账后、段状态定前，进程被掐断
        time.sleep(0.5)
        book.check("庚：送 4 这笔写到一半，进程被掐断",
                   status == "DOWN" and not srv.alive(), f"状态={status} 进程活着={srv.alive()}")
    finally:
        srv.stop()

    # ---- 辛：干净进程拉起，帧号还在段上 ----
    srv = Server(db)
    if not srv.wait_up():
        print("掐断之后后端拉不起来")
        return 1
    try:
        p = srv.port
        _, segs = req(p, "GET", "/片段")
        seg = find_seg(segs, crashed_seg)
        book.check("庚：掐断后不能只留下跳过来的 4 —— 帧号账是 [1,2]，1 和 2 没丢",
                   seg["frame_nos"] == [1, 2] and seg["frames"] == 2,
                   f"frame_nos={seg['frame_nos']} frames={seg['frames']}")
        book.check("庚：掐断这段不能因此提交索引（仍写入中、索引未提交）",
                   seg["state"] == "写入中" and seg["index_state"] == "未提交",
                   f"state={seg['state']} index_state={seg['index_state']}")
        book.check("辛：进程拉起后帧号还在段上（片段册）", seg["frame_nos"] == [1, 2],
                   f"{seg['frame_nos']}")
        check_books_agree(book, p, QIAN, crashed_seg, "辛：拉起后在写的这段")
        check_books_agree(book, p, QIAN, seg_id, "辛：拉起后先封口的这段")
        check_books_agree(book, p, QIAN, gap_seg, "辛：拉起后不跳号的这段")
    finally:
        srv.stop()
    return book.summary()


if __name__ == "__main__":
    sys.exit(main())
