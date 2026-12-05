CREATE DATABASE querymind_app;

CREATE ROLE qm_reader LOGIN PASSWORD 'qm_reader_pwd';
GRANT CONNECT ON DATABASE rees46 TO qm_reader;

\connect rees46
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO qm_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO qm_reader;
ALTER ROLE qm_reader SET default_transaction_read_only = on;
ALTER ROLE qm_reader SET statement_timeout = '30s';