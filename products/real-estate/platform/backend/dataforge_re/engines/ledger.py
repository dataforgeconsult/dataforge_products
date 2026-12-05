"""Permissioned land-title ledger.

Each title event (register, transfer, dispute, resolve, revoke) is an append-only entry whose hash chains to the previous
entry.  Periodically (DFRE_LEDGER_ANCHOR_HOURS, or on demand) pending entries are sealed into a block: a Merkle root over
the entry hashes, chained to the previous block and signed with the installation's Ed25519 key.  Verification recomputes
the document hash, the entry hash, the Merkle inclusion proof, the block chain and the signature - any tampering fails.

`anchor_external` is the integration point for a Hyperledger Fabric channel or a public-chain notarisation service.
"""
from __future__ import annotations

import base64
import hashlib
import json
from functools import lru_cache
from typing import Any, Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization
from sqlalchemy import func, select

from ..db import LedgerBlock, LedgerEntry, Title, session_scope, to_dict, utcnow
from ..security import derive
from ..services import audit, emit, job_handler
from ..settings import get_settings

GENESIS = "0" * 64


def h(b: bytes | str) -> str:
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()


def canonical(d: dict[str, Any]) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), default=str)


@lru_cache
def signing_key() -> Ed25519PrivateKey:
    pem = get_settings().ledger_signing_key
    if pem:
        return serialization.load_pem_private_key(base64.b64decode(pem), password=None)  # type: ignore[return-value]
    return Ed25519PrivateKey.from_private_bytes(derive("ledger-signing-key"))


def public_key_pem() -> str:
    return signing_key().public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def key_id() -> str:
    raw = signing_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return h(raw)[:16]


