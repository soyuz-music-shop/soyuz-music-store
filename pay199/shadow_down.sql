-- Revoke membership from the dedicated login first. No CASCADE.
BEGIN;
DROP VIEW pay199_read.postings, pay199_read.stock, pay199_read.editions;
REVOKE USAGE ON SCHEMA pay199_read FROM pay199_reader;
DROP SCHEMA pay199_read;
DROP ROLE pay199_reader;
COMMIT;
