-- Initialize dedicated databases for Tian-Admin v2 microservices.
-- Executed automatically by official postgres:16 entrypoint on first startup.

CREATE DATABASE ehs_iam_catalog_db;
\connect ehs_iam_catalog_db;
CREATE EXTENSION IF NOT EXISTS ltree;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Dedicated IoT platform database (devices, plugins, TSL products, telemetry)
CREATE DATABASE tian_iot_db;
\connect tian_iot_db;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Dedicated Dynamic Form Engine database (definitions, elastic-slot records, outbox)
CREATE DATABASE tian_form_db;
\connect tian_form_db;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Dedicated Approval Workflow database (DAG definitions, instances, flat todo read-model)
CREATE DATABASE tian_workflow_db;
\connect tian_workflow_db;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Dedicated AI Agent Harness database (providers, sessions, event ledger, RAG, HITL, audits)
CREATE DATABASE tian_ai_db;
\connect tian_ai_db;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
