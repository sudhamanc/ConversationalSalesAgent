## MODIFIED Requirements

### Requirement: Contact details before the order

After a new company is registered and, at the end of that turn, no contact email is on file (`customer_context.contact.email`), the gateway SHALL show a contact card (name, email, optional phone). When discovery saved a contact email in the same turn, the gateway SHALL NOT show the card. The card's fields SHALL be pre-filled with the name, email and phone already on file, no field SHALL show a validation error before the customer acts, and its Save button SHALL be disabled until a name and a valid email are entered and then sends "My contact details: name <name>, email <email>, phone <phone>.". The discovery agent SHALL save these details as a CRM contact and record them as `customer_context.contact`. `create_order` SHALL refuse to create an order without a valid contact email (taken from the call or from `customer_context.contact.email`) and return `error: contact_email_required`; the gateway SHALL then show the contact card, and once discovery has saved the contact the gateway SHALL hand off to order_agent in the same turn to create the order. Quote, order, payment and installation emails SHALL go to the contact email, and no notification SHALL contain a payment-method token.

#### Scenario: Contact skipped at registration
- **WHEN** a new customer accepts a quote without having given an email
- **THEN** no order is created and the contact card is shown
- **AND** after the customer saves name and email, the order is created in the same turn with that email

#### Scenario: Contact given with the company
- **WHEN** the customer's introduction includes name, email and phone and discovery calls `add_new_company` and then `add_new_contact` in the same turn
- **THEN** the stream contains no contact surface for that turn

#### Scenario: Payment receipt email
- **WHEN** a payment succeeds for a customer whose contact email is jane@acme.com
- **THEN** the payment confirmation is queued to jane@acme.com and names the method as "Visa card ending 1111", not its token

## ADDED Requirements

### Requirement: Plan picker

A product list surface (`list_available_products`, `search_products_by_criteria`) SHALL let the customer choose several plans at once: a multi-select `ChoicePicker` with one option per plan (label: plan name; description: technology and download/upload speeds; value: "<plan name> (<product id>)"), and the Buttons "Quote selected plans" (or "Add selected to my quote" when the session has a quote), "Compare selected" and "Help me choose". The first two SHALL be disabled until at least one plan is chosen and SHALL send the chosen values in their message ("I'd like a quote for these plans: …", "Please add these plans to my quote <offer id>: …", "Please compare these plans: …"). Product lists returned in the same turn SHALL be shown as one picker: the gateway SHALL re-emit the surface with the same `surface_id` and all plans, and the UI SHALL replace it in place. Internet plans SHALL still be limited to those sold at the checked address. The surface SHALL contain no prices.

#### Scenario: Voice and SD-WAN listed in one turn
- **WHEN** the product agent calls `list_available_products` for Voice and then for SD-WAN in one turn
- **THEN** the second `a2ui` event has the same `surface_id` as the first and its picker offers the four voice and three SD-WAN plans

#### Scenario: Quoting two chosen plans
- **WHEN** the customer chooses Business Fiber 5 Gbps and SD-WAN Enterprise and clicks "Quote selected plans"
- **THEN** the message "I'd like a quote for these plans: Business Fiber 5 Gbps (FIB-5G),SD-WAN Enterprise (SDWAN-ENT)." is sent

#### Scenario: Nothing chosen
- **WHEN** no plan is chosen
- **THEN** "Quote selected plans" and "Compare selected" are disabled

### Requirement: Quote delivery is stated

When a contact email is on file, the quote surface SHALL state "We'll email this quote to <email>." and offer "Send to someone else" (message "Please send quote <offer id> to someone else.") instead of "Email it to me".

#### Scenario: Email on file
- **WHEN** a quote is shown for a customer whose contact email is sam@bhubhu.com
- **THEN** the surface reads "We'll email this quote to sam@bhubhu.com." and has a "Send to someone else" Button and no "Email it to me" Button

### Requirement: Coverage card follows the journey

When the session already has a quote (`offer_context.offer_id`), the serviceability surface SHALL offer "Place my order" (message "Please place my order for quote <offer id>.") and "Change my plans" instead of "Show plans" and "Get a quote".

#### Scenario: Coverage checked after quoting
- **WHEN** coverage is checked for a customer who has quote OFF-D11CDC2620
- **THEN** the serviceability surface's Buttons are "Place my order" and "Change my plans"

When a serviceable coverage surface and a plan picker are both sent in one response and the session has no quote, the gateway SHALL re-send the coverage surface under the same surface id without Buttons, with the caption "Plans available at this address are below." When no plan picker follows in that response, the coverage surface SHALL keep its Buttons.

#### Scenario: Plans follow the coverage check
- **WHEN** one response holds a serviceable `check_service_availability` result and then a `list_available_products` result
- **THEN** the coverage surface is re-sent with the same surface id, with no Buttons and the caption "Plans available at this address are below."

#### Scenario: No plans follow
- **WHEN** a response holds a serviceable coverage result and no product list
- **THEN** the coverage surface keeps "Show plans" and "Get a quote"

### Requirement: Superseded quotes and carts close

When a quote or cart surface arrives, the UI SHALL close every earlier open surface of the same kind with the badge "Updated below" (no Button highlighted, all disabled). A surface that already shows a choice keeps it.

#### Scenario: Quote updated with a second plan
- **WHEN** a quote surface for Fiber 5 Gbps is open and a new quote surface for Fiber 5 Gbps and SD-WAN Enterprise arrives
- **THEN** the first quote surface is disabled with the badge "Updated below"
