# Alyssia's Angels — Crowdfunding Platform PRD

## Original problem statement
A multi-use crowdfunding platform inspired by NICU families. Fundraisers create
campaigns (Medical, Memorial, Education, Creative). Donors pay via PayPal — funds
arrive in the platform owner's central PayPal account; the platform's ledger
tracks per-campaign balances and the fundraiser requests payouts.

## Stack
- Backend: FastAPI + MongoDB (motor), bcrypt + PyJWT, Resend (email), Emergent Object Storage (uploads), PayPal Orders v2 REST (Live mode)
- Frontend: React 19, Tailwind, Shadcn UI, react-router-dom v7, Sonner toasts
- Design: Light mode · deep blue (#1E3A8A) + emerald (#059669); fonts Outfit + DM Sans

## Personas
- Donor — discovers a campaign via shareable `/donate/:id` link, enters amount, pays on PayPal, auto-credited to the ledger
- Fundraiser — creates/manages campaigns at `/dashboard` (nav: "My fundraisers"), submits KYC, requests payouts
- Public visitor — browses `/discover`, `/fundraisers` (directory), `/fundraisers/:id` (per-creator page), `/campaigns/:id`
- Admin — `admin@platform.com / Admin@12345` (force change on first login); panel at `/admin`

## Financial engine
- PayPal fee: 3.49% + $0.49 · Total user fee: 8.5% + $0.49 · Platform net ~5%
- $100 → PayPal $3.98 · Fundraiser $91.01 · Platform $5.01

## Implemented

### Iteration 1 (MVP)
- JWT auth + force password change for default admin
- Campaign CRUD with image upload
- Public landing / discover / detail with PayPal donate button
- Fundraiser dashboard + payout requests
- Admin panel: log donations, approve/reject/mark paid, assign PayPal URL

### Iteration 2 (Hardening + Notifications)
- Resend emails (campaign activation, payout decisions, payout request → admin)
- Brute-force lockout (5/15min, email-keyed)
- KYC identity verification (ID upload + admin review; gates payout approval)
- Comments (anonymous + authenticated; admin soft-delete)
- CSV exports for ledger & payouts

### Iteration 3 (Brand + PayPal API + Public Directory)
- Rebrand to **Alyssia's Angels** (navbar, landing hero, login/register, terms, emails, title)
- Removed "Made with Emergent" badge from public/index.html
- **PayPal Orders v2 LIVE API integration** — donors enter amount on `/donate/:campaignId`, click Pay → PayPal approval → return URL captures + auto-writes ledger transaction (idempotent on `paypal_order_id`)
- Campaigns now default to `Active` on creation — no Pending state
- Public **Fundraisers directory** at `/fundraisers` and per-creator page `/fundraisers/:id`
- Admin auto-reset on backend start (`RESET_ADMIN_ON_START=true`) → `Admin@12345 + requires_password_change=true`
- Footer with Terms / Admin sign-in link
- Terms of Service page at `/terms-of-service` with platform name

## Backlog
- (P1, you) Verify a custom sender domain in Resend so emails reach all recipients (currently sender `onboarding@resend.dev` only delivers to Resend account owner)
- (P1, optional) Map PayPal `ORDER_NOT_APPROVED` to HTTP 400 (currently 502) for cleaner client errors
- (P2) Rate-limit / captcha on POST /api/comments to mitigate anonymous spam
- (P2) Pagination + status filter on /api/admin/kyc
- (P2) PayPal webhooks → defense-in-depth auto-capture in case donor closes tab before return URL fires
- (P3) Refactor 1.3k-line server.py into routers (auth/admin/donate/kyc/comments/payouts/csv)
- (P3) Add `paypal_order_id` unique index to ledger_transactions (currently `sparse` non-unique)
- (P3) Donor optional sign-in to view their donation history
- (P3) Sandbox toggle in admin UI (currently env var only)

## Test credentials
See `/app/memory/test_credentials.md`. Admin auto-resets on every backend restart.
