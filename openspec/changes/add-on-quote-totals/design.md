## Context

`generate_offer_quote` (OfferManagement) prices a quote. For a customer with existing services (`sales_common.repositories.customer_services.existing_services`), it adds:
- `quote_type: "add_on"`;
- `existing_services`;
- `existing_monthly_total`;
- `combined_monthly_total`.

The gateway turns the tool result into an A2UI card in `SuperAgent/server/api/a2ui.py` (the `generate_offer_quote` builder), using the catalog components Title, Caption, Text, Row (`label_value`), Table and Divider.

## Goals / Non-Goals

**Goals:** every total on the add-on card says whether it covers the add-on or the whole account. Discounts are explained. The current services are named.

**Non-Goals:** price changes, a different term policy, service removal.

## Decisions

1. **The tool computes the combined yearly total.** `combined_yearly_total = round(combined_monthly_total * 12, 2)` is added by `_add_on_fields`, next to `combined_monthly_total`. The card only shows numbers it is given (deterministic data comes from tools). `existing_term_months` comes from `existing_services()["term_months"]`.
2. **The add-on bundle label is set after pricing.** The pricing result is cached by items, term, BANT and bundle rate, and the same cache serves new-customer quotes. So `generate_offer_quote` relabels the `bundle` entry of its own deep copy of `discount_breakdown` when the quote is an add-on and the customer has existing services. The cached entry is not mutated.
3. **Discount lines come from `discount_breakdown`.** Each entry becomes a row: `"<label> (<rate_display>)"` with the value `-$amount`. Quotes stored before this change (or other quote tools) without a breakdown fall back to the single "Discount" line, so `get_quote_details` cards still work.
4. **Sections use `Title` size `sm`** (an h4), allowed by the catalog. The current-services caption lists the product names from `existing_services` in order. The card's Table still lists only the new lines.
5. **The term note** is shown only when `existing_term_months` equals the quote's term. A customer who re-quotes the add-on on another term sees the plain term.

## Risks / Trade-offs

- A longer card. It stays one card, and the regular quote only gains one discount line per discount type. Accepted, since clarity is the point of the change.
- `offer_context` grows by two numbers. That is negligible.
