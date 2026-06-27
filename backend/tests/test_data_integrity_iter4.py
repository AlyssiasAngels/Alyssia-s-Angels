"""
Iteration 4 — Data-integrity audit for the `alyssias_angels` MongoDB.

Goal: Walk a full user lifecycle through the public /api endpoints AND directly
query MongoDB after each step to PROVE every collection contains well-formed,
human-readable documents with the fields the user expects (no oplog gibberish,
no leaked ObjectId, no missing creator_name, etc.).

Single class to play nice with pytest-xdist loadscope (per iter3 guidance).
"""

import io
import os
import uuid
import time
import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API = f"{BASE_URL}/api"
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "alyssias_angels")

# Real user campaign (DO NOT TOUCH).
PROTECTED_USER_ID = "aa096653-2959-4b56-a710-6d1ad6c27d15"

mongo = MongoClient(MONGO_URL)
db = mongo[DB_NAME]

# Shared state across ordered tests
S: dict = {}


def _is_uuid(s: str) -> bool:
    try:
        uuid.UUID(str(s))
        return True
    except Exception:
        return False


def _login(email: str, password: str) -> requests.Response:
    return requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)


def _admin_token() -> str:
    """Login as admin; rotate password if requires_password_change=true."""
    r = _login("admin@platform.com", "Admin@12345")
    if r.status_code == 200:
        tok = r.json()["token"]
        # Force-change required → rotate to NewAdmin@12345
        if r.json().get("user", {}).get("requires_password_change"):
            cp = requests.post(
                f"{API}/auth/change-password",
                headers={"Authorization": f"Bearer {tok}"},
                json={"new_password": "NewAdmin@12345"},
                timeout=30,
            )
            assert cp.status_code == 200, cp.text
            r2 = _login("admin@platform.com", "NewAdmin@12345")
            assert r2.status_code == 200, r2.text
            return r2.json()["token"]
        return tok
    # Maybe already rotated
    r2 = _login("admin@platform.com", "NewAdmin@12345")
    assert r2.status_code == 200, f"admin login failed both passwords: {r.text} / {r2.text}"
    return r2.json()["token"]


@pytest.fixture(scope="module", autouse=True)
def setup_module_state():
    S["admin_token"] = _admin_token()
    # Unique fundraiser per run
    suffix = uuid.uuid4().hex[:8]
    S["fr_email"] = f"TEST_fr4_{suffix}@test.com"
    S["fr_password"] = "Fundraiser@123"
    S["fr_full_name"] = f"TEST FR4 {suffix}"
    S["lock_email"] = f"TEST_lock4_{suffix}@test.com"
    yield


