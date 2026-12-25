-- Invented data as a v0.5.2 install (schema revision 038) holds it.
-- Columns that v0.5.2 filled in from Python defaults are spelled out here.

INSERT INTO workspace_servers (id, name, hostname, port, username, workspace_root, status, worker_user,
    worker_user_password)
VALUES (71, 'build-1', 'build-1.invalid', 2222, 'root', '/srv/work', 'online', 'coder', 'plain pw');

INSERT INTO project_configs (
    project_id, project_slug, repo_owner, repo_name, default_branch, task_source, git_provider,
    workspace_config, ai_config, local_path, worker_user_override, git_provider_token_enc,
    integration_config
) VALUES (
    'acme/shop', 'shop', 'acme', 'shop', 'trunk', 'gitea', 'gitea',
    '{"strategy": "worktree"}', '{"note": "šaltibarščiai"}', '/srv/shop', 'coder', 'gAAAA-invented',
    '{"notion_database_id": "db-1"}'
);

INSERT INTO project_workspace_servers (project_id, workspace_server_id, priority)
VALUES ('acme/shop', 71, 3);

INSERT INTO project_instructions (id, project_id, phase_name, content, is_active)
VALUES (72, 'acme/shop', '__global__', 'Always run the tests.', true);

INSERT INTO project_secrets (id, project_id, name, encrypted_value, inject_as)
VALUES (73, 'acme/shop', 'API_KEY', 'gAAAA-also-invented', 'env_var');

INSERT INTO agent_settings (
    id, agent_name, display_name, description, supports_session, default_timeout, max_retries,
    environment_vars, cli_flags, command_templates, enabled, agent_type, needs_non_root,
    consolidated_default
) VALUES (
    74, 'house-agent', 'House agent', 'Added by hand', false, 120, 2,
    '{"REGION": "eu"}', '{"--fast": ""}', '{"task": "house {prompt_file}"}', true, 'cli_binary',
    false, true
);

INSERT INTO workflow_templates (
    id, name, description, label_rules, triggers, phases, is_default, is_system
) VALUES (
    75, 'house-rules', 'A template the operator wrote', '[]',
    '[{"type": "label", "match_any": ["bug"]}]', '[{"phase_name": "implement"}]', false, false
);

INSERT INTO task_runs (
    id, run_type, task_id, project_id, title, description, branch_name, workspace_path,
    workspace_server_id, repo_owner, repo_name, default_branch, task_source, git_provider,
    task_source_meta, use_claude_api, execution_mode, status, current_phase, retry_count,
    max_retries, planning_result, coding_results, pr_url, approved, workflow_template_id
) VALUES (
    76, 'ai_task', '12', 'acme/shop', 'Fix the cart', 'It loses items', 'feature/ai-12',
    '/srv/work/12', 71, 'acme', 'shop', 'trunk', 'gitea', 'gitea',
    '{"issue_number": 12}', false, 'structured', 'completed', 'finalization', 1,
    3, '{"subtasks": [1, 2]}', '{"results": ["done"]}', 'https://git.invalid/acme/shop/pulls/5',
    true, 75
);

INSERT INTO phase_executions (
    id, run_id, phase_name, order_index, trigger_mode, status, retry_count, max_retries,
    notify_source
) VALUES (77, 76, 'implement', 0, 'auto', 'completed', 0, 3, false);

INSERT INTO agent_invocations (
    id, run_id, phase_execution_id, workspace_server_id, agent_name, phase_name, prompt_text,
    response_text, prompt_chars, response_chars, status, estimated_cost_usd
) VALUES (78, 76, 77, 71, 'claude', 'implement', 'Fix it', 'Fixed', 6, 5, 'success', 0.25);

INSERT INTO task_logs (id, run_id, level, phase, message)
VALUES (79, 76, 'info', 'implement', 'Tests pass');

INSERT INTO discovered_agents (id, workspace_server_id, agent_name, user_context, agent_type, path)
VALUES
    (80, 71, 'claude', 'admin', 'cli_binary', '/usr/bin/claude'),
    (81, 71, 'claude', 'worker', 'cli_binary', '/home/coder/bin/claude');

INSERT INTO workspace_readiness (id, project_id, workspace_server_id, validation_status, check_results)
VALUES (82, 'acme/shop', 71, 'passed', '{"node": "ok"}');

INSERT INTO platform_crons (
    id, name, description, schedule, prompt, agent_name, enabled, run_count, execution_log
) VALUES (
    83, 'nightly check', 'Added by hand', '0 3 * * *', 'Check the build', 'claude', false, 4,
    '[{"result": "success"}]'
);

INSERT INTO git_connections (id, name, provider, base_url, token_enc, scope, project_id, is_default)
VALUES (84, 'house git', 'gitea', 'https://git.invalid', 'gAAAA-invented-token', 'project', 'acme/shop', true);
