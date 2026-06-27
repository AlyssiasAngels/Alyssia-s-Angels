"""End-to-end pytest backend test for Platform Ledger Crowdfunding."""
import os
import io
import time
import uuid
import pytest
import requests
from pathlib import Path
from dotenv import load_dotenv

# Load frontend .env to get REACT_APP_BACKEND_URL
load_dotenv(Path(__file__).resolve().parents[2] / "frontend" / ".env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_EMAIL = "admin@platform.com"
ADMIN_OLD_PW = "Admin@12345"
ADMIN_NEW_PW = "NewAdmin@12345"

# Unique fundraiser per run to avoid email conflicts
FR_EMAIL = f"test_fr_{uuid.uuid4().hex[:8]}@test.com"
FR_PW = "Fundraiser@123"
FR_NAME = "Test Fundraiser"

session = requests.Session()
state = {}  # shared between tests


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---- AUTH ----
class TestAuth:
    def test_health_root(self):
        r = session.get(f"{API}/")
        assert r.status_code == 200
        assert r.json().get("status") == "ok"

    def test_register_fundraiser(self):
        r = session.post(f"{API}/auth/register", json={
            "full_name": FR_NAME, "email": FR_EMAIL, "password": FR_PW
        })
        assert r.status_code == 200, r.text
        data = r.json()
        assert "token" in data and data["user"]["email"] == FR_EMAIL
        assert data["user"]["requires_password_change"] is False
        state["fr_token"] = data["token"]
        state["fr_id"] = data["user"]["id"]

    def test_me_fundraiser(self):
        r = session.get(f"{API}/auth/me", headers=auth(state["fr_token"]))
        assert r.status_code == 200
        assert r.json()["requires_password_change"] is False

    def test_admin_login_requires_password_change(self):
        # Try old password first; if it fails, try new (admin may already have been changed in a prior run)
        r = session.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_OLD_PW})
        if r.status_code == 401:
            r = session.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_NEW_PW})
            assert r.status_code == 200, r.text
            data = r.json()
            state["admin_token"] = data["token"]
            state["admin_already_changed"] = True
            return
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["user"]["role"] == "admin"
        assert data["user"]["requires_password_change"] is True
        state["admin_token"] = data["token"]
        state["admin_already_changed"] = False

    def test_admin_change_password(self):
        if state.get("admin_already_changed"):
            pytest.skip("Admin already had password changed in prior run")
        r = session.post(f"{API}/auth/change-password",
                         json={"current_password": ADMIN_OLD_PW, "new_password": ADMIN_NEW_PW},
                         headers=auth(state["admin_token"]))
        assert r.status_code == 200, r.text
        # me should now be false
        m = session.get(f"{API}/auth/me", headers=auth(state["admin_token"]))
        assert m.json()["requires_password_change"] is False

    def test_admin_login_new_password(self):
        r = session.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_NEW_PW})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["user"]["requires_password_change"] is False
        state["admin_token"] = data["token"]

    def test_unauth_endpoint_returns_401(self):
        r = session.post(f"{API}/campaigns", json={
            "title": "x", "description": "x", "category": "Medical", "goal_amount": 100
        })
        assert r.status_code == 401

    def test_regular_user_admin_403(self):
        r = session.get(f"{API}/admin/campaigns", headers=auth(state["fr_token"]))
        assert r.status_code == 403


