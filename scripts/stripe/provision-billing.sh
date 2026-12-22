#!/usr/bin/env bash
# Provision the Stripe catalogue that docs/deployment/billing.md §2 describes.
#
# Creates, in whichever Stripe account the key names:
#   * the `mesh_job_credits` meter (sum, mapped on `stripe_customer_id`)
#   * a Product per purchasable tier (starter, team), each with a flat monthly price, a flat annual
#     price and a metered per-credit overage price on that meter
#   * a one-time extra-credit pack Product with one price
#
# It is idempotent: every price carries a `lookup_key`, and a price that already exists is reused
# rather than duplicated. Re-running it after a partial failure finishes the job.
#
# It does NOT create the webhook endpoint, the restricted key or the portal configuration. Those
# name a live hostname and a permission set, so they stay in billing.md as operator steps.
#
# Usage:
#   STRIPE_KEY=rk_test_... ./scripts/stripe/provision-billing.sh
#   STRIPE_KEY=rk_live_... ./scripts/stripe/provision-billing.sh      # deliberately, once
#
# Prices are read from scripts/stripe/pricing.env so that changing a number is a one-line diff with
# the reasoning in docs/pricing/subscription-cost-analysis.md beside it.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=pricing.env
. "$here/pricing.env"

: "${STRIPE_KEY:?set STRIPE_KEY to a restricted key (rk_...) for the target account}"

# Set when any price was repriced, so the run can warn that the old ids are now archived.
REPRICED_ANY=""

api() { stripe "$@" --api-key "$STRIPE_KEY"; }

# EVERYTHING THE CLI PRINTS BEFORE THE FIRST `{` IS DROPPED. The Stripe CLI is not guaranteed to
# print JSON and nothing else: a plugin hint line was observed ahead of the body on a cold
# subcommand, and `json.load` on that dies with "Expecting value: line 1 column 1" - which reads
# like a Stripe failure and is not one. Slicing from the first brace makes every parse below
# indifferent to whatever preamble is in front of it.
json_only() { sed -n '/^[[{]/,$p'; }

# Cents as dollars. `bc` prints ".15" for 15 cents, with no leading zero, and these lines are what
# an operator reads to confirm a price change.
dollars() { printf '%d.%02d' "$(( $1 / 100 ))" "$(( $1 % 100 ))"; }

# A price's id by lookup key, blank when it does not exist yet. The lookup key is what makes this
# script safe to re-run: Stripe enforces it unique per account among active prices.
price_id_for() {
  api prices list --lookup-keys "$1" --limit 1 2>/dev/null | json_only \
    | python3 -c 'import json,sys; d=json.load(sys.stdin).get("data") or [{}]; print(d[0].get("id",""))' 2>/dev/null \
    || true
}

json_field() { json_only | python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1],""))' "$1"; }

# A price's CURRENT amount by lookup key, blank when there is no such price.
price_amount_for() {
  api prices list --lookup-keys "$1" --limit 1 2>/dev/null | json_only \
    | python3 -c 'import json,sys; d=json.load(sys.stdin).get("data") or [{}]; a=d[0].get("unit_amount"); print("" if a is None else a)' 2>/dev/null \
    || true
}

