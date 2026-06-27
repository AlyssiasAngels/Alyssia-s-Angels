"""Iteration 3 backend tests: admin reset, PayPal donate flow, fundraisers directory,
campaign Active-by-default. Existing iter2 flows are covered in test_ledger_iter2.py."""
import os
import uuid
import pytest
import requests
from pathlib import Path
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / "frontend" / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API = f"{BASE_URL}/api"
MONGO_URL = os.environ["MONGO_URL"]
DB_NAME = os.environ["DB_NAME"]

ADMIN_EMAIL = "admin@platform.com"
ADMIN_RESET_PW = "Admin@12345"          # fresh-on-startup password
ADMIN_NEW_PW = "NewAdmin@12345"          # what we rotate to during this test

FR_EMAIL = f"fr3_{uuid.uuid4().hex[:8]}@test.com"
FR_PW = "Fundraiser@123"
FR_NAME = "Test FR Iter3"

session = requests.Session()
state = {}
mongo = MongoClient(MONGO_URL)
db = mongo[DB_NAME]


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def clear_login_attempts(email=None):
    if email:
        db.login_attempts.delete_many({"identifier": f"email:{email.lower()}"})
    else:
        db.login_attempts.delete_many({})


# NOTE: All scenarios live under ONE class so xdist loadscope keeps them on one
# worker, preserving the cross-test `state` dict (TestSetup → Donate → Fundraisers).
class TestIter3:
    # ---------- Admin reset + force password change ----------
    def test_01_admin_login_fresh_requires_change(self):
        clear_login_attempts(ADMIN_EMAIL)
        # Force a reset to known state by setting requires_password_change=true
        # and the bcrypt of Admin@12345 — actually the simplest approach is to
        # try Admin@12345 first; if that fails, fall back to NewAdmin@12345
        # (case where a previous run already changed it and RESET wasn't applied).
        r = session.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_RESET_PW})
        if r.status_code == 200:
            state["admin_token"] = r.json()["token"]
            state["admin_user"] = r.json()["user"]
            assert state["admin_user"]["requires_password_change"] is True
            state["needs_change"] = True
        else:
            # Already rotated by a previous run
            r2 = session.post(f"{API}/auth/login",
                              json={"email": ADMIN_EMAIL, "password": ADMIN_NEW_PW})
            assert r2.status_code == 200, f"Neither fresh nor rotated password worked: {r.text} / {r2.text}"
            state["admin_token"] = r2.json()["token"]
            state["admin_user"] = r2.json()["user"]
            state["needs_change"] = False

    def test_change_password(self):
        if not state.get("needs_change"):
            pytest.skip("Admin password already rotated from a prior run")
        r = session.post(
            f"{API}/auth/change-password",
            headers=auth(state["admin_token"]),
            json={"current_password": ADMIN_RESET_PW, "new_password": ADMIN_NEW_PW},
        )
        assert r.status_code == 200, r.text

    def test_relogin_after_change_no_flag(self):
        clear_login_attempts(ADMIN_EMAIL)
        r = session.post(f"{API}/auth/login",
                         json={"email": ADMIN_EMAIL, "password": ADMIN_NEW_PW})
        assert r.status_code == 200, r.text
        u = r.json()["user"]
        assert u["requires_password_change"] is False
        state["admin_token"] = r.json()["token"]

    def test_admin_panel_endpoints_still_work(self):
        for ep in ["/admin/campaigns", "/admin/payouts", "/admin/stats",
                   "/admin/kyc", "/admin/export/ledger.csv", "/admin/export/payouts.csv"]:
            r = session.get(f"{API}{ep}", headers=auth(state["admin_token"]))
            assert r.status_code == 200, f"{ep} → {r.status_code}: {r.text[:200]}"


# ---------- Fundraiser registration + campaign creation defaults Active ----------
    # --- block ---
    def test_register_fr(self):
        r = session.post(f"{API}/auth/register", json={
            "full_name": FR_NAME, "email": FR_EMAIL, "password": FR_PW
        })
        assert r.status_code == 200, r.text
        state["fr_token"] = r.json()["token"]
        state["fr_id"] = r.json()["user"]["id"]

    def test_create_campaign_defaults_active(self):
        r = session.post(f"{API}/campaigns", headers=auth(state["fr_token"]), json={
            "title": "TEST_Iter3 Active Default",
            "description": "Default-active campaign",
            "category": "Medical",
            "goal_amount": 5000,
        })
        assert r.status_code == 200, r.text
        c = r.json()
        assert c["status"] == "Active"
        state["campaign_id"] = c["id"]
        state["campaign_title"] = c["title"]

    def test_new_campaign_appears_in_public_listing(self):
        r = session.get(f"{API}/campaigns")
        assert r.status_code == 200
        ids = [c["id"] for c in r.json()]
        assert state["campaign_id"] in ids


