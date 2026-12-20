//! The billing gateway (`adapters/stripe_billing/__init__.py`, contract `contracts/billing.py`) as
//! direct HTTPS calls to Stripe's REST API (ADR-004: no SDK). Each call sends what the Python SDK
//! (stripe 15.6.0, `StripeClient`) sends for the same method: the pinned `Stripe-Version`, a bearer
//! key, the form body `_api_encode` + `urlencode` write (brackets left literal), the adapter's
//! idempotency key on every write and the SDK's own random one on a write that names none. A
//! `StripeClient` built without `max_network_retries` does not retry, so neither does this.
//! `verify_event` is `stripe.Webhook.construct_event` (tolerance 300 s, every `v1` signature tried in
//! order, `hmac.compare_digest`'s refusal of non-ASCII text), followed by the parse the SDK does.

use std::sync::OnceLock;
use std::time::Duration;

use chrono::{DateTime, Utc};
use hmac::{Hmac, Mac};
use serde_json::{Map, Value, json};
use sha2::Sha256;

use crate::python_api::optional_env;

/// `settings/billing.py` `STRIPE_API_VERSION`.
pub const API_VERSION: &str = "2026-08-26.dahlia";
/// The meter's event name (`OVERAGE_EVENT_NAME`).
const OVERAGE_EVENT_NAME: &str = "mesh_job_credits";
/// `stripe.DEFAULT_API_BASE`.
const DEFAULT_API_BASE: &str = "https://api.stripe.com";
/// `Webhook.DEFAULT_TOLERANCE`.
const TOLERANCE_S: f64 = 300.0;
/// The SDK's requests client timeout.
const TIMEOUT: Duration = Duration::from_secs(80);

type Form = Vec<(String, String)>;

pub struct Gateway {
    api_key: String,
    webhook_secret: String,
    console: String,
    base: String,
}

/// `get_billing_gateway()`: runtime composition binds one exactly when `billing.enabled()`.
pub fn gateway() -> Option<Gateway> {
    if !super::billing_enabled() {
        return None;
    }
    let base = optional_env("STRIPE_API_BASE", "");
    let base = py_compat::strip(&base);
    Some(Gateway {
        api_key: optional_env("STRIPE_API_KEY", ""),
        webhook_secret: optional_env("STRIPE_WEBHOOK_SECRET", ""),
        console: optional_env("CONSOLE_BASE_URL", "http://localhost:3000")
            .trim_end_matches('/')
            .to_owned(),
        base: if base.is_empty() {
            DEFAULT_API_BASE.to_owned()
        } else {
            base.to_owned()
        },
    })
}

fn client() -> &'static reqwest::Client {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    CLIENT.get_or_init(|| {
        reqwest::Client::builder()
            .timeout(TIMEOUT)
            .build()
            .expect("an HTTP client")
    })
}

/// `urllib.parse.quote_plus` (UTF-8, nothing safe but the unreserved set; a space is `+`).
pub fn quote_plus(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                out.push(char::from(b));
            }
            b' ' => out.push('+'),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// `urlencode(list(_api_encode(params)))` with `%5B`/`%5D` turned back into brackets, as the
/// requestor does over the whole string.
fn encode(form: &Form) -> String {
    form.iter()
        .map(|(k, v)| format!("{}={}", quote_plus(k), quote_plus(v)))
        .collect::<Vec<_>>()
        .join("&")
        .replace("%5B", "[")
        .replace("%5D", "]")
}

fn pairs(items: &[(&str, &str)]) -> Form {
    items
        .iter()
        .map(|(k, v)| ((*k).to_owned(), (*v).to_owned()))
        .collect()
}

/// `_generate_idempotency_key`: 16 random bytes in uuid shape.
fn random_key() -> String {
    let mut b = [0u8; 16];
    if getrandom::fill(&mut b).is_err() {
        b = *uuid::Uuid::new_v4().as_bytes();
    }
    let h: String = b.iter().map(|x| format!("{x:02x}")).collect();
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    )
}

