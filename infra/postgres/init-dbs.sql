-- Initialize IAM control-plane catalog DB for local development.
-- Executed automatically by official postgres:16 entrypoint on first startup.

CREATE DATABASE ehs_iam_catalog_db;

\connect ehs_iam_catalog_db;
CREATE EXTENSION IF NOT EXISTS ltree;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
