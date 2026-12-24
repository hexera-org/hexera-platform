# Runbook: narrow the production deployer's actAs (pen test B-02)

**Finding.** `github-deployer@hexera-prod` holds `roles/iam.serviceAccountUser` on the whole
project. That lets it deploy a workload as **every** service account in hexera-prod, including
`firebase-adminsdk-fbsvc` (which can mint tokens) and `prod-admin`. It also holds broad admin roles
(storage, storage HMAC keys, Cloud SQL, Redis, network, load balancer, instance, service usage).

**Fix in this change.** `create-workload-identity.sh` no longer puts `roles/iam.serviceAccountUser`
in the project roster. Step 4b binds it on each runtime identity instead. The only exception is the
personal-environment host (hexera-dev), whose deploy creates each slug's identities itself.
`preflight.sh` now checks actAs on each identity the deployment uses, so a release fails at the
start, before anything changes, if one of those grants is missing. The script never removes the
project-wide binding. It reports it and prints the command, and the owner removes it in step 3 below.

## Who the deployer must be able to act as in hexera-prod

| Identity | Used by |
|---|---|
| `prod-api@` | API service, `prod-maintenance-sweep`, `prod-meter-sweep` (job + scheduler OAuth) |
| `prod-console@` | console service |
| `prod-admin@` | admin console, `prod-outreach` (job + scheduler OAuth) |
| `prod-mesh@` | mesh job |
| `prod-migrate@` | migration job |
| `prod-queue-depth@` | queue-depth job + scheduler OAuth |
| `prod-worker@` | worker instance template (B-03, `worker-identity.md`) |
| `688073002171-compute@developer` | **transition only**: lets the deployer rebuild a template on the old account during B-03 rollback. Remove at B-03 clean-up |

Not on the list: `firebase-adminsdk-fbsvc`, `github-deployer` itself, or any account added later
that is not one of the identities above.

## Owner steps

Do B-03 steps 1 to 4 first, so that `prod-worker` exists. Then:

```bash
PROJECT=hexera-prod
DEPLOYER=github-deployer@hexera-prod.iam.gserviceaccount.com

# 1. per-identity actAs (either run the script, which does exactly this...)
DEPLOYMENT_ID=prod GCP_PROJECT_ID=$PROJECT GITHUB_REPOSITORY=hexera-org/hexera-platform \
  ACTAS_SERVICE_ACCOUNTS="prod-api prod-console prod-admin prod-mesh prod-migrate prod-queue-depth prod-worker 688073002171-compute@developer.gserviceaccount.com" \
  bash deploy/gcp/scripts/create-workload-identity.sh
#    ...or make the bindings by hand:
for sa in prod-api prod-console prod-admin prod-mesh prod-migrate prod-queue-depth prod-worker; do
  gcloud iam service-accounts add-iam-policy-binding $sa@$PROJECT.iam.gserviceaccount.com \
    --project $PROJECT --member serviceAccount:$DEPLOYER --role roles/iam.serviceAccountUser
done
gcloud iam service-accounts add-iam-policy-binding 688073002171-compute@developer.gserviceaccount.com \
  --project $PROJECT --member serviceAccount:$DEPLOYER --role roles/iam.serviceAccountUser

# 2. check each identity now names the deployer
for sa in prod-api prod-console prod-admin prod-mesh prod-migrate prod-queue-depth prod-worker; do
  echo "== $sa"; gcloud iam service-accounts get-iam-policy $sa@$PROJECT.iam.gserviceaccount.com \
    --project $PROJECT --format='value(bindings)'
done

# 3. remove the project-wide grant
gcloud projects remove-iam-policy-binding $PROJECT --member serviceAccount:$DEPLOYER \
  --role roles/iam.serviceAccountUser --condition None
```

Note: running the script (option 1) also adds the project roles in its roster, if any are missing.
On hexera-prod it adds nothing new; they are all held today. It does not remove any role.

**Prove it.** Run a release, or a manual `deploy.yml` dispatch for prod, with the prod environment
approval. `preflight.sh` should print
`permission: iam.serviceAccounts.actAs (granted per runtime identity, not project-wide)`, and every
stage should pass. Read-only check that the project-level binding is gone:

```bash
gcloud projects get-iam-policy hexera-prod --flatten='bindings[].members' \
  --filter="bindings.members:serviceAccount:$DEPLOYER" --format='value(bindings.role)'
```

**Rollback.** Put back the project-wide grant:
`gcloud projects add-iam-policy-binding hexera-prod --member serviceAccount:$DEPLOYER --role roles/iam.serviceAccountUser --condition None`.

**Later, after B-03 clean-up:** remove the transition grant on the default compute account:

```bash
gcloud iam service-accounts remove-iam-policy-binding 688073002171-compute@developer.gserviceaccount.com \
  --project hexera-prod --member serviceAccount:$DEPLOYER --role roles/iam.serviceAccountUser
```

## The broad admin roles: what this change does not do

The other admin roles are each needed by a named deploy stage today (see the comments on
`DEPLOYER_ROLES` in `create-workload-identity.sh`). Removing one breaks the next release. What can
be narrowed safely, each as its own decision:

- **`roles/storage.hmacKeyAdmin`** is held in prod although the scripted prod roster does not
  include it. Prod's object-store key was minted by an owner. The deploy only *lists* keys, in the
  `storage` stage (`preflight.sh` asks for `storage.hmacKeys.list`). To narrow it, replace the role
  with a custom role holding `storage.hmacKeys.list,storage.hmacKeys.get`:

  ```bash
  gcloud iam roles create hexeraDeployHmacRead --project hexera-prod --title 'Hexera deploy - HMAC key read' \
    --permissions storage.hmacKeys.list,storage.hmacKeys.get --stage GA
  gcloud projects add-iam-policy-binding hexera-prod --member serviceAccount:$DEPLOYER \
    --role projects/hexera-prod/roles/hexeraDeployHmacRead --condition None
  gcloud projects remove-iam-policy-binding hexera-prod --member serviceAccount:$DEPLOYER \
    --role roles/storage.hmacKeyAdmin --condition None
  ```

  The `storage` stage's preflight would then report `storage.hmacKeys.create` as missing. That is
  correct only once the stage reuses the pinned key and never mints one. Check
  `create-object-storage.sh` for prod before you apply this.
- **`roles/cloudsql.admin`, `roles/redis.admin`, `roles/compute.networkAdmin`,
  `roles/servicenetworking.networksAdmin`, `roles/compute.loadBalancerAdmin`,
  `roles/serviceusage.serviceUsageAdmin`** are only used by the `data`, `edge` and API-enable
  stages, which change rarely. The structural fix is a second identity that holds them and is
  used only by an owner-approved infrastructure workflow. The everyday release deployer would then
  keep `run.admin`, `artifactregistry.writer`, `compute.instanceAdmin.v1`, `cloudscheduler.admin`,
  `storage.admin` (buckets only), `hexeraDeploySecrets` and per-identity actAs. That is a separate
  change to `deploy.yml`, which is not in this PR.
