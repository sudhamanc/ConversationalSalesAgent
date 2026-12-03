## ADDED Requirements

### Requirement: Removal terms for an existing service

When a customer asks to remove, disconnect or terminate a service they already have, the order agent SHALL call `get_service_removal_terms` before it replies, and it SHALL NOT answer that removal is handled elsewhere. The tool SHALL find the named service among the customer's existing services (`existing_services`). It SHALL return:
- the service's monthly price, order and order status;
- the contract term, contract start (the order date), contract end and months remaining;
- whether the service is active (its order is `fulfilled`);
- the early termination fee;
- any open removal request for the same service.

The fee SHALL be 50% of the remaining monthly charges for an active service. It SHALL be 0 for a service that is not active yet, and unknown (`null`) when no term is on file. The tool SHALL return the error `customer_not_identified` without a customer, `no_existing_services` when the customer has none, `service_not_found` (with the customer's service names) when nothing matches, and `ambiguous_service` (with the candidates) when several services match. The agent SHALL state the term and the fee briefly, then ask whether to submit a disconnect request or have the retention team call first.

#### Scenario: Active SD-WAN on a 36-month term
- **WHEN** customer C has a fulfilled order for SDWAN-PRO at $150.00/month, ordered 6 full months ago on a 36-month term, and writes "I would like to remove my SDWAN service."
- **THEN** the order agent calls `get_service_removal_terms` with service "SDWAN", which returns 30 months remaining and an early termination fee of $2,250.00. The reply asks whether to submit a disconnect request or have retention call first.

#### Scenario: Service not active yet
- **WHEN** the matched service's order is `pending_payment`
- **THEN** the early termination fee is 0, and the fee policy says the order can be cancelled at no charge before activation

#### Scenario: Name matches two services
- **WHEN** customer C has Business Voice Standard and Business Voice Enterprise and asks to remove "voice"
- **THEN** the tool returns `ambiguous_service` with both candidates, and the agent asks which one

#### Scenario: Service the customer does not have
- **WHEN** customer C has only Business Fiber 1 Gbps and asks to remove their SD-WAN
- **THEN** the tool returns `service_not_found` listing Business Fiber 1 Gbps

### Requirement: Removal requests are recorded

On the customer's choice, the order agent SHALL call `request_service_removal` with `request_type` `disconnect` or `retention_callback`. The tool SHALL store a request with a ticket id `SCR-…` and status `open`, holding the service, order, term and fee figures, any reason and preferred contact time, and the contact email. In the same transaction it SHALL enqueue a `service_change_request` email to the customer's contact email (else the order's). The result SHALL include the ticket id, the request type and status, the terms, and `email_notification_id`. An open request for the same customer, service and order SHALL be returned as it is, with `already_requested: true`; the tool SHALL NOT create a second request or send a second email. The tool SHALL NOT change any order, fulfillment or service. The agent's reply SHALL give the ticket id and the email it was sent to, and say that the service stays active until the disconnect is completed.

#### Scenario: Disconnect request recorded
- **WHEN** the customer answers "Please submit a disconnect request for my SD-WAN"
- **THEN** a `service_change_requests` row with request_type `disconnect` and status `open` exists, a pending `service_change_request` notification exists for the contact email, and the reply names the `SCR-…` ticket

#### Scenario: Retention callback without terms first
- **WHEN** the customer writes "Please have the retention team call me about my SD-WAN"
- **THEN** the order agent may call `request_service_removal` with request_type `retention_callback` directly, and the reply names the ticket

#### Scenario: Repeated request
- **WHEN** the customer asks again to disconnect the same SD-WAN service while its request is open
- **THEN** the tool returns the existing ticket with `already_requested: true`, and no new notification is enqueued

#### Scenario: Removal request email
- **WHEN** the dispatcher renders a `service_change_request` notification
- **THEN** the email states the ticket id, the request type, the service, the contract term and end, the early termination fee estimate, and that the retention team will contact the customer
