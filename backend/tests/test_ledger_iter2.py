"""Iteration 2 backend tests: brute-force lockout, KYC, comments, CSV export, payout gating."""
import io
import os
import uuid
import csv as csv_module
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
ADMIN_PW = "NewAdmin@12345"

FR_EMAIL = f"fr2_{uuid.uuid4().hex[:8]}@test.com"
FR_PW = "Fundraiser@123"
FR_NAME = "Test FR Iter2"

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


# ---------- Setup ----------
class TestSetup:
    def test_admin_login(self):
        clear_login_attempts(ADMIN_EMAIL)
        r = session.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
        assert r.status_code == 200, r.text
        state["admin_token"] = r.json()["token"]

    def test_register_fr(self):
        r = session.post(f"{API}/auth/register", json={
            "full_name": FR_NAME, "email": FR_EMAIL, "password": FR_PW
        })
        assert r.status_code == 200, r.text
        state["fr_token"] = r.json()["token"]
        state["fr_id"] = r.json()["user"]["id"]


# ---------- Brute force lockout ----------
class TestBruteForceLockout:
    def test_lockout_after_5_failures(self):
        lock_email = f"lock_{uuid.uuid4().hex[:8]}@test.com"
        # register so user exists
        rr = session.post(f"{API}/auth/register", json={
            "full_name": "Lock User", "email": lock_email, "password": "ValidPass@123"
        })
        assert rr.status_code == 200
        clear_login_attempts(lock_email)

        # 4 failed attempts -> 401
        for i in range(4):
            r = session.post(f"{API}/auth/login", json={"email": lock_email, "password": "Wrong@123"})
            assert r.status_code == 401, f"attempt {i+1} expected 401, got {r.status_code}"

        # 5th failed -> 429 (lockout sets and same call returns 429)
        r5 = session.post(f"{API}/auth/login", json={"email": lock_email, "password": "Wrong@123"})
        assert r5.status_code == 429, f"5th attempt expected 429, got {r5.status_code}: {r5.text}"
        assert "Too many failed attempts" in r5.json().get("detail", "")

        # subsequent attempt (even with correct password) -> 429
        r6 = session.post(f"{API}/auth/login", json={"email": lock_email, "password": "ValidPass@123"})
        assert r6.status_code == 429, f"locked correct-pw attempt expected 429, got {r6.status_code}"

        # clear and verify correct login works + clears counter
        clear_login_attempts(lock_email)
        r_ok = session.post(f"{API}/auth/login", json={"email": lock_email, "password": "ValidPass@123"})
        assert r_ok.status_code == 200, r_ok.text
        rec = db.login_attempts.find_one({"identifier": f"email:{lock_email}"})
        assert rec is None, "successful login should delete login_attempts record"


# ---------- KYC ----------
class TestKYC:
    def test_kyc_initial_status(self):
        r = session.get(f"{API}/auth/me", headers=auth(state["fr_token"]))
        d = r.json()
        assert d["kyc_status"] == "none"
        assert d["identity_verified"] is False

    def test_upload_doc(self):
        png = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
               b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff'
               b'\xff?\x00\x05\xfe\x02\xfe\xa3\xa3\xc4\xb6\x00\x00\x00\x00IEND\xaeB`\x82')
        files = {"file": ("id.png", io.BytesIO(png), "image/png")}
        r = session.post(f"{API}/upload", headers=auth(state["fr_token"]), files=files)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "path" in data and "url" in data
        state["doc_path"] = data["path"]

    def test_kyc_submit(self):
        r = session.post(f"{API}/kyc/submit", headers=auth(state["fr_token"]),
                         json={"legal_name": "Test Legal Name", "document_path": state["doc_path"]})
        assert r.status_code == 200, r.text
        assert r.json()["kyc_status"] == "pending"

        # /auth/me reflects pending
        m = session.get(f"{API}/auth/me", headers=auth(state["fr_token"])).json()
        assert m["kyc_status"] == "pending"
        assert m["kyc_legal_name"] == "Test Legal Name"
        assert m["identity_verified"] is False

    def test_admin_kyc_list_403_for_fr(self):
        r = session.get(f"{API}/admin/kyc", headers=auth(state["fr_token"]))
        assert r.status_code == 403

    def test_admin_kyc_list(self):
        r = session.get(f"{API}/admin/kyc", headers=auth(state["admin_token"]))
        assert r.status_code == 200
        items = r.json()
        ids = [u["id"] for u in items]
        assert state["fr_id"] in ids

    def test_admin_kyc_reject(self):
        r = session.post(f"{API}/admin/kyc/review", headers=auth(state["admin_token"]),
                         json={"user_id": state["fr_id"], "decision": "rejected",
                               "rejection_reason": "Blurry doc"})
        assert r.status_code == 200, r.text
        m = session.get(f"{API}/auth/me", headers=auth(state["fr_token"])).json()
        assert m["kyc_status"] == "rejected"
        assert m["kyc_rejection_reason"] == "Blurry doc"
        assert m["identity_verified"] is False

    def test_admin_kyc_verify(self):
        # resubmit
        r0 = session.post(f"{API}/kyc/submit", headers=auth(state["fr_token"]),
                          json={"legal_name": "Test Legal Name", "document_path": state["doc_path"]})
        assert r0.status_code == 200
        r = session.post(f"{API}/admin/kyc/review", headers=auth(state["admin_token"]),
                         json={"user_id": state["fr_id"], "decision": "verified"})
        assert r.status_code == 200, r.text
        m = session.get(f"{API}/auth/me", headers=auth(state["fr_token"])).json()
        assert m["kyc_status"] == "verified"
        assert m["identity_verified"] is True


