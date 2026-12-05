"""Legislative arm: bill lifecycle, votes, member records and attendance, moderated public comment."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import func, select

from ..db import Bill, BillEvent, Member, Org, PublicComment, Sitting, Vote, aware, session_scope, to_dict, utcnow
from ..services import audit
from .common import redact, sentiment

STAGES = ["introduced", "first_reading", "second_reading", "committee", "third_reading", "concurrence", "passed", "assent"]
TERMINAL = {"assent": "assented", "rejected": "rejected", "withdrawn": "withdrawn", "lapsed": "lapsed"}


def progress(stage: str) -> int:
    return round((STAGES.index(stage) + 1) / len(STAGES) * 100) if stage in STAGES else 100


def bills(org_id: str, q: str = "", status: str = "", topic: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Bill).where(Bill.org_id == org_id)
        if q:
            stmt = stmt.where(Bill.title.ilike(f"%{q}%") | Bill.number.ilike(f"%{q}%"))
        if status:
            stmt = stmt.where(Bill.status == status)
        mem = {m.id: m for m in s.execute(select(Member).where(Member.org_id == org_id)).scalars()}
        counts = dict(s.execute(select(PublicComment.bill_id, func.count(PublicComment.id)).where(PublicComment.org_id == org_id,
                                PublicComment.status == "published").group_by(PublicComment.bill_id)).all())
        out = []
        for b in s.execute(stmt.order_by(Bill.last_action_at.desc())).scalars():
            if topic and topic not in (b.topics or []):
                continue
            d = to_dict(b)
            sp = mem.get(b.sponsor_id or "")
            d.update(sponsor=sp.name if sp else "", sponsor_party=sp.party if sp else "", progress=progress(b.stage), comments=counts.get(b.id, 0))
            out.append(d)
        return out


def bill_detail(org_id: str, bill_id: str, public: bool = False) -> dict[str, Any]:
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if not b or b.org_id != org_id:
            raise KeyError(bill_id)
        mem = {m.id: m for m in s.execute(select(Member).where(Member.org_id == org_id)).scalars()}
        events = [to_dict(e) for e in s.execute(select(BillEvent).where(BillEvent.bill_id == b.id).order_by(BillEvent.at)).scalars()]
        votes = []
        for v in s.execute(select(Vote).where(Vote.bill_id == b.id).order_by(Vote.held_at)).scalars():
            tally = Counter(v.casts.values())
            by_party: dict[str, Counter] = defaultdict(Counter)
            for mid, choice in v.casts.items():
                if mid in mem:
                    by_party[mem[mid].party][choice] += 1
            votes.append({"stage": v.stage, "held_at": to_dict(v)["held_at"], "result": v.result, "tally": dict(tally),
                          "by_party": {p: dict(c) for p, c in by_party.items()},
                          "members": [{"name": mem[m].name, "party": mem[m].party, "constituency": mem[m].constituency, "choice": c}
                                      for m, c in v.casts.items() if m in mem]})
        cq = select(PublicComment).where(PublicComment.bill_id == b.id)
        if public:
            cq = cq.where(PublicComment.status == "published")
        comments = [to_dict(c) for c in s.execute(cq.order_by(PublicComment.created_at.desc()).limit(200)).scalars()]
        stance = Counter(c["stance"] for c in comments if c["status"] == "published")
        sp = mem.get(b.sponsor_id or "")
        return {**to_dict(b), "sponsor": sp.name if sp else "", "progress": progress(b.stage), "events": events, "votes": votes,
                "comments": comments, "stance": dict(stance)}


def advance(org_id: str, bill_id: str, stage: str, note: str, actor: str, kind: str = "stage") -> dict[str, Any]:
    if stage not in STAGES and stage not in TERMINAL:
        raise ValueError(f"stage must be one of {STAGES + list(TERMINAL)}")
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if not b or b.org_id != org_id:
            raise KeyError(bill_id)
        now = utcnow()
        s.add(BillEvent(org_id=org_id, bill_id=b.id, stage=stage, kind=kind, note=note, at=now))
        if kind == "stage":
            b.stage = stage
            b.status = TERMINAL.get(stage, "passed" if stage == "passed" else "active")
            if b.status != "active":
                b.comments_open = False
        b.last_action_at = now
        audit(s, org_id, actor, f"bill.{kind}", b.number, {"stage": stage})
        return to_dict(b)


def record_vote(org_id: str, bill_id: str, stage: str, casts: dict[str, str], actor: str) -> dict[str, Any]:
    if any(c not in ("yes", "no", "abstain", "absent") for c in casts.values()):
        raise ValueError("each cast must be yes, no, abstain or absent")
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if not b or b.org_id != org_id:
            raise KeyError(bill_id)
        t = Counter(casts.values())
        res = "passed" if t["yes"] > t["no"] else "failed"
        s.add(Vote(org_id=org_id, bill_id=b.id, stage=stage, held_at=utcnow(), result=res, casts=casts))
        s.add(BillEvent(org_id=org_id, bill_id=b.id, stage=stage, kind="vote", note=f"{t['yes']} yes, {t['no']} no, {t['abstain']} abstain - {res}", at=utcnow()))
        b.last_action_at = utcnow()
        audit(s, org_id, actor, "bill.vote", b.number, {"stage": stage, "result": res, **t})
        return {"result": res, "tally": dict(t)}


def members(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        ms = s.execute(select(Member).where(Member.org_id == org_id, Member.active.is_(True))).scalars().all()
        sittings = s.execute(select(Sitting).where(Sitting.org_id == org_id)).scalars().all()
        votes = s.execute(select(Vote).where(Vote.org_id == org_id)).scalars().all()
    out = []
    for m in ms:
        held = [x for x in sittings if x.chamber == m.chamber]
        present = sum(1 for x in held if m.id in (x.present or []))
        cast = [v.casts.get(m.id) for v in votes if m.id in v.casts]
        voted = [c for c in cast if c in ("yes", "no", "abstain")]
        out.append({"id": m.id, "name": m.name, "party": m.party, "constituency": m.constituency, "chamber": m.chamber,
                    "attendance": round(present / len(held), 3) if held else None, "sittings": len(held),
                    "votes_cast": len(voted), "votes_missed": len(cast) - len(voted), "yes": cast.count("yes"), "no": cast.count("no")})
    return sorted(out, key=lambda x: (x["attendance"] is None, x["attendance"] or 0))


def add_comment(org_id: str, bill_id: str, text: str, stance: str = "", region: str = "") -> dict[str, Any]:
    if len((text or "").strip()) < 10:
        raise ValueError("Comment is too short")
    red, n = redact(text.strip()[:4000])
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if not b or b.org_id != org_id:
            raise KeyError(bill_id)
        if not b.comments_open or (b.comment_deadline and aware(b.comment_deadline) < utcnow()):
            raise PermissionError("Public comment on this bill is closed")
        o = s.get(Org, org_id)
        moderated = (o.settings or {}).get("comment_moderation", True)
        c = PublicComment(org_id=org_id, bill_id=bill_id, text=red, stance=stance if stance in ("support", "oppose", "neutral") else sentiment(red),
                          region=region[:80], status="pending" if moderated else "published", redactions=n)
        s.add(c)
        s.flush()
        return {"id": c.id, "status": c.status, "redactions": n}


def moderate(org_id: str, cid: str, status: str, actor: str):
    with session_scope() as s:
        c = s.get(PublicComment, cid)
        if not c or c.org_id != org_id:
            raise KeyError(cid)
        c.status = status
        audit(s, org_id, actor, f"comment.{status}", cid)
