# FinPulse Collections & Dialer — Existing Product Capabilities

Last updated: 2026-11-15
Owner: Core Collections Product Team

## 1. Existing Modules
- **Collections Dashboard (`/collections/summary`)**: Aggregates daily recovered INR amounts by loan bucket (DPD 1-30, DPD 31-60, DPD 61-90). Known operational requirement: only `SETTLED` payments in `Asia/Kolkata` business day should count toward daily targets.
- **Outbound Dialer (`/dialer/call`)**: Manual click-to-call and preview dialer. Enforces TRAI/RBI quiet hours (08:00–19:00 IST). Currently logs raw call audio (`wav`) to S3/local archive, but **does not transcribe calls or auto-populate disposition codes**.
- **Agent Wrap-Up & CRM**: Agents manually select 1 of 18 disposition codes and type free-text promise-to-pay (PTP) notes after every call. Average post-call wrap-up time is **94 seconds** (~38% of agent shift).
- **Quality Assurance (QA)**: Supervisors manually audit **2.5% of calls** weekly due to staffing limits.
- **WhatsApp Payment Reminders**: Dispatched via external Meta BSP Gateway (`v2` legacy & `v3_strict` HMAC-signed mode). Strict opt-in and daily frequency caps (max 3/day) enforced.
- **Reporting & Exports**: JSON APIs exist for collections and agent metrics; CSV download button is planned for Q1 (tracked in `HIST-PRD-019`).

## 2. Guardrails & Non-Negotiables
- Never bypass customer opt-in or TRAI/RBI quiet-hours compliance rules.
- Never alter settled ledger amounts without Finance reconciliation approval.
- AI features assisting agents must include human-in-the-loop confirmation before modifying loan terms or customer PTP commitments.
