from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
from fastapi.responses import FileResponse
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from database import Base, engine, get_db
from models import HotspotPackage, HotspotVoucher
from schemas import (
    PackageCreate,
    PackageResponse,
    VoucherGenerateRequest,
    VoucherRedeemRequest,
    VoucherResponse,
)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Hotspot & ISP Billing API",
    description="Manage hotspot packages, vouchers, subscribers, and router status.",
    version="0.4.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

static_dir = Path(__file__).resolve().parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/app", StaticFiles(directory=static_dir, html=True), name="static")


def _generate_unique_code(db: Session) -> str:
    while True:
        code = f"WF-{secrets.token_hex(3).upper()}"
        exists = db.query(HotspotVoucher).filter(HotspotVoucher.code == code).first()
        if not exists:
            return code


@app.get("/")
def root():
    return {
        "service": "Hotspot & ISP Billing API",
        "status": "running",
        "docs_url": "/docs",
        "app_url": "/app/",
    }
@app.get("/portal", include_in_schema=False)
def serve_portal():
    return FileResponse("static/portal.html")

@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/packages", response_model=PackageResponse, status_code=201)
def create_package(payload: PackageCreate, db: Session = Depends(get_db)):
    existing = (
        db.query(HotspotPackage)
        .filter(HotspotPackage.name == payload.name.strip())
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400, detail="A package with this name already exists."
        )

    package = HotspotPackage(
        name=payload.name.strip(),
        price=payload.price,
        duration_hours=payload.duration_hours,
        speed_mbps=payload.speed_mbps,
        is_active=payload.is_active,
    )
    db.add(package)
    db.commit()
    db.refresh(package)
    return package


@app.get("/packages", response_model=list[PackageResponse])
def list_packages(db: Session = Depends(get_db)):
    return db.query(HotspotPackage).order_by(HotspotPackage.id.asc()).all()


@app.patch("/packages/{package_id}/toggle", response_model=PackageResponse)
def toggle_package_active(package_id: int, db: Session = Depends(get_db)):
    package = (
        db.query(HotspotPackage)
        .filter(HotspotPackage.id == package_id)
        .first()
    )
    if not package:
        raise HTTPException(status_code=404, detail="Package not found.")

    package.is_active = not package.is_active
    db.commit()
    db.refresh(package)
    return package


@app.post("/vouchers/generate", response_model=list[VoucherResponse], status_code=201)
def generate_vouchers(
    payload: VoucherGenerateRequest, db: Session = Depends(get_db)
):
    package = (
        db.query(HotspotPackage)
        .filter(HotspotPackage.id == payload.package_id)
        .first()
    )
    if not package:
        raise HTTPException(status_code=404, detail="Package not found.")
    if not package.is_active:
        raise HTTPException(status_code=400, detail="Package is inactive.")

    created_vouchers: list[HotspotVoucher] = []
    for _ in range(payload.count):
        voucher = HotspotVoucher(
            code=_generate_unique_code(db),
            package_id=package.id,
            status="unused",
        )
        db.add(voucher)
        created_vouchers.append(voucher)

    db.commit()
    for v in created_vouchers:
        db.refresh(v)
    return created_vouchers


@app.get("/vouchers", response_model=list[VoucherResponse])
def list_vouchers(db: Session = Depends(get_db)):
    return db.query(HotspotVoucher).order_by(HotspotVoucher.id.desc()).all()


@app.post("/vouchers/redeem", response_model=VoucherResponse)
def redeem_voucher(payload: VoucherRedeemRequest, db: Session = Depends(get_db)):
    normalized_code = payload.code.strip().upper()
    voucher = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.code == normalized_code)
        .first()
    )
    if not voucher:
        raise HTTPException(status_code=404, detail="Voucher code not found.")
    if voucher.status != "unused":
        raise HTTPException(
            status_code=400,
            detail=f"Voucher cannot be redeemed (current status: {voucher.status}).",
        )

    package = (
        db.query(HotspotPackage)
        .filter(HotspotPackage.id == voucher.package_id)
        .first()
    )
    if not package:
        raise HTTPException(status_code=404, detail="Associated package not found.")

    now = datetime.now(timezone.utc)
    voucher.status = "active"
    voucher.device_mac = payload.device_mac.strip() if payload.device_mac else None
    voucher.redeemed_at = now
    voucher.expires_at = now + timedelta(hours=package.duration_hours)

    db.commit()
    db.refresh(voucher)
    return voucher


