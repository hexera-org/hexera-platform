# What a credit costs us, and what the tiers therefore cost

Why `scripts/stripe/pricing.env` holds the numbers it holds. Written 2026-12-21 against us-central1
on-demand rates. The mechanics of turning billing on live in
[billing.md](../deployment/billing.md); this file is only about the numbers.

---

## 1. What a credit is

From `settings/policy.py`, a successful job debits

```
JOB_BASE_CREDITS (10)  +  minutes × CREDITS_PER_MESH_MINUTE (1)
```

So **one credit is about one mesh-minute**, with ten credits of fixed charge per job covering the
things that happen whether the mesh takes one minute or ninety: the VM starting, the image pull, the
upload, the geometry read, the planner's model calls and the object store.

A failed job debits nothing, so every cost below is spread over successful jobs only.

## 2. What a mesh-minute costs

The ladder in `contracts/mesh_machine.py`, at us-central1 on-demand rates. N2 highmem prices
linearly from $0.131/hr per 2 vCPU + 16 GB; `c2d-standard-32` is Google's published
$1.452768/hr.

| Machine | Memory | Cores | $/hour | $/mesh-minute |
|---|---|---|---|---|
| `n2-highmem-8` | 64 GB | 8 | 0.524 | **0.0087** |
| `n2-highmem-16` | 128 GB | 16 | 1.048 | **0.0175** |
| `n2-highmem-32` | 256 GB | 32 | 2.096 | **0.0349** |
| `n2-highmem-64` | 512 GB | 64 | 4.192 | **0.0699** |
| `c2d-standard-32` (RUN-10 speed machine) | 128 GB | 32 | 1.4528 | **0.0242** |

A mesh that fits the Cloud Run job never reaches that ladder. cost-estimate.md prices the job at
8 vCPU / 16 GiB, billed only while running, and its own table — 1,000 runs of 10 minutes for about
$80 — works out at roughly **$0.008 a mesh-minute**, the cheapest rung there is. The ladder is for
the meshes that do not fit, which is the minority of jobs and the majority of compute.

The idle floor is NOT in any of these. cost-estimate.md puts a steady-state production
environment at **$205-260 a month** before a single mesh runs — Cloud SQL, Redis, the warm worker
floor, the API's minimum instance and Cloud NAT. That floor is spread over all tenants, not charged
per job, and it is why the first two Starter subscriptions pay for the lights rather than for
themselves. It also sets a real signup target: **two Starter customers, or one Team customer, clears
the floor.**

These are on-demand and carry no committed-use discount. Any CUD we take later is margin we did not
price in, which is the direction to be wrong in.

## 3. Three jobs, costed end to end

**An ordinary mesh.** Twelve mesh-minutes. A mesh this size does **not** reach the VM ladder at all:
per [cost-estimate.md](../deployment/cost-estimate.md) it runs as a Cloud Run Job at 8 vCPU / 16 GiB,
billed only while running, which that document costs at roughly **$0.008 a minute** — cheaper than
the smallest VM rung and with no boot to pay for.

| | |
|---|---|
| compute, 12 min on Cloud Run | $0.10 |
| planner and chat model calls | $0.15 |
| Cloud SQL, object store, API and sweep share | $0.05 |
| **total** | **$0.30** |
| debited | 10 + 12 = 22 credits |
| **cost per credit** | **$0.014** |

**A big FEA mesh.** The cast knuckle in `application/plan_cost.py`: ten million elements, 96 minutes,
on the 256 GB rung.

| | |
|---|---|
| compute, 96 min | $3.35 |
| fixed overheads and model calls | $0.30 |
| **total** | **$3.65** |
| debited | 10 + 96 = 106 credits |
| **cost per credit** | **$0.034** |

**A CAD repair with the verifier.** AGENTS.md §CRS-4 sets a per-file model budget of **$2 to $5**,
shared by the search and the verifier. Say $3.50 of model on a repair whose geometry work takes 20
minutes on the `n2-highmem-16` rung.

| | |
|---|---|
| compute, 20 min | $0.35 |
| model, per the CRS budget | $3.50 |
| **total** | **$3.85** |
| debited | 10 + 20 = 30 credits |
| **cost per credit** | **$0.128** |

## 4. The finding this forces

**Cost per credit spans 6× — $0.021 to $0.128 — and the credit formula cannot see the difference.**
`JOB_BASE_CREDITS` is a flat ten whether the job spent $0.15 of model or $3.50 of it, because the
expensive part of a CRS repair is tokens, not minutes, and only minutes are metered.

