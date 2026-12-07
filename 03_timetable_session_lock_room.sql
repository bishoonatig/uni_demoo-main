BEGIN;

-- Create the lock table if this database has not received its original definition.
CREATE TABLE IF NOT EXISTS timetable_session_locks (
    offering_id BIGINT NOT NULL REFERENCES course_offerings(id) ON DELETE CASCADE,
    academic_term_id BIGINT NOT NULL REFERENCES academic_terms(id) ON DELETE CASCADE,
    activity_type VARCHAR(20) NOT NULL CHECK (activity_type IN ('LECTURE', 'SECTION', 'LAB')),
    session_number INTEGER NOT NULL CHECK (session_number > 0),
    time_slot_id BIGINT NOT NULL REFERENCES time_slots(id),
    room_id BIGINT REFERENCES rooms(id),
    PRIMARY KEY (offering_id, academic_term_id, activity_type, session_number)
);

-- Upgrade older installations that stored only the time slot.
ALTER TABLE timetable_session_locks
    ADD COLUMN IF NOT EXISTS room_id BIGINT REFERENCES rooms(id);

CREATE UNIQUE INDEX IF NOT EXISTS timetable_session_locks_identity_key
    ON timetable_session_locks
       (offering_id, academic_term_id, activity_type, session_number);

-- Backfill current placements into existing locks. This repairs stale time values
-- that the old ON CONFLICT DO NOTHING implementation could leave behind.
UPDATE timetable_session_locks AS lock_row
SET time_slot_id = ts.time_slot_id,
    room_id = ts.room_id
FROM timetable_sessions AS ts
WHERE ts.offering_id = lock_row.offering_id
  AND ts.academic_term_id = lock_row.academic_term_id
  AND ts.activity_type = lock_row.activity_type
  AND ts.session_number = lock_row.session_number;

COMMIT;
