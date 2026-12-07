-- Automation rules: scheduled work dispatch. Additive migration only.
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE t_automations (
  id uuid PRIMARY KEY,
  workspace_id uuid NOT NULL REFERENCES t_workspaces(id),
  owner_user_id uuid NOT NULL REFERENCES t_users(id),
  name varchar(120) NOT NULL,
  enabled boolean NOT NULL DEFAULT true,
  trigger_type varchar(16) NOT NULL DEFAULT 'schedule'
    CHECK (trigger_type IN ('schedule')),
  schedule_kind varchar(16) NOT NULL
    CHECK (schedule_kind IN ('daily','weekly','monthly','interval')),
  schedule_time varchar(5),
  weekdays integer[],
  day_of_month integer CHECK (day_of_month BETWEEN 1 AND 28),
  interval_minutes integer CHECK (interval_minutes BETWEEN 5 AND 10080),
  timezone varchar(64) NOT NULL DEFAULT 'Asia/Shanghai',
  action_type varchar(24) NOT NULL DEFAULT 'dispatch_work'
    CHECK (action_type IN ('dispatch_work')),
  work_template jsonb NOT NULL,
  next_run_at timestamptz,
  last_run_at timestamptz,
  last_status varchar(16),
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_t_automations_workspace_id ON t_automations(workspace_id);
CREATE INDEX ix_t_automations_owner_user_id ON t_automations(owner_user_id);
CREATE INDEX ix_t_automations_next_run_at ON t_automations(next_run_at);

CREATE TABLE t_automation_runs (
  id uuid PRIMARY KEY,
  workspace_id uuid NOT NULL REFERENCES t_workspaces(id),
  automation_id uuid NOT NULL REFERENCES t_automations(id) ON DELETE CASCADE,
  trigger_kind varchar(16) NOT NULL CHECK (trigger_kind IN ('schedule','manual')),
  scheduled_for timestamptz NOT NULL,
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  status varchar(16) NOT NULL CHECK (status IN ('success','failed','skipped')),
  work_id uuid REFERENCES t_works(id) ON DELETE SET NULL,
  error text
);
CREATE INDEX ix_t_automation_runs_workspace_id ON t_automation_runs(workspace_id);
CREATE INDEX ix_t_automation_runs_automation_id ON t_automation_runs(automation_id);
CREATE INDEX ix_t_automation_runs_started_at ON t_automation_runs(started_at);

ALTER TABLE t_works DROP CONSTRAINT t_works_source_type_check;
ALTER TABLE t_works ADD CONSTRAINT t_works_source_type_check
  CHECK (source_type IN ('manual','conversation','agent_collaboration','workflow','automation'));

COMMIT;