# ENSURE ONE PRICE AT ONE AMOUNT. $1 product, $2 lookup key, $3 amount in cents, then any extra
# `stripe prices create` arguments (the recurring shape).
#
# WHY THIS IS NOT JUST "CREATE IF ABSENT". A STRIPE PRICE IS IMMUTABLE: its `unit_amount` cannot be
# edited. So repricing is not an update, it is a new price plus `transfer_lookup_key`, which moves
# the key off the old price and onto the new one. Without this, a second run of the script against
# an account that already had prices found the key taken and silently kept the OLD amount - which
# is exactly what happened to shared dev, where Starter sat at the September placeholder of $49
# while this file said $149, and nothing anywhere reported a disagreement.
#
# EXISTING SUBSCRIPTIONS ARE NOT REPRICED, deliberately. They keep billing on the old price object,
# which is still there, merely archived and without the key. Customers are grandfathered until
# somebody migrates them on purpose; this script does not touch a live subscription.
ensure_price() {
  local product="$1" key="$2" want="$3"; shift 3
  local have
  have="$(price_amount_for "$key")"

  if [ "$have" = "$want" ]; then
    echo "    $key: already \$$(dollars "$want") - unchanged"
    return
  fi

  if [ -n "$have" ]; then
    local old_id
    old_id="$(price_id_for "$key")"
    echo "    $key: REPRICED \$$(dollars "$have") -> \$$(dollars "$want") (was $old_id)"
    REPRICED_ANY=1
    api prices create --product "$product" --currency usd --unit-amount "$want" \
      --lookup-key "$key" -d "transfer_lookup_key=true" "$@" >/dev/null
    # Archived only AFTER the key has moved, so a failure above leaves the old price still sellable
    # rather than leaving the tier with no price at all.
    api prices update "$old_id" --active=false >/dev/null
  else
    echo "    $key: created at \$$(dollars "$want")"
    api prices create --product "$product" --currency usd --unit-amount "$want" \
      --lookup-key "$key" "$@" >/dev/null
  fi
}

# ---------------------------------------------------------------- the meter
# The event name is fixed in code (adapters/stripe_billing.OVERAGE_EVENT_NAME). A wrong name does
# not fail anything: usage simply accumulates in a meter nobody bills on.
meter_id="$(
  api billing meters list --limit 100 2>/dev/null | json_only \
    | python3 -c '
import json,sys
data = json.load(sys.stdin).get("data") or []
print(next((m["id"] for m in data if m.get("event_name") == "mesh_job_credits"), ""))' 2>/dev/null || true
)"

if [ -z "$meter_id" ]; then
  echo "creating meter mesh_job_credits"
  meter_id="$(api billing meters create \
    --display-name "Mesh job credits" \
    --event-name mesh_job_credits \
    -d "default_aggregation[formula]=sum" \
    -d "customer_mapping[type]=by_id" \
    -d "customer_mapping[event_payload_key]=stripe_customer_id" \
    -d "value_settings[event_payload_key]=value" | json_field id)"
fi
[ -n "$meter_id" ] || { echo "could not create or find the meter; stopping" >&2; exit 1; }
echo "meter: $meter_id"

# ---------------------------------------------------------------- the tiers
# $1 tier slug, $2 display name, $3 description, $4 monthly cents, $5 annual cents,
# $6 overage cents per credit, $7 included credits
provision_tier() {
  local slug="$1" name="$2" desc="$3" monthly="$4" annual="$5" overage="$6" included="$7"
  local product flat_key annual_key over_key existing

  flat_key="hexera_${slug}_monthly"
  annual_key="hexera_${slug}_annual"
  over_key="hexera_${slug}_overage"

  existing="$(price_id_for "$flat_key")"
  if [ -n "$existing" ]; then
    product="$(api prices retrieve "$existing" | json_field product)"
    echo "tier $slug: reusing product $product"
  else
    product="$(api products create \
      --name "$name" \
      --description "$desc" \
      -d "tax_code=$PRODUCT_TAX_CODE" \
      -d "metadata[hexera_tier]=$slug" \
      -d "metadata[included_credits]=$included" | json_field id)"
    echo "tier $slug: created product $product"
  fi

  ensure_price "$product" "$flat_key" "$monthly" \
    -d "recurring[interval]=month" -d "metadata[hexera_tier]=$slug"
  # THE ANNUAL PRICE IS CREATED BUT NOTHING SELLS IT YET. settings/billing.py resolves only the
  # monthly and overage ids, so `price_for` cannot return this one and no checkout can reach it.
  # It is created now because the price list is the thing being decided in this change, and an
  # existing price is what a later annual-checkout change needs; selling it additionally wants an
  # env var in billing.py, a row in settings/inventory.py and a monthly/annual choice in the
  # console. Until then it sits inert in Stripe, which costs nothing.
  ensure_price "$product" "$annual_key" "$annual" \
    -d "recurring[interval]=year" -d "metadata[hexera_tier]=$slug"
  # The overage price is metered on the meter above and billed in arrears beside the flat fee. Its
  # unit is ONE CREDIT, which is what the meter sweep reports.
  ensure_price "$product" "$over_key" "$overage" \
    -d "recurring[interval]=month" \
    -d "recurring[usage_type]=metered" \
    -d "recurring[meter]=$meter_id" \
    -d "metadata[hexera_tier]=$slug"

  # `tr`, not `${slug^^}`: macOS ships bash 3.2, where the case-expansion form is a syntax error.
  local upper
  upper="$(printf '%s' "$slug" | tr '[:lower:]' '[:upper:]')"
  echo "  STRIPE_PRICE_${upper}=$(price_id_for "$flat_key")"
  echo "  STRIPE_PRICE_${upper}_ANNUAL=$(price_id_for "$annual_key")"
  echo "  STRIPE_PRICE_${upper}_OVERAGE=$(price_id_for "$over_key")"
}

