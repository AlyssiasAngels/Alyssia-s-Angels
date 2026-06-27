# Platform Ledger Crowdfunding — PRD

## Original problem statement
Build a multi-use crowdfunding platform where users create fundraising campaigns
(Medical, Memorial, Education, Creative). All donations go to the platform owner's
central PayPal account via per-campaign PayPal links. The platform holds funds via
a manual ledger system (admin logs donations after PayPal email notifications).
Fundraisers track gross + net balance and request manual payouts.

## Stack
- Backend: FastAPI + MongoDB (motor), bcrypt + PyJWT, Resend for email
- Frontend: React 19, Tailwind, Shadcn UI, react-router-dom v7, Sonner toasts
- Object storage: Emergent Object Storage (campaign images + KYC documents)
- Design: Light mode · deep blue (#1E3A8A) + emerald (#059669)

## Personas
- Public donor — browses campaigns, donates via PayPal, can comment (optionally anonymous)
- Fundraiser — creates campaigns, submits KYC, tracks balance, requests payouts
- Admin — assigns per-campaign PayPal URL, logs donations, reviews KYC, approves/rejects payouts, exports CSV

## Financial engine
- PayPal inbound fee: 3.49% + $0.49
- Total user fee: 8.5% + $0.49
- fundraiser_share = gross - (8.5% + 0.49)
- platform_profit = settled_cash - fundraiser_share  (~5% net)
- Verified $100 → PayPal $3.98 · Fundraiser $91.01 · Platform $5.01

## Implemented
### Iteration 1 (2026-02)
- JWT auth + force-password-change for default admin
- Campaign CRUD with image uploads
- Public landing/discover/detail pages with per-campaign PayPal donate button
- Fundraiser dashboard + payout requests
- Admin panel: log donation, assign PayPal URL, approve/reject/mark paid

### Iteration 2 (2026-02)
- **Resend email notifications**: campaign activation, payout decision (Approved/Paid/Rejected), payout request (admin notification). Sender `onboarding@resend.dev` (test mode only delivers to Resend account owner — verify a custom domain in Resend to enable delivery to all recipients).
- **Brute-force lockout**: 5 failed logins → 15-min lockout (429). Keyed by email so k8s ingress pod-splitting doesn't bypass.
- **KYC identity verification**: fundraiser uploads government ID image + legal name → admin reviews → `identity_verified=true`. Payout `Approved/Paid` decisions blocked until verified; `Rejected` always works.
- **Comments**: anonymous + authenticated comments on campaign pages; admin soft-delete moderation; 1000-char limit; empty body rejected.
- **CSV exports**: `/api/admin/export/ledger.csv` and `/api/admin/export/payouts.csv` (admin-only, attachment Content-Disposition).
- **Dashboard KYC banner**: status-aware (none/pending/rejected) with CTA. Admin payouts table shows Verified/Not verified badge per requester.

## Backlog
- (P1) Verify custom sender domain in Resend so notification emails actually deliver in production.
- (P2) Rate-limit / captcha on `POST /api/comments` to mitigate anonymous spam.
- (P2) Pagination + status filter on `/api/admin/kyc`.
- (P2) Refactor `server.py` (~1100 lines) into routers — auth/admin/kyc/comments/payouts.
- (P2) Donor optional account with "my donations" page.
- (P3) Auto PayPal API integration (PAYPAL_CLIENT_ID/SECRET already in .env) — would replace manual `Log Donation` admin flow with webhooks.

## Test credentials
See `/app/memory/test_credentials.md` (admin password rotated to `NewAdmin@12345` during iteration 1 testing).