def merkle_root(leaves: list[str]) -> str:
    if not leaves:
        return GENESIS
    level = list(leaves)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [h(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def merkle_proof(leaves: list[str], idx: int) -> list[tuple[str, str]]:
    proof, level = [], list(leaves)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        sib = idx ^ 1
        proof.append(("L" if sib < idx else "R", level[sib]))
        level = [h(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
        idx //= 2
    return proof


def apply_proof(leaf: str, proof: list[tuple[str, str]]) -> str:
    cur = leaf
    for side, sib in proof:
        cur = h(sib + cur) if side == "L" else h(cur + sib)
    return cur


def _append(s, org_id: str, title_id: str, event: str, payload: dict[str, Any], actor: str) -> LedgerEntry:
    last = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq.desc()).limit(1)).scalar_one_or_none()
    seq = (last.seq + 1) if last else 1
    prev = last.entry_hash if last else GENESIS
    ph = h(canonical(payload))
    eh = h(canonical({"seq": seq, "title_id": title_id, "event": event, "payload_hash": ph, "prev": prev}))
    e = LedgerEntry(org_id=org_id, seq=seq, title_id=title_id, event=event, payload=payload, payload_hash=ph, prev_hash=prev, entry_hash=eh, actor=actor)
    s.add(e)
    s.flush()
    return e


def ocr(content: bytes, filename: str) -> str:
    """Best-effort OCR (Tesseract). PDFs are rasterised with pdftoppm when available."""
    import io
    import shutil
    import subprocess
    import tempfile

    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return ""
    if not shutil.which("tesseract"):
        return ""
    try:
        if filename.lower().endswith(".pdf") and shutil.which("pdftoppm"):
            with tempfile.TemporaryDirectory() as d:
                p = f"{d}/doc.pdf"
                open(p, "wb").write(content)
                subprocess.run(["pdftoppm", "-r", "200", "-png", "-l", "3", p, f"{d}/pg"], check=True, timeout=60)
                import glob

                return "\n".join(pytesseract.image_to_string(Image.open(x)) for x in sorted(glob.glob(f"{d}/pg*.png")))[:20000]
        return pytesseract.image_to_string(Image.open(io.BytesIO(content)))[:20000]
    except Exception:
        return ""


def register(org_id: str, data: dict[str, Any], doc: Optional[bytes], filename: str, actor: str) -> dict[str, Any]:
    from .privacy import tokenize

    if not data.get("title_no") or not data.get("owner_name"):
        raise ValueError("title_no and owner_name are required")
    doc_hash = h(doc) if doc else h(canonical({k: data.get(k) for k in ("title_no", "lga", "area_m2", "plot_ref", "owner_name")}))
    text = ocr(doc, filename) if doc else ""
    owner_tok = tokenize(org_id, "owner_name", data["owner_name"], subject=data["owner_name"])
    with session_scope() as s:
        if s.execute(select(Title.id).where(Title.org_id == org_id, Title.title_no == data["title_no"])).first():
            raise ValueError(f"Title {data['title_no']} is already registered")
        dup = s.execute(select(Title).where(Title.org_id == org_id, Title.doc_hash == doc_hash)).scalar_one_or_none()
        t = Title(org_id=org_id, title_no=data["title_no"].strip(), title_type=data.get("title_type") or "C of O", lga=data.get("lga") or "",
                  state=data.get("state") or "Lagos", owner_token=owner_tok, area_m2=data.get("area_m2"), plot_ref=data.get("plot_ref") or "",
                  doc_hash=doc_hash, doc_cid=("sha256:" + doc_hash) if doc else "", ocr_text=text,
                  status="disputed" if dup else "pending", dispute_note=f"Same document already registered as {dup.title_no}" if dup else "")
        s.add(t)
        s.flush()
        _append(s, org_id, t.id, "register", {"title_no": t.title_no, "doc_hash": doc_hash, "owner": owner_tok, "lga": t.lga, "area_m2": t.area_m2}, actor)
        if dup:
            _append(s, org_id, t.id, "dispute", {"reason": t.dispute_note}, "system")
        audit(s, org_id, actor, "registry.registered", t.title_no, {"duplicate_of": dup.title_no if dup else None})
        out = to_dict(t)
    emit("registry.registered", {"org_id": org_id, "title_no": out["title_no"]})
    return out


def event(org_id: str, title_id: str, ev: str, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    from .privacy import tokenize

    if ev not in ("transfer", "dispute", "resolve", "revoke"):
        raise ValueError("unknown event")
    with session_scope() as s:
        t = s.get(Title, title_id)
        if not t or t.org_id != org_id:
            raise KeyError(title_id)
        if t.status == "revoked":
            raise ValueError("Title is revoked")
        p = dict(payload)
        if ev == "transfer":
            if t.status == "disputed":
                raise ValueError("A disputed title cannot be transferred until the dispute is resolved")
            if not p.get("new_owner_name"):
                raise ValueError("new_owner_name is required")
            p = {"from": t.owner_token, "to": tokenize(org_id, "owner_name", p.pop("new_owner_name"), subject=None), "consideration": p.get("consideration")}
            t.owner_token = p["to"]
        elif ev == "dispute":
            t.status, t.dispute_note = "disputed", p.get("reason", "")
        elif ev == "resolve":
            t.status, t.dispute_note = ("anchored" if t.block_height else "pending"), ""
        elif ev == "revoke":
            t.status = "revoked"
        _append(s, org_id, t.id, ev, p, actor)
        audit(s, org_id, actor, f"registry.{ev}", t.title_no, {k: v for k, v in p.items() if k not in ("from", "to")})
        return to_dict(t)


def seal_block(org_id: str, actor: str = "system") -> Optional[dict[str, Any]]:
    with session_scope() as s:
        pending = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.block_height.is_(None)).order_by(LedgerEntry.seq)).scalars().all()
        if not pending:
            return None
        last = s.execute(select(LedgerBlock).where(LedgerBlock.org_id == org_id).order_by(LedgerBlock.height.desc()).limit(1)).scalar_one_or_none()
        height = (last.height + 1) if last else 1
        prev = last.block_hash if last else GENESIS
        root = merkle_root([e.entry_hash for e in pending])
        header = {"org": org_id, "height": height, "prev": prev, "merkle_root": root, "count": len(pending), "first_seq": pending[0].seq,
                  "last_seq": pending[-1].seq}
        bh = h(canonical(header))
        sig = base64.b64encode(signing_key().sign(bytes.fromhex(bh))).decode()
        b = LedgerBlock(org_id=org_id, height=height, prev_block_hash=prev, merkle_root=root, entry_count=len(pending), block_hash=bh, signature=sig,
                        signer_key_id=key_id(), anchor_ref=anchor_external(header, bh))
        s.add(b)
        for e in pending:
            e.block_height = height
        for t in s.execute(select(Title).where(Title.org_id == org_id, Title.id.in_({e.title_id for e in pending}))).scalars():
            t.block_height = height
            if t.status == "pending":
                t.status = "anchored"
        audit(s, org_id, actor, "registry.block_sealed", str(height), {"entries": len(pending), "root": root})
        return to_dict(b)


def anchor_external(header: dict[str, Any], block_hash: str) -> str:
    """Integration point: submit block_hash to a Hyperledger Fabric chaincode or notary. Local-only by default."""
    return f"local:{block_hash[:16]}"


def _block_header(b: LedgerBlock, entries: list[LedgerEntry]) -> dict[str, Any]:
    return {"org": b.org_id, "height": b.height, "prev": b.prev_block_hash, "merkle_root": b.merkle_root, "count": b.entry_count,
            "first_seq": entries[0].seq if entries else None, "last_seq": entries[-1].seq if entries else None}


def verify(org_id: str, title_no: str, doc: Optional[bytes] = None, doc_hash: Optional[str] = None) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        return ok

    with session_scope() as s:
        t = s.execute(select(Title).where(Title.org_id == org_id, Title.title_no == title_no)).scalar_one_or_none()
        if not t:
            return {"title_no": title_no, "valid": False, "status": "not_found", "checks": [{"check": "Title exists", "ok": False, "detail": "No such title"}]}
        reg = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.title_id == t.id, LedgerEntry.event == "register")).scalar_one()
        given = h(doc) if doc else doc_hash
        if given:
            check("Document matches registered hash", given == reg.payload["doc_hash"], f"{given[:12]}... vs {reg.payload['doc_hash'][:12]}...")
        check("Title record matches ledger", t.doc_hash == reg.payload["doc_hash"], "stored hash vs ledger payload")
        ok_entry = h(canonical(reg.payload)) == reg.payload_hash and h(canonical({"seq": reg.seq, "title_id": reg.title_id, "event": reg.event,
                                                                                  "payload_hash": reg.payload_hash, "prev": reg.prev_hash})) == reg.entry_hash
        check("Ledger entry integrity", ok_entry, f"entry #{reg.seq}")
        prev_e = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.seq == reg.seq - 1)).scalar_one_or_none()
        check("Hash chain link", (prev_e.entry_hash if prev_e else GENESIS) == reg.prev_hash, "links to previous entry")
        anchored = reg.block_height is not None
        if anchored:
            b = s.execute(select(LedgerBlock).where(LedgerBlock.org_id == org_id, LedgerBlock.height == reg.block_height)).scalar_one()
            entries = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.block_height == b.height)
                                .order_by(LedgerEntry.seq)).scalars().all()
            leaves = [e.entry_hash for e in entries]
            idx = leaves.index(reg.entry_hash)
            check("Merkle inclusion proof", apply_proof(reg.entry_hash, merkle_proof(leaves, idx)) == b.merkle_root, f"block {b.height}")
            hdr_ok = h(canonical(_block_header(b, entries))) == b.block_hash
            check("Block header integrity", hdr_ok, b.block_hash[:16])
            try:
                Ed25519PublicKey.from_public_bytes(signing_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)) \
                    .verify(base64.b64decode(b.signature), bytes.fromhex(b.block_hash))
                sig_ok = True
            except Exception:
                sig_ok = False
            check("Registry signature", sig_ok, f"key {b.signer_key_id}")
        else:
            check("Anchored in a sealed block", False, "pending until the next anchoring run")
        history = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.title_id == t.id).order_by(LedgerEntry.seq)).scalars().all()
        hard = [c for c in checks if c["check"] != "Anchored in a sealed block"]
        valid = all(c["ok"] for c in hard)
        status = "revoked" if t.status == "revoked" else ("tampered" if not valid else ("disputed" if t.status == "disputed" else ("verified" if anchored else "pending")))
        return {"title_no": t.title_no, "valid": valid and t.status not in ("revoked",), "status": status, "checks": checks,
                "title": to_dict(t, exclude=("ocr_text",)),
                "history": [{"seq": e.seq, "event": e.event, "at": to_dict(e)["at"], "actor": e.actor, "block": e.block_height,
                             "entry_hash": e.entry_hash} for e in history]}


