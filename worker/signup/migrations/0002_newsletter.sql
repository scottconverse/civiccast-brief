-- Existing consent applies only to episode alerts. Newsletter requires its own confirmation.
ALTER TABLE subscriptions ADD COLUMN purpose TEXT NOT NULL DEFAULT 'episodes'
  CHECK (purpose IN ('episodes', 'newsletter'));
CREATE INDEX subscriptions_purpose ON subscriptions(city, purpose, status);
CREATE TABLE newsletter_issues (
  city TEXT NOT NULL, id TEXT NOT NULL, content TEXT NOT NULL, publish_at TEXT NOT NULL,
  PRIMARY KEY (city, id)
);
-- Atomic sending claims prevent concurrent cron invocations from duplicating deliveries.
-- A stranded sending claim requires operator reconciliation; never automatically resend an ambiguous delivery.
CREATE TABLE newsletter_deliveries (
  city TEXT NOT NULL, issue_id TEXT NOT NULL, subscription_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('sending', 'sent', 'failed')),
  attempts INTEGER NOT NULL, at TEXT NOT NULL, message_id TEXT, error TEXT,
  PRIMARY KEY (city, issue_id, subscription_id)
);
