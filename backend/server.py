from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

import os
import uuid
import logging
import requests
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional

import bcrypt
import jwt
from fastapi import (
    FastAPI,
    APIRouter,
    HTTPException,
    Depends,
    Request,
    Response,
    UploadFile,
    File,
    Form,
    Header,
    Query,
)
from fastapi.responses import StreamingResponse
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field, ConfigDict
import io

# ---------- Logging ----------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("ledger")

# ---------- MongoDB ----------
MONGO_URL = os.environ["MONGO_URL"]
DB_NAME = os.environ["DB_NAME"]
client = AsyncIOMotorClient(MONGO_URL)
db = client[DB_NAME]

# ---------- Constants ----------
JWT_ALGORITHM = "HS256"
JWT_ACCESS_MINUTES = 60 * 24  # 1 day for convenience
APP_NAME = os.environ.get("APP_NAME", "ledger-crowdfunding")
STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
EMERGENT_KEY = os.environ.get("EMERGENT_LLM_KEY")

storage_key: Optional[str] = None

# ---------- App ----------
app = FastAPI(title="Platform Ledger Crowdfunding")
api = APIRouter(prefix="/api")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Helpers ----------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: str, email: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=JWT_ACCESS_MINUTES),
        "type": "access",
    }
    return jwt.encode(payload, os.environ["JWT_SECRET"], algorithm=JWT_ALGORITHM)


def d2(x) -> float:
    """Round to 2 decimal places."""
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def process_donation(gross: float) -> dict:
    """Spec formula: PayPal 3.49% + 0.49, total user fee 8.5% + 0.49, platform = settled - fundraiser."""
    actual_paypal_fee = gross * 0.0349 + 0.49
    settled_cash = gross - actual_paypal_fee
    total_user_fee = gross * 0.085 + 0.49
    fundraiser_share = gross - total_user_fee
    platform_profit = settled_cash - fundraiser_share
    return {
        "paypal_fee_deducted": d2(actual_paypal_fee),
        "platform_fee_deducted": d2(platform_profit),
        "fundraiser_share": d2(fundraiser_share),
        "settled_cash": d2(settled_cash),
    }


# ---------- Auth dependency ----------
async def get_current_user(
    authorization: Optional[str] = Header(None),
) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = authorization[7:]
    try:
        payload = jwt.decode(token, os.environ["JWT_SECRET"], algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

    user = await db.users.find_one({"id": payload["sub"]}, {"password_hash": 0})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    user.pop("_id", None)
    return user


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return user


# ---------- Pydantic Models ----------
class RegisterIn(BaseModel):
    full_name: str
    email: EmailStr
    password: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class CampaignCreateIn(BaseModel):
    title: str
    description: str
    category: str  # Medical, Memorial, Education, Creative
    goal_amount: float
    image_url: Optional[str] = None


class CampaignUpdatePayPalIn(BaseModel):
    paypal_button_url: str
    status: Optional[str] = "Active"


class LogDonationIn(BaseModel):
    campaign_id: str
    donor_name: Optional[str] = "Anonymous"
    gross_amount: float


class PayoutRequestIn(BaseModel):
    campaign_id: str
    amount_requested: float
    payout_paypal_email: EmailStr


class PayoutDecisionIn(BaseModel):
    payout_id: str
    decision: str  # Approved | Paid | Rejected


# ---------- Object Storage ----------
def init_storage() -> Optional[str]:
    global storage_key
    if storage_key:
        return storage_key
    if not EMERGENT_KEY:
        logger.warning("EMERGENT_LLM_KEY not set; storage disabled")
        return None
    try:
        r = requests.post(
            f"{STORAGE_URL}/init", json={"emergent_key": EMERGENT_KEY}, timeout=30
        )
        r.raise_for_status()
        storage_key = r.json()["storage_key"]
        logger.info("Object storage initialized")
        return storage_key
    except Exception as e:
        logger.error(f"Storage init failed: {e}")
        return None


def put_object(path: str, data: bytes, content_type: str) -> dict:
    key = init_storage()
    if not key:
        raise HTTPException(status_code=500, detail="Storage not available")
    r = requests.put(
        f"{STORAGE_URL}/objects/{path}",
        headers={"X-Storage-Key": key, "Content-Type": content_type},
        data=data,
        timeout=120,
    )
    r.raise_for_status()
    return r.json()


def get_object(path: str):
    key = init_storage()
    if not key:
        raise HTTPException(status_code=500, detail="Storage not available")
    r = requests.get(
        f"{STORAGE_URL}/objects/{path}",
        headers={"X-Storage-Key": key},
        timeout=60,
    )
    r.raise_for_status()
    return r.content, r.headers.get("Content-Type", "application/octet-stream")


# ---------- Routes ----------
@api.get("/")
async def root():
    return {"message": "Platform Ledger Crowdfunding API", "status": "ok"}


# ---- Auth ----
@api.post("/auth/register")
async def register(body: RegisterIn):
    email = body.email.lower().strip()
    existing = await db.users.find_one({"email": email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    user = {
        "id": str(uuid.uuid4()),
        "full_name": body.full_name,
        "email": email,
        "password_hash": hash_password(body.password),
        "role": "user",
        "requires_password_change": False,
        "payout_paypal_email": None,
        "identity_verified": False,
        "created_at": now_iso(),
    }
    await db.users.insert_one(user)
    token = create_access_token(user["id"], user["email"], user["role"])
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "full_name": user["full_name"],
            "email": user["email"],
            "role": user["role"],
            "requires_password_change": False,
        },
    }


@api.post("/auth/login")
async def login(body: LoginIn):
    email = body.email.lower().strip()
    user = await db.users.find_one({"email": email})
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token(user["id"], user["email"], user["role"])
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "full_name": user.get("full_name", ""),
            "email": user["email"],
            "role": user["role"],
            "requires_password_change": user.get("requires_password_change", False),
        },
    }


