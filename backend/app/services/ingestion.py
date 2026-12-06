"""Conversation import: JSON, CSV and TXT are normalized into one shape before storage.

Normalized conversation:
  {external_id, channel, subject, agent_email, agent_name, started_at,
   messages: [{speaker_role, speaker_name, ts, text}]}
"""

import csv
import io
import json
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import aws
from app.core.errors import Invalid
from app.models import Conversation, Message, User
from app.models.org import Role

CHANNELS = {"phone", "email", "chat"}
MAX_BYTES = 5 * 1024 * 1024
ROLE_ALIASES = {"agent": "agent", "support": "agent", "rep": "agent", "representative": "agent",
                "customer": "customer", "client": "customer", "caller": "customer", "user": "customer",
                "system": "system", "bot": "system", "ivr": "system"}


def norm_role(raw: str | None) -> str:
    key = (raw or "").strip().lower()
    if key not in ROLE_ALIASES:
        raise Invalid(f"Unknown speaker role {raw!r}. Use agent, customer or system.")
    return ROLE_ALIASES[key]


def norm_channel(raw: str | None) -> str:
    ch = (raw or "").strip().lower()
    ch = {"call": "phone", "voice": "phone", "mail": "email", "live_chat": "chat", "livechat": "chat"}.get(ch, ch)
    if ch not in CHANNELS:
        raise Invalid(f"Unknown channel {raw!r}. Use phone, email or chat.")
    return ch


def parse_ts(raw) -> datetime | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=UTC)
    s = str(raw).strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"):
        try:
            dt = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    raise Invalid(f"Unrecognized timestamp {raw!r}")


def _finish(conv: dict) -> dict:
    if not conv.get("messages"):
        raise Invalid(f"Conversation {conv.get('external_id') or ''} has no messages")
    conv["channel"] = norm_channel(conv.get("channel"))
    for m in conv["messages"]:
        if not (m.get("text") or "").strip():
            raise Invalid("Messages must have text")
    if not conv.get("started_at"):
        conv["started_at"] = next((m["ts"] for m in conv["messages"] if m.get("ts")), None)
    return conv


def parse_json(data: bytes) -> list[dict]:
    try:
        doc = json.loads(data)
    except json.JSONDecodeError as exc:
        raise Invalid(f"Invalid JSON: {exc}") from exc
    items = doc.get("conversations", [doc]) if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise Invalid("JSON must be a conversation, a list, or {\"conversations\": [...]}")
    out = []
    for c in items:
        msgs = [{"speaker_role": norm_role(m.get("speaker_role") or m.get("role") or m.get("speaker")),
                 "speaker_name": m.get("speaker_name") or m.get("name"),
                 "ts": parse_ts(m.get("timestamp") or m.get("ts")), "text": m.get("text", "")}
                for m in c.get("messages", [])]
        out.append(_finish({"external_id": c.get("external_id") or c.get("id"), "channel": c.get("channel"),
                            "subject": c.get("subject"), "agent_email": c.get("agent_email"),
                            "agent_name": c.get("agent_name"), "started_at": parse_ts(c.get("started_at")),
                            "messages": msgs}))
    return out


def parse_csv(data: bytes) -> list[dict]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    required = {"conversation_id", "channel", "speaker_role", "text"}
    if not reader.fieldnames or not required <= set(reader.fieldnames):
        raise Invalid(f"CSV needs columns {sorted(required)} (optional: timestamp, speaker_name, agent_email, "
                      "agent_name, subject)")
    convs: dict[str, dict] = {}
    for row in reader:
        cid = row["conversation_id"].strip()
        c = convs.setdefault(cid, {"external_id": cid, "channel": row["channel"], "subject": row.get("subject"),
                                   "agent_email": row.get("agent_email"), "agent_name": row.get("agent_name"),
                                   "messages": []})
        c["messages"].append({"speaker_role": norm_role(row["speaker_role"]),
                              "speaker_name": row.get("speaker_name") or None,
                              "ts": parse_ts(row.get("timestamp")), "text": row["text"]})
    return [_finish(c) for c in convs.values()]


