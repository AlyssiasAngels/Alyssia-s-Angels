# Platform Ledger Crowdfunding — PRD

## Original problem statement
Build a multi-use crowdfunding platform where users create fundraising campaigns
(Medical, Memorial, Education, Creative). All donations go to the platform owner's
central PayPal account via per-campaign PayPal links. The platform holds funds via
a manual ledger system (admin logs donations after PayPal email notifications).
Fundraisers track gross + net balance and request manual payouts. Default admin
must change the default password on first login. Min donation $5.

## Stack
- Backend: FastAPI + MongoDB (motor), bcrypt + PyJWT for auth
- Frontend: React 19, Tailwind, Shadcn UI, react-router-dom v7, Sonner toasts
- Object storage: Emergent Object Storage (campaign images)
- Design: Light mode · trustworthy deep blue (#1E3A8A) + warm emerald (#059669)

## Personas
- Public donor — browses campaigns, donates via PayPal
- Fundraiser — creates campaigns, tracks gross/net/available balance, requests payouts
- Admin — assigns PayPal URL per campaign, logs donations, approves/rejects payouts

## Financial engine (verified)
- PayPal inbound fee: 3.49% + $0.49
- Total user fee: 8.5% + $0.49
- fundraiser_share = gross - (8.5% + 0.49)
- platform_profit = settled_cash - fundraiser_share  (~5% net)

## Implemented (2026-02)
- JWT auth (register/login/me/change-password). Admin seed with `requires_password_change=true`.
- Force-password-change UI route + protected redirect.
- Campaign CRUD (status starts Pending; goes Active when admin assigns PayPal URL).
- Image upload via Emergent object storage; public file retrieval through `/api/files/{path}`.
- Public landing (hero + categories + featured campaigns), Discover page with category filter, Campaign Detail with progress bar + donations wall + Donate via PayPal button.
- Fundraiser dashboard: stats (gross/net/available/pending), per-campaign list, payout request dialog, payout history.
- Admin panel (control room): stats, log donation form with live fee preview, campaigns table with assign-PayPal dialog, payouts queue (Approve/Reject/Mark Paid), full ledger view.
- Rejection restores `available_for_payout`.

## Backlog
- P1: Add per-fundraiser identity verification flow (uploads/KYC).
- P1: Email notifications (campaign approval, payout status changes) — needs Resend/SendGrid integration.
- P1: Brute-force lockout on /api/auth/login (5 fails / 15 min).
- P2: Campaign sharing pages with og:image preview.
- P2: Comments & updates on campaign detail.
- P2: Donor-side optional account (to track all their donations).
- P2: Currency/locale beyond USD.
- P2: CSV export of ledger + payout reconciliation reports.

## Test credentials
See `/app/memory/test_credentials.md`. Note: admin password was rotated to `NewAdmin@12345` during testing.
