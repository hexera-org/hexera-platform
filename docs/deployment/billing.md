# Billing: turning Stripe on for an environment

How an environment starts charging, and what an operator does by hand that the deploy cannot. Billing
is **opt-in per environment**. If the Stripe credentials are empty, that environment does not
charge: the API answers its billing routes `503`, the console's Billing page says plans are not on
sale, and the deploy skips the meter sweep and says why. Empty price ids leave only that tier or
add-on unsold in that deployment.

Design and model: #47 (hybrid tiers, overage metered in arrears), the credit gate (a signup grant is a
budget, not a free tier) and overage-only metering (0008).

---

## 1. What charges, and when

| Event | Ledger | Stripe |
|---|---|---|
| Signup | `grant` of `SIGNUP_GRANT_CREDITS` | nothing |
| A period is paid (`invoice.paid`, `subscription_create`/`subscription_cycle`) | `grant` of the tier's `included_credits` | the flat recurring price |
| A job **succeeds** | `debit` of `JOB_BASE_CREDITS + minutes × CREDITS_PER_MESH_MINUTE` | nothing yet |
| …and the balance did not cover all of it, **for a paying tenant** | the uncovered part is recorded as the debit's `overage` and paid back as a `refund` | the meter sweep reports that `overage` to the meter within ~15 minutes |
| A job fails | nothing | nothing |

A tenant **without** a paid plan never accrues overage. Its balance can go slightly negative, which
is the last run's minutes, and the credit gate then refuses its next run until it buys a plan.

## 2. In Stripe, once per Stripe account (sandbox and live separately)

1. **A meter** with event name **`mesh_job_credits`**, aggregation **sum**, customer mapping on
   `stripe_customer_id`. The name is fixed in code (`adapters/stripe_billing.OVERAGE_EVENT_NAME`).
   If the name is wrong nothing fails: usage just goes into a meter nobody bills on.
2. **Per purchasable tier (`starter`, `team`)** a Product with two Prices:
   - a **recurring monthly** flat price → `STRIPE_PRICE_<TIER>`
   - a **metered** usage price on the meter above, per credit → `STRIPE_PRICE_<TIER>_OVERAGE`
   `enterprise` gets no price. It is invoiced from the admin console.
3. **A one-time extra-credit Product** with one Price → `STRIPE_PRICE_EXTRA_CREDITS`. One purchased
   pack grants `EXTRA_CREDITS_AMOUNT` credits after Checkout completes.
4. **A webhook endpoint** at `https://<api-host>/api/v1/webhooks/stripe`, sending exactly:
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
   `customer.subscription.created`, `customer.subscription.updated`,
   `customer.subscription.deleted`, `invoice.paid`, `invoice.payment_failed`. Its signing secret
   is the `whsec_…` value below.
5. **A restricted key** (`rk_…`) with write access to Customers, Subscriptions, Checkout Sessions,
   Invoices, Invoice Items, Billing Portal and Meter Events. Never use a secret key (`sk_…`): it can
   also move money out.
6. **Customer portal** enabled with cancellation (at period end), payment method updates, invoice
   history and customer details, and subscription updates for the starter/team flat prices. Tier
   changes go through the console's **Switch to …** button (`POST /billing/plan`), which opens a
   Stripe-hosted portal flow for the existing subscription. The API refuses a second plan checkout.

## 3. In Secret Manager, per GCP project

Put a value in each container **before** naming it to the deploy. A reference to a container with no
version produces a revision that never becomes ready.

```bash
printf '%s' 'rk_live_…'  | gcloud secrets versions add stripe-api-key        --project <project> --data-file=-
printf '%s' 'whsec_…'    | gcloud secrets versions add stripe-webhook-secret --project <project> --data-file=-
openssl rand -hex 32 | tr -d '\n' | gcloud secrets versions add admin-api-key --project <project> --data-file=-
```

`create-secrets.sh` creates the three containers. `admin-api-key` is the admin console's
cross-tenant billing credential, and nothing else presents it.

## 4. In GitHub, per environment (Settings → Environments → `dev` / `prod` → Variables)

| Variable | Value |
|---|---|
| `STRIPE_API_KEY_SECRET` | `stripe-api-key` |
| `STRIPE_WEBHOOK_SECRET_SECRET` | `stripe-webhook-secret` |
| `ADMIN_API_KEY_SECRET` | `admin-api-key` |
| `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_STARTER_OVERAGE`, `STRIPE_PRICE_TEAM`, `STRIPE_PRICE_TEAM_OVERAGE`, `STRIPE_PRICE_EXTRA_CREDITS` | the `price_…` ids from §2 |
| `EXTRA_CREDITS_AMOUNT` | credits granted by one extra-credit pack |
| `CONSOLE_BASE_URL` | the console's public origin, e.g. `https://console.hexera.ai`. Optional when the environment has a `CONSOLE_DOMAIN`, which it defaults to. Required otherwise, and the API stage refuses rather than send a paying customer back to `localhost` |

