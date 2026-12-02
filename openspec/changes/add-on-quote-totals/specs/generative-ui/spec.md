## ADDED Requirements

### Requirement: Quote card itemizes discounts

The quote surface SHALL show each entry of the quote's `discount_breakdown` as its own line with its label, rate and amount. A quote without a breakdown SHALL show one "Discount" line with the total discount.

#### Scenario: Bundle and term discounts
- **WHEN** a quote has a 10% bundle discount of $24.90 and a 10% 36-month discount of $22.41
- **THEN** the quote card shows both lines with their rates and amounts instead of one "Discount" line

### Requirement: Add-on quote card separates the add-on from the account

The quote surface of an add-on quote SHALL have a section for the add-on (term, discounts, "Add-on monthly total", "Add-on yearly total") and a section for the account after the add-on ("Current services" with the names of the current services, "New monthly total", "New yearly total"). When the add-on's term equals the current services' term, the term SHALL say so.

#### Scenario: Second internet line
- **WHEN** an add-on quote for Business Fiber 1 Gbps has monthly total $201.69, yearly total $2,420.28, current services $1,143.72, combined monthly $1,345.41, combined yearly $16,144.92 and the same 36-month term as the current services
- **THEN** the card shows "Add-on monthly total" $201.69, "Add-on yearly total" $2,420.28, "Current services" $1,143.72 with the current service names, "New monthly total" $1,345.41 and "New yearly total" $16,144.92
- **AND** the term reads "36 months (same as your current services)"
- **AND** the card's table lists only Business Fiber 1 Gbps
