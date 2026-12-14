# Original User Request

## Initial Request — 2026-11-10T04:04:57Z

Audit end-to-end all code and data flows in the sports universe, identify and resolve all errors, edge cases, quota issues, and runtime bugs for production hardening, and evaluate and grade the system across stability, latency, prediction/arbiter accuracy, user experience, and risk controls.

Working directory: C:/Users/Vill3/Desktop/kalshi-ai-trader
Integrity mode: development

## Verification Resources
- Test suites: existing automated tests under `tests/` in the repository
- External APIs: live API calls using configured keys and quotas (including dual Gemini API key pool `SPORTS_GEMINI_SHADOW_KEY` for Shadow Income rotation at 20 calls/key/day = 40 total/day with Gemini 3.6 Flash model, and Kalshi endpoints)

## Requirements

### R1. End-to-End Sports Universe Audit
Audit all code and data flows across the sports universe, including backend routes (`backend/routes/engine_sports.py`), engines under `backend/sports_engine/` (Gemini arbiter, ladder engine, rollover 90 engine, gameboard services, settlement engine, Kalshi integration), database schemas, and frontend dashboard integration (`static/saas_dashboard.html`), examining recent updates (dual Gemini key rotation pool, alternate leg candidate selection and swap endpoints, gameboard card cleanup, and modal scrolling).

### R2. Error and Bug Remediation
Identify and resolve all discovered errors, edge cases, API quota issues (including dual Gemini key rotation limits), and runtime bugs across the sports universe components without introducing regressions into existing functionality.

### R3. Evaluation and Grading
Evaluate and grade the entire sports universe across stability, latency, prediction/arbiter accuracy, user experience, and risk controls, and output the complete evaluation findings, scores, and category grades into `sports_universe_grade_report.md` in the project root.

## Acceptance Criteria

### Audit & Defect Coverage
- [ ] Complete end-to-end audit findings documented for all sports backend routes, engines, database schemas, and frontend dashboard components.
- [ ] All identified errors, edge cases, quota handling flaws, and runtime bugs are resolved in code.

### Verification & Testing
- [ ] All existing automated tests under `tests/` pass with zero failures.
- [ ] Targeted automated tests are added for sports universe components and verify all implemented fixes.
- [ ] Live API interactions with Gemini and Kalshi endpoints succeed using configured keys and respect quota constraints.

### Deliverable
- [ ] `sports_universe_grade_report.md` is generated in the project root containing comprehensive audit findings, bug resolutions, and an institutional scorecard grading stability, latency, prediction/arbiter accuracy, user experience, and risk controls.
