from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.security import current_user, require
from src.services import retests


class CreateCampaign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total_clamps: int = Field(ge=0, le=500)
    coupon_reference_c: float = Field(0.0, ge=0, le=25)


class CellTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cover_cell"]
    cover: str = Field(min_length=1, max_length=32)
    zone: str = Field(min_length=1, max_length=32)
    minute: int = Field(ge=0, le=6)
    press_setting: str = Field(min_length=1, max_length=32)


class CouponTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["standard_coupon"]
    # Optional: a different standard piece may carry its own reference temperature.
    reference_c: float | None = Field(None, ge=0, le=25)


Target = Annotated[CellTarget | CouponTarget, Field(discriminator="kind")]


class Zeroing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    bias_c: float = Field(ge=-25, le=25)
    tolerance_c: float = Field(ge=0, le=5)


class ClampOpen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clamp_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    target: Target


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clamp_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    reading_c: float = Field(ge=0, le=25)


router = APIRouter(tags=["Re-test and calibration"])


@router.post("/runs/{run_id}/retest", status_code=201)
def create_campaign(run_id: UUID, data: CreateCampaign, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"retest:{user['id']}", 20):
        raise Problem(429, "retest_limited", "Retest quota reached.")
    return retests.create(run_id, user["id"], data.total_clamps, data.coupon_reference_c)


@router.get("/retest")
def list_campaigns(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return retests.list_campaigns(limit, offset)


@router.post("/retest/{campaign_id}/zeroing")
def book_zeroing(campaign_id: UUID, data: Zeroing, user=Depends(require(Role.ANALYST))):
    return retests.zeroing(campaign_id, user["id"], data.sheet_id, data.bias_c, data.tolerance_c)


@router.post("/retest/{campaign_id}/clamps")
def open_clamp(campaign_id: UUID, data: ClampOpen, user=Depends(require(Role.ANALYST))):
    return retests.open_clamp(campaign_id, user["id"], data.clamp_id, data.target.model_dump())


@router.post("/retest/{campaign_id}/receipts")
def receipt(campaign_id: UUID, data: Receipt, user=Depends(require(Role.ANALYST))):
    return retests.receipt(campaign_id, user["id"], data.clamp_id, data.reading_c)


@router.get("/retest/{campaign_id}")
def readback(campaign_id: UUID, _user=Depends(current_user)):
    return retests.readback(campaign_id)


@router.get("/retest/{campaign_id}/next-clamp")
def next_clamp(campaign_id: UUID, _user=Depends(current_user)):
    return retests.next_clamp(campaign_id)