provision_tier starter "Hexera Starter" \
  "Meshing and CAD repair for one engineer. ${STARTER_CREDITS} credits a month included." \
  "$STARTER_MONTHLY_CENTS" "$STARTER_ANNUAL_CENTS" "$STARTER_OVERAGE_CENTS" "$STARTER_CREDITS"

provision_tier team "Hexera Team" \
  "Meshing and CAD repair for a team, with higher concurrency. ${TEAM_CREDITS} credits a month included." \
  "$TEAM_MONTHLY_CENTS" "$TEAM_ANNUAL_CENTS" "$TEAM_OVERAGE_CENTS" "$TEAM_CREDITS"

# `enterprise` gets no price on purpose: it is invoiced from the admin console.

# ---------------------------------------------------------- the credit pack
pack_key="hexera_extra_credits"
pack_existing="$(price_id_for "$pack_key")"
if [ -n "$pack_existing" ]; then
  pack_product="$(api prices retrieve "$pack_existing" | json_field product)"
else
  pack_product="$(api products create \
    --name "Hexera extra credits" \
    --description "A one-time pack of ${EXTRA_CREDITS_AMOUNT} credits, granted when Checkout completes." \
    -d "tax_code=$PRODUCT_TAX_CODE" \
    -d "metadata[credits]=$EXTRA_CREDITS_AMOUNT" | json_field id)"
fi
# Set on every run, not only at creation: the pack product shipped without a tax code and a
# `payment`-mode checkout refuses it, so an account provisioned before this fix is cured by a rerun.
api products update "$pack_product" -d "tax_code=$PRODUCT_TAX_CODE" >/dev/null
ensure_price "$pack_product" "$pack_key" "$EXTRA_CREDITS_CENTS"
echo "  STRIPE_PRICE_EXTRA_CREDITS=$(price_id_for "$pack_key")"
echo "  EXTRA_CREDITS_AMOUNT=$EXTRA_CREDITS_AMOUNT"

echo
if [ -n "$REPRICED_ANY" ]; then
  echo "WARNING: prices changed, and the OLD price ids are archived."
  echo "  A deployment still binding an old id CANNOT START A NEW CHECKOUT until it is redeployed"
  echo "  with the ids above - Stripe refuses an archived price in a new Checkout Session. Existing"
  echo "  subscriptions keep billing on the old price and are unaffected."
  echo "  So: set the variables below FIRST, redeploy, and only then announce the new prices."
  echo
fi
echo "Done. Put the ids above in the environment's GitHub variables (billing.md §4), then deploy app=true."
echo "Still to do by hand (billing.md §2): the webhook endpoint, the restricted key and the customer portal."
