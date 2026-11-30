## ADDED Requirements

### Requirement: Existing services are known

The system SHALL derive a customer's existing services from their orders whose status is `pending_payment`, `paid`, `confirmed` or `fulfilled`. For each order the products SHALL come from the order's quote items, or from its order lines when the order has no quote. The derived list SHALL give each product with its monthly price, order and order status, plus the monthly total and the latest order's contract term. The returning-customer summary SHALL report these products as the customer's active services.

#### Scenario: Second order is included
- **WHEN** a customer has a fulfilled order for FIB-1G, VOICE-STD and VOICE-UCAAS and a pending order for SDWAN-PRO
- **THEN** their existing services list all four products and the monthly total of both orders

#### Scenario: Cancelled order is ignored
- **WHEN** a customer's only order is cancelled
- **THEN** they have no existing services

### Requirement: Add-on quotes for existing customers

When the customer has existing services, `generate_offer_quote` SHALL quote only the requested products they do not already have, and report the others in `already_has`. It SHALL compute the bundle discount rate over the product families of the existing services plus the new products, and apply it to the new lines only. When no term is given, it SHALL use the existing services' term. Its result SHALL include `quote_type: "add_on"`, `existing_services`, `existing_monthly_total` and `combined_monthly_total`, which is the existing total plus the add-on's monthly total. The quote's own totals SHALL cover only the new lines. When the session's quote has been ordered, the offer agent SHALL quote further plans as a new quote holding only those plans, never re-adding ordered plans.

#### Scenario: SD-WAN added after an internet and voice order
- **WHEN** customer C has an order for FIB-1G, VOICE-STD and VOICE-UCAAS on a 36-month term and asks "I'd like a quote for SD-WAN Professional"
- **THEN** the quote holds only SDWAN-PRO on a 36-month term with the internet+SD-WAN bundle rate, and `combined_monthly_total` equals the existing monthly total plus the SD-WAN monthly price

#### Scenario: Plan already ordered
- **WHEN** customer C, who already has FIB-1G, asks for a quote for FIB-1G and SDWAN-PRO
- **THEN** the quote holds only SDWAN-PRO and `already_has` lists FIB-1G

### Requirement: Orders are built from the quote

When an order is placed for a known quote, `create_order` SHALL write one order line per quoted product, priced at the quote's final price. The order total SHALL be the quote's monthly total, whatever service type or price the model passes. It SHALL refuse a quote whose status is `ordered` with the error `quote_already_ordered`. After creating the order, it SHALL mark the session's `offer_context` with `status: "ordered"` and the `order_id`. For "Place my order" on a quote, the order agent SHALL call `create_order` without building a cart, and it SHALL NOT invent a cart id. `create_cart` SHALL return the customer's active cart when one exists.

#### Scenario: Order for a three-plan quote
- **WHEN** the customer says "I'll take quote OFF-1 (36 months). Please place my order." and OFF-1 holds FIB-1G, VOICE-STD and VOICE-UCAAS with a monthly total of $266.75
- **THEN** the order has three lines and a total of $266.75, and no cart tool is called

#### Scenario: Quote ordered twice
- **WHEN** `create_order` is called for quote OFF-1 that is already ordered
- **THEN** it returns `quote_already_ordered` and creates no order

### Requirement: Saved payment method in one step

When the customer asks to pay with their saved, same or existing payment method, the payment agent SHALL pay with it when exactly one method is saved, and SHALL ask which one when several are saved. It SHALL call `get_payment_methods` at most once per turn.

#### Scenario: One saved method
- **WHEN** the customer has one saved ACH method ending 7890 and says "use my saved payment method" for an order due $323.19
- **THEN** the agent calls `get_payment_methods` once and `process_payment` with that method's token for $323.19

### Requirement: Agents cannot loop on tools

Every agent service SHALL refuse a tool call that repeats the same tool with the same arguments for the third time in one invocation. It SHALL refuse every tool call after `AGENT_MAX_TOOL_CALLS` (default 12) calls in one invocation, with a result telling the model to answer from earlier results. After `AGENT_MAX_MODEL_CALLS` (default 20) model calls in one invocation, it SHALL end the run with a short apology instead of calling the model again.

#### Scenario: Repeated lookup
- **WHEN** an agent calls `get_payment_methods` with the same arguments a third time in one invocation
- **THEN** the tool does not run and the call returns `{"success": false, "error": "repeated_call"}`