/// A header value as `http.client` writes it (latin-1); text it cannot encode, or a line break
/// (`requests` refuses it), is an error raised before anything is sent.
fn header_value(text: &str) -> Result<reqwest::header::HeaderValue, String> {
    let mut bytes = Vec::with_capacity(text.len());
    for c in text.chars() {
        let u = u32::from(c);
        if u > 0xff {
            return Err(format!(
                "UnicodeEncodeError: header value {text:?} is not latin-1"
            ));
        }
        bytes.push(u as u8);
    }
    reqwest::header::HeaderValue::from_bytes(&bytes)
        .map_err(|_| format!("InvalidHeader: header value {text:?}"))
}

/// Whether text in an idempotency key would leave Python (http.client takes any latin-1 control
/// character but a line break) yet not this client (an HTTP header value cannot hold one).
pub fn unsendable_in_header(text: &str) -> bool {
    text.chars()
        .any(|c| matches!(u32::from(c), 0x00..=0x08 | 0x0b | 0x0c | 0x0e..=0x1f | 0x7f))
}

/// `str(value)` for a scalar Stripe answered; an object or list there is not a shape Stripe
/// sends for these fields.
fn scalar_str(v: &Value) -> Result<String, String> {
    match v {
        Value::Array(_) | Value::Object(_) => {
            Err("an object where Stripe answers a scalar".to_owned())
        }
        _ => Ok(py_compat::to_str(v)),
    }
}

/// `str(obj.<key>)`: an absent attribute is the SDK object's AttributeError.
fn attr_str(obj: &Map<String, Value>, key: &str) -> Result<String, String> {
    obj.get(key)
        .ok_or_else(|| format!("AttributeError: {key}"))
        .and_then(scalar_str)
}

/// What Python's `int(text)` makes of a `str`.
pub enum IntText {
    Int(i128),
    /// ValueError.
    Invalid,
    /// Non-ASCII text (Python reads Unicode digits; not modelled here).
    Unmodelled,
}

/// `int(s)` for a `str`: surrounding whitespace, a sign, ASCII digits with single underscores
/// between them.
pub fn int_text(s: &str) -> IntText {
    let t = py_compat::strip(s);
    if !t.is_ascii() {
        return IntText::Unmodelled;
    }
    let (negative, digits) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    let ok = !digits.is_empty()
        && !digits.starts_with('_')
        && !digits.ends_with('_')
        && !digits.contains("__")
        && digits.bytes().all(|b| b.is_ascii_digit() || b == b'_');
    if !ok {
        return IntText::Invalid;
    }
    let clean: String = digits.chars().filter(|&c| c != '_').collect();
    match clean.parse::<i128>() {
        Ok(n) => IntText::Int(if negative { -n } else { n }),
        Err(_) => IntText::Unmodelled,
    }
}

/// `int(value)` for a JSON value Stripe answered (truthy: callers test `or 0` first).
fn int_of(v: &Value) -> Result<i64, String> {
    let n: i128 = match v {
        Value::Bool(b) => i128::from(*b),
        Value::Number(n) => match (n.as_i64(), n.as_u64(), n.as_f64()) {
            (Some(i), _, _) => i128::from(i),
            (None, Some(u), _) => i128::from(u),
            (_, _, Some(f)) if f.is_finite() => f.trunc() as i128,
            _ => return Err("int() of a non-finite float".to_owned()),
        },
        Value::String(s) => match int_text(s) {
            IntText::Int(n) => n,
            _ => return Err(format!("ValueError: invalid literal for int(): {s:?}")),
        },
        _ => return Err("TypeError: int() of a container".to_owned()),
    };
    i64::try_from(n).map_err(|_| "an amount past 64 bits".to_owned())
}

/// `datetime.fromtimestamp(seconds, tz=UTC)`: Python's datetime holds years 1 to 9999.
pub fn from_timestamp(seconds: i128) -> Result<DateTime<Utc>, String> {
    if !(-62_135_596_800..=253_402_300_799).contains(&seconds) {
        return Err("ValueError: timestamp out of range".to_owned());
    }
    DateTime::from_timestamp(seconds as i64, 0).ok_or_else(|| "timestamp out of range".to_owned())
}