# ---------- Payout gating ----------
class TestPayoutGating:
    def test_create_campaign_and_donation(self):
        # Need to first revoke kyc to test gating before verifying
        # We'll create a second fundraiser for the gating test (cleaner)
        email = f"frg_{uuid.uuid4().hex[:8]}@test.com"
        rr = session.post(f"{API}/auth/register", json={
            "full_name": "Gating FR", "email": email, "password": FR_PW
        })
        assert rr.status_code == 200
        state["g_token"] = rr.json()["token"]
        state["g_id"] = rr.json()["user"]["id"]

        # Create campaign
        rc = session.post(f"{API}/campaigns", headers=auth(state["g_token"]), json={
            "title": "TEST_Gating Campaign", "description": "x",
            "category": "Medical", "goal_amount": 1000
        })
        assert rc.status_code == 200
        cid = rc.json()["id"]
        state["g_campaign_id"] = cid

        # Activate
        ra = session.post(f"{API}/admin/campaigns/{cid}/paypal",
                          headers=auth(state["admin_token"]),
                          json={"paypal_button_url": "https://paypal.me/x", "status": "Active"})
        assert ra.status_code == 200

        # Log donation
        rd = session.post(f"{API}/admin/donations/log", headers=auth(state["admin_token"]),
                          json={"campaign_id": cid, "donor_name": "X", "gross_amount": 100})
        assert rd.status_code == 200

        # Request payout
        rp = session.post(f"{API}/payouts/request", headers=auth(state["g_token"]), json={
            "campaign_id": cid, "amount_requested": 50, "payout_paypal_email": "fr@pp.com"
        })
        assert rp.status_code == 200, rp.text
        state["g_payout_id"] = rp.json()["payout_id"]

    def test_approve_blocked_without_kyc(self):
        r = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                         json={"payout_id": state["g_payout_id"], "decision": "Approved"})
        assert r.status_code == 400, f"expected 400, got {r.status_code}: {r.text}"
        assert "identity" in r.json().get("detail", "").lower() or "verif" in r.json().get("detail", "").lower()

    def test_rejection_works_without_kyc(self):
        # Create another payout to reject
        rp = session.post(f"{API}/payouts/request", headers=auth(state["g_token"]), json={
            "campaign_id": state["g_campaign_id"], "amount_requested": 10, "payout_paypal_email": "fr@pp.com"
        })
        assert rp.status_code == 200
        pid = rp.json()["payout_id"]
        r = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                         json={"payout_id": pid, "decision": "Rejected"})
        assert r.status_code == 200, r.text
        assert r.json()["payout_status"] == "Rejected"

    def test_approve_after_kyc_verified(self):
        # Submit and verify KYC for gating fundraiser
        # upload doc
        png = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
               b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff'
               b'\xff?\x00\x05\xfe\x02\xfe\xa3\xa3\xc4\xb6\x00\x00\x00\x00IEND\xaeB`\x82')
        files = {"file": ("id.png", io.BytesIO(png), "image/png")}
        up = session.post(f"{API}/upload", headers=auth(state["g_token"]), files=files).json()
        session.post(f"{API}/kyc/submit", headers=auth(state["g_token"]),
                     json={"legal_name": "Gating Legal", "document_path": up["path"]})
        rv = session.post(f"{API}/admin/kyc/review", headers=auth(state["admin_token"]),
                          json={"user_id": state["g_id"], "decision": "verified"})
        assert rv.status_code == 200

        # Now approve
        r = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                         json={"payout_id": state["g_payout_id"], "decision": "Approved"})
        assert r.status_code == 200, r.text
        assert r.json()["payout_status"] == "Approved"

        # Then Paid
        r2 = session.post(f"{API}/admin/payouts/decision", headers=auth(state["admin_token"]),
                          json={"payout_id": state["g_payout_id"], "decision": "Paid"})
        assert r2.status_code == 200
        assert r2.json()["payout_status"] == "Paid"