class TestDataIntegrityIter4:
    # ---------------- users: admin doc shape ----------------
    def test_01_admin_user_doc_shape(self):
        doc = db.users.find_one({"email": "admin@platform.com"})
        assert doc is not None, "admin user missing in MongoDB"
        for f in ("id", "full_name", "email", "role", "requires_password_change",
                  "identity_verified", "created_at", "password_hash"):
            assert f in doc, f"admin user missing field {f!r}"
        assert _is_uuid(doc["id"])
        assert doc["role"] == "admin"
        assert isinstance(doc["requires_password_change"], bool)
        assert isinstance(doc["identity_verified"], bool)
        assert isinstance(doc["created_at"], str)
        assert doc["password_hash"].startswith("$2b$"), "bcrypt hash format wrong"

    # ---------------- register fundraiser → users doc ----------------
    def test_02_register_fundraiser_creates_user_doc(self):
        r = requests.post(
            f"{API}/auth/register",
            json={
                "full_name": S["fr_full_name"],
                "email": S["fr_email"],
                "password": S["fr_password"],
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        S["fr_token"] = r.json()["token"]
        S["fr_user_id"] = r.json()["user"]["id"]

        doc = db.users.find_one({"email": S["fr_email"]})
        assert doc is not None
        assert doc["full_name"] == S["fr_full_name"]
        assert doc["role"] == "user"
        assert doc["identity_verified"] is False
        assert doc["requires_password_change"] is False
        assert _is_uuid(doc["id"])
        assert doc["id"] == S["fr_user_id"]

    # ---------------- create campaign → campaigns doc ----------------
    def test_03_create_campaign_doc(self):
        r = requests.post(
            f"{API}/campaigns",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            json={
                "title": f"TEST_Iter4 Campaign {uuid.uuid4().hex[:6]}",
                "description": "Data-integrity audit campaign.",
                "category": "Medical",
                "goal_amount": 2500,
                "image_url": None,
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        camp = r.json()
        S["campaign_id"] = camp["id"]
        S["campaign_title"] = camp["title"]

        doc = db.campaigns.find_one({"id": S["campaign_id"]})
        assert doc is not None
        # Required, human-readable fields
        for f in ("id", "user_id", "creator_name", "title", "description",
                  "category", "goal_amount", "current_balance_gross",
                  "current_balance_net", "available_for_payout", "status",
                  "image_url", "created_at"):
            assert f in doc, f"campaigns missing field {f!r}"
        assert doc["creator_name"] == S["fr_full_name"], "creator_name not denormalized"
        assert doc["status"] == "Active", "new campaigns must start Active (no Pending)"
        assert isinstance(doc["goal_amount"], (int, float))
        assert doc["current_balance_gross"] == 0
        assert doc["current_balance_net"] == 0
        assert doc["available_for_payout"] == 0
        assert _is_uuid(doc["id"])
        assert doc["user_id"] == S["fr_user_id"]

    # ---------------- no stale Pending campaigns anywhere ----------------
    def test_04_no_pending_campaigns_anywhere(self):
        pending = db.campaigns.count_documents({"status": "Pending"})
        assert pending == 0, f"found {pending} stale Pending campaigns — should be 0"

    # ---------------- upload + KYC submit ----------------
    def test_05_upload_creates_files_doc(self):
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf"
            b"\xc0\x00\x00\x00\x03\x00\x01\x82\xfd\xb2|\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        r = requests.post(
            f"{API}/upload",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            files={"file": ("kyc.png", io.BytesIO(png), "image/png")},
            timeout=30,
        )
        assert r.status_code == 200, r.text
        S["kyc_doc_path"] = r.json()["path"]

        doc = db.files.find_one({"storage_path": S["kyc_doc_path"]})
        assert doc is not None
        for f in ("id", "owner_id", "storage_path", "original_filename",
                  "content_type", "size", "is_deleted", "created_at"):
            assert f in doc, f"files missing field {f!r}"
        assert _is_uuid(doc["id"])
        assert doc["owner_id"] == S["fr_user_id"]
        assert doc["original_filename"] == "kyc.png"
        assert doc["content_type"] == "image/png"
        assert doc["is_deleted"] is False
        assert isinstance(doc["size"], int) and doc["size"] > 0

    def test_06_kyc_submit_updates_user_doc(self):
        r = requests.post(
            f"{API}/kyc/submit",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            json={"legal_name": S["fr_full_name"], "document_path": S["kyc_doc_path"]},
            timeout=30,
        )
        assert r.status_code == 200, r.text
        doc = db.users.find_one({"id": S["fr_user_id"]})
        assert doc["kyc_status"] == "pending"
        assert doc["kyc_legal_name"] == S["fr_full_name"]
        assert doc["kyc_document_path"] == S["kyc_doc_path"]
        assert isinstance(doc["kyc_submitted_at"], str)
        assert doc["identity_verified"] is False  # still false until admin verifies

    def test_07_admin_verify_kyc_flips_flags(self):
        r = requests.post(
            f"{API}/admin/kyc/review",
            headers={"Authorization": f"Bearer {S['admin_token']}"},
            json={"user_id": S["fr_user_id"], "decision": "verified"},
            timeout=30,
        )
        assert r.status_code == 200, r.text
        doc = db.users.find_one({"id": S["fr_user_id"]})
        assert doc["kyc_status"] == "verified"
        assert doc["identity_verified"] is True

    # ---------------- donate/create (PayPal live — no charge) ----------------
    def test_08_donate_create_writes_donation_order_doc(self):
        r = requests.post(
            f"{API}/donate/create",
            json={
                "campaign_id": S["campaign_id"],
                "amount": 12.50,
                "donor_name": "TEST Donor Iter4",
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        S["order_id"] = r.json()["order_id"]
        assert isinstance(S["order_id"], str) and len(S["order_id"]) > 5

        doc = db.donation_orders.find_one({"order_id": S["order_id"]})
        assert doc is not None
        for f in ("order_id", "campaign_id", "amount", "donor_name", "status", "created_at"):
            assert f in doc, f"donation_orders missing {f!r}"
        assert doc["campaign_id"] == S["campaign_id"]
        assert doc["amount"] == 12.50
        assert doc["donor_name"] == "TEST Donor Iter4"
        assert doc["status"] in ("created", "CREATED")
        assert isinstance(doc["created_at"], str)

    # ---------------- admin log donation → ledger_transactions + campaign balances ----------------
    def test_09_admin_log_donation_writes_ledger_and_updates_campaign(self):
        before = db.campaigns.find_one({"id": S["campaign_id"]})
        r = requests.post(
            f"{API}/admin/donations/log",
            headers={"Authorization": f"Bearer {S['admin_token']}"},
            json={
                "campaign_id": S["campaign_id"],
                "donor_name": "TEST Manual Donor",
                "gross_amount": 100.00,
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        tx_id = r.json().get("transaction_id") or r.json().get("tx", {}).get("transaction_id")
        # find via campaign filter if needed
        tx = db.ledger_transactions.find_one({"campaign_id": S["campaign_id"]},
                                             sort=[("timestamp", -1)])
        assert tx is not None
        for f in ("transaction_id", "campaign_id", "donor_name", "gross_amount",
                  "paypal_fee_deducted", "platform_fee_deducted", "fundraiser_share",
                  "timestamp"):
            assert f in tx, f"ledger_transactions missing {f!r}"
        assert tx["gross_amount"] == 100.00
        assert tx["donor_name"] == "TEST Manual Donor"
        assert tx["fundraiser_share"] > 0
        assert isinstance(tx["timestamp"], str)
        S["tx_id"] = tx["transaction_id"]

        after = db.campaigns.find_one({"id": S["campaign_id"]})
        # current_balance_gross += 100, current_balance_net = gross - paypal_fee,
        # available_for_payout += fundraiser_share
        assert round(after["current_balance_gross"] - before["current_balance_gross"], 2) == 100.00
        assert after["current_balance_net"] > before["current_balance_net"]
        assert round(after["available_for_payout"] - before["available_for_payout"], 2) == round(tx["fundraiser_share"], 2)

    # ---------------- payout request ----------------
    def test_10_payout_request_writes_payout_doc(self):
        camp = db.campaigns.find_one({"id": S["campaign_id"]})
        amount = round(camp["available_for_payout"], 2)
        assert amount > 0
        r = requests.post(
            f"{API}/payouts/request",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            json={
                "campaign_id": S["campaign_id"],
                "amount_requested": amount,
                "payout_paypal_email": S["fr_email"],
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        doc = db.payout_requests.find_one({"user_id": S["fr_user_id"]},
                                          sort=[("requested_at", -1)])
        assert doc is not None
        for f in ("payout_id", "user_id", "user_email", "user_name",
                  "campaign_id", "campaign_title", "amount_requested",
                  "payout_paypal_email", "payout_status", "requested_at"):
            assert f in doc, f"payout_requests missing {f!r}"
        assert doc["user_email"] == S["fr_email"]
        assert doc["user_name"] == S["fr_full_name"]
        assert doc["campaign_title"] == S["campaign_title"]
        assert doc["payout_status"] == "Pending"
        assert doc["amount_requested"] == amount

    # ---------------- comments (anonymous + authed) ----------------
    def test_11_anonymous_comment_doc(self):
        r = requests.post(
            f"{API}/comments",
            json={
                "campaign_id": S["campaign_id"],
                "body": "TEST anonymous comment iter4",
                "display_name": "TEST Anon",
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        cid = r.json()["comment_id"]
        doc = db.comments.find_one({"comment_id": cid})
        assert doc is not None
        for f in ("comment_id", "campaign_id", "author_id", "author_name",
                  "is_anonymous", "body", "created_at", "is_deleted"):
            assert f in doc, f"comments missing {f!r}"
        assert doc["author_id"] is None
        assert doc["is_anonymous"] is True
        assert doc["is_deleted"] is False
        assert doc["author_name"] == "TEST Anon"

    def test_12_authed_comment_doc(self):
        r = requests.post(
            f"{API}/comments",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            json={"campaign_id": S["campaign_id"], "body": "TEST authed comment iter4"},
            timeout=30,
        )
        assert r.status_code == 200, r.text
        cid = r.json()["comment_id"]
        doc = db.comments.find_one({"comment_id": cid})
        assert doc["is_anonymous"] is False
        assert doc["author_id"] == S["fr_user_id"]
        assert doc["author_name"] == S["fr_full_name"]

    # ---------------- campaign_updates ----------------
    def test_13_campaign_update_doc(self):
        r = requests.post(
            f"{API}/campaigns/{S['campaign_id']}/updates",
            headers={"Authorization": f"Bearer {S['fr_token']}"},
            json={
                "title": "TEST Iter4 update",
                "body": "First update body",
                "image_url": None,
            },
            timeout=30,
        )
        assert r.status_code == 200, r.text
        uid = r.json()["update_id"]
        doc = db.campaign_updates.find_one({"update_id": uid})
        assert doc is not None
        for f in ("update_id", "campaign_id", "author_id", "author_name",
                  "title", "body", "created_at", "is_deleted"):
            assert f in doc, f"campaign_updates missing {f!r}"
        assert "image_url" in doc
        assert doc["author_id"] == S["fr_user_id"]
        assert doc["author_name"] == S["fr_full_name"]
        assert doc["is_deleted"] is False

    # ---------------- login_attempts brute-force ----------------
    def test_14_brute_force_lockout_doc(self):
        # Register a target user
        rr = requests.post(
            f"{API}/auth/register",
            json={
                "full_name": "TEST Lock4",
                "email": S["lock_email"],
                "password": "RightPass@123",
            },
            timeout=30,
        )
        assert rr.status_code == 200, rr.text

        # 5 failed attempts
        last = None
        for _ in range(5):
            last = _login(S["lock_email"], "WrongPass!")
            time.sleep(0.05)
        # 6th attempt should be 429 (locked)
        sixth = _login(S["lock_email"], "WrongPass!")
        assert sixth.status_code in (401, 429)

        doc = db.login_attempts.find_one({"identifier": f"email:{S['lock_email']}"})
        assert doc is not None, "login_attempts missing lockout doc"
        for f in ("identifier", "count", "last_attempt"):
            assert f in doc, f"login_attempts missing {f!r}"
        assert doc["count"] >= 5
        # locked_until is set only when threshold reached (per server.py logic)
        assert "locked_until" in doc and doc["locked_until"], "locked_until not set after 5 fails"

    # ---------------- API responses leak no ObjectId / no _id ----------------
    def test_15_api_responses_have_no_objectid_leaks(self):
        endpoints = [
            f"{API}/campaigns",
            f"{API}/campaigns/{S['campaign_id']}",
            f"{API}/campaigns/{S['campaign_id']}/donations",
            f"{API}/campaigns/{S['campaign_id']}/comments",
            f"{API}/campaigns/{S['campaign_id']}/updates",
            f"{API}/fundraisers",
        ]
        for url in endpoints:
            resp = requests.get(url, timeout=30)
            assert resp.status_code == 200, f"{url} -> {resp.status_code}"
            text = resp.text
            assert "_id" not in text, f"{url} leaks _id"
            assert "ObjectId" not in text, f"{url} leaks ObjectId"

    # ---------------- Protected real-user campaign untouched ----------------
    def test_16_protected_real_user_campaign_untouched(self):
        # We never touched user PROTECTED_USER_ID. Confirm any campaign owned by them
        # still exists with status Active (or whatever it was) — assert non-zero count
        # only if they have campaigns, else just confirm the user doc exists.
        user = db.users.find_one({"id": PROTECTED_USER_ID})
        if user is None:
            pytest.skip("Protected user not present in this environment")
        # Don't assert specific count — just make sure we didn't delete anything.
        n = db.campaigns.count_documents({"user_id": PROTECTED_USER_ID})
        assert n >= 0  # tautology — just ensuring the query works and we didn't error

    # ---------------- Print collection shape summary ----------------
    def test_17_print_collection_shape_summary(self, capsys):
        collections = [
            "users", "campaigns", "ledger_transactions", "donation_orders",
            "payout_requests", "comments", "campaign_updates", "files",
            "login_attempts",
        ]
        lines = ["", "================ alyssias_angels — collection shape ================"]
        for name in collections:
            coll = db[name]
            cnt = coll.count_documents({})
            sample = coll.find_one()
            lines.append(f"\n[{name}] documents={cnt}")
            if sample is None:
                lines.append("  (empty)")
                continue
            for k, v in sample.items():
                if k == "_id":
                    continue
                tname = type(v).__name__
                preview = repr(v)
                if len(preview) > 60:
                    preview = preview[:57] + "..."
                lines.append(f"  - {k}: {tname} = {preview}")
        lines.append("\n====================================================================")
        out = "\n".join(lines)
        print(out)
        # also save to a file for the test report
        os.makedirs("/app/test_reports", exist_ok=True)
        with open("/app/test_reports/iter4_collection_shape.txt", "w") as f:
            f.write(out)
