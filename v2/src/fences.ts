/**
 * These checks live beside the tables because a stale process can keep
 * executing an older prepared statement after its application lease ended.
 * Cursors remain readable after release for audit and repeatable close.
 */
export const fences = `
CREATE TRIGGER IF NOT EXISTS prevent_fenced_event
BEFORE INSERT ON job_events
WHEN EXISTS (
  SELECT 1 FROM turn_fences f WHERE f.task_id=NEW.task_id AND f.turn=NEW.turn
) OR EXISTS (
  SELECT 1 FROM release_fences r WHERE r.task_id=NEW.task_id
)
BEGIN
  SELECT RAISE(ABORT,'turn already fenced');
END;

CREATE TRIGGER IF NOT EXISTS prevent_stale_turn
BEFORE INSERT ON job_events
WHEN NOT EXISTS (
  SELECT 1 FROM jobs j WHERE j.id=NEW.task_id AND j.turn=NEW.turn AND j.status='running'
)
BEGIN
  SELECT RAISE(ABORT,'event belongs to an inactive turn');
END;

CREATE TRIGGER IF NOT EXISTS prevent_released_job_update
BEFORE UPDATE ON jobs
WHEN EXISTS (SELECT 1 FROM release_fences r WHERE r.task_id=OLD.id)
BEGIN
  SELECT RAISE(ABORT,'task already released');
END;

CREATE TRIGGER IF NOT EXISTS prevent_released_writer
BEFORE INSERT ON writers
WHEN EXISTS (SELECT 1 FROM release_fences r WHERE r.task_id=NEW.task_id)
BEGIN
  SELECT RAISE(ABORT,'released task cannot reserve a writer');
END;

CREATE TRIGGER IF NOT EXISTS prevent_unfenced_writer_release
BEFORE DELETE ON writers
WHEN NOT EXISTS (SELECT 1 FROM release_fences r WHERE r.task_id=OLD.task_id)
BEGIN
  SELECT RAISE(ABORT,'writer release requires a durable release fence');
END;

CREATE TRIGGER IF NOT EXISTS confirm_release_after_terminal_turn
BEFORE INSERT ON release_fences
WHEN NOT EXISTS (
  SELECT 1 FROM jobs j JOIN turn_fences f ON f.task_id=j.id AND f.turn=j.turn
  WHERE j.id=NEW.task_id AND j.status IN ('abandoned','completed','failed')
)
BEGIN
  SELECT RAISE(ABORT,'cannot release an active or unfenced turn');
END;

CREATE TRIGGER IF NOT EXISTS valid_command_transition
BEFORE UPDATE OF status ON control_commands
WHEN OLD.status<>NEW.status AND NOT (
  (OLD.status='accepted' AND NEW.status IN ('dispatched','unsent'))
  OR (OLD.status='dispatched' AND NEW.status IN ('observed_delivered','unsent','rejected'))
)
BEGIN
  SELECT RAISE(ABORT,'invalid command transition');
END;

CREATE TRIGGER IF NOT EXISTS validate_delivery_observation
BEFORE UPDATE OF status,observed_seq ON control_commands
WHEN NEW.status='observed_delivered' AND NOT EXISTS (
  SELECT 1 FROM job_events e WHERE e.seq=NEW.observed_seq AND e.task_id=NEW.task_id
    AND json_extract(e.payload,'$.kind')='user_message'
    AND json_extract(e.payload,'$.input_id')=NEW.id
)
BEGIN
  SELECT RAISE(ABORT,'delivery requires matching user_message');
END;
`;
