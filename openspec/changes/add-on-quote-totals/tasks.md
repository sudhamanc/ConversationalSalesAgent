## 1. Offer tool (OfferManagement)

- [x] 1.1 `_add_on_fields` adds `combined_yearly_total` and `existing_term_months`; `_publish_offer_context` copies them; verify: `pytest OfferManagement/tests -q` add-on test asserts both — verified: test_add_on_quote_holds_only_the_new_plan asserts combined_yearly_total, existing_term_months and offer_context (13 passed, 8 DB-backed skipped)
- [x] 1.2 Add-on bundle discount labelled "Bundle Discount (with your current services)" on the quote's own copy (cache untouched); new-customer label unchanged; verify: offer tests for both cases — verified: same test asserts the add-on bundle label; test_new_customer_bundle_label_names_the_families

## 2. Quote card (SuperAgent/server/api)

- [x] 2.1 Discount lines from `discount_breakdown`, single "Discount" fallback; verify: `pytest SuperAgent/tests/test_a2ui.py -q` incl. catalog validation — verified: test_quote_itemizes_discounts_or_falls_back_to_one_line, catalog validation (52 a2ui tests pass)
- [x] 2.2 Add-on card sections, add-on and new yearly totals, current service names, same-term note; verify: a2ui add-on test — verified: test_add_on_quote_separates_the_add_on_from_the_account (all rows in order, names caption, table lists only the new line), test_add_on_on_another_term_has_no_same_term_note

## 3. Docs and verification

- [x] 3.1 `openspec/BASELINE.md` `offer_context` shape and `OfferManagement/AGENTS.md`; verify: `pytest tests/test_baseline_doc.py -q` — verified: 23 passed
- [x] 3.2 Gateway, offer and offline eval suites pass; verify: `pytest SuperAgent/tests -q`, `pytest OfferManagement/tests -q`, offline evals — verified: gateway 206 passed, 13 skipped; offer 13 passed, 8 skipped; offline evals 65 passed, 16 skipped; `npm run build` succeeds (card not checked in a browser)
- [ ] 3.3 Golden evals (`scripts/eval.sh --only offer`): billed, not run in this change; to run before archiving
