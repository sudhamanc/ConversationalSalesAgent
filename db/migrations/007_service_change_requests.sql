-- =========================================================================
-- 007: Service change requests (owner: order_agent).
-- A customer's request to disconnect one of their existing services, or to
-- get a call from the retention team first (the "D" of MACD). Recorded as a
-- ticket; nothing here changes an order or a service
-- (spec: sales-data-store "Service change requests are stored").
-- status: open | in_progress | completed | withdrawn
-- =========================================================================
CREATE TABLE IF NOT EXISTS service_change_requests (
    request_id             TEXT PRIMARY KEY,
    customer_id            TEXT NOT NULL,
    order_id               TEXT,
    product_id             TEXT,
    product_name           TEXT NOT NULL,
    request_type           TEXT NOT NULL CHECK (request_type IN ('disconnect', 'retention_callback')),
    status                 TEXT NOT NULL DEFAULT 'open'
                           CHECK (status IN ('open', 'in_progress', 'completed', 'withdrawn')),
    reason                 TEXT,
    preferred_contact_time TEXT,
    contact_email          TEXT,
    monthly_price          DOUBLE PRECISION,
    term_months            INTEGER,
    months_remaining       INTEGER,
    early_termination_fee  DOUBLE PRECISION,
    contract_end           TEXT,
    notification_id        TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scr_customer_status ON service_change_requests(customer_id, status);
