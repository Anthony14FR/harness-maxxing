"""The fixed notes the runner writes in a conversation, each with a code: the interface shows them in the user's
language (`sessions.note.<code>`), journals keep the English text (also the ones written before the codes)."""
from __future__ import annotations

STOPPED = "Stopped."
INTERRUPTED = "Interrupted to take your new message into account - Harness continues the task with it."
INTERRUPTED_TASKS = INTERRUPTED + " Background tasks keep running."
INJECT_ADDED = ("Background work is running (sub-agents or tasks): your message was added to the task without "
                "stopping it. The engine reads it as soon as nothing can be cut short.")
INJECT_WAITS = ("Background work is running (a sub-agent, or a task being started): your message waits so as not to "
                "cut it short - it is added as soon as it can be (Stop ends the work now).")
INJECT_LATE = "Your message could not be added to the running turn: it will be sent when the turn ends."
STEER_BUSY = ("Background work is running (sub-agents or tasks): your message waits so as not to stop it - it runs as "
              "soon as the work allows (Stop ends the work now).")
STEER_WAITS = "This turn cannot be interrupted without stopping its work: your message runs as soon as it ends."
STEER_SLOW = ("The engine is still finishing its step: your message runs as soon as it stops (Stop ends the turn "
              "now).")

# web/src/pages/sessions/log.ts: consecutive `wait_*` notes are one row, the latest
CODES = {STOPPED: "stopped", INTERRUPTED: "interrupted", INTERRUPTED_TASKS: "interrupted_tasks",
         INJECT_ADDED: "wait_added", INJECT_WAITS: "wait_agents", INJECT_LATE: "wait_late",
         STEER_BUSY: "wait_busy", STEER_WAITS: "wait_turn", STEER_SLOW: "wait_step"}