# ---- CAMPAIGN + UPLOAD ----
class TestCampaign:
    def test_create_campaign_pending(self):
        r = session.post(f"{API}/campaigns", headers=auth(state["fr_token"]), json={
            "title": "TEST_Help Medical",
            "description": "Need help",
            "category": "Medical",
            "goal_amount": 5000
        })
        assert r.status_code == 200, r.text
        c = r.json()
        assert c["status"] == "Pending"
        assert c["category"] == "Medical"
        state["campaign_id"] = c["id"]

    def test_pending_not_in_public_listing(self):
        r = session.get(f"{API}/campaigns")
        assert r.status_code == 200
        ids = [c["id"] for c in r.json()]
        assert state["campaign_id"] not in ids

    def test_upload_image(self):
        # Tiny valid 1x1 PNG bytes
        png = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
               b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff'
               b'\xff?\x00\x05\xfe\x02\xfe\xa3\xa3\xc4\xb6\x00\x00\x00\x00IEND\xaeB`\x82')
        files = {"file": ("test.png", io.BytesIO(png), "image/png")}
        r = session.post(f"{API}/upload", headers=auth(state["fr_token"]), files=files)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "url" in data and data["url"].startswith("/api/files/")
        state["upload_url"] = data["url"]
        # Verify retrievable
        full = f"{BASE_URL}{data['url']}"
        rr = session.get(full)
        assert rr.status_code == 200
        assert rr.headers.get("Content-Type", "").startswith("image/")

    def test_admin_assign_paypal_activates(self):
        r = session.post(f"{API}/admin/campaigns/{state['campaign_id']}/paypal",
                         headers=auth(state["admin_token"]),
                         json={"paypal_button_url": "https://paypal.me/test", "status": "Active"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "Active"

    def test_campaign_now_public(self):
        r = session.get(f"{API}/campaigns")
        ids = [c["id"] for c in r.json()]
        assert state["campaign_id"] in ids

    def test_category_filter(self):
        r = session.get(f"{API}/campaigns", params={"category": "Medical"})
        assert r.status_code == 200
        for c in r.json():
            assert c["category"] == "Medical"

    def test_min_donation_400(self):
        r = session.post(f"{API}/admin/donations/log", headers=auth(state["admin_token"]),
                         json={"campaign_id": state["campaign_id"], "donor_name": "Bob", "gross_amount": 4.99})
        assert r.status_code == 400

    def test_log_donation_math(self):
        r = session.post(f"{API}/admin/donations/log", headers=auth(state["admin_token"]),
                         json={"campaign_id": state["campaign_id"], "donor_name": "Alice", "gross_amount": 100})
        assert r.status_code == 200, r.text
        tx = r.json()
        assert tx["paypal_fee_deducted"] == 3.98
        assert tx["fundraiser_share"] == 91.01
        assert tx["platform_fee_deducted"] == 5.01
        # Check campaign balances
        c = session.get(f"{API}/campaigns/{state['campaign_id']}").json()
        assert abs(c["current_balance_gross"] - 100.0) < 0.01
        assert abs(c["current_balance_net"] - 91.01) < 0.01
        assert abs(c["available_for_payout"] - 91.01) < 0.01

    def test_public_donations_hides_fees(self):
        r = session.get(f"{API}/campaigns/{state['campaign_id']}/donations")
        assert r.status_code == 200
        items = r.json()
        assert len(items) >= 1
        for item in items:
            assert "platform_fee_deducted" not in item
            assert "paypal_fee_deducted" not in item
            assert "donor_name" in item
            assert "gross_amount" in item

    def test_dashboard_summary(self):
        r = session.get(f"{API}/dashboard/summary", headers=auth(state["fr_token"]))
        assert r.status_code == 200
        d = r.json()
        assert abs(d["gross_total"] - 100.0) < 0.01
        assert abs(d["net_total"] - 91.01) < 0.01
        assert abs(d["available_for_payout"] - 91.01) < 0.01


# ---- PAYOUT ----
class TestPayout:
    def test_payout_over_balance_400(self):
        r = session.post(f"{API}/payouts/request", headers=auth(state["fr_token"]),
                         json={"campaign_id": state["campaign_id"],
                               "amount_requested": 9999, "payout_paypal_email": "fr@pp.com"})
        assert r.status_code == 400

    def test_request_payout_locks_funds(self):
        r = session.post(f"{API}/payouts/request", headers=auth(state["fr_token"]),
                         json={"campaign_id": state["campaign_id"],
                               "amount_requested": 50, "payout_paypal_email": "fr@pp.com"})
        assert r.status_code == 200, r.text
        p = r.json()
        assert p["payout_status"] == "Pending"
        state["payout_id"] = p["payout_id"]
        c = session.get(f"{API}/campaigns/{state['campaign_id']}").json()
        assert abs(c["available_for_payout"] - 41.01) < 0.01

    def test_admin_approve_then_paid(self):
        r = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                         json={"payout_id": state["payout_id"], "decision": "Approved"})
        assert r.status_code == 200
        assert r.json()["payout_status"] == "Approved"
        r2 = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                          json={"payout_id": state["payout_id"], "decision": "Paid"})
        assert r2.status_code == 200
        assert r2.json()["payout_status"] == "Paid"

    def test_reject_restores_balance(self):
        # New payout request for $10
        r = session.post(f"{API}/payouts/request", headers=auth(state["fr_token"]),
                         json={"campaign_id": state["campaign_id"],
                               "amount_requested": 10, "payout_paypal_email": "fr@pp.com"})
        assert r.status_code == 200, r.text
        pid = r.json()["payout_id"]
        before = session.get(f"{API}/campaigns/{state['campaign_id']}").json()["available_for_payout"]
        rd = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                          json={"payout_id": pid, "decision": "Rejected"})
        assert rd.status_code == 200
        assert rd.json()["payout_status"] == "Rejected"
        after = session.get(f"{API}/campaigns/{state['campaign_id']}").json()["available_for_payout"]
        assert abs(after - (before + 10)) < 0.01
