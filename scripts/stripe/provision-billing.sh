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

api() { stripe "$@" --api-key "$STRIPE_KEY"; }

# A price's id by lookup key, blank when it does not exist yet. The lookup key is what makes this
# script safe to re-run: Stripe enforces it unique per account among active prices.
price_id_for() {
  api prices list --lookup-keys "$1" --limit 1 2>/dev/null \
    | python3 -c 'import json,sys; d=json.load(sys.stdin).get("data") or [{}]; print(d[0].get("id",""))' 2>/dev/null \
    || true
}

json_field() { python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1],""))' "$1"; }

# ---------------------------------------------------------------- the meter
# The event name is fixed in code (adapters/stripe_billing.OVERAGE_EVENT_NAME). A wrong name does
# not fail anything: usage simply accumulates in a meter nobody bills on.
meter_id="$(
  api billing meters list --limit 100 2>/dev/null \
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
      -d "metadata[hexera_tier]=$slug" \
      -d "metadata[included_credits]=$included" | json_field id)"
    echo "tier $slug: created product $product"
  fi

  if [ -z "$(price_id_for "$flat_key")" ]; then
    api prices create --product "$product" --currency usd \
      --unit-amount "$monthly" -d "recurring[interval]=month" \
      --lookup-key "$flat_key" -d "metadata[hexera_tier]=$slug" >/dev/null
  fi
  # THE ANNUAL PRICE IS CREATED BUT NOTHING SELLS IT YET. settings/billing.py resolves only the
  # monthly and overage ids, so `price_for` cannot return this one and no checkout can reach it.
  # It is created now because the price list is the thing being decided in this change, and an
  # existing price is what a later annual-checkout change needs; selling it additionally wants an
  # env var in billing.py, a row in settings/inventory.py and a monthly/annual choice in the
  # console. Until then it sits inert in Stripe, which costs nothing.
  if [ -z "$(price_id_for "$annual_key")" ]; then
    api prices create --product "$product" --currency usd \
      --unit-amount "$annual" -d "recurring[interval]=year" \
      --lookup-key "$annual_key" -d "metadata[hexera_tier]=$slug" >/dev/null
  fi
  # The overage price is metered on the meter above and billed in arrears beside the flat fee. Its
  # unit is ONE CREDIT, which is what the meter sweep reports.
  if [ -z "$(price_id_for "$over_key")" ]; then
    api prices create --product "$product" --currency usd \
      --unit-amount "$overage" \
      -d "recurring[interval]=month" \
      -d "recurring[usage_type]=metered" \
      -d "recurring[meter]=$meter_id" \
      --lookup-key "$over_key" -d "metadata[hexera_tier]=$slug" >/dev/null
  fi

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
if [ -z "$(price_id_for "$pack_key")" ]; then
  pack_product="$(api products create \
    --name "Hexera extra credits" \
    --description "A one-time pack of ${EXTRA_CREDITS_AMOUNT} credits, granted when Checkout completes." \
    -d "metadata[credits]=$EXTRA_CREDITS_AMOUNT" | json_field id)"
  api prices create --product "$pack_product" --currency usd \
    --unit-amount "$EXTRA_CREDITS_CENTS" --lookup-key "$pack_key" >/dev/null
fi
echo "  STRIPE_PRICE_EXTRA_CREDITS=$(price_id_for "$pack_key")"
echo "  EXTRA_CREDITS_AMOUNT=$EXTRA_CREDITS_AMOUNT"

echo
echo "Done. Put the ids above in the environment's GitHub variables (billing.md §4), then deploy app=true."
echo "Still to do by hand (billing.md §2): the webhook endpoint, the restricted key and the customer portal."