# ---------- Comments ----------
class TestComments:
    def test_anonymous_comment(self):
        # Use g_campaign_id (Active campaign)
        cid = state["g_campaign_id"]
        r = session.post(f"{API}/comments", json={
            "campaign_id": cid, "body": "Great cause!", "display_name": "Stranger"
        })
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["is_anonymous"] is True
        assert d["author_id"] is None
        assert d["author_name"] == "Stranger"
        state["anon_comment_id"] = d["comment_id"]

    def test_auth_comment(self):
        cid = state["g_campaign_id"]
        r = session.post(f"{API}/comments", headers=auth(state["fr_token"]), json={
            "campaign_id": cid, "body": "Thanks for support"
        })
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["is_anonymous"] is False
        assert d["author_id"] == state["fr_id"]
        assert d["author_name"] == FR_NAME
        state["auth_comment_id"] = d["comment_id"]

    def test_list_comments(self):
        cid = state["g_campaign_id"]
        r = session.get(f"{API}/campaigns/{cid}/comments")
        assert r.status_code == 200
        ids = [c["comment_id"] for c in r.json()]
        assert state["anon_comment_id"] in ids
        assert state["auth_comment_id"] in ids

    def test_empty_body_400(self):
        r = session.post(f"{API}/comments", json={
            "campaign_id": state["g_campaign_id"], "body": "   "
        })
        assert r.status_code == 400

    def test_too_long_400(self):
        r = session.post(f"{API}/comments", json={
            "campaign_id": state["g_campaign_id"], "body": "x" * 1001
        })
        assert r.status_code == 400

    def test_admin_delete_403_for_fr(self):
        r = session.delete(f"{API}/admin/comments/{state['anon_comment_id']}",
                           headers=auth(state["fr_token"]))
        assert r.status_code == 403

    def test_admin_delete(self):
        r = session.delete(f"{API}/admin/comments/{state['anon_comment_id']}",
                           headers=auth(state["admin_token"]))
        assert r.status_code == 200
        # list no longer contains
        r2 = session.get(f"{API}/campaigns/{state['g_campaign_id']}/comments")
        ids = [c["comment_id"] for c in r2.json()]
        assert state["anon_comment_id"] not in ids


# ---------- CSV Export ----------
class TestCSVExport:
    def test_ledger_csv_403_for_fr(self):
        r = session.get(f"{API}/admin/export/ledger.csv", headers=auth(state["fr_token"]))
        assert r.status_code == 403

    def test_ledger_csv(self):
        r = session.get(f"{API}/admin/export/ledger.csv", headers=auth(state["admin_token"]))
        assert r.status_code == 200, r.text
        assert "text/csv" in r.headers.get("content-type", "")
        assert 'attachment; filename="ledger.csv"' in r.headers.get("content-disposition", "")
        text = r.text
        first_line = text.splitlines()[0]
        expected = "transaction_id,timestamp,campaign_id,campaign_title,campaign_owner,donor_name,gross_amount,paypal_fee_deducted,platform_fee_deducted,fundraiser_share"
        assert first_line == expected, f"header mismatch:\n{first_line}\n!=\n{expected}"
        # at least one data row
        rdr = csv_module.reader(io.StringIO(text))
        rows = list(rdr)
        assert len(rows) >= 2, "expected at least header + one row"

    def test_payouts_csv_403_for_fr(self):
        r = session.get(f"{API}/admin/export/payouts.csv", headers=auth(state["fr_token"]))
        assert r.status_code == 403

    def test_payouts_csv(self):
        r = session.get(f"{API}/admin/export/payouts.csv", headers=auth(state["admin_token"]))
        assert r.status_code == 200, r.text
        assert "text/csv" in r.headers.get("content-type", "")
        assert 'attachment; filename="payouts.csv"' in r.headers.get("content-disposition", "")
        header = r.text.splitlines()[0]
        for col in ["payout_id", "requested_at", "payout_status", "user_email",
                    "user_name", "campaign_title", "amount_requested", "payout_paypal_email"]:
            assert col in header, f"missing column {col} in header: {header}"


# ---------- RBAC ----------
class TestRBAC:
    def test_admin_kyc_review_403(self):
        r = session.post(f"{API}/admin/kyc/review", headers=auth(state["fr_token"]),
                         json={"user_id": state["fr_id"], "decision": "verified"})
        assert r.status_code == 403