/// `_invoice_of` then the route's `_invoice`: every field read with a default, as the adapter
/// reads a draft, a finalised or a voided invoice alike. A row that is not an object has none of
/// the attributes and reads as all defaults.
fn invoice_of(row: &Value) -> Result<Value, String> {
    let obj = row.as_object();
    // a converted StripeObject field is always truthy and `str()`s as its JSON; Stripe sends these
    // fields as scalars, and a field that is not one is refused here (an int field: Python's
    // TypeError too; a text field: Python would show the object)
    if let Some(o) = obj
        && [
            "id",
            "number",
            "status",
            "amount_due",
            "amount_paid",
            "currency",
            "created",
            "hosted_invoice_url",
        ]
        .iter()
        .any(|k| o.get(*k).is_some_and(|v| v.is_object() || v.is_array()))
    {
        return Err("an invoice field that is not a scalar".to_owned());
    }
    let get = |k: &str| obj.and_then(|o| o.get(k)).filter(|v| py_compat::truthy(v));
    let text = |k: &str| get(k).map_or(Ok(String::new()), scalar_str);
    let int = |k: &str| get(k).map_or(Ok(0), int_of);
    let created = match get("created") {
        None => Value::Null,
        Some(v) => Value::String(super::iso(from_timestamp(i128::from(int_of(v)?))?)),
    };
    Ok(json!({
        "id": text("id")?,
        "number": text("number")?,
        "status": text("status")?,
        "amount_due": int("amount_due")?,
        "amount_paid": int("amount_paid")?,
        "currency": text("currency")?,
        "created_at": created,
        "hosted_url": text("hosted_invoice_url")?,
    }))
}

/// The ways a webhook delivery can come out of `verify_event`.
pub enum Verified {
    /// The parsed event (a JSON object).
    Event(Map<String, Value>),
    /// `EventVerificationFailed`: the route's 400.
    Refused,
    /// A body or header whose reading this port does not model exactly: Python decides.
    Unmodelled,
}

/// The hex HMAC-SHA256; `None` when the key cannot start one (fails closed: nothing verifies).
fn hmac_hex(secret: &str, message: &[u8]) -> Option<String> {
    let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).ok()?;
    mac.update(message);
    Some(
        mac.finalize()
            .into_bytes()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect(),
    )
}

