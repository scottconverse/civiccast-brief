-- Episode mail is claimed before it is sent, as the newsletter already does, so a run that dies
-- after the send cannot send again. SQLite cannot change a CHECK in place, so the table is rebuilt.
CREATE TABLE deliveries_claimed (
  city TEXT NOT NULL,
  guid TEXT NOT NULL,
  subscription_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('sending', 'sent', 'failed')),
  message_id TEXT,
  error TEXT,
  at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (city, guid, subscription_id)
);
INSERT INTO deliveries_claimed (city, guid, subscription_id, status, message_id, error, at, attempts)
  SELECT city, guid, subscription_id, status, message_id, error, at, attempts FROM deliveries;
DROP TABLE deliveries;
ALTER TABLE deliveries_claimed RENAME TO deliveries;