@app.get("/vouchers/{code}/status")
def check_voucher_status(code: str, db: Session = Depends(get_db)):
    normalized_code = code.strip().upper()
    voucher = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.code == normalized_code)
        .first()
    )
    if not voucher:
        raise HTTPException(status_code=404, detail="Voucher code not found.")

    now = datetime.now(timezone.utc)
    if voucher.status == "active" and voucher.expires_at is not None:
        expires_at = (
            voucher.expires_at
            if voucher.expires_at.tzinfo is not None
            else voucher.expires_at.replace(tzinfo=timezone.utc)
        )
        if now >= expires_at:
            voucher.status = "expired"
            db.commit()
            db.refresh(voucher)

    return {
        "code": voucher.code,
        "status": voucher.status,
        "device_mac": voucher.device_mac,
        "redeemed_at": voucher.redeemed_at,
        "expires_at": voucher.expires_at,
        "is_currently_valid": voucher.status == "active",
    }


@app.post("/vouchers/{code}/disconnect", response_model=VoucherResponse)
def disconnect_voucher(code: str, db: Session = Depends(get_db)):
    normalized_code = code.strip().upper()
    voucher = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.code == normalized_code)
        .first()
    )
    if not voucher:
        raise HTTPException(status_code=404, detail="Voucher code not found.")
    if voucher.status != "active":
        raise HTTPException(
            status_code=400,
            detail=f"Only active vouchers can be disconnected (current status: {voucher.status}).",
        )

    now = datetime.now(timezone.utc)
    voucher.status = "expired"
    voucher.expires_at = now
    db.commit()
    db.refresh(voucher)
    return voucher


@app.get("/sessions/active", response_model=list[VoucherResponse])
def list_active_sessions(db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    active_vouchers = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.status == "active")
        .order_by(HotspotVoucher.expires_at.asc())
        .all()
    )

    valid_sessions: list[HotspotVoucher] = []
    changed = False
    for voucher in active_vouchers:
        if voucher.expires_at is not None:
            expires_at = (
                voucher.expires_at
                if voucher.expires_at.tzinfo is not None
                else voucher.expires_at.replace(tzinfo=timezone.utc)
            )
            if now >= expires_at:
                voucher.status = "expired"
                changed = True
                continue
        valid_sessions.append(voucher)

    if changed:
        db.commit()

    return valid_sessions


@app.get("/devices/{device_mac}/vouchers", response_model=list[VoucherResponse])
def get_device_vouchers(device_mac: str, db: Session = Depends(get_db)):
    normalized_mac = device_mac.strip().upper()
    vouchers = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.device_mac.isnot(None))
        .order_by(HotspotVoucher.id.desc())
        .all()
    )
    return [
        v
        for v in vouchers
        if v.device_mac and v.device_mac.strip().upper() == normalized_mac
    ]


@app.get("/reports/revenue")
def revenue_report(db: Session = Depends(get_db)):
    packages = db.query(HotspotPackage).all()
    package_map = {pkg.id: pkg for pkg in packages}

    redeemed_vouchers = (
        db.query(HotspotVoucher)
        .filter(HotspotVoucher.status.in_(["active", "expired"]))
        .all()
    )

    total_revenue = 0.0
    by_package: dict[str, dict] = {
        pkg.name: {
            "package_id": pkg.id,
            "package_name": pkg.name,
            "unit_price": pkg.price,
            "vouchers_redeemed": 0,
            "revenue": 0.0,
        }
        for pkg in packages
    }

    for voucher in redeemed_vouchers:
        pkg = package_map.get(voucher.package_id)
        if not pkg:
            continue
        total_revenue += pkg.price
        entry = by_package[pkg.name]
        entry["vouchers_redeemed"] += 1
        entry["revenue"] += pkg.price

    return {
        "total_redeemed_vouchers": len(redeemed_vouchers),
        "total_revenue": total_revenue,
        "breakdown_by_package": list(by_package.values()),
    }