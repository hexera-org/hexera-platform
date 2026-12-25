# Runbook: Redis AUTH and in-transit encryption on Memorystore (pen test B-08)

**Finding.** `hexera-prod-redis` (Redis 7.0, STANDARD_HA, 1 GB, private service access on the
`default` VPC) has AUTH off and `transitEncryptionMode: DISABLED`. That VPC also carries the
worker VMs, which parse customer CAD files. Anything that can reach 10.62.22.164:6379 can read and
write the queues, job events, websocket tickets and leases.

**What the code now supports** (all off by default, so nothing changes until the steps below are run):

| Setting (deploy env / picker) | Effect |
|---|---|
| `REDIS_PASSWORD_SECRET` (`redis_password_secret`) | The Secret Manager container that holds the AUTH string. The API, the maintenance sweep and the queue-depth job get it as the `REDIS_PASSWORD` secret reference. Workers fetch it by name in `startup.sh`. It never appears in `REDIS_URL`, the instance metadata or the worker env object. |
| `REDIS_TLS` (`redis_tls`) | Clients dial `rediss://` and verify the server certificate against the CA |
| `REDIS_TLS_CA_SECRET` (`redis_tls_ca_secret`) | The container that holds the instance's server CA (PEM). It is mounted as a file at `/etc/hexera/redis-ca/ca.pem` on Cloud Run, and written to that path and mounted read-only on workers. |

The application builds the credentialed URL in memory (`settings/redis_connection.py`). Celery uses
`broker_use_ssl` / `redis_backend_use_ssl` and redis-py uses `ssl_cert_reqs=required`. The
certificate chain is always verified. Hostname checking is off by default
(`REDIS_TLS_CHECK_HOSTNAME`), because clients dial the instance by private IP, Google does not
document an IP SAN on the server certificate, and the CA is unique to the instance.
`create-data-tier.sh` creates a **new** instance with `--transit-encryption-mode=server-authentication`
and `--enable-auth` when these settings are on. It refuses to run against an existing instance whose
mode does not match: TLS on but the instance has none, or the instance has AUTH but no secret is named.

## What Google's documentation says (checked 2026-12-23)

- **In-transit encryption can only be turned on when an instance is created.** "You can only enable
  in-transit encryptions when you initially create your Redis instance." So `hexera-prod-redis` has
  to be **replaced** by a new instance. The connect mode can't be changed in place either.
- A TLS instance serves on **port 6378** and has its own CA, which is valid for 10 years. Google
  publishes a new CA after 5 years, and you add it to the CA file next to the old one. The server
  certificate rotates every 180 days, which drops connections for a few seconds. Our clients
  already retry.
- With TLS on, Redis 7.x supports about 65,000 connections on any size, and some instance memory is
  reserved for TLS. Google recommends benchmarking, because TLS costs some latency and client CPU.
- **AUTH can be turned on for an existing instance** (`gcloud redis instances update --enable-auth`).
  On Redis 6.x and 7.x, connections that are already open keep working. Any **new** connection
  without the string fails. The string is generated when AUTH is enabled, and a new one is
  generated each time it is re-enabled.

## Option B (recommended): new instance with AUTH and TLS, one short window

Before the window (no impact on users):

```bash
PROJECT=hexera-prod; REGION=us-central1; NEW=hexera-prod-redis-tls

# B1. create the new instance next to the old one (about 10 minutes). Same shape as today.
gcloud redis instances create $NEW --project $PROJECT --region $REGION \
  --tier standard --size 1 --redis-version redis_7_0 \
  --network projects/$PROJECT/global/networks/default --connect-mode private-service-access \
  --transit-encryption-mode server-authentication --enable-auth \
  --display-name 'Hexera broker (prod)' --labels app=hexera,deployment-id=prod,managed-by=deploy
gcloud redis instances describe $NEW --project $PROJECT --region $REGION \
  --format='value(state,host,port,authEnabled,transitEncryptionMode)'   # READY ... 6378 True SERVER_AUTHENTICATION

# B2. put the AUTH string and the server CA in Secret Manager (values go through a pipe only)
gcloud secrets create redis-auth-string --project $PROJECT --replication-policy automatic
gcloud redis instances get-auth-string $NEW --project $PROJECT --region $REGION --format='value(authString)' \
  | tr -d '\n' | gcloud secrets versions add redis-auth-string --project $PROJECT --data-file=-
gcloud secrets create redis-server-ca --project $PROJECT --replication-policy automatic
gcloud redis instances describe $NEW --project $PROJECT --region $REGION \
  --format='value(serverCaCerts[].cert)' | tr ';' '\n' \
  | gcloud secrets versions add redis-server-ca --project $PROJECT --data-file=-
```

