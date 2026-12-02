from __future__ import annotations
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.ring import push_frame

router = APIRouter(tags=["采集"])


class PushIn(BaseModel):
    camera_id: int
    frame_no: Optional[int] = None


@router.post("/采集/送帧")
def push(body: PushIn):
    try:
        with db() as conn:
            return push_frame(conn, body.camera_id, body.frame_no)
    except HTTPException as e:
        if e.status_code == 409 and "卡满" in str(e.detail):
            with db() as conn:
                conn.execute("UPDATE cameras SET rec_state='停录' WHERE id=?", (body.camera_id,))
        raise
