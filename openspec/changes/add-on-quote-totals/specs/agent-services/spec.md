## ADDED Requirements

### Requirement: Add-on quotes report account-wide totals

An add-on quote from `generate_offer_quote` SHALL return `combined_yearly_total` (the combined monthly total times 12) and `existing_term_months` (the term of the customer's current services, or null). Its bundle discount line SHALL be labelled as earned with the customer's current services. Prices and rates SHALL NOT change.

#### Scenario: Second internet line
- **WHEN** a customer with current services totalling $1,143.72 a month on a 36-month term is quoted Business Fiber 1 Gbps at $201.69 a month
- **THEN** the quote has `combined_monthly_total` 1345.41, `combined_yearly_total` 16144.92 and `existing_term_months` 36
- **AND** its bundle discount line is labelled "Bundle Discount (with your current services)"

#### Scenario: New customer
- **WHEN** a customer without existing services is quoted
- **THEN** the quote has no `combined_yearly_total` and its bundle label names the product families as before