The deploy grants `secretAccessor` on both secrets to `prod-api` (API and sweeps),
`prod-queue-depth` and the worker identity. To grant ahead of time:

```bash
for s in redis-auth-string redis-server-ca; do
  for sa in prod-api prod-queue-depth prod-worker; do
    gcloud secrets add-iam-policy-binding $s --project $PROJECT \
      --member serviceAccount:$sa@$PROJECT.iam.gserviceaccount.com --role roles/secretmanager.secretAccessor --condition None
  done
done
```

(Use the default compute account in place of `prod-worker` if B-03 has not been rolled out yet.)

**B3. Code change (a small PR).** In the prod branch of the picker in `.github/workflows/deploy.yml`:

```
echo "redis_instance=hexera-prod-redis-tls"
echo "redis_password_secret=redis-auth-string"
echo "redis_tls=true"
echo "redis_tls_ca_secret=redis-server-ca"
```

**The window (about 30 to 45 minutes, announce it).** Redis on prod has persistence turned off.
Its contents (queued Celery tasks, job event logs, websocket tickets, leases, rate limits) are not
copied to the new instance. So:

1. Pause intake: stop new jobs from being submitted, or announce that uploads will be queued.
   Wait for running jobs to finish. Check with:
   `gcloud logging read 'resource.type="gce_instance" AND "queue_depth="' --limit 5 --project hexera-prod`,
   or the admin console's Fleet page, until the queue is empty and no jobs are running.
2. Release a `v*` tag that includes B3 (every tier). The data stage confirms the new instance
   matches the TLS and AUTH settings and writes `REDIS_URL=redis://<new-ip>:6378/0`. Then the API,
   the sweep, the queue-depth job and the workers roll onto it. The workers get a new template
   because the metadata changed (opportunistic roll; for a fast cut-over, recreate the idle VMs:
   `gcloud compute instance-groups managed rolling-action replace prod-workers --zone us-central1-a --project hexera-prod --max-unavailable 100% --type proactive`
   only once nothing is running).
3. Verify:
   - `gcloud run services describe prod-api --region us-central1 --project hexera-prod --format='value(spec.template.spec.containers[0].env)'`
     shows `REDIS_TLS=true` and `REDIS_PASSWORD` as a secretKeyRef, with no value.
   - The newest `prod-queue-depth` execution succeeded and logged `queue_depth=` lines.
   - On a worker: `sudo docker logs hexera-worker 2>&1 | grep -i 'Connected to rediss://'`.
   - Submit one small job and watch it finish. Check the console's live progress stream too,
     because it uses Redis pub/sub.
4. Resume intake.

**Rollback** (inside the window): revert the B3 PR and release again. The old instance is
untouched, so runtimes go back to `hexera-prod-redis` without AUTH or TLS.

**After a week of stable running:** delete the old instance
(`gcloud redis instances delete hexera-prod-redis --region us-central1 --project hexera-prod`).

## Option A (interim): AUTH only, on the existing instance

This fixes "no AUTH" without TLS. It is quicker but leaves traffic in plain text, and B-08 stays
half open.

1. Merge a picker change that sets only `redis_password_secret=redis-auth-string`, but do **not**
   release it yet.
2. Window start. Enable AUTH and store the string:
   ```bash
   gcloud redis instances update hexera-prod-redis --project hexera-prod --region us-central1 --enable-auth
   gcloud secrets create redis-auth-string --project hexera-prod --replication-policy automatic   # if absent
   gcloud redis instances get-auth-string hexera-prod-redis --project hexera-prod --region us-central1 \
     --format='value(authString)' | tr -d '\n' | gcloud secrets versions add redis-auth-string --project hexera-prod --data-file=-
   ```
   Connections that are already open keep working (Redis 7.0). Any new connection without the
   string fails: a Cloud Run scale-out, the queue-depth job every minute, a worker that reconnects.
3. Release right away. Everything that reconnects then sends the string. The window lasts from
   step 2 to the end of the release, so keep it short and pause intake as in Option B.
4. Rollback: `gcloud redis instances update hexera-prod-redis --no-enable-auth ...`, then revert
   the picker. Disabling AUTH does not affect clients that send no password.

Note: the deploy refuses an instance that has AUTH on when no `REDIS_PASSWORD_SECRET` is named.
Also, if `REDIS_PASSWORD_SECRET` is named while AUTH is still off, clients send AUTH to a server
that has no password and Redis refuses the connection. So the order above (enable, store, release)
matters.

## Shared dev and personal environments

Nothing changes. Their picker branches state no Redis AUTH or TLS settings. Personal environments
share `hexera-dev-redis`, so any change to that instance affects all of them at once. Plan it as a
dev window of its own.
