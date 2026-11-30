## MODIFIED Requirements

### Requirement: Bounded handoff chaining

The system SHALL chain at most 3 automatic handoffs per user turn.

#### Scenario: Chain limit reached
- **WHEN** handoff conditions would trigger a fourth automatic handoff in one turn
- **THEN** the turn ends after the third handoff and the condition is re-evaluated on the next user turn

#### Scenario: Registration, coverage, order and scheduling in one turn
- **WHEN** a customer whose order request waits for a location gives their company, address and contact, discovery registers them, the address is serviceable and the order agent creates the order
- **THEN** the same streamed response continues with the installation slots from `service_fulfillment_agent`

## ADDED Requirements

### Requirement: Location before plans, prices and orders

When the router picks `product_agent`, `offer_management_agent` or `order_agent` and the session knows no service location (no `serviceability_context` and no `customer_context.address.zip_code`), the gateway SHALL send the turn to `discovery_agent` instead, with the customer's message followed by a gateway note asking discovery to collect, in one message, the business name, the service address (street, city, state, ZIP) and the contact name, email and phone, because plans, prices and availability depend on the location. The gateway SHALL record `pending_request` `{target, message}` with the original target and the customer's message. The transcript SHALL keep the customer's own message. A general product question routed to `product_agent` (it asks what a service or technology is, how it works or how two compare, for example "What is SD-WAN?" or "What's the difference between fiber and coax?", and names no plans, prices, offers, options or availability) SHALL go to `product_agent` without the gate, because its answer is the same everywhere; any `pending_request` SHALL be kept.

#### Scenario: General product question before identification
- **WHEN** a new visitor asks "What is SD-WAN?" and the router picks `product_agent`
- **THEN** the turn goes to `product_agent` and no `pending_request` is recorded

#### Scenario: Plans asked before identification
- **WHEN** a new visitor's first message is "What are your current internet, security and voice plans?" and the router picks `product_agent`
- **THEN** `discovery_agent` answers, asking for business name, service address and contact details
- **AND** `pending_request` is `{target: "product_agent", message: "What are your current internet, security and voice plans?"}`

#### Scenario: Location known
- **WHEN** `serviceability_context` is set and the router picks `product_agent`
- **THEN** the turn goes to `product_agent` and no `pending_request` is recorded

### Requirement: Pending request resumes after the coverage check

After `serviceability_agent` reports a serviceable address in a turn and `pending_request` is set, the gateway SHALL hand off in the same turn to `pending_request.target` with a message that quotes the customer's original request and summarizes the coverage result (network, maximum speed, internet plan ids sold at the address), and SHALL clear `pending_request`. When the pending target is `offer_management_agent` or `order_agent` and the customer's request names no plan (no product id such as `FIB-5G` and no plan name such as "Fiber 5 Gbps", "UCaaS" or "SD-WAN Enterprise"), the gateway SHALL hand off to `product_agent` instead, asking it to show the plans at the address so the customer can choose what to quote. When the address is not serviceable, the gateway SHALL clear `pending_request` without a handoff.

#### Scenario: Quote asked without a plan
- **WHEN** `pending_request` is `{target: "offer_management_agent", message: "I'd like a quote for business internet for my office"}` and the coverage check is serviceable
- **THEN** the handoff goes to `product_agent` and no quote is generated in that turn

#### Scenario: Quote asked for named plans
- **WHEN** `pending_request` is `{target: "offer_management_agent", message: "Quote me Fiber 5 Gbps and UCaaS"}` and the coverage check is serviceable
- **THEN** the handoff goes to `offer_management_agent`

#### Scenario: Plans shown after registration
- **WHEN** a customer with `pending_request` for `product_agent` gives "We're Bhubhu Inc at 213 Main Street, Philadelphia PA 19103, I'm Sam, sam@bhubhu.com, 488-308-3777"
- **THEN** the same streamed response contains the discovery confirmation, the serviceability result for ZIP 19103 and a `product_agent` reply answering the original plan question

#### Scenario: Not serviceable
- **WHEN** the coverage check for a customer with `pending_request` returns not serviceable
- **THEN** no handoff to the pending target occurs and `pending_request` is cleared

### Requirement: Checked addresses are not re-checked

When the router picks `serviceability_agent`, `serviceability_context` holds a result for the customer's ZIP, and the customer's message contains no different five-digit ZIP, the gateway SHALL add a note with the stored result to the message it sends, telling the agent to answer from it and to call its tools only for a different address.

#### Scenario: Asking about coverage again
- **WHEN** coverage at ZIP 19103 was checked earlier in the session and the customer asks "is service available at my office?"
- **THEN** the message sent to `serviceability_agent` carries the stored result and the agent replies without calling `check_service_availability`

#### Scenario: Different address
- **WHEN** the customer asks "can you check 100 Pine St, Hartford CT 06103?"
- **THEN** no stored-result note is added

### Requirement: Named plans are quoted together

The router SHALL send a message in which the customer names the plans they want ("I'd like Fiber 5 Gbps, SD-WAN Enterprise and UCaaS", "I'd like a quote for these plans: …", "Please add these plans to my quote …") to `offer_management_agent`.

#### Scenario: Three plans named
- **WHEN** the customer says "I would like Fiber 5 Gbps, SD WAN Enterprise and Unified Communications (UCaaS)"
- **THEN** the router target is `offer_management_agent`
