-- What starting v0.5.2 changed in a database at revision 038. Alembic has none of it:
-- the statements come from _run_migrations in v0.5.2's backend/main.py, without the ones
-- that had nothing left to do.

ALTER TABLE workspace_servers ADD COLUMN setup_log JSONB;
ALTER TABLE workspace_servers ADD COLUMN server_type TEXT NOT NULL DEFAULT 'remote';
ALTER TABLE local_terminal_sessions ADD COLUMN agent_session_id TEXT;

ALTER TABLE agent_configs RENAME TO role_configs;
ALTER TABLE agent_prompt_overrides RENAME TO role_prompt_overrides;
ALTER TABLE role_prompt_overrides RENAME COLUMN agent_config_id TO role_config_id;

ALTER TABLE discovered_agents ADD COLUMN user_context VARCHAR(20) NOT NULL DEFAULT 'admin';
ALTER TABLE discovered_agents DROP CONSTRAINT uq_server_agent;
CREATE UNIQUE INDEX uq_server_agent_ctx
ON discovered_agents (workspace_server_id, agent_name, user_context);

CREATE TABLE workspace_readiness (
    id SERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES project_configs(project_id) ON DELETE CASCADE,
    workspace_server_id INTEGER NOT NULL REFERENCES workspace_servers(id) ON DELETE CASCADE,
    validation_status TEXT NOT NULL DEFAULT 'pending',
    validated_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    check_results JSONB,
    validation_report JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(project_id, workspace_server_id)
);

CREATE TABLE platform_crons (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    schedule TEXT NOT NULL,
    prompt TEXT NOT NULL,
    session_id TEXT,
    agent_name TEXT NOT NULL DEFAULT 'claude',
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    next_run_at TIMESTAMPTZ,
    last_run_at TIMESTAMPTZ,
    last_result TEXT,
    run_count INTEGER NOT NULL DEFAULT 0,
    execution_log JSONB NOT NULL DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ
);
