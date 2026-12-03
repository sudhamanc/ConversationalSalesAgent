## ADDED Requirements

### Requirement: Removal requests reach the order agent

The router SHALL send a request to remove, disconnect, terminate or cancel one of the customer's own services ("remove my SD-WAN service", "disconnect our voice lines") to `order_agent`. A general question about the cancellation policy or fees SHALL still go to `faq_agent`. A removal request (`is_service_removal_request`) routed to `order_agent` SHALL be exempt from the location gate. When no customer is identified (no `customer_context.customer_id`), the gateway SHALL instead send the turn to discovery with a note to identify the account, and SHALL record `pending_request {target: "order_agent", message, kind: "service_removal"}`. After a discovery turn that leaves `customer_context.customer_id` set while such a request is pending, the handoff policy SHALL hand off to `order_agent` with the original request and clear `pending_request`, with no coverage check first. "cancel my order", "remove from my cart" and similar order or cart requests SHALL NOT count as removal requests.

#### Scenario: Identified customer
- **WHEN** an identified customer with an address on file writes "I would like to remove my SDWAN service."
- **THEN** the turn goes to `order_agent` with the message unchanged

#### Scenario: Unidentified customer
- **WHEN** a session with no customer writes "Please disconnect our voice service"
- **THEN** the turn goes to `discovery_agent` with the identification note, and `pending_request.kind` is `service_removal`

#### Scenario: Resume after identification
- **WHEN** discovery identifies the customer in the next turn while that removal request is pending
- **THEN** the handoff policy hands off to `order_agent` with the original request, and `pending_request` is cleared

#### Scenario: Order cancellation is not a removal
- **WHEN** the customer writes "cancel my order"
- **THEN** `is_service_removal_request` is false
