## ADDED Requirements

### Requirement: Payment handoff follows each order

The gateway SHALL treat payment as done only for the order it paid, which is the order whose id equals `payment_context.order_id`. When installation is scheduled for an order that has no completed payment, the handoff policy SHALL hand off to `payment_agent`, even when the session holds a completed payment for an earlier order. The journey flags SHALL report a payment status only for the current order.

#### Scenario: Second order in a session
- **WHEN** order ORD-1 was paid in the session and installation is then scheduled for order ORD-2
- **THEN** the gateway hands off to `payment_agent` for ORD-2 and the payment form is shown

### Requirement: Busy session message

When a turn fails because the session was changed by a turn still running (`StaleSessionError`), the gateway SHALL send the error message "I'm still finishing your previous request. Please try again in a moment." and log a warning, not a turn failure.

#### Scenario: Message sent during a running turn
- **WHEN** the customer sends a message while the previous turn of the same session is still running and the new turn hits `StaleSessionError`
- **THEN** the chat shows the busy-session message
