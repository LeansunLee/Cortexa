-- Remove historical task/workflow/meeting baggage. Tables were kept by earlier
-- feature removals; this migration drops them and strips the orphan permissions.
BEGIN;
SET LOCAL lock_timeout = '5s';

DROP TABLE IF EXISTS
  t_task_runs,
  t_tasks,
  t_workflow_edges,
  t_workflow_nodes,
  t_workflows,
  t_meeting_messages,
  t_meeting_rounds,
  t_meeting_participants,
  t_meeting_conclusions,
  t_meetings,
  t_todo_items;

UPDATE t_roles
SET permissions = ((permissions::jsonb - 'workflows.manage' - 'tasks.manage')::json)
WHERE permissions::jsonb ?| array['workflows.manage','tasks.manage'];

COMMIT;