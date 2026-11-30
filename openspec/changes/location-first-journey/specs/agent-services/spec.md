## ADDED Requirements

### Requirement: Location and contact collected together

When the gateway note says the customer's location is needed, the discovery agent SHALL ask in one message for the business name, the service address and the contact name, email and phone, explaining that plans and prices depend on the location. When the message that introduces the company also gives contact details, the discovery agent SHALL call `add_new_contact` in the same turn after `add_new_company`, and SHALL tell the customer which email will receive quotes and order confirmations and that they can name someone else.

#### Scenario: Contact in the introduction
- **WHEN** the customer says "We're Bhubhu Inc at 213 Main Street Philadelphia PA 19103. I'm Sam, sam@bhubhu.com, 488-308-3777"
- **THEN** discovery calls `add_new_company` and `add_new_contact` in that turn and does not ask for the email again

### Requirement: Quotes cover every named plan and accumulate

The offer agent SHALL include every plan the customer names in one `generate_offer_quote` call, and SHALL NOT drop a named plan without saying why. When the session has an active quote and the customer asks to add plans or asks for a quote on further plans, it SHALL re-quote the existing items plus the new ones on the same term, unless the customer asks to replace the quote. The offer agent SHALL NOT quote a plan the customer did not name, pick or discuss in the conversation: when a quote is asked for with no plan, it SHALL ask in one sentence which plans to quote, without calling `generate_offer_quote`.

#### Scenario: Quote without a plan
- **WHEN** the customer asks "Can I get a quote for internet?" and no plan was named or discussed in the conversation
- **THEN** the offer agent asks which plans to quote and no quote is saved

#### Scenario: Adding plans to a quote
- **WHEN** quote OFF-1 holds FIB-5G and the customer sends "Please add these plans to my quote OFF-1: SD-WAN Enterprise (SDWAN-ENT),Unified Communications (UCaaS) (VOICE-UCAAS)."
- **THEN** `generate_offer_quote` is called with FIB-5G, SDWAN-ENT and VOICE-UCAAS on the quote's term

### Requirement: Quotes go to the email on file

The offer agent SHALL NOT ask for an email address when `customer_context.contact.email` is set. For "Please email me quote …" it SHALL use that email and say where the quote went. When the customer asks to send the quote to someone else, it SHALL ask for that person's name and email and then re-quote the same items and term with `customer_email` set to that address.

#### Scenario: Email on file
- **WHEN** the customer whose contact email is sam@bhubhu.com asks "Please email me quote OFF-1"
- **THEN** the offer agent does not ask for an email and its reply names sam@bhubhu.com

### Requirement: Stored coverage answers repeat questions

The serviceability agent SHALL answer from `serviceability_context` (or the gateway's stored-result note) when the customer asks about an address already checked in the session, without calling its tools, and SHALL call its tools for a different address.

#### Scenario: Repeat question
- **WHEN** coverage at ZIP 19103 is in `serviceability_context` and the customer asks whether their office is covered
- **THEN** the agent replies from the stored result and calls no tool

### Requirement: Service tests reflect the ordered plan

`run_service_tests` SHALL report speed-test results between 93 % and 98 % of the download and upload speeds of the internet plan in `order_context.service_type`, and between 900 and 980 Mbps when that plan is unknown.

#### Scenario: Fiber 5 Gbps
- **WHEN** `order_context.service_type` is "Business Fiber 5 Gbps + SD-WAN Enterprise"
- **THEN** the download and upload results are between 4650 and 4900 Mbps
