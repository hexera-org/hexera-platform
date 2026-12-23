"""A geometry worker's remote-control side, stood in for by rust/tools/check_stop.sh: kombu's own pidbox Node (as a celery
worker runs it) under a worker's name, answering `stop_reading` after `delay` seconds with whatever the check left for it in
Redis (`check-stop:reply:<name>`, JSON; `"raise"` makes the handler raise, which the Node answers as an error). It ends no
task. Run with the recording stack's settings: python fake_geometry_worker.py <name> <delay_s>"""
import json
import sys
import time

sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here

import redis  # noqa: E402

from meshpipeline.adapters.pipeline_execution.celery_app import celery_app  # noqa: E402
import meshpipeline.settings.providers as provcfg  # noqa: E402

NAME, DELAY = sys.argv[1], float(sys.argv[2])
SAID = redis.Redis.from_url(provcfg.REDIS_URL)


def stop_reading(state, session_id, **_):
    time.sleep(DELAY)
    raw = SAID.get(f"check-stop:reply:{NAME}")
    reply = json.loads(raw) if raw is not None else {"ended": []}
    if reply == "raise":
        raise RuntimeError(f"no tasks of {session_id} here")
    return reply


with celery_app.connection_for_write() as conn:
    node = celery_app.control.mailbox(conn).Node(hostname=NAME, channel=conn.default_channel,
                                                 handlers={"stop_reading": stop_reading})
    node.listen(callback=None)
    print("listening", NAME, flush=True)
    while True:
        try:
            conn.drain_events(timeout=1)
        except TimeoutError:
            pass
