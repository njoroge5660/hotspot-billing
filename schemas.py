from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class PackageCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    price: float = Field(..., gt=0)
    duration_hours: int = Field(..., gt=0)
    speed_mbps: Optional[float] = Field(default=None, gt=0)
    is_active: bool = True


class PackageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price: float
    duration_hours: int
    speed_mbps: Optional[float]
    is_active: bool
    created_at: datetime


class VoucherGenerateRequest(BaseModel):
    package_id: int = Field(..., gt=0)
    count: int = Field(default=1, ge=1, le=100)


class VoucherRedeemRequest(BaseModel):
    code: str = Field(..., min_length=3, max_length=32)
    device_mac: Optional[str] = Field(default=None, max_length=64)


class VoucherResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    package_id: int
    status: str
    device_mac: Optional[str]
    redeemed_at: Optional[datetime]
    expires_at: Optional[datetime]
    created_at: datetime