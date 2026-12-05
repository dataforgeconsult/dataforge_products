"""FRD/PRD -> recon configuration draft (human review required before it becomes a recon).

Flow: extract text -> prompt with JSON schema + example -> validate with pydantic -> self-repair loop
-> store as PENDING_REVIEW draft (YAML + assumptions + open questions + field provenance)
-> reviewer edits / approves -> new recon (or new version of an existing recon).
"""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError

from ..config.loader import config_json_schema, load_config, parse_config_text, to_yaml
from ..settings import get_settings
from ..store import repository as repo
from ..store.db import utcnow
from .gateway import AIGateway, extract_json
from .prompts import CONFIG_GEN_SYSTEM, CONFIG_REPAIR

log = logging.getLogger(__name__)
EXAMPLE = Path(__file__).with_name("example_config.yaml")


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if ext == ".docx":
        import docx

        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:  # FRDs keep field mappings in tables
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as e:  # optional dependency
            raise ValueError("install openpyxl to read Excel mapping documents") from e
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets:
            lines.append(f"# sheet {ws.title}")
            for row in ws.iter_rows(values_only=True):
                lines.append(" | ".join("" if v is None else str(v) for v in row))
        return "\n".join(lines)
    return data.decode("utf-8", errors="replace")


def _errors(e: Exception) -> list[str]:
    if isinstance(e, ValidationError):
        return [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
    return [str(e)]


def generate_config_draft(filename: str, data: bytes, model: Optional[str] = None, hint: Optional[str] = None,
                          created_by: Optional[str] = None, recon_id: Optional[str] = None,
                          gateway: Optional[AIGateway] = None, max_repairs: int = 2) -> dict[str, Any]:
    s = get_settings()
    text = extract_text(filename, data)
    truncated = len(text) > s.ai_max_input_chars
    doc = text[: s.ai_max_input_chars]
    example = EXAMPLE.read_text() if EXAMPLE.exists() else ""
    system = CONFIG_GEN_SYSTEM.replace("{schema}", json.dumps(config_json_schema())).replace("{example}", example)
    user = f"Document: {filename}\n"
    if recon_id:
        user += f"Use recon_id: {recon_id}\n"
    if hint:
        user += f"Reviewer guidance: {hint}\n"
    user += f"\n----- DOCUMENT START -----\n{doc}\n----- DOCUMENT END -----"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    gw = gateway or AIGateway()
    used_model, result, errors = None, {}, []
    for attempt in range(max_repairs + 1):
        content, used_model = gw.chat(messages, model=model, json_mode=True, temperature=0.0)
        try:
            result = extract_json(content)
            cfg_raw = result.get("config", result)
            if recon_id:
                cfg_raw["recon_id"] = recon_id
            cfg = load_config(cfg_raw)
            errors = []
            break
        except (ValidationError, ValueError, json.JSONDecodeError) as e:
            errors = _errors(e)
            log.info("config draft validation failed (attempt %s): %s", attempt + 1, errors[:5])
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": CONFIG_REPAIR.format(errors="\n".join(errors[:40]))}]
    cfg_raw = result.get("config", result) if isinstance(result, dict) else {}
    if errors:
        import yaml

        cfg_yaml = yaml.safe_dump(cfg_raw, sort_keys=False) if cfg_raw else None
    else:
        cfg_yaml = to_yaml(cfg)
    questions = list(result.get("open_questions") or [])
    if truncated:
        questions.insert(0, f"Document was truncated to {s.ai_max_input_chars} characters; check later sections.")
    return repo.save_draft(
        recon_id=(cfg_raw or {}).get("recon_id") or recon_id, source_filename=filename, source_text=text,
        config_yaml=cfg_yaml, assumptions=result.get("assumptions") or [], open_questions=questions,
        field_sources=result.get("field_sources") or [], validation_errors=errors,
        confidence=result.get("confidence"), status="PENDING_REVIEW" if cfg_yaml else "FAILED",
        model=used_model, created_by=created_by,
    )


def validate_draft_yaml(config_yaml: str) -> list[str]:
    try:
        load_config(parse_config_text(config_yaml))
        return []
    except Exception as e:
        return _errors(e)


def edit_draft(draft_id: str, config_yaml: str, editor: Optional[str] = None) -> dict[str, Any]:
    d = repo.get_draft(draft_id)
    if d["status"] not in ("PENDING_REVIEW", "FAILED"):
        raise ValueError(f"draft is {d['status']}")
    errs = validate_draft_yaml(config_yaml)
    return repo.update_draft(draft_id, config_yaml=config_yaml, validation_errors=errs, status="PENDING_REVIEW",
                             reviewed_by=editor)


def approve_draft(draft_id: str, reviewer: str, comment: Optional[str] = None) -> dict[str, Any]:
    d = repo.get_draft(draft_id)
    if d["status"] != "PENDING_REVIEW":
        raise ValueError(f"draft is {d['status']}, expected PENDING_REVIEW")
    cfg = load_config(parse_config_text(d["config_yaml"]))  # raises if still invalid
    rec = repo.save_recon(cfg, created_by=reviewer, comment=comment or f"approved AI draft {draft_id}", source="ai_draft")
    repo.update_draft(draft_id, status="APPROVED", reviewed_by=reviewer, reviewed_at=utcnow(), review_comment=comment,
                      recon_id=cfg.recon_id, validation_errors=[])
    return rec


def reject_draft(draft_id: str, reviewer: str, comment: Optional[str] = None) -> dict[str, Any]:
    return repo.update_draft(draft_id, status="REJECTED", reviewed_by=reviewer, reviewed_at=utcnow(),
                             review_comment=comment)