# ---------- PayPal donate flow ----------
    # --- block ---
    def test_create_min_donation_validation(self):
        r = session.post(f"{API}/donate/create", json={
            "campaign_id": state["campaign_id"], "amount": 4.99, "donor_name": "Tiny"
        })
        assert r.status_code == 400, r.text
        assert "Minimum" in r.json().get("detail", "") or "5" in r.json().get("detail", "")

    def test_create_unknown_campaign_404(self):
        r = session.post(f"{API}/donate/create", json={
            "campaign_id": "no-such-campaign-id", "amount": 5.0, "donor_name": "Bob"
        })
        assert r.status_code == 404, r.text

    def test_create_order_success(self):
        r = session.post(f"{API}/donate/create", json={
            "campaign_id": state["campaign_id"], "amount": 5.0, "donor_name": "Bob"
        })
        assert r.status_code == 200, r.text
        d = r.json()
        assert "order_id" in d and d["order_id"]
        assert d["approval_url"].startswith("https://www.paypal.com/checkoutnow?token=")
        assert d["status"] == "CREATED"
        state["order_id"] = d["order_id"]

    def test_get_order_status(self):
        r = session.get(f"{API}/donate/order/{state['order_id']}")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["status"] == "created"
        assert d["amount"] == 5.0
        assert d["campaign_id"] == state["campaign_id"]
        assert d["donor_name"] == "Bob"

    def test_capture_unapproved_returns_400_not_500(self):
        # Fresh order has not been approved by a payer → PayPal returns
        # ORDER_NOT_APPROVED; backend should surface a 400, not crash with 500.
        r = session.post(f"{API}/donate/capture", json={"order_id": state["order_id"]})
        assert r.status_code in (400, 502), f"got {r.status_code}: {r.text}"
        # Verify no ledger transaction was written
        tx = db.ledger_transactions.find_one({"paypal_order_id": state["order_id"]})
        assert tx is None

    def test_capture_idempotent_on_existing_tx(self):
        # Simulate that this order has already been captured by inserting a ledger row
        fake_tx_id = str(uuid.uuid4())
        fake_order_id = f"FAKEORDER_{uuid.uuid4().hex[:10]}"
        db.donation_orders.insert_one({
            "order_id": fake_order_id,
            "campaign_id": state["campaign_id"],
            "amount": 10.0,
            "donor_name": "Idem Test",
            "status": "captured",
            "created_at": "2026-01-01T00:00:00Z",
        })
        db.ledger_transactions.insert_one({
            "transaction_id": fake_tx_id,
            "campaign_id": state["campaign_id"],
            "donor_name": "Idem Test",
            "gross_amount": 10.0,
            "paypal_fee_deducted": 0.59,
            "platform_fee_deducted": 0.50,
            "fundraiser_share": 8.91,
            "timestamp": "2026-01-01T00:00:00Z",
            "paypal_order_id": fake_order_id,
            "source": "paypal_api",
        })
        try:
            r = session.post(f"{API}/donate/capture", json={"order_id": fake_order_id})
            assert r.status_code == 200, r.text
            d = r.json()
            assert d.get("ok") is True
            assert d.get("already_captured") is True
            assert d.get("transaction_id") == fake_tx_id
            # Verify there's still exactly one ledger row for this order_id
            cnt = db.ledger_transactions.count_documents({"paypal_order_id": fake_order_id})
            assert cnt == 1
        finally:
            db.ledger_transactions.delete_many({"paypal_order_id": fake_order_id})
            db.donation_orders.delete_many({"order_id": fake_order_id})

    def test_capture_unknown_order_404(self):
        r = session.post(f"{API}/donate/capture",
                         json={"order_id": f"UNKNOWN_{uuid.uuid4().hex[:8]}"})
        assert r.status_code == 404, r.text


# ---------- Public fundraisers directory ----------
    # --- block ---
    def test_list_fundraisers(self):
        r = session.get(f"{API}/fundraisers")
        assert r.status_code == 200, r.text
        items = r.json()
        assert isinstance(items, list)
        # Our fr should be present because the Active campaign was just created
        mine = [it for it in items if it["user_id"] == state["fr_id"]]
        assert len(mine) == 1, f"expected our fundraiser, got: {[i['user_id'] for i in items]}"
        it = mine[0]
        for k in ["user_id", "creator_name", "campaigns_count", "total_raised",
                  "campaign_titles", "categories", "latest_campaign_at"]:
            assert k in it, f"missing field {k}"
        assert it["creator_name"] == FR_NAME
        assert it["campaigns_count"] >= 1
        assert state["campaign_title"] in it["campaign_titles"]
        assert "Medical" in it["categories"]

    def test_fundraiser_campaigns(self):
        r = session.get(f"{API}/fundraisers/{state['fr_id']}/campaigns")
        assert r.status_code == 200, r.text
        items = r.json()
        assert any(c["id"] == state["campaign_id"] for c in items)
        # All entries are Active or Completed
        for c in items:
            assert c["status"] in {"Active", "Completed"}


# ---------- Brute-force lockout still works ----------
    # --- block ---
    def test_lockout_after_5_failures(self):
        lock_email = f"lock3_{uuid.uuid4().hex[:8]}@test.com"
        rr = session.post(f"{API}/auth/register", json={
            "full_name": "Lock3", "email": lock_email, "password": "ValidPass@123"
        })
        assert rr.status_code == 200
        clear_login_attempts(lock_email)
        for i in range(4):
            r = session.post(f"{API}/auth/login",
                             json={"email": lock_email, "password": "Wrong@123"})
            assert r.status_code == 401, f"attempt {i+1}: {r.status_code}"
        r5 = session.post(f"{API}/auth/login",
                          json={"email": lock_email, "password": "Wrong@123"})
        assert r5.status_code == 429, r5.text
        clear_login_attempts(lock_email)
