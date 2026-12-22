"""Consume the message the Rust producer wrote (queue.rs `enqueue_for_python`) with Celery's own
Python code, and check it is the task a worker would run. Exit 0 when it is.

Run with the recording stack's environment: python3 rust/tools/check_celery_message.py
"""
import json
import sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here

import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app

with celery_app.connection_for_read() as conn:
    queue = conn.SimpleQueue("geometry_checks", no_ack=False)
    msg = queue.get(timeout=5)
    headers, body = msg.headers, msg.decode()
    msg.ack()
    queue.close()

args, kwargs, embed = body
problems = []
expect = {"task": "worker.tasks.measure_walls", "id": "rust-check-measure-walls", "root_id": "rust-check-measure-walls",
          "timelimit": [120, 60], "lang": "py", "retries": 0}
for k, v in expect.items():
    if headers.get(k) != v:
        problems.append(f"header {k}: {headers.get(k)!r} != {v!r}")
if kwargs != {"session_id": "0a5e0000-0000-4000-8000-000000000001", "words": ["Bracket", "Wärmetauscher ✓"],
              "size": {"bytes": 123456, "ratio": 0.5}} or args != []:
    problems.append(f"body: {args!r} {kwargs!r}")
if headers.get("kwargsrepr") != repr(kwargs):
    problems.append(f"kwargsrepr {headers.get('kwargsrepr')!r} != {repr(kwargs)!r}")
from datetime import datetime
eta = datetime.fromisoformat(headers["eta"])  # Celery parses it the same way
if eta.tzinfo is None:
    problems.append("eta without timezone")
task = celery_app.tasks[headers["task"]]
print("decoded task", task.name, "kwargs", json.dumps(kwargs, ensure_ascii=False), "eta", headers["eta"])
print("OK" if not problems else "PROBLEMS:\n" + "\n".join(problems))
sys.exit(1 if problems else 0)
