## ADDED Requirements

### Requirement: Service change requests are stored

The database SHALL hold a `service_change_requests` table, owned by the order agent and created by migration `007_service_change_requests.sql`. Each row SHALL hold a request id (`SCR-…`), customer id, order id, product id and name, request type (`disconnect` or `retention_callback`, enforced by a check constraint), status (`open`, `in_progress`, `completed` or `withdrawn`), reason, preferred contact time, contact email, monthly price, term months, months remaining, early termination fee, contract end, notification id, and created and updated timestamps. A `(customer_id, status)` index SHALL support the open-request lookup.

#### Scenario: Migration applied
- **WHEN** `python -m sales_common.migrate` runs on a database at migration 006
- **THEN** `service_change_requests` exists and `schema_migrations` lists 007

#### Scenario: Unknown request type rejected
- **WHEN** a row with request_type `upgrade` is inserted
- **THEN** the insert fails on the check constraint