@api.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    return {
        "id": user["id"],
        "full_name": user.get("full_name", ""),
        "email": user["email"],
        "role": user["role"],
        "requires_password_change": user.get("requires_password_change", False),
        "payout_paypal_email": user.get("payout_paypal_email"),
    }


@api.post("/auth/change-password")
async def change_password(
    body: PasswordChangeIn, user: dict = Depends(get_current_user)
):
    full = await db.users.find_one({"id": user["id"]})
    if not full or not verify_password(body.current_password, full["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password incorrect")
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    await db.users.update_one(
        {"id": user["id"]},
        {
            "$set": {
                "password_hash": hash_password(body.new_password),
                "requires_password_change": False,
            }
        },
    )
    return {"ok": True}


# ---- Upload ----
@api.post("/upload")
async def upload(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    allowed = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    if file.content_type not in allowed:
        raise HTTPException(status_code=400, detail="Only image uploads allowed")
    ext = (file.filename or "img").split(".")[-1].lower() if "." in (file.filename or "") else "bin"
    path = f"{APP_NAME}/uploads/{user['id']}/{uuid.uuid4()}.{ext}"
    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Max 8MB upload")
    result = put_object(path, data, file.content_type)
    await db.files.insert_one(
        {
            "id": str(uuid.uuid4()),
            "owner_id": user["id"],
            "storage_path": result["path"],
            "original_filename": file.filename,
            "content_type": file.content_type,
            "size": result["size"],
            "is_deleted": False,
            "created_at": now_iso(),
        }
    )
    # Return a relative URL that the frontend can use through our /api/files endpoint
    return {"path": result["path"], "url": f"/api/files/{result['path']}"}


@api.get("/files/{file_path:path}")
async def get_file(file_path: str):
    # Public file serving (campaign images are public)
    record = await db.files.find_one(
        {"storage_path": file_path, "is_deleted": False}
    )
    if not record:
        raise HTTPException(status_code=404, detail="File not found")
    data, ctype = get_object(file_path)
    return StreamingResponse(io.BytesIO(data), media_type=record.get("content_type", ctype))


# ---- Campaigns ----
@api.post("/campaigns")
async def create_campaign(body: CampaignCreateIn, user: dict = Depends(get_current_user)):
    if body.goal_amount < 1:
        raise HTTPException(status_code=400, detail="Goal must be at least $1")
    if body.category not in {"Medical", "Memorial", "Education", "Creative"}:
        raise HTTPException(status_code=400, detail="Invalid category")
    campaign = {
        "id": str(uuid.uuid4()),
        "user_id": user["id"],
        "creator_name": user.get("full_name", ""),
        "title": body.title.strip(),
        "description": body.description.strip(),
        "category": body.category,
        "goal_amount": d2(body.goal_amount),
        "current_balance_gross": 0.0,
        "current_balance_net": 0.0,
        "available_for_payout": 0.0,
        "status": "Pending",  # Active once admin assigns PayPal URL
        "paypal_button_url": None,
        "image_url": body.image_url,
        "created_at": now_iso(),
    }
    await db.campaigns.insert_one(campaign)
    campaign.pop("_id", None)
    return campaign


@api.get("/campaigns")
async def list_campaigns(
    category: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    mine: bool = Query(False),
    authorization: Optional[str] = Header(None),
):
    q = {}
    if category and category != "All":
        q["category"] = category
    if status:
        q["status"] = status
    else:
        # Public: only Active
        if not mine:
            q["status"] = {"$in": ["Active", "Completed"]}

    if mine:
        # Need auth
        user = await get_current_user(authorization)
        q["user_id"] = user["id"]

    cursor = db.campaigns.find(q, {"_id": 0}).sort("created_at", -1)
    items = await cursor.to_list(500)
    return items


@api.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str):
    c = await db.campaigns.find_one({"id": campaign_id}, {"_id": 0})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return c


@api.get("/campaigns/{campaign_id}/donations")
async def get_campaign_donations(campaign_id: str):
    items = (
        await db.ledger_transactions.find({"campaign_id": campaign_id}, {"_id": 0})
        .sort("timestamp", -1)
        .to_list(200)
    )
    # Public view: hide platform_fee_deducted from public
    public = [
        {
            "transaction_id": t["transaction_id"],
            "donor_name": t.get("donor_name", "Anonymous"),
            "gross_amount": t["gross_amount"],
            "timestamp": t["timestamp"],
        }
        for t in items
    ]
    return public


# ---- Admin: campaign management ----
@api.get("/admin/campaigns")
async def admin_list_campaigns(admin: dict = Depends(require_admin)):
    items = await db.campaigns.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


@api.post("/admin/campaigns/{campaign_id}/paypal")
async def admin_assign_paypal(
    campaign_id: str,
    body: CampaignUpdatePayPalIn,
    admin: dict = Depends(require_admin),
):
    c = await db.campaigns.find_one({"id": campaign_id})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found")
    await db.campaigns.update_one(
        {"id": campaign_id},
        {
            "$set": {
                "paypal_button_url": body.paypal_button_url.strip(),
                "status": body.status or "Active",
            }
        },
    )
    updated = await db.campaigns.find_one({"id": campaign_id}, {"_id": 0})
    return updated


@api.post("/admin/donations/log")
async def admin_log_donation(body: LogDonationIn, admin: dict = Depends(require_admin)):
    if body.gross_amount < 5:
        raise HTTPException(status_code=400, detail="Minimum donation is $5")
    c = await db.campaigns.find_one({"id": body.campaign_id})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found")
    split = process_donation(body.gross_amount)
    tx = {
        "transaction_id": str(uuid.uuid4()),
        "campaign_id": body.campaign_id,
        "donor_name": (body.donor_name or "Anonymous").strip() or "Anonymous",
        "gross_amount": d2(body.gross_amount),
        "paypal_fee_deducted": split["paypal_fee_deducted"],
        "platform_fee_deducted": split["platform_fee_deducted"],
        "fundraiser_share": split["fundraiser_share"],
        "timestamp": now_iso(),
        "logged_by_admin_id": admin["id"],
    }
    await db.ledger_transactions.insert_one(tx)
    await db.campaigns.update_one(
        {"id": body.campaign_id},
        {
            "$inc": {
                "current_balance_gross": d2(body.gross_amount),
                "current_balance_net": split["fundraiser_share"],
                "available_for_payout": split["fundraiser_share"],
            }
        },
    )
    tx.pop("_id", None)
    return tx


@api.get("/admin/transactions")
async def admin_transactions(admin: dict = Depends(require_admin)):
    items = (
        await db.ledger_transactions.find({}, {"_id": 0})
        .sort("timestamp", -1)
        .to_list(1000)
    )
    return items


@api.get("/admin/stats")
async def admin_stats(admin: dict = Depends(require_admin)):
    pipeline = [
        {
            "$group": {
                "_id": None,
                "gross": {"$sum": "$gross_amount"},
                "platform_profit": {"$sum": "$platform_fee_deducted"},
                "fundraiser": {"$sum": "$fundraiser_share"},
                "paypal_fees": {"$sum": "$paypal_fee_deducted"},
                "count": {"$sum": 1},
            }
        }
    ]
    agg = await db.ledger_transactions.aggregate(pipeline).to_list(1)
    totals = agg[0] if agg else {"gross": 0, "platform_profit": 0, "fundraiser": 0, "paypal_fees": 0, "count": 0}
    totals.pop("_id", None)
    campaigns_count = await db.campaigns.count_documents({})
    pending_payouts = await db.payout_requests.count_documents({"payout_status": "Pending"})
    users_count = await db.users.count_documents({"role": "user"})
    return {
        "gross": d2(totals.get("gross", 0)),
        "platform_profit": d2(totals.get("platform_profit", 0)),
        "fundraiser_total": d2(totals.get("fundraiser", 0)),
        "paypal_fees": d2(totals.get("paypal_fees", 0)),
        "donations_count": totals.get("count", 0),
        "campaigns_count": campaigns_count,
        "users_count": users_count,
        "pending_payouts": pending_payouts,
    }


# ---- Payouts ----
@api.post("/payouts/request")
async def request_payout(body: PayoutRequestIn, user: dict = Depends(get_current_user)):
    c = await db.campaigns.find_one({"id": body.campaign_id, "user_id": user["id"]})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found or not yours")
    available = float(c.get("available_for_payout", 0))
    if body.amount_requested <= 0:
        raise HTTPException(status_code=400, detail="Amount must be positive")
    if body.amount_requested > available + 0.001:
        raise HTTPException(
            status_code=400, detail=f"Requested exceeds available balance (${available:.2f})"
        )
    payout = {
        "payout_id": str(uuid.uuid4()),
        "user_id": user["id"],
        "user_email": user["email"],
        "user_name": user.get("full_name", ""),
        "campaign_id": body.campaign_id,
        "campaign_title": c["title"],
        "amount_requested": d2(body.amount_requested),
        "payout_paypal_email": body.payout_paypal_email.lower().strip(),
        "payout_status": "Pending",
        "requested_at": now_iso(),
        "processed_at": None,
        "admin_notes": None,
    }
    # Lock the funds
    await db.campaigns.update_one(
        {"id": body.campaign_id},
        {"$inc": {"available_for_payout": -d2(body.amount_requested)}},
    )
    # Persist user's payout email
    await db.users.update_one(
        {"id": user["id"]},
        {"$set": {"payout_paypal_email": body.payout_paypal_email.lower().strip()}},
    )
    await db.payout_requests.insert_one(payout)
    payout.pop("_id", None)
    return payout


@api.get("/payouts/mine")
async def my_payouts(user: dict = Depends(get_current_user)):
    items = (
        await db.payout_requests.find({"user_id": user["id"]}, {"_id": 0})
        .sort("requested_at", -1)
        .to_list(500)
    )
    return items


@api.get("/admin/payouts")
async def admin_payouts(admin: dict = Depends(require_admin)):
    items = (
        await db.payout_requests.find({}, {"_id": 0})
        .sort("requested_at", -1)
        .to_list(1000)
    )
    return items


@api.post("/admin/payouts/decision")
async def admin_payout_decision(body: PayoutDecisionIn, admin: dict = Depends(require_admin)):
    if body.decision not in {"Approved", "Paid", "Rejected"}:
        raise HTTPException(status_code=400, detail="Invalid decision")
    p = await db.payout_requests.find_one({"payout_id": body.payout_id})
    if not p:
        raise HTTPException(status_code=404, detail="Payout not found")
    if p["payout_status"] in {"Paid", "Rejected"}:
        raise HTTPException(status_code=400, detail="Already finalized")

    update = {
        "payout_status": body.decision,
        "processed_at": now_iso(),
    }
    await db.payout_requests.update_one({"payout_id": body.payout_id}, {"$set": update})

    # If rejected, return funds back to the campaign's available_for_payout
    if body.decision == "Rejected":
        await db.campaigns.update_one(
            {"id": p["campaign_id"]},
            {"$inc": {"available_for_payout": float(p["amount_requested"])}},
        )
    updated = await db.payout_requests.find_one({"payout_id": body.payout_id}, {"_id": 0})
    return updated


# ---------- Dashboard summary ----------
@api.get("/dashboard/summary")
async def dashboard_summary(user: dict = Depends(get_current_user)):
    campaigns = await db.campaigns.find({"user_id": user["id"]}, {"_id": 0}).to_list(200)
    gross = sum(float(c.get("current_balance_gross", 0)) for c in campaigns)
    net = sum(float(c.get("current_balance_net", 0)) for c in campaigns)
    available = sum(float(c.get("available_for_payout", 0)) for c in campaigns)
    pending = await db.payout_requests.count_documents(
        {"user_id": user["id"], "payout_status": "Pending"}
    )
    return {
        "campaign_count": len(campaigns),
        "gross_total": d2(gross),
        "net_total": d2(net),
        "available_for_payout": d2(available),
        "pending_payouts": pending,
    }


# ---------- Startup ----------
@app.on_event("startup")
async def on_startup():
    # Indexes
    await db.users.create_index("email", unique=True)
    await db.users.create_index("id", unique=True)
    await db.campaigns.create_index("id", unique=True)
    await db.campaigns.create_index("user_id")
    await db.ledger_transactions.create_index("campaign_id")
    await db.payout_requests.create_index("user_id")

    # Seed admin
    admin_email = os.environ["ADMIN_EMAIL"].lower().strip()
    admin_password = os.environ["ADMIN_PASSWORD"]
    existing = await db.users.find_one({"email": admin_email})
    if not existing:
        await db.users.insert_one(
            {
                "id": str(uuid.uuid4()),
                "full_name": "Platform Admin",
                "email": admin_email,
                "password_hash": hash_password(admin_password),
                "role": "admin",
                "requires_password_change": True,
                "identity_verified": True,
                "payout_paypal_email": None,
                "created_at": now_iso(),
            }
        )
        logger.info(f"Seeded admin: {admin_email}")
    else:
        logger.info(f"Admin already exists: {admin_email}")

    # Initialize storage (best effort)
    init_storage()


@app.on_event("shutdown")
async def on_shutdown():
    client.close()


app.include_router(api)
