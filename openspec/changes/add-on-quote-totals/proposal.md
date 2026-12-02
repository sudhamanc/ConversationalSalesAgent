## Why

The add-on flow from `existing-customer-add-on` worked in a live test (session rmCqE1lABvUH17DgNm0GDI-1, 2026-11-30, bigdaddy Inc). A customer with four active services added a second Fiber 1 Gbps line and got a quote, an order and the payment step for that line alone. The add-on quote card, however, was hard to read:

- **"Yearly total $2,420.28" covers the add-on alone.** It sits directly under "New monthly total $1,345.41", which covers the whole account, so a reader takes $2,420.28 as the yearly cost of everything. The real figure is $16,144.92.
- **"Discount −$47.31" is one unexplained number.** It is a 10% bundle discount earned by the customer's current services plus a 10% 36-month term discount.
- **The bundle label is misleading.** `generate_offer_quote` labels it "Multi-Product Bundle Discount (Internet)", naming only the new line's family, although the current services earned it.
- **"Current services $1,143.72" doesn't say what it covers.**
- **The term doesn't say it matches the account.** "Contract term 36 months" gives no sign that it is the term of the current services.

## What Changes

- **Offer tool (`generate_offer_quote`).** For an add-on quote it also returns:
  - `combined_yearly_total` (the combined monthly total × 12);
  - `existing_term_months` (the term of the current services).

  The bundle discount line of an add-on is labelled "Bundle Discount (with your current services)". The add-on keys are copied into `offer_context`.
- **Quote card (gateway A2UI).**
  - Every quote lists each discount from `discount_breakdown` as its own line (label, rate and amount). A quote without a breakdown keeps the single "Discount" line.
  - The add-on card has two sections:
    - **"This add-on"**: term, discounts, "Add-on monthly total", "Add-on yearly total";
    - **"Your account after this add-on"**: "Current services" with a caption naming them, "New monthly total" and "New yearly total".
  - When the add-on uses the existing term, the term reads "36 months (same as your current services)".

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `agent-services`: add-on quotes report the combined yearly total and the existing term, and label the bundle discount as earned with current services.
- `generative-ui`: the quote card itemizes discounts; the add-on card shows the add-on and the account after it, each with monthly and yearly totals.

## Non-goals

- Changing any price, discount rate or how the term is chosen.
- Removing or changing services (separate work).
- Changing the new-customer quote layout beyond the itemized discount lines.

## Impact

- `OfferManagement/offer_management/tools/pricing_tools.py` and its tests.
- `SuperAgent/server/api/a2ui.py` and `SuperAgent/tests/test_a2ui.py`.
- `openspec/BASELINE.md` (the `offer_context` shape) and `OfferManagement/AGENTS.md`.
- No schema, port, service or routing change.
