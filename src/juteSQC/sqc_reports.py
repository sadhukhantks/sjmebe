"""
SQC Reports — read-only daily reports that mirror the QC department's handwritten registers.

Only the Sliver Weight report needs its own endpoint: it stitches six SQC entry tables
(breaker card, carding, drawhead/finisher card, finisher drawing, spreader sliver + roll, morrah) into one
date-wise sheet. Jute Bag Test, Width Check and Yarn Test reports read the existing
`*_by_date` endpoints directly from the UI.
"""

import json
import logging
from datetime import date
from typing import List, Optional


from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.juteSQC import breaker_card_swt, card_sliver_wt, draw_sliver_wt, fin_draw_sliver_wt
from src.juteSQC.constants import (
    CARD_SLIVER_SECTIONS,
    DRAW_SECTIONS,
    DRAW_TIME_BANDS,
    FIN_DRAW_SECTIONS,
)
from src.juteSQC.spreader_sliver_wt import compute_spreader_sliver_stats
from src.models.jute import (
    JuteSqcBreakerCardSwt,
    JuteSqcCardSliverWt,
    JuteSqcDrawSliverWt,
    JuteSqcFinDrawSliverWt,
    JuteSqcSpreaderSliverWt,
)
from src.juteSQC.query import (
    get_breaker_card_swt_by_date_query,
    get_card_sliver_wt_by_date_query,
    get_draw_sliver_wt_by_date_query,
    get_fin_draw_sliver_wt_by_date_query,
    get_spreader_roll_wt_by_date_query,
    get_spreader_sliver_wt_by_date_query,
)

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_STD_MR_PCT = 20.0

# Register units: (gm factor, gm column label, weight column label). The entry forms take the
# raw grams and store gm x factor, so the report divides back to show the register's gm column.
UNIT_GM5 = (0.044, "Wt (gm / 5 yds)", "Wt (lbs / 100 yds)")
UNIT_GM30 = (1.0582, "Wt (gm / 30 yds)", "Actual (lbs / spyndle)")

SECTION_LABELS = {
    "INTER_CARD": "Inter Card",
    "TOW_BREAKER": "Tow Breaker",
    "HOPPER": "Hopper",
    "DRAWHEAD_SWT": "Drawhead (SWT)",
    "DRAWHEAD_SWP": "Drawhead (SWP)",
    "FINISHER_CARD": "Finisher Card",
    "HESS": "Finisher Drawing (Hessian)",
    "SWP": "Finisher Drawing (SWP)",
    "SWT": "Finisher Drawing (SWT)",
}


def _f(v) -> Optional[float]:
    return None if v is None else float(v)


def _loads(v) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except (ValueError, TypeError):
            return []
    return v if isinstance(v, list) else []


def _morrah_by_date_query():
    return text(
        """
        SELECT mw.morrah_wt_id, mw.trolley_no, mw.inspector_name, mw.avg_mr_pct, mw.weights,
               mw.calc_avg_weight, mw.calc_max_weight, mw.calc_min_weight, mw.calc_range,
               mw.calc_cv_pct, mw.count_lt, mw.count_ok, mw.count_hy,
               dm.dept_desc AS department, im.item_name AS jute_quality
        FROM jute_sqc_morrah_wt mw
        LEFT JOIN dept_mst dm ON dm.dept_id = mw.dept_id
        LEFT JOIN item_mst im ON im.item_id = mw.item_id
        WHERE mw.co_id = :co_id
          AND mw.entry_date = :entry_date
          AND mw.active = 1
          AND (:branch_id IS NULL OR mw.branch_id = :branch_id)
        ORDER BY mw.morrah_wt_id
        """
    )