/// `hmac.compare_digest` on two ASCII strings.
fn same(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

/// An integer literal longer than 18 digits outside the strings of a JSON text: Python reads it
/// exactly, serde_json as a float.
fn has_long_integer(text: &[u8]) -> bool {
    let (mut i, mut in_string) = (0, false);
    while i < text.len() {
        let b = text[i];
        if in_string {
            match b {
                b'\\' => i += 1,
                b'"' => in_string = false,
                _ => {}
            }
            i += 1;
            continue;
        }
        if b == b'"' {
            in_string = true;
            i += 1;
            continue;
        }
        if b.is_ascii_digit() {
            let start = i;
            while i < text.len() && text[i].is_ascii_digit() {
                i += 1;
            }
            let fraction = i < text.len() && matches!(text[i], b'.' | b'e' | b'E');
            if !fraction && i - start > 18 {
                return true;
            }
            while i < text.len()
                && (text[i].is_ascii_alphanumeric() || matches!(text[i], b'.' | b'+' | b'-'))
            {
                i += 1;
            }
            continue;
        }
        i += 1;
    }
    false
}

/// Field names the SDK coerces while it builds the event's objects (`decimal_string` fields become
/// `Decimal`, `_inner_class_dicts` fields are iterated as mappings); a value that coercion would
/// refuse makes `construct_event` raise. Any such value is left to Python.
const DECIMAL_FIELDS: [&str; 12] = [
    "amount_decimal",
    "flat_amount_decimal",
    "fx_rate",
    "gross_amount_decimal",
    "local_amount_decimal",
    "metric_tons",
    "metric_tons_available",
    "national_amount_decimal",
    "percent_ownership",
    "quantity_decimal",
    "unit_amount_decimal",
    "unit_cost_decimal",
];
const DICT_FIELDS: [&str; 2] = ["currency_options", "automatic_transfer_rules_by_currency"];

/// A plain decimal literal `Decimal()` certainly accepts.
fn plain_decimal(s: &str) -> bool {
    let t = s.trim_matches(' ');
    let t = t.strip_prefix(['+', '-']).unwrap_or(t);
    let (mantissa, exponent) = match t.find(['e', 'E']) {
        Some(i) => (&t[..i], Some(&t[i + 1..])),
        None => (t, None),
    };
    let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let digits = |x: &str| x.bytes().all(|b| b.is_ascii_digit());
    let exponent_ok = exponent.is_none_or(|e| {
        let e = e.strip_prefix(['+', '-']).unwrap_or(e);
        !e.is_empty() && digits(e)
    });
    (!whole.is_empty() || !fraction.is_empty()) && digits(whole) && digits(fraction) && exponent_ok
}

fn coercion_hazard(v: &Value) -> bool {
    fn decimal_hazard(v: &Value) -> bool {
        match v {
            Value::String(s) => !plain_decimal(s),
            Value::Array(a) => a.iter().any(decimal_hazard),
            _ => false,
        }
    }
    match v {
        // a one-key `$` object: the py_compat helpers would read it as an encoded Python value
        // (`$path`, `$int`, ...), where Python sees a plain mapping
        Value::Object(m) if m.len() == 1 && m.keys().all(|k| k.starts_with('$')) => true,
        Value::Object(m) => m.iter().any(|(k, x)| {
            (DECIMAL_FIELDS.contains(&k.as_str()) && decimal_hazard(x))
                || (DICT_FIELDS.contains(&k.as_str()) && !x.is_object())
                || coercion_hazard(x)
        }),
        Value::Array(a) => a.iter().any(coercion_hazard),
        _ => false,
    }
}

impl Gateway {
    async fn call(
        &self,
        post: bool,
        path: &str,
        form: &Form,
        idempotency: Option<String>,
    ) -> Result<Map<String, Value>, String> {
        let mut url = format!("{}{}", self.base, path);
        let encoded = encode(form);
        let mut request = if post {
            client().post(&url)
        } else {
            if !form.is_empty() {
                url = format!("{url}?{encoded}");
            }
            client().get(&url)
        };
        request = request
            .header(
                reqwest::header::AUTHORIZATION,
                header_value(&format!("Bearer {}", self.api_key))?,
            )
            .header("Stripe-Version", API_VERSION)
            .header(reqwest::header::USER_AGENT, "Stripe/v1 hexera-rust");
        if post {
            let key = idempotency.unwrap_or_else(random_key);
            request = request
                .header("Idempotency-Key", header_value(&key)?)
                .header(
                    reqwest::header::CONTENT_TYPE,
                    "application/x-www-form-urlencoded",
                )
                .body(encoded);
        }
        let response = request
            .send()
            .await
            .map_err(|e| format!("APIConnectionError: {e}"))?;
        let status = response.status();
        let body = response
            .bytes()
            .await
            .map_err(|e| format!("APIConnectionError: {e}"))?;
        let parsed: Value = serde_json::from_slice(&body)
            .map_err(|_| format!("APIError: invalid response body (HTTP {status})"))?;
        if !status.is_success() {
            return Err(format!("Stripe answered {status} for {path}"));
        }
        match parsed {
            Value::Object(m) => Ok(m),
            _ => Err(format!("Stripe answered a non-object for {path}")),
        }
    }

    /// `ensure_customer`: idempotent on the organisation.
    pub async fn ensure_customer(
        &self,
        organization_id: &str,
        email: &str,
        name: &str,
    ) -> Result<String, String> {
        let form = pairs(&[
            ("email", email),
            ("name", name),
            ("metadata[organization_id]", organization_id),
        ]);
        let customer = self
            .call(
                true,
                "/v1/customers",
                &form,
                Some(format!("customer:{organization_id}")),
            )
            .await?;
        attr_str(&customer, "id")
    }

    /// `start_checkout`: a subscription-mode session, the metered price beside the flat one.
    pub async fn start_checkout(
        &self,
        customer_id: &str,
        price_id: &str,
        overage_price_id: &str,
        organization_id: &str,
        plan: &str,
    ) -> Result<String, String> {
        let mut form = pairs(&[
            ("mode", "subscription"),
            ("customer", customer_id),
            ("line_items[0][price]", price_id),
            ("line_items[0][quantity]", "1"),
        ]);
        if !overage_price_id.is_empty() {
            form.push(("line_items[1][price]".into(), overage_price_id.into()));
        }
        form.extend(pairs(&[
            (
                "success_url",
                &format!("{}/settings/billing?checkout=success", self.console),
            ),
            (
                "cancel_url",
                &format!("{}/settings/billing?checkout=cancelled", self.console),
            ),
            (
                "subscription_data[metadata][organization_id]",
                organization_id,
            ),
            ("subscription_data[metadata][plan]", plan),
            ("metadata[organization_id]", organization_id),
            ("metadata[plan]", plan),
        ]));
        let key = format!("checkout:{organization_id}:{plan}:{}", uuid::Uuid::new_v4());
        let session = self
            .call(true, "/v1/checkout/sessions", &form, Some(key))
            .await?;
        attr_str(&session, "url")
    }

    /// `start_credit_checkout`: a payment-mode session for one-off packs.
    pub async fn start_credit_checkout(
        &self,
        customer_id: &str,
        price_id: &str,
        organization_id: &str,
        quantity: i64,
        credits_per_pack: i64,
    ) -> Result<String, String> {
        let total = i128::from(quantity) * i128::from(credits_per_pack);
        let form = pairs(&[
            ("mode", "payment"),
            ("customer", customer_id),
            ("line_items[0][price]", price_id),
            ("line_items[0][quantity]", &quantity.to_string()),
            (
                "success_url",
                &format!("{}/settings/billing?checkout=success", self.console),
            ),
            (
                "cancel_url",
                &format!("{}/settings/billing?checkout=cancelled", self.console),
            ),
            ("metadata[organization_id]", organization_id),
            ("metadata[credit_pack]", "one_off"),
            ("metadata[credits_per_pack]", &credits_per_pack.to_string()),
            ("metadata[quantity]", &quantity.to_string()),
            ("metadata[total_credits]", &total.to_string()),
        ]);
        let key = format!(
            "credits-checkout:{organization_id}:{quantity}:{}",
            uuid::Uuid::new_v4()
        );
        let session = self
            .call(true, "/v1/checkout/sessions", &form, Some(key))
            .await?;
        attr_str(&session, "url")
    }

    /// `billing_portal`.
    pub async fn billing_portal(&self, customer_id: &str) -> Result<String, String> {
        let form = pairs(&[
            ("customer", customer_id),
            ("return_url", &format!("{}/settings/billing", self.console)),
        ]);
        let session = self
            .call(true, "/v1/billing_portal/sessions", &form, None)
            .await?;
        attr_str(&session, "url")
    }

    /// `plan_change_portal`: the hosted subscription-update flow.
    pub async fn plan_change_portal(
        &self,
        customer_id: &str,
        subscription_id: &str,
    ) -> Result<String, String> {
        let form = pairs(&[
            ("customer", customer_id),
            ("return_url", &format!("{}/settings/billing", self.console)),
            ("flow_data[type]", "subscription_update"),
            (
                "flow_data[subscription_update][subscription]",
                subscription_id,
            ),
            ("flow_data[after_completion][type]", "portal_homepage"),
        ]);
        let session = self
            .call(true, "/v1/billing_portal/sessions", &form, None)
            .await?;
        attr_str(&session, "url")
    }

    /// `report_usage`: one meter event, keyed by the ledger row.
    pub async fn report_usage(
        &self,
        customer_id: &str,
        quantity: i64,
        scope: &str,
    ) -> Result<(), String> {
        let form = pairs(&[
            ("event_name", OVERAGE_EVENT_NAME),
            ("payload[stripe_customer_id]", customer_id),
            ("payload[value]", &quantity.to_string()),
        ]);
        self.call(
            true,
            "/v1/billing/meter_events",
            &form,
            Some(format!("usage:{scope}")),
        )
        .await
        .map(|_| ())
    }

    /// `create_invoice`: the item, the invoice that includes it, then its finalisation; answered as
    /// the route's `_invoice`.
    pub async fn create_invoice(
        &self,
        customer_id: &str,
        amount: i64,
        currency: &str,
        description: &str,
        days_until_due: i64,
        scope: Option<String>,
    ) -> Result<Value, String> {
        let item_key = scope.unwrap_or_else(|| format!("{customer_id}:{amount}:{description}"));
        let item = pairs(&[
            ("customer", customer_id),
            ("amount", &amount.to_string()),
            ("currency", currency),
            ("description", description),
        ]);
        self.call(
            true,
            "/v1/invoiceitems",
            &item,
            Some(format!("invoiceitem:{item_key}")),
        )
        .await?;
        let invoice = pairs(&[
            ("customer", customer_id),
            ("collection_method", "send_invoice"),
            ("days_until_due", &days_until_due.to_string()),
            ("description", description),
            ("pending_invoice_items_behavior", "include"),
        ]);
        let drawn = self
            .call(
                true,
                "/v1/invoices",
                &invoice,
                Some(format!("invoice:{item_key}")),
            )
            .await?;
        // sanitize_id: quote_plus of the id, which must be a str
        let id = match drawn.get("id") {
            Some(Value::String(s)) => quote_plus(s),
            Some(_) => return Err("TypeError: quote_from_bytes() of a non-str id".to_owned()),
            None => return Err("AttributeError: id".to_owned()),
        };
        let finalized = self
            .call(
                true,
                &format!("/v1/invoices/{id}/finalize"),
                &Vec::new(),
                Some(format!("invoice-finalize:{item_key}")),
            )
            .await?;
        invoice_of(&Value::Object(finalized))
    }

    /// `list_invoices`, each answered as the route's `_invoice`.
    pub async fn list_invoices(&self, customer_id: &str, limit: i64) -> Result<Vec<Value>, String> {
        let form = pairs(&[("customer", customer_id), ("limit", &limit.to_string())]);
        let page = self.call(false, "/v1/invoices", &form, None).await?;
        // `for row in page.data`: a list's items, a mapping's keys, a str's characters
        let rows: Vec<Value> = match page.get("data") {
            None => return Err("AttributeError: data".to_owned()),
            Some(Value::Array(a)) => a.clone(),
            // a `{"object": "list"}` is a ListObject and iterates its own data; any other
            // StripeObject refuses iteration (SDK 15.6: TypeError)
            Some(Value::Object(m)) if m.get("object").and_then(Value::as_str) == Some("list") => {
                match m.get("data") {
                    Some(Value::Array(a)) => a.clone(),
                    _ => return Err("TypeError: a list object without a data list".to_owned()),
                }
            }
            Some(Value::Object(_)) => {
                return Err("TypeError: StripeObject is not iterable".to_owned());
            }
            Some(Value::String(s)) => s.chars().map(|c| Value::String(c.into())).collect(),
            Some(_) => return Err("TypeError: page.data is not iterable".to_owned()),
        };
        rows.iter().map(invoice_of).collect()
    }

    /// `verify_event`: `Webhook.construct_event(payload, signature, secret)`.
    pub fn verify_event(&self, payload: &[u8], signature: &str) -> Verified {
        let Ok(text) = std::str::from_utf8(payload) else {
            return Verified::Refused;
        };
        if signature.is_empty() || self.webhook_secret.is_empty() {
            return Verified::Refused;
        }
        if !signature.is_ascii() {
            return Verified::Unmodelled;
        }
        // _get_timestamp_and_signatures: every item split on its first two "="
        let items: Vec<Vec<&str>> = signature
            .split(',')
            .map(|i| i.splitn(3, '=').collect())
            .collect();
        let mut stamps = Vec::new();
        for item in items.iter().filter(|i| i[0] == "t") {
            match item.get(1) {
                Some(v) => stamps.push(*v),
                None => return Verified::Refused,
            }
        }
        let timestamp = match stamps.first().map(|t| int_text(t)) {
            Some(IntText::Int(n)) => n,
            Some(IntText::Unmodelled) => return Verified::Unmodelled,
            Some(IntText::Invalid) | None => return Verified::Refused,
        };
        let mut signatures = Vec::new();
        for item in items.iter().filter(|i| i[0] == "v1") {
            match item.get(1) {
                Some(v) => signatures.push(*v),
                None => return Verified::Refused,
            }
        }
        if signatures.is_empty() {
            return Verified::Refused;
        }
        let mut signed = format!("{timestamp}.").into_bytes();
        signed.extend_from_slice(payload);
        let Some(expected) = hmac_hex(&self.webhook_secret, &signed) else {
            return Verified::Refused;
        };
        if !signatures.iter().any(|s| same(&expected, s)) {
            return Verified::Refused;
        }
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64());
        if (timestamp as f64) < now - TOLERANCE_S {
            return Verified::Refused;
        }
        // json.loads, then build_v1_event
        if has_long_integer(text.as_bytes()) {
            return Verified::Unmodelled;
        }
        let Ok(parsed) = serde_json::from_str::<Value>(text) else {
            return Verified::Unmodelled;
        };
        let Value::Object(event) = parsed else {
            return Verified::Refused; // `values.get` on a non-mapping
        };
        if event.get("object") == Some(&Value::String("v2.core.event".into())) {
            return Verified::Refused;
        }
        if event.values().any(coercion_hazard) {
            return Verified::Unmodelled;
        }
        Verified::Event(event)
    }
}

