"""帧号脚本：采集按帧号收，不能只靠无名的加一。

本仓库只贯彻一种缺号待法：等补（停在写入中，帧数只算点过名的号，
缺的号补上、凑满门槛才封口并提交索引）。打空洞那一路没有实现；
凡两种待法会分岔的地方，本脚本都把等补这一边的账钉死。

场面（门槛用种子默认的每段 4 帧）：
  1. 不带帧号的送帧必须失败；
  2. 跳号后的状态：1、2、4 —— 仍写入中，帧数 3，缺 3，索引未提交；
  3. 同一帧号送两次只算一帧；
  4. 后挡的帧号不能写进前挡这段；
  5. 补进来的若不是缺的那个号，不能顺手写进后挡；
     且帧数到门槛但缺号没补上，不能带着跳过的号封口、提交索引；
  6. 补上缺号之后：凑满门槛，封口并提交索引；
  7. 连续不跳号仍按门槛封口并提交索引；
  8. 片段帧数、索引、圆盘三本账对上同一笔。

跑法：.venv/bin/python scripts/frame_no_script.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Book, Server, check_books_agree, find_seg, new_db_path, norm, req  # noqa: E402

QIAN, HOU = 1, 2  # 前挡 / 后挡


def push(port, camera_id, frame_no="__不给__"):
    body = {"camera_id": camera_id}
    if frame_no != "__不给__":
        body["frame_no"] = frame_no
    status, seg = req(port, "POST", "/采集/送帧", body)
    return status, norm(seg)


def main() -> int:
    book = Book("帧号脚本")
    db = new_db_path()
    srv = Server(db)
    if not srv.wait_up():
        print("后端没拉起来")
        return 1
    try:
        p = srv.port
        req(p, "POST", f"/机位/{QIAN}/开录")
        req(p, "POST", f"/机位/{HOU}/开录")

        # 1. 不带帧号的送帧必须失败（先让这笔在脚本里失败，再让采集能填号）
        status, _ = push(p, QIAN)
        book.check("不带帧号的送帧被拒绝", isinstance(status, int) and 400 <= status < 500,
                   f"状态={status}")
        status, _ = push(p, QIAN, 0)
        book.check("帧号 0 被拒绝（帧号从 1 起）", isinstance(status, int) and 400 <= status < 500,
                   f"状态={status}")

        # 2. 跳号后的状态：1、2、4 —— 等补：停在写入中，帧数只算点过名的号
        _, s1 = push(p, QIAN, 1)
        book.check("帧号 1 入账，写入中，帧数 1",
                   s1["state"] == "写入中" and s1["frames"] == 1 and s1["frame_nos"] == [1],
                   f"{s1}")
        _, s2 = push(p, QIAN, 2)
        book.check("帧号 2 入账，帧数 2", s2["frames"] == 2 and s2["frame_nos"] == [1, 2], f"{s2}")
        _, s4 = push(p, QIAN, 4)
        seg_id = s4["id"]
        book.check("跳号（缺 3）后这段仍写入中（等补，不打空洞）",
                   s4["state"] == "写入中", f"state={s4['state']}")
        book.check("帧数只算点过名的号：3", s4["frames"] == 3, f"frames={s4['frames']}")
        book.check("帧号账是 [1,2,4]，缺号账是 [3]",
                   s4["frame_nos"] == [1, 2, 4] and s4["missing"] == [3], f"{s4}")
        book.check("缺号没补上，索引保持未提交", s4["index_state"] == "未提交",
                   f"index_state={s4['index_state']}")

        # 3. 同一帧号送两次只算一帧
        _, dup = push(p, QIAN, 2)
        book.check("帧号 2 再送一次，帧数不加", dup["frames"] == 3 and dup["frame_nos"] == [1, 2, 4],
                   f"frames={dup['frames']} frame_nos={dup['frame_nos']}")

        # 4. 后挡的帧号不能写进前挡这段
        _, h1 = push(p, HOU, 1)
        book.check("后挡收帧号 1，自己开一段，帧数 1",
                   h1["id"] != seg_id and h1["frames"] == 1 and h1["frame_nos"] == [1], f"{h1}")
        _, segs = req(p, "GET", "/片段")
        qian_seg = find_seg(segs, seg_id)
        book.check("后挡送完，前挡这段帧数不变（仍 3）", qian_seg["frames"] == 3,
                   f"frames={qian_seg['frames']}")

        # 5. 补进来的若不是缺的那个号（缺 3 却送来 5）：记进前挡自己账上，不顺手写进后挡；
        #    帧数凑到门槛但缺号没补上，不能封口、不能提交索引
        _, s5 = push(p, QIAN, 5)
        book.check("送来 5（不是缺的 3），记进前挡这段，帧数 4，仍缺 3",
                   s5["frames"] == 4 and s5["frame_nos"] == [1, 2, 4, 5] and s5["missing"] == [3],
                   f"{s5}")
        book.check("帧数到门槛但缺号没补上：不封口、索引未提交",
                   s5["state"] == "写入中" and s5["index_state"] == "未提交",
                   f"state={s5['state']} index_state={s5['index_state']}")
        _, segs = req(p, "GET", "/片段")
        hou_seg = find_seg(segs, h1["id"])
        book.check("后挡那段没被顺手写进（帧数仍 1，帧号仍 [1]）",
                   hou_seg["frames"] == 1 and hou_seg["frame_nos"] == [1], f"{hou_seg}")

        # 6. 补上缺号 3：凑满门槛，封口并提交索引
        _, s3 = push(p, QIAN, 3)
        book.check("补上缺号 3，帧号账齐 [1,2,3,4,5]，缺号账空",
                   s3["frame_nos"] == [1, 2, 3, 4, 5] and s3["missing"] == [], f"{s3}")
        book.check("凑满门槛：封口并提交索引",
                   s3["state"] == "已封口" and s3["index_state"] == "已提交",
                   f"state={s3['state']} index_state={s3['index_state']}")
        check_books_agree(book, p, QIAN, seg_id, "跳号补齐封口的这段")

        # 7. 连续不跳号仍按门槛封口并提交索引
        cur = None
        for n in (1, 2, 3, 4):
            _, cur = push(p, QIAN, n)
        book.check("不跳号连送 1..4，到门槛即封口并提交索引",
                   cur["state"] == "已封口" and cur["frames"] == 4
                   and cur["index_state"] == "已提交" and cur["frame_nos"] == [1, 2, 3, 4],
                   f"{cur}")
        check_books_agree(book, p, QIAN, cur["id"], "不跳号封口的这段")
        check_books_agree(book, p, HOU, h1["id"], "后挡在写的这段")
    finally:
        srv.stop()
    return book.summary()


if __name__ == "__main__":
    sys.exit(main())
