# Runbook: move the worker fleet to its own service account (pen test B-03)

**Finding.** The production worker fleet (`prod-workers`) runs as the project's default compute
service account, `688073002171-compute@developer.gserviceaccount.com`, with the `cloud-platform`
scope. That account can read `postgres-password`, `user-token-secret`, `mesh-api-key`,
`minio-secret-key` and the model-provider keys (including `deepseek-api-key`, which no worker reads
any more), and it can act as `prod-mesh`. Every other VM in the project would get the same access.

**Fix.** The fleet runs as a dedicated account, `prod-worker@hexera-prod.iam.gserviceaccount.com`,
which holds only what a worker uses. `.github/workflows/deploy.yml` pins
`worker_service_account=prod-worker` for production. `create-worker-fleet.sh` builds a new instance
template for that account and rolls the group onto it with the usual opportunistic roll: no VM is
replaced while it runs a job, and each idle worker moves itself. Before it creates the template, the
script checks that the new account can pull the image, read the env object and read every secret
`startup.sh` fetches. If any of those grants is missing, it stops with the group still on its old
template. `preflight.sh` stops a release earlier, before anything rolls, if the account does not exist.

**Why the scope stays `cloud-platform`.** Access scopes are an older filter that sits on top of IAM.
Secret Manager and Cloud Run jobs accept no scope narrower than `cloud-platform`, so a "minimal"
scope list would either still include it or break those calls. On a dedicated account, IAM is what
limits the workers. The scope was only a problem because the default account is shared.

## What the new account holds

| Grant | Where | Made by |
|---|---|---|
| `roles/secretmanager.secretAccessor` | each secret `startup.sh` reads: `postgres-password`, `minio-secret-key`, `deepinfra-api-key`, `openai-api-key`, `mesh-api-key`, `user-token-secret` (plus `anthropic-api-key` if `ANTHROPIC_API_KEY_SECRET` is set, plus `redis-auth-string` once Redis AUTH is on, see `redis-auth-tls.md`) | the deploy (the deployer can set secret IAM) |
| `roles/storage.objectUser` | `gs://prod-exchange-688073002171` (mesh workspaces) | the deploy |
| `roles/storage.objectViewer` | `gs://prod-artifacts-688073002171` (where `deploy/worker.env` lives) | the deploy |
| `roles/run.jobsExecutorWithOverrides`, `roles/run.viewer` | Cloud Run job `prod-mesh` | the deploy |
| `roles/artifactregistry.reader` | repository `mesh` (us-central1) | **owner** |
| `projects/hexera-prod/roles/hexeraWorkerSelfRetire` | project (instance group managers have no narrower IAM resource) | **owner** |
| `roles/logging.logWriter`, `roles/monitoring.metricWriter` | project (write-only) | **owner** |

It does **not** get `stripe-*`, `admin-api-key`, `console-*`, `google-client-secret` or
`deepseek-api-key`, any project-level read role, or `actAs` on any account. The script still
*tries* to give it `actAs` on `prod-mesh` for the big-VM mesh route. Production's deployer cannot
make that grant and the owner should not make it: prod workers have no
`compute.instances.create`, so that route does not run there.

Note: the workers also receive the object-store HMAC secret (`minio-secret-key`). That key belongs to
`prod-api`, so through the S3 API the workers act as `prod-api` on the artifacts bucket. Giving the
workers an HMAC key of their own is a separate follow-up.

## Owner steps (run once, BEFORE the first `v*` release that includes this change)

```bash
PROJECT=hexera-prod
WORKER=prod-worker@hexera-prod.iam.gserviceaccount.com
DEPLOYER=github-deployer@hexera-prod.iam.gserviceaccount.com

# 1. the account
gcloud iam service-accounts create prod-worker --project $PROJECT \
  --display-name 'Hexera pipeline worker'

# 2. project-level grants the deployer cannot make
gcloud projects add-iam-policy-binding $PROJECT --member serviceAccount:$WORKER \
  --role projects/hexera-prod/roles/hexeraWorkerSelfRetire --condition None
gcloud projects add-iam-policy-binding $PROJECT --member serviceAccount:$WORKER \
  --role roles/logging.logWriter --condition None
gcloud projects add-iam-policy-binding $PROJECT --member serviceAccount:$WORKER \
  --role roles/monitoring.metricWriter --condition None

# 3. pull the worker image
gcloud artifacts repositories add-iam-policy-binding mesh --project $PROJECT \
  --location us-central1 --member serviceAccount:$WORKER --role roles/artifactregistry.reader

# 4. let the deployer build a template that runs as it (needed once B-02 removes the deployer's
#    project-wide serviceAccountUser; harmless before that)
gcloud iam service-accounts add-iam-policy-binding $WORKER --project $PROJECT \
  --member serviceAccount:$DEPLOYER --role roles/iam.serviceAccountUser
```