#[cfg(test)]
mod tests {

    #[test]
    fn a_marker_shaped_object_from_stripe_is_left_to_python() {
        assert!(coercion_hazard(
            &serde_json::json!({"billing_reason": {"$path": "subscription_cycle"}})
        ));
        assert!(coercion_hazard(
            &serde_json::json!({"metadata": {"plan": {"$int": "team"}}})
        ));
        assert!(!coercion_hazard(
            &serde_json::json!({"metadata": {"plan": "team", "$note": 1}})
        ));
    }

    #[test]
    fn an_invoice_field_that_is_not_a_scalar_is_refused() {
        assert!(invoice_of(&serde_json::json!({"id": "in_1", "amount_due": {}})).is_err());
        assert!(invoice_of(&serde_json::json!({"id": "in_1", "amount_due": 5})).is_ok());
    }

    use super::*;

    #[test]
    fn form_encoding_matches_urlencode() {
        let form = pairs(&[
            ("name", "A [b] & c \u{fc}"),
            ("metadata[organization_id]", "o"),
        ]);
        assert_eq!(
            encode(&form),
            "name=A+[b]+%26+c+%C3%BC&metadata[organization_id]=o"
        );
    }

    #[test]
    fn python_int_text() {
        assert!(matches!(int_text(" +1_700 "), IntText::Int(1700)));
        assert!(matches!(int_text("1__0"), IntText::Invalid));
        assert!(matches!(int_text("_1"), IntText::Invalid));
        assert!(matches!(int_text("-0012"), IntText::Int(-12)));
        assert!(matches!(int_text("\u{661}"), IntText::Unmodelled));
    }

    #[test]
    fn long_integers_are_seen_outside_strings_only() {
        assert!(has_long_integer(br#"{"a": 1234567890123456789}"#));
        assert!(!has_long_integer(
            br#"{"a": "1234567890123456789", "b": 1.234567890123456789}"#
        ));
        assert!(!has_long_integer(br#"{"a": 123456789012345678}"#));
    }

    #[test]
    fn decimals() {
        assert!(plain_decimal("2900"));
        assert!(plain_decimal("-1.5e3"));
        assert!(plain_decimal(".5"));
        assert!(!plain_decimal("abc"));
        assert!(!plain_decimal("1_0"));
        assert!(!plain_decimal("."));
    }
}