Two honest ways out, neither taken in this change:

1. **A repair surcharge** — debit the CRS model spend as credits, so a repair that burns its $5
   budget debits roughly fifty credits rather than ten. This is the correct fix and it is a change
   to `policy.py` and `credit_service.py`, not to a price.
2. **Price every credit at the worst case** — about $0.13 — which triples what an ordinary mesh
   customer pays so that repair customers do not lose money.

Until (1) exists, the prices below take a third route: **set the included allowances so that even an
all-repair month stays close to breakeven, while an ordinary meshing month keeps an 80%+ margin.**
That is why the allowances below are smaller than the ones `plans.py` shipped with.

## 5. What Navier AI charges

Read from navier.ai on 2026-12-21.

| | Navier (Prism) |
|---|---|
| Subscription | **$500 per seat per month** |
| Free tier | yes, "free to get started"; contents and limits unpublished |
| Compute | **extra**, billed by the machine from start to shutdown, at the rate Prism quotes before launch; no public per-hour rate |
| Spend control | a budget approved per task, plus a spend cap |
| Machines | 16–192 CPU cores, or up to eight H200 GPUs |
| Annual price | none published |
| Enterprise | no tier; "engagements", typically 3 months, scoped and priced per project |

The shape matters more than the number. **Navier's $500 buys the tool; the simulation is extra and
unpriced in public.** A Navier customer cannot know their monthly bill before they run.

## 6. The prices, and why they undercut

| | Free | **Starter** | **Team** | Enterprise |
|---|---|---|---|---|
| Monthly | $0 | **$149** | **$399** | invoiced |
| Annual | — | $1,490 | $3,990 | invoiced |
| Credits included | 100 at signup, once | 1,500 / month | 4,500 / month | 100,000 / month |
| Overage per credit | n/a — the gate refuses | $0.15 | $0.12 | contract |
| Concurrent jobs | 1 | 3 | 10 | 50 |

Against Navier:

- **Starter undercuts a single Navier seat by 70%** ($149 against $500) and includes about 1,500
  mesh-minutes. Navier's $500 includes none.
- **Team undercuts a single Navier seat by 20%** at $399, covers ten concurrent jobs rather than one
  person, and includes about 4,500 mesh-minutes.
- **The bill is knowable in advance.** A flat tier with a published per-credit overage is a number a
  customer can budget; "the rate Prism shows before launch" is not.
- **An annual price exists**, at twelve months for ten. Navier publishes none, so this is
  uncontested. It is **created in Stripe but not yet purchasable**: `settings/billing.py` resolves
  only the monthly and overage ids, so no checkout can reach it. Selling it wants an env var there,
  a row in `settings/inventory.py` and a monthly/annual choice in the console — a separate change.
- **The free tier is concrete** — 100 credits, no card — against an unquantified "free to get
  started".

Margins that produces, per §3:

| | revenue per included credit | ordinary mesh ($0.014) | big FEA ($0.034) | all-repair ($0.128) |
|---|---|---|---|---|
| Starter | $0.099 | 86% | 66% | −29% |
| Team | $0.089 | 84% | 62% | −44% |

Those are gross margins on mesh execution only; the $205-260 monthly floor from §2 sits underneath
all of them and is cleared by the second Starter or the first Team subscription.

The right-hand column is the bet: a tenant whose entire allowance goes to CRS repairs loses us money
until the surcharge in §4.1 lands. It is bounded — the allowance caps the loss at roughly $45 on
Starter and $175 on Team per month, and overage past the allowance is priced above worst-case cost
($0.15 and $0.12 against $0.128), so the loss cannot grow with usage. The unbounded version of this
mistake would be an unmetered tier, which is what we are not shipping.

## 7. The credit ladder

Cheapest to dearest, so that a subscription beats a pack and a pack beats an overage:

| | $/credit |
|---|---|
| included in Team | 0.089 |
| included in Starter | 0.099 |
| prepaid pack, 1,000 for $110 | 0.110 |
| Team overage | 0.120 |
| Starter overage | 0.150 |

The pack sits below both overage rates on purpose: a tenant who can see an overage coming should be
able to prepay out of it.

## 8. What to revisit

- **The $0.15 model-call estimate per ordinary job** is the softest number here. It is not measured;
  it is a guess at the planner's and chat's token spend. Measure it before the next price change.
- **The 12-minute median job** comes from the knuckle notes, not from production telemetry. Once the
  meter has a month of real data, recompute §3 from it.
- **No committed-use discount is priced in.** Taking one on the `n2-highmem` ladder moves every
  margin in §6 up.