The deploy makes the secret, bucket and job grants itself. To make them ahead of time instead:

```bash
for s in postgres-password minio-secret-key deepinfra-api-key openai-api-key mesh-api-key user-token-secret; do
  gcloud secrets add-iam-policy-binding $s --project $PROJECT \
    --member serviceAccount:$WORKER --role roles/secretmanager.secretAccessor --condition None
done
gcloud storage buckets add-iam-policy-binding gs://prod-exchange-688073002171 \
  --member serviceAccount:$WORKER --role roles/storage.objectUser
gcloud storage buckets add-iam-policy-binding gs://prod-artifacts-688073002171 \
  --member serviceAccount:$WORKER --role roles/storage.objectViewer
gcloud run jobs add-iam-policy-binding prod-mesh --project $PROJECT --region us-central1 \
  --member serviceAccount:$WORKER --role roles/run.jobsExecutorWithOverrides
gcloud run jobs add-iam-policy-binding prod-mesh --project $PROJECT --region us-central1 \
  --member serviceAccount:$WORKER --role roles/run.viewer
```

## Rollout

The next production release that selects `workers` (every `v*` tag does) creates
`prod-workers-tpl-<hash>` with `serviceAccounts[0].email = prod-worker@…` and rolls the group onto it.
No maintenance window is needed: running jobs finish on the old VMs.

Watch it:

```bash
gcloud compute instance-groups managed list-instances prod-workers --zone us-central1-a --project hexera-prod
for vm in $(gcloud compute instance-groups managed list-instances prod-workers --zone us-central1-a \
              --project hexera-prod --format='value(name)'); do
  gcloud compute instances describe $vm --zone us-central1-a --project hexera-prod \
    --format='value(name,serviceAccounts[0].email)'
done
```

Done when every instance reports `prod-worker@…`, the watchdog guest attributes are published
(step 7 of `create-worker-fleet.sh` checks this), and a test job meshes end to end.

**Rollback.** Before the clean-up below, the old account still has every grant it had. Point the
group back at the previous template:

```bash
gcloud compute instance-groups managed rolling-action start-update prod-workers --zone us-central1-a \
  --project hexera-prod --version template=<previous prod-workers-tpl-...> --type opportunistic
```

Then set `worker_service_account=` (empty) in the prod picker so the next release does not roll
forward again.

## Clean-up (only after every VM runs as prod-worker and a release has been healthy for a day)

This removes the default compute account's access, which is the part that closes B-03:

```bash
COMPUTE=688073002171-compute@developer.gserviceaccount.com
for s in postgres-password minio-secret-key deepinfra-api-key deepseek-api-key openai-api-key mesh-api-key user-token-secret; do
  gcloud secrets remove-iam-policy-binding $s --project hexera-prod \
    --member serviceAccount:$COMPUTE --role roles/secretmanager.secretAccessor
done
gcloud iam service-accounts remove-iam-policy-binding prod-mesh@hexera-prod.iam.gserviceaccount.com \
  --project hexera-prod --member serviceAccount:$COMPUTE --role roles/iam.serviceAccountUser
gcloud projects remove-iam-policy-binding hexera-prod --member serviceAccount:$COMPUTE \
  --role projects/hexera-prod/roles/hexeraWorkerSelfRetire --condition None
gcloud projects remove-iam-policy-binding hexera-prod --member serviceAccount:$COMPUTE \
  --role roles/monitoring.metricWriter --condition None
gcloud storage buckets remove-iam-policy-binding gs://prod-artifacts-688073002171 \
  --member serviceAccount:$COMPUTE --role roles/storage.objectViewer
gcloud storage buckets remove-iam-policy-binding gs://prod-exchange-688073002171 \
  --member serviceAccount:$COMPUTE --role roles/storage.objectUser
# and whatever the compute account still holds on the mesh job and the image repository:
gcloud run jobs get-iam-policy prod-mesh --project hexera-prod --region us-central1
gcloud artifacts repositories get-iam-policy mesh --project hexera-prod --location us-central1
```

Verify with `gcloud secrets get-iam-policy <name> --project hexera-prod` for each secret. The
default compute account should appear on none of them.

## Shared dev and personal environments

These are unchanged: `worker_service_account` is empty for them, so they keep the default compute
account. To move shared dev, an owner repeats steps 1 to 4 with `dev-worker@hexera-dev` and the dev
names, then sets `worker_service_account=dev-worker` in the shared-dev branch of the picker.
Personal fleets can't each get their own account, because the project-level grants above need an
owner.
