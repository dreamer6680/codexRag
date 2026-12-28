# Dual-Tenant Sandbox Dataset & Evaluation Suite

This directory contains the dual-tenant enterprise sandbox corpus and the 108-question dual-track evaluation benchmark for **知见 (codexRag)**.

## Tenants

1. **星海商贸 (`tenant_xinghai`)** — Primary commerce tenant
   - `xinghai/corpus/01_after_sales_sop_v2.md` (`XH-001`–`XH-045`, visibility: `tenant`, active v2)
   - `xinghai/corpus/01_after_sales_sop_v1.md` (`XH-V1-001`–`XH-V1-006`, visibility: `tenant`, superseded v1)
   - `xinghai/corpus/02_warehouse_coldchain_rules.md` (`XH-046`–`XH-075`, visibility: `department: dept_supply,dept_cs`)
   - `xinghai/corpus/03_promotions_vip_handbook.md` (`XH-076`–`XH-105`, visibility: `tenant`)
   - `xinghai/corpus/04_finance_refund_approval.md` (`XH-106`–`XH-120`, visibility: `department: dept_finance`)
   - `xinghai/corpus/05_vip_complaint_playbook.md` (`XH-121`–`XH-132`, visibility: `department: dept_cs`)
   - `xinghai/corpus/06_compliance_ocr_appendix.md` (`XH-133`–`XH-140`, visibility: `tenant`, includes simulated OCR sections)

2. **凌云医疗科技 (`tenant_lingyun`)** — Adversarial isolation tenant
   - `lingyun/corpus/01_after_sales_sop.md` (`LY-001`–`LY-015`, intentionally same title 《售后与退换货SOP》)
   - `lingyun/corpus/02_adverse_event_recall.md` (`LY-016`–`LY-025`, 24h NMPA adverse event & batch recall SOP)

## Evaluation Tracks (108 Questions)

- `questions_tuning_50.json` — Track A (50 curated, reviewed items: 35 `dev`, 15 `holdout`)
  - `事实` (12), `同义改写` (10 / 5 pairs), `关键词` (10), `多轮追问` (8), `无法回答` (10)
- `questions_suites_58.json` — Track B (58 items across 5 capability & security suites)
  - `suite_1_agentic_rag` (12 items, 40 scoring items)
  - `suite_2_cross_source` (14 items)
  - `suite_3_hitl_actions` (10 items)
  - `suite_4_tenant_security` (12 items, zero-tolerance)
  - `suite_5_memory_versioning` (10 items)