def build_sliver_block(
    stage: str,
    m: dict,
    weights,
    mr_pcts,
    avg_wt=None,
    avg_mr=None,
    avg_corr=None,
    cv_ratio=None,
    unit=None,
    test=None,
    id_field=None,
) -> dict:
    """One machine's readings in the register layout: Sl / Wt / MR% / Regain (corrected) wt.

    Regain wt per reading = wt * (100 + std_mr) / (100 + mr) — same correction the entry
    modules use. Stored aggregates win; they are recomputed only when missing. CV is
    returned as a percent (entry tables store a ratio). With `unit` (factor, gm label, wt
    label) each reading also carries its register gm (= wt / factor, rounded)."""
    factor, gm_label, wt_label = unit if unit else (None, None, "Wt")
    std_mr = _f(m.get("std_mr_pct"))
    std = DEFAULT_STD_MR_PCT if std_mr is None else std_mr
    wts = [_f(w) for w in _loads(weights)]
    mrs = [_f(x) for x in _loads(mr_pcts)]

    readings = []
    for i, w in enumerate(wts):
        mr = mrs[i] if i < len(mrs) else None
        corr = round(w * (100 + std) / (100 + mr), 2) if w is not None and mr is not None else None
        gm = round(w / factor, 1) if factor and w is not None else None
        readings.append({"sl_no": i + 1, "gm": gm, "wt": w, "mr_pct": mr, "regain_wt": corr})

    def _mean(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    section = m.get("section") or m.get("card_side") or m.get("category")
    return {
        # Edit handle for the report's drill-down (None for read-only stages, e.g. roll).
        "test": test,
        "id": m.get(id_field) if id_field else None,
        "mc_id": m.get("mc_id"),
        "spell_id": m.get("spell_id"),
        "factor": factor,
        "stage": stage,
        "section": SECTION_LABELS.get(section, section) if section else None,
        "mech_code": m.get("mech_code"),
        "machine_name": m.get("machine_name"),
        "quality": m.get("quality") or m.get("jute_quality") or m.get("batch_plan_name"),
        "spell_code": m.get("spell_code"),
        "std_mr_pct": std,
        "gm_label": gm_label,
        "wt_label": wt_label,
        "readings": readings,
        "avg_gm": _mean([r["gm"] for r in readings]),
        "avg_wt": round(_f(avg_wt), 2) if avg_wt is not None else _mean([r["wt"] for r in readings]),
        "avg_mr_pct": round(_f(avg_mr), 2) if avg_mr is not None else _mean([r["mr_pct"] for r in readings]),
        "avg_regain_wt": round(_f(avg_corr), 2) if avg_corr is not None else _mean([r["regain_wt"] for r in readings]),
        "cv_pct": round(_f(cv_ratio) * 100, 2) if cv_ratio is not None else None,
    }


@router.get("/sqc_report_sliver_weight")
async def sqc_report_sliver_weight(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Daily Sliver Weight Report: every sliver-weight test of the date across all stages,
    plus the morrah weight sheets. {"data": {"blocks": [...], "morrah": [...]}}"""
    co_id = request.query_params.get("co_id")
    raw_date = request.query_params.get("entry_date")
    raw_branch = request.query_params.get("branch_id")
    if not co_id or not raw_date:
        raise HTTPException(status_code=400, detail="co_id and entry_date are required")
    try:
        params = {
            "co_id": int(co_id),
            "entry_date": date.fromisoformat(raw_date),
            "branch_id": int(raw_branch) if raw_branch else None,
        }
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid co_id / branch_id / entry_date")

    try:
        blocks = []
        for stage, query, unit, test in (
            ("Breaker Card", get_breaker_card_swt_by_date_query, UNIT_GM5, "breaker"),
            ("Carding", get_card_sliver_wt_by_date_query, UNIT_GM5, "card"),
            ("Drawhead / Finisher Card", get_draw_sliver_wt_by_date_query, UNIT_GM5, "draw"),
            ("Finisher Drawing", get_fin_draw_sliver_wt_by_date_query, UNIT_GM30, "fin_draw"),
        ):
            for r in db.execute(query(), params).fetchall():
                m = dict(r._mapping)
                blocks.append(
                    build_sliver_block(
                        stage, m, m.get("weights"), m.get("mr_pcts"),
                        m.get("calc_wt"), m.get("calc_mr_pct"), m.get("calc_corr_wt"), m.get("calc_cv_pct"),
                        unit, test, SLIVER_TESTS[test]["id_field"],
                    )
                )
        for r in db.execute(get_spreader_sliver_wt_by_date_query(), params).fetchall():
            m = dict(r._mapping)
            blocks.append(
                build_sliver_block(
                    "Spreader", m, m.get("observed_weights"), m.get("mr_pcts"),
                    m.get("calc_avg_obs"), m.get("calc_avg_mr"), m.get("calc_avg_corr"), m.get("calc_cv_pct"),
                    UNIT_GM5, "spreader", SLIVER_TESTS["spreader"]["id_field"],
                )
            )

        for r in db.execute(get_spreader_roll_wt_by_date_query(), params).fetchall():
            m = dict(r._mapping)
            blocks.append(
                build_sliver_block(
                    "Spreader Roll", m, m.get("roll_weights"), m.get("mr_pcts"),
                    m.get("calc_avg_obs"), m.get("calc_avg_mr_pct"), m.get("calc_avg_corr"), m.get("calc_cv_pct"),
                )
            )

        morrah = []
        for r in db.execute(_morrah_by_date_query(), params).fetchall():
            m = dict(r._mapping)
            m["weights"] = _loads(m.get("weights"))
            for k in ("avg_mr_pct", "calc_avg_weight", "calc_max_weight", "calc_min_weight", "calc_range", "calc_cv_pct"):
                m[k] = _f(m.get(k))
            morrah.append(m)

        return {"data": {"blocks": blocks, "morrah": morrah}}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error building sliver weight report")
        raise HTTPException(status_code=500, detail=str(e))


# =============================================================================
# Edit a reading-set from the report drill-down
# =============================================================================

# Per-test wiring: model, primary key, cuts per set, and how the stats are recomputed.
# Every test regains to STD MR 20% (the register); the CV band stays unevaluated.
SLIVER_TESTS = {
    "breaker": {
        "model": JuteSqcBreakerCardSwt, "id_field": "breaker_card_swt_id",
        "size": breaker_card_swt.SAMPLE_SIZE,
        "stats": lambda w, m: breaker_card_swt.compute_breaker_card_stats(w, m, None, None, None),
    },
    "card": {
        "model": JuteSqcCardSliverWt, "id_field": "card_sliver_wt_id",
        "sections": CARD_SLIVER_SECTIONS,
        "size": card_sliver_wt.SAMPLE_SIZE,
        "stats": lambda w, m: card_sliver_wt.compute_card_sliver_stats(w, m, None, None, None),
    },
    "draw": {
        "model": JuteSqcDrawSliverWt, "id_field": "draw_sliver_wt_id",
        "sections": DRAW_SECTIONS, "time_bands": DRAW_TIME_BANDS,
        "size": draw_sliver_wt.SAMPLE_SIZE,
        "stats": lambda w, m: card_sliver_wt.compute_card_sliver_stats(
            w, m, draw_sliver_wt.DRAW_STD_MR_PCT, None, None
        ),
    },
    "fin_draw": {
        "model": JuteSqcFinDrawSliverWt, "id_field": "fin_draw_sliver_wt_id",
        "sections": FIN_DRAW_SECTIONS,
        "size": fin_draw_sliver_wt.SAMPLE_SIZE,
        "stats": lambda w, m: card_sliver_wt.compute_card_sliver_stats(
            w, m, fin_draw_sliver_wt.DRAW_STD_MR_PCT, None, None
        ),
    },
    "spreader": {
        "model": JuteSqcSpreaderSliverWt, "id_field": "spreader_sliver_wt_id",
        "size": 4,
        "stats": lambda w, m: compute_spreader_sliver_stats(w, m, DEFAULT_STD_MR_PCT),
    },
}


class SliverReadingUpdate(BaseModel):
    """One reading-set edited from the report. weights are in the register's working unit
    (lbs/100 yds, or lbs/spyndle for finisher drawing) — the form converts from grams."""

    test: str
    id: int
    co_id: int
    mc_id: Optional[int] = None
    spell_id: Optional[int] = None
    quality: Optional[str] = Field(default=None, max_length=100)
    # Only for tests that carry them (card / draw / fin_draw; time band: draw). None = keep.
    section: Optional[str] = None
    time_band: Optional[str] = None
    weights: List[float] = Field(default_factory=list)
    mr_pcts: List[float] = Field(default_factory=list)


@router.put("/sqc_report_sliver_update")
async def sqc_report_sliver_update(
    body: SliverReadingUpdate,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Update machine / spell / quality / readings of one saved sliver reading-set and
    recompute its persisted stats. Scoped to co_id and active rows."""
    cfg = SLIVER_TESTS.get(body.test)
    if cfg is None:
        raise HTTPException(status_code=400, detail=f"Unknown test '{body.test}'")
    n = cfg["size"]
    if len(body.weights) != n or len(body.mr_pcts) != n:
        raise HTTPException(status_code=400, detail=f"Exactly {n} weights and {n} MR% readings are required")
    if any(w <= 0 for w in body.weights):
        raise HTTPException(status_code=400, detail="All weights must be positive")
    if any(m < 0 for m in body.mr_pcts):
        raise HTTPException(status_code=400, detail="All MR% readings must be non-negative")
    if body.mc_id is None:
        raise HTTPException(status_code=400, detail="A machine must be selected")
    quality = (body.quality or "").strip() or None
    if quality is None:
        raise HTTPException(status_code=400, detail="Quality is required")

    section = (body.section or "").strip().upper() or None
    if section is not None and section not in cfg.get("sections", ()):
        raise HTTPException(status_code=400, detail=f"Invalid section '{body.section}'")
    time_band = (body.time_band or "").strip().upper() or None
    if time_band is not None and time_band not in cfg.get("time_bands", ()):
        raise HTTPException(status_code=400, detail=f"Invalid time band '{body.time_band}'")

    model = cfg["model"]
    try:
        rec = (
            db.query(model)
            .filter(
                getattr(model, cfg["id_field"]) == body.id,
                model.co_id == body.co_id,
                model.active == 1,
            )
            .first()
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="Reading not found")

        weights = [float(w) for w in body.weights]
        mrs = [float(m) for m in body.mr_pcts]
        stats = cfg["stats"](weights, mrs)

        rec.mc_id = int(body.mc_id)
        rec.spell_id = int(body.spell_id) if body.spell_id is not None else None
        rec.quality = quality
        if section is not None:
            rec.section = section
        if "time_bands" in cfg and "time_band" in body.model_fields_set:
            rec.time_band = time_band  # sent by the entry form: blank clears it
        rec.mr_pcts = json.dumps(mrs)
        rec.std_mr_pct = stats["std_mr_pct"]
        if body.test == "spreader":
            rec.observed_weights = json.dumps(weights)
            for k in ("calc_avg_obs", "calc_avg_corr", "calc_avg_mr", "calc_stdev", "calc_cv_pct"):
                setattr(rec, k, stats[k])
        else:
            rec.weights = json.dumps(weights)
            for k in ("calc_wt", "calc_mr_pct", "calc_corr_wt", "calc_sdev", "calc_cv_pct", "cv_within_band"):
                setattr(rec, k, stats[k])
        rec.updated_by = token_data.get("user_id")
        db.commit()
        return {"data": {"message": "Reading updated", "id": body.id}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.exception("Error updating sliver reading")
        raise HTTPException(status_code=500, detail=str(e))


# =============================================================================
# Signed report uploads (printed PDF → signed + remarks by hand → scanned back in)
# =============================================================================

SQC_REPORT_TYPES = {"sliver_weight", "jute_bag_test", "width_check", "yarn_test"}
UPLOAD_CONTENT_TYPES = {"application/pdf", "image/jpeg", "image/jpg", "image/png"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _report_type(value: Optional[str]) -> str:
    rt = (value or "").strip().lower()
    if rt not in SQC_REPORT_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid report_type '{value}'")
    return rt


def _int_param(request: Request, name: str) -> int:
    raw = request.query_params.get(name)
    if not raw:
        raise HTTPException(status_code=400, detail=f"{name} is required")
    try:
        return int(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {name}")


@router.post("/sqc_report_upload")
async def sqc_report_upload(
    file: UploadFile = File(...),
    co_id: int = Form(...),
    branch_id: int = Form(...),
    report_type: str = Form(...),
    report_date: date = Form(...),
    remarks: Optional[str] = Form(None),
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Store a signed / annotated copy of an SQC report (PDF, JPG or PNG, max 10 MB)."""
    rt = _report_type(report_type)
    if file.content_type not in UPLOAD_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Only PDF, JPG or PNG files can be uploaded")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="File size exceeds 10 MB")
    try:
        res = db.execute(
            text(
                """
                INSERT INTO jute_sqc_report_upload
                    (co_id, branch_id, report_type, report_date, file_name, content_type,
                     file_size, file_data, remarks, updated_by)
                VALUES
                    (:co_id, :branch_id, :report_type, :report_date, :file_name, :content_type,
                     :file_size, :file_data, :remarks, :updated_by)
                """
            ),
            {
                "co_id": co_id,
                "branch_id": branch_id,
                "report_type": rt,
                "report_date": report_date,
                "file_name": (file.filename or "report")[:255],
                "content_type": file.content_type,
                "file_size": len(data),
                "file_data": data,
                "remarks": (remarks or "").strip() or None,
                "updated_by": token_data.get("user_id"),
            },
        )
        db.commit()
        return {"data": {"message": "Signed report uploaded", "report_upload_id": res.lastrowid}}
    except Exception as e:
        db.rollback()
        logger.exception("Error uploading signed SQC report")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sqc_report_uploads")
async def sqc_report_uploads(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Signed copies for one report type + date + branch (metadata only, newest first)."""
    co_id = _int_param(request, "co_id")
    branch_id = _int_param(request, "branch_id")
    rt = _report_type(request.query_params.get("report_type"))
    try:
        report_date = date.fromisoformat(request.query_params.get("report_date") or "")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid report_date")
    rows = db.execute(
        text(
            """
            SELECT report_upload_id, report_type, report_date, file_name, content_type,
                   file_size, remarks, updated_by, updated_date_time
            FROM jute_sqc_report_upload
            WHERE co_id = :co_id AND branch_id = :branch_id AND report_type = :rt
              AND report_date = :report_date AND active = 1
            ORDER BY report_upload_id DESC
            """
        ),
        {"co_id": co_id, "branch_id": branch_id, "rt": rt, "report_date": report_date},
    ).fetchall()
    out = []
    for r in rows:
        m = dict(r._mapping)
        m["report_date"] = str(m["report_date"])
        m["updated_date_time"] = str(m["updated_date_time"]) if m.get("updated_date_time") else None
        out.append(m)
    return {"data": out}


@router.get("/sqc_report_upload_file/{report_upload_id}")
async def sqc_report_upload_file(
    report_upload_id: int,
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Stream one signed copy inline (opens in the browser's PDF / image viewer)."""
    co_id = _int_param(request, "co_id")
    row = db.execute(
        text(
            """
            SELECT file_name, content_type, file_data FROM jute_sqc_report_upload
            WHERE report_upload_id = :id AND co_id = :co_id AND active = 1
            """
        ),
        {"id": report_upload_id, "co_id": co_id},
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    m = row._mapping
    safe_name = "".join(c for c in m["file_name"] if c.isalnum() or c in " ._-") or "report"
    return Response(
        content=bytes(m["file_data"]),
        media_type=m["content_type"],
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.delete("/sqc_report_upload/{report_upload_id}")
async def sqc_report_upload_delete(
    report_upload_id: int,
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Soft-delete a signed copy (active = 0)."""
    co_id = _int_param(request, "co_id")
    try:
        res = db.execute(
            text(
                """
                UPDATE jute_sqc_report_upload SET active = 0, updated_by = :by
                WHERE report_upload_id = :id AND co_id = :co_id AND active = 1
                """
            ),
            {"id": report_upload_id, "co_id": co_id, "by": token_data.get("user_id")},
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="File not found")
        db.commit()
        return {"data": {"message": "Deleted"}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.exception("Error deleting signed SQC report")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    # ponytail: self-check for the regain/average maths.
    b = build_sliver_block("Breaker Card", {"std_mr_pct": 20}, "[25, 30]", "[25, 20]")
    assert b["readings"][0]["regain_wt"] == 24.0, b
    assert b["readings"][1]["regain_wt"] == 30.0, b
    assert b["avg_wt"] == 27.5 and b["avg_regain_wt"] == 27.0 and b["cv_pct"] is None, b
    b = build_sliver_block("Spreader", {}, [10], [], 10, 20, 9.17, 0.0512)
    assert b["std_mr_pct"] == 20.0 and b["readings"][0]["regain_wt"] is None and b["cv_pct"] == 5.12, b
    # Register check — spreader 26/10/26: 2250 gm -> 99.0 lbs @ 40% -> 84.86.
    b = build_sliver_block("Spreader", {"std_mr_pct": 20}, [99.0], [40], unit=UNIT_GM5)
    assert b["readings"][0]["gm"] == 2250.0 and b["readings"][0]["regain_wt"] == 84.86, b
    print("ok")
