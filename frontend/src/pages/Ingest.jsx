import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Ingest() {
  const [cams, setCams] = useState([]);
  const [cid, setCid] = useState(1);
  const [fno, setFno] = useState(1);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api("/机位").then((rows) => {
      setCams(rows);
      if (rows[0]) setCid(rows[0].id);
    }).catch((e) => setErr(e.message));
  }, []);

  const push = async () => {
    setErr("");
    try {
      const seg = await api("/采集/送帧", {
        method: "POST",
        body: JSON.stringify({ camera_id: cid, frame_no: Number(fno) }),
      });
      setLast(seg);
      // 顺手的下一笔：封口了就开新段从 1 起；缺号先补缺号；否则接着最大的来
      if (seg.state === "已封口") setFno(1);
      else if (seg.missing && seg.missing.length) setFno(seg.missing[0]);
      else setFno(Math.max(...seg.frame_nos) + 1);
    } catch (e) {
      setErr(e.message);
    }
  };

  return (
    <section className="sheet">
      <h2>采集</h2>
      <div className="form-line">
        <select value={cid} onChange={(e) => setCid(Number(e.target.value))}>
          {cams.map((c) => (
            <option key={c.id} value={c.id}>{c.name} · {c.rec_state}</option>
          ))}
        </select>
        <label>
          帧号
          <input
            type="number"
            min="1"
            value={fno}
            onChange={(e) => setFno(e.target.value)}
            style={{ width: "6em" }}
          />
        </label>
        <button onClick={push}>送入一帧</button>
      </div>
      {err && <p className="err">{err}</p>}
      {last && (
        <p>
          片段 {last.seq} 槽 {last.slot_no} · 已写 {last.frames} 帧 ·
          帧号 {last.frame_nos.join("、")}
          {last.missing.length > 0 && <> · 缺 {last.missing.join("、")}</>} ·
          <span className={`tag tag-${last.state}`}>{last.state}</span>
          <span className={`tag tag-${last.index_state}`}>{last.index_state}</span>
        </p>
      )}
    </section>
  );
}