def verify_chain(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        entries = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq)).scalars().all()
        prev = GENESIS
        for e in entries:
            if e.prev_hash != prev or h(canonical(e.payload)) != e.payload_hash:
                return {"valid": False, "broken_at_seq": e.seq, "entries": len(entries)}
            if h(canonical({"seq": e.seq, "title_id": e.title_id, "event": e.event, "payload_hash": e.payload_hash, "prev": e.prev_hash})) != e.entry_hash:
                return {"valid": False, "broken_at_seq": e.seq, "entries": len(entries)}
            prev = e.entry_hash
        blocks = s.execute(select(LedgerBlock).where(LedgerBlock.org_id == org_id).order_by(LedgerBlock.height)).scalars().all()
        pb = GENESIS
        for b in blocks:
            be = [e for e in entries if e.block_height == b.height]
            if b.prev_block_hash != pb or merkle_root([e.entry_hash for e in be]) != b.merkle_root or h(canonical(_block_header(b, be))) != b.block_hash:
                return {"valid": False, "broken_at_block": b.height, "entries": len(entries), "blocks": len(blocks)}
            pb = b.block_hash
        return {"valid": True, "entries": len(entries), "blocks": len(blocks), "signer_key_id": key_id()}


@job_handler("registry.seal")
def _seal_job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return seal_block(org_id, params.get("actor", "scheduler")) or {"sealed": False}
