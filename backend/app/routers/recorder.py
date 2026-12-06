"""Lifecycle and status API for the background live option-chain recorder."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.options.chain_recorder import (
    get_recorder_status,
    start_recorder,
    stop_recorder,
)

router = APIRouter(prefix="/api/recorder", tags=["option-chain-recorder"])


class RecorderStart(BaseModel):
    interval_minutes: int = Field(default=5, ge=1, le=60)


@router.get("/status")
def recorder_status():
    return get_recorder_status()


@router.post("/start")
def recorder_start(request: RecorderStart):
    try:
        return start_recorder(request.interval_minutes)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not start option-chain recorder: {exc}") from exc


@router.post("/stop")
def recorder_stop():
    return stop_recorder()
