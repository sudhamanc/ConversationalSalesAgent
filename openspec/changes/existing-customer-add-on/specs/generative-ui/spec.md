## ADDED Requirements

### Requirement: One surface per cart, quote and order

The surface id of a cart, quote or order result SHALL be derived from that cart, quote or order id (`cart-<cart_id>`, `quote-<offer_id>`, `order-<order_id>`), so that repeated results for the same entity update one surface in place. The cart surface of a turn SHALL be sent once, when the turn ends, with the turn's latest cart. It SHALL NOT be sent when an order was created in that turn.

#### Scenario: Items added one by one
- **WHEN** a turn adds three items to cart CART-1 with three `add_to_cart` calls and creates no order
- **THEN** one cart surface with three items is sent at the end of the turn

#### Scenario: Order created in the same turn
- **WHEN** a turn adds items to a cart and then creates an order
- **THEN** no cart surface is sent and the order surface is shown

#### Scenario: Quote returned twice
- **WHEN** a turn returns quote OFF-1 twice
- **THEN** the chat shows one quote surface for OFF-1

### Requirement: Add-on quote card

The quote surface of a quote with `quote_type: "add_on"` SHALL list only the new products. It SHALL add the customer's current services monthly total and the new combined monthly total.

#### Scenario: SD-WAN add-on
- **WHEN** an add-on quote holds SDWAN-PRO with `existing_monthly_total` 266.75 and `combined_monthly_total` 589.94
- **THEN** the quote card shows the SD-WAN line, "Current services" $266.75 and "New monthly total" $589.94