These are container **names** and price ids. No value here is a secret. They apply to **shared dev
and to production only**. A personal environment (`-f slug=…`) runs in the same `dev` GitHub
environment but ignores them, because its webhook, console and secrets are not the ones these
values name. Then deploy `app=true`.
The API stage binds the credentials and price ids, and the new **Meter sweep** stage provisions
`<deployment>-meter-sweep`, a Cloud Run job on the application image running as the API's identity
every 15 minutes.

## 5. Proving it works

```bash
# the catalogue as the deployment sees it: billing_enabled true, starter/team purchasable
curl -s https://<api-host>/api/v1/billing/plans -H "x-api-key: …"
# the sweep ran, and what it did
gcloud run jobs executions list --job <deployment>-meter-sweep --region us-central1 --project <project>
gcloud logging read 'resource.labels.job_name="<deployment>-meter-sweep"' --limit 20 --freshness 1h
```

End to end, in a Stripe **sandbox**:
1. Buy Starter from `/settings/billing` with card `4242 4242 4242 4242`.
2. Check that the page returns with the success banner and, within a minute, shows Starter and a
   balance raised by the allowance.
3. Run meshes past the allowance.
4. Check that the job's next execution logs `reported > 0` and that the customer's upcoming invoice
   in Stripe shows the overage.

## 6. Turning it off

Clear `STRIPE_API_KEY_SECRET` in the environment's variables and redeploy `app=true`. The API stage
drops the Stripe bindings and price ids without needing `API_ENV_PRUNE`, and the billing routes
return `503`. The sweep stage **pauses** the existing schedule rather than deleting the job, so
turning billing back on resumes it. Existing subscriptions keep billing in Stripe until they are
cancelled there.

---

## 7. Changing a price in an environment that is already selling

Run `scripts/stripe/provision-billing.sh` with `STRIPE_KEY` set to that account's restricted key.
The numbers it writes live in `scripts/stripe/pricing.env`, and the reasoning behind them in
[the cost analysis](../pricing/subscription-cost-analysis.md).

**A Stripe price is immutable.** `unit_amount` cannot be edited, so the script reprices by creating
a new price with `transfer_lookup_key=true` and archiving the old one. That has one consequence
worth planning around:

> An **archived price cannot start a new Checkout Session**. Between the moment the script runs and
> the moment the environment is redeployed with the new ids, **new subscriptions fail** while the
> deployment still names the archived price. **Existing subscriptions are unaffected** - they keep
> billing against the old price object, which survives archived and keyless.

So the order is: run the script, set the variables it prints, **redeploy**, then announce. The
script prints this warning itself whenever it repriced anything.

If an environment is caught mid-way and needs to keep selling at the old price until a redeploy is
possible, reactivate the old prices - they are archived, not deleted:

```bash
stripe prices update <old_price_id> --api-key "$STRIPE_KEY" --active=true
```

Never archive a price an **active subscription** still references without checking
`stripe subscriptions list` first.

## 8. A free account, for internal testing

A 100% off coupon on the subscription, not a bypass: the subscription is real, Stripe marks the $0
invoice **paid**, `invoice.paid` fires, and the period's allowance is granted. So this exercises the
whole path rather than stepping around it, which is the point of a test account.

```bash
coupon=$(stripe coupons create --api-key "$STRIPE_KEY" \
  --percent-off 100 --duration forever --name "Hexera internal testing (100% off)" \
  -d "metadata[purpose]=internal_test_account" | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')

# ON THE SUBSCRIPTION. `discounts[0][coupon]`, NOT `coupon`: a subscription on
# `billing_mode.type=flexible` rejects the older parameter outright.
stripe post /v1/subscriptions/<sub_id> --api-key "$STRIPE_KEY" -d "discounts[0][coupon]=$coupon"
```

The discount covers the metered overage item too, so an overage month also invoices $0.

Confirm it took by reading the coupon rather than the subscription - expanding `discounts.coupon` on
a subscription comes back empty on the pinned API version:

```bash
stripe get /v1/coupons/$coupon --api-key "$STRIPE_KEY"   # percent_off 100, valid, times_redeemed 1
```

**Without Stripe at all** - which is the only option in a personal environment, where the deploy
forces every Stripe and admin variable empty - the operator endpoints do the same job and charge
nothing, because no subscription exists:

```bash
curl -X POST "$API/api/v1/admin/ops/organizations/<org_id>/manual-plan" \
  -H "X-Admin-Key: $ADMIN_API_KEY" -H 'content-type: application/json' \
  -d '{"plan":"team"}'
curl -X POST "$API/api/v1/admin/ops/organizations/<org_id>/credit-grants" \
  -H "X-Admin-Key: $ADMIN_API_KEY" -H 'content-type: application/json' \
  -d '{"amount":4500,"operation_id":"'"$(uuidgen)"'","reason":"internal testing"}'
```

`manual-plan` **refuses while a provider subscription is live**, so cancel the Stripe subscription
first or use the coupon route instead. A manual plan grants no allowance by itself: nothing invoices,
so nothing triggers the grant, which is what the credit grant beside it is for.