_TXT_LINE = re.compile(r"^\s*(?:\[(?P<ts>[^\]]+)\]\s*)?(?P<role>[A-Za-z]+)(?:\s*\((?P<name>[^)]+)\))?\s*:\s*(?P<text>.+)$")
_HEADER = re.compile(r"^\s*(conversation-id|channel|agent|subject|date)\s*:\s*(.+)$", re.I)


def parse_txt(data: bytes) -> list[dict]:
    """Blocks separated by '---'. Header lines (Channel:, Agent: Name <email>, Subject:, Conversation-ID:)
    then lines like '[2026-03-01 10:02] Agent (Sam): text' or 'Customer: text'."""
    out = []
    for block in re.split(r"^\s*---+\s*$", data.decode("utf-8", errors="replace"), flags=re.M):
        if not block.strip():
            continue
        conv = {"messages": []}
        for line in block.splitlines():
            if not line.strip():
                continue
            h = _HEADER.match(line)
            if h and not conv["messages"]:
                key, val = h.group(1).lower(), h.group(2).strip()
                if key == "agent":
                    em = re.search(r"<([^>]+)>", val)
                    conv["agent_email"] = em.group(1) if em else None
                    conv["agent_name"] = re.sub(r"<[^>]+>", "", val).strip()
                elif key == "conversation-id":
                    conv["external_id"] = val
                elif key == "date":
                    conv["started_at"] = parse_ts(val)
                else:
                    conv[key] = val
                continue
            m = _TXT_LINE.match(line)
            if m and m.group("role").lower() in ROLE_ALIASES:
                conv["messages"].append({"speaker_role": norm_role(m.group("role")), "speaker_name": m.group("name"),
                                         "ts": parse_ts(m.group("ts")), "text": m.group("text").strip()})
            elif conv["messages"]:
                conv["messages"][-1]["text"] += " " + line.strip()  # continuation line
        out.append(_finish(conv))
    return out


PARSERS = {"json": parse_json, "csv": parse_csv, "txt": parse_txt}


def import_file(db: Session, org_id: uuid.UUID, filename: str, data: bytes, fmt: str | None = None,
                store_raw: bool = True) -> dict:
    fmt = (fmt or filename.rsplit(".", 1)[-1]).lower()
    if fmt not in PARSERS:
        raise Invalid("Format must be json, csv or txt")
    if len(data) > MAX_BYTES:
        raise Invalid("File too large (max 5 MB)")
    parsed = PARSERS[fmt](data)
    raw_key = None
    if store_raw:
        raw_key = aws.org_key(org_id, "raw", f"{uuid.uuid4()}.{fmt}")
        aws.put_object(raw_key, data)
    created, warnings = [], []
    for c in parsed:
        conv = store_conversation(db, org_id, c, fmt, raw_key, warnings)
        created.append(conv)
    db.flush()
    return {"imported": len(created), "conversation_ids": [str(c.id) for c in created], "warnings": warnings}


def store_conversation(db: Session, org_id: uuid.UUID, c: dict, fmt: str, raw_key: str | None,
                       warnings: list[str]) -> Conversation:
    agent_id = None
    if c.get("agent_email"):
        # Agents are matched only inside the importing org.
        agent = db.execute(select(User).where(User.email == c["agent_email"].lower(), User.org_id == org_id,
                                              User.role == Role.AGENT)).scalar_one_or_none()
        if agent:
            agent_id = agent.id
        else:
            warnings.append(f"Agent {c['agent_email']} not found in this organization; left unassigned")
    conv = Conversation(org_id=org_id, external_id=c.get("external_id"), channel=c["channel"],
                        subject=c.get("subject"), agent_user_id=agent_id, agent_name=c.get("agent_name"),
                        source_format=fmt, raw_s3_key=raw_key, started_at=c.get("started_at"),
                        meta=c.get("meta", {}))
    for i, m in enumerate(c["messages"]):
        conv.messages.append(Message(org_id=org_id, seq=i, speaker_role=m["speaker_role"],
                                     speaker_name=m.get("speaker_name"), ts=m.get("ts"), text=m["text"]))
    db.add(conv)
    return conv
