## ADDED Requirements

### Requirement: Removal terms and request cards

A `get_service_removal_terms` result SHALL produce an A2UI surface of kind `service_change`. It is titled "Remove <service>?" and shows the monthly price, contract term, contract end, months remaining and early termination fee (or that no fee applies before activation). It has the buttons "Submit disconnect request" and "Have retention call me first", whose customer messages name the service. When the result reports an open request, the card SHALL show that ticket and no buttons. A `request_service_removal` result SHALL produce a `service_change` surface with id `service-request-<request_id>`, showing the ticket, its type and status, the service, the fee estimate and the email the confirmation went to, with no buttons. Error results SHALL produce no card.

#### Scenario: Terms card
- **WHEN** `get_service_removal_terms` returns SD-WAN Pro with 30 months remaining and a $2,250.00 fee
- **THEN** the surface shows those figures and both buttons, and "Submit disconnect request" sends "Please submit a disconnect request for my SD-WAN Pro."

#### Scenario: Request card
- **WHEN** `request_service_removal` returns request SCR-20261202-ABCD1234
- **THEN** the surface id is `service-request-SCR-20261202-ABCD1234`, and the card shows the ticket and the contact email
