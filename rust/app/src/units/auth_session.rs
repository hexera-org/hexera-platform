//! `POST /auth/session` (`api/auth.py` `create_session`): the console's Identity Platform token
//! turned into the account it names, provisioning one the first time
//! (`application/account_service.resolve_or_provision`, with the signup grant of
//! `credit_service.grant_signup_credits` and `signup_claims`), in the one transaction `get_db` holds,
//! and the audit lines after its commit.
//!
//! Decided before anything is counted or written, and handed to Python: a body or header this port
//! does not read exactly, a token `firebase_token::verify` leaves to Python, a certificate set it
//! could not fetch (Python fetches for itself, and answers its 500 on an outage), and claims whose
//! case folding or storage this port does not reproduce (a uid or address beyond ASCII, a NUL).

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, SubsecRound, Utc};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::{PgConnection, Row};
use uuid::Uuid;

use super::firebase_token::{self, Verdict, Verified};
use crate::python_api::{self, int_env, optional_env};

const ROUTE: &str = "POST /auth/session";
/// `api/auth.py` `REFUSAL`: one answer for every refused token.
const REFUSAL: &str = "Invalid or expired sign-in token";
const GATE: &str = "Invalid or missing X-API-Key header";
const CLOSED: &str = "This deployment is not accepting new accounts";
/// `credit_service.SIGNUP_REASON`.
const SIGNUP_REASON: &str = "signup grant";
/// `credit_service._SIGNUP_GRANT_NAMESPACE`.
const SIGNUP_GRANT_NAMESPACE: Uuid = Uuid::from_u128(0x6f1d7c62_2b7e_4f53_9d0c_6a3b1f0e9a41);
/// `signup_claims._DIGEST_CONTEXT`.
const DIGEST_CONTEXT: &[u8] = b"hexera-signup-grant-claim:v1:";
/// `settings/inventory.py` `DEFAULT_WITHHELD_DOMAINS`.
// recorded-literal: the catalogue's default disposable-inbox domains
const DEFAULT_WITHHELD_DOMAINS: &str = "mailinator.com,guerrillamail.com,guerrillamail.net,sharklasers.com,10minutemail.com,temp-mail.org,tempmail.com,yopmail.com,trashmail.com,getnada.com,dispostable.com,maildrop.cc,mailnesia.com,throwawaymail.com,fakeinbox.com,mintemail.com,emailondeck.com,tempr.email,moakt.com";

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => crate::original::proxy(State(o), req).await,
        None => python_api::json(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

fn refused(status: StatusCode, detail: &str) -> Response {
    python_api::json_dumps(status, &json!({ "detail": detail }))
}

/// The settings the route reads, as Python parses them at import.
struct Settings {
    mesh_api_key: String,
    project_id: String,
    signup_enabled: bool,
    grant: i64,
    withheld: String,
}

/// `None` where this port does not read a setting as Python does (Python answers then).
fn settings() -> Option<Settings> {
    let withheld = optional_env("SIGNUP_GRANT_WITHHELD_DOMAINS", DEFAULT_WITHHELD_DOMAINS);
    let signup = optional_env("CONSOLE_SIGNUP_ENABLED", "true");
    Some(Settings {
        mesh_api_key: optional_env("MESH_API_KEY", ""),
        project_id: optional_env("FIREBASE_PROJECT_ID", ""),
        // `.lower() == "true"`: no letter of "true" is the lower case of anything but its ASCII capital
        signup_enabled: signup.eq_ignore_ascii_case("true"),
        grant: int_env("SIGNUP_GRANT_CREDITS", "100").ok()?,
        withheld: withheld.is_ascii().then_some(withheld)?,
    })
}

pub async fn handle(req: Request) -> Response {
    let Some(spec) = crate::validation::spec(ROUTE) else {
        return to_python(req).await;
    };
    let (req, checked) = match crate::validation::check_request(req, spec, &HashMap::new()).await {
        Ok(got) => got,
        Err(answer) => return answer,
    };
    // FastAPI reads the body and headers before the endpoint runs: its 422 comes first
    let v = match checked {
        crate::validation::Checked::Valid(v) => v,
        crate::validation::Checked::Refused(r) => {
            return crate::validation::refused_counted(req, r.items).await;
        }
        crate::validation::Checked::Python => return to_python(req).await,
    };
    let Some(s) = settings() else {
        return to_python(req).await;
    };
    let id_token = v.str("id_token").unwrap_or_default().to_owned();
    let organization_name = v.str("organization_name").unwrap_or_default().to_owned();
    // THE INTERNAL GATE
    let mut gate_refused = false;
    if !s.mesh_api_key.is_empty() {
        let mut sent = req.headers().get_all("x-api-key").iter();
        let (first, second) = (sent.next(), sent.next());
        if second.is_some() {
            return to_python(req).await;
        }
        match first.map(|k| k.as_bytes()) {
            None | Some([]) => gate_refused = true,
            // BYTES, not str (pen test C-08): the UTF-8 of the header's latin-1 reading against the setting's
            // (`auth::secrets_equal`), so a header beyond ASCII is a wrong key, never Python's 500
            Some(k) => {
                let presented: String = k.iter().map(|&b| char::from(b)).collect();
                gate_refused = !crate::auth::secrets_equal(&presented, &s.mesh_api_key);
            }
        }
    }
    let verdict = if gate_refused {
        None
    } else if py_compat::strip(&id_token).is_empty() || s.project_id.is_empty() {
        Some(Verdict::Refuse)
    } else {
        // fetched OUTSIDE the token's own checks, as the adapter does: a cold cache fetches even for
        // a malformed token, and an outage is Python's to answer
        let Ok(certs) = firebase_token::google_certs().await else {
            return to_python(req).await;
        };
        let now = chrono::Utc::now().timestamp();
        Some(firebase_token::verify(
            &id_token,
            &s.project_id,
            &certs,
            now,
        ))
    };
    match &verdict {
        Some(Verdict::Python) => return to_python(req).await,
        Some(Verdict::Accept(t)) if !stored_as_sent(t, &organization_name) => {
            return to_python(req).await;
        }
        _ => {}
    }
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let token = match verdict {
        None => return refused(StatusCode::UNAUTHORIZED, GATE),
        Some(Verdict::Accept(t)) => t,
        Some(_) => {
            refused_audit("invalid_token");
            return refused(StatusCode::UNAUTHORIZED, REFUSAL);
        }
    };
    match resolve_or_provision(&s, &token, &organization_name).await {
        Ok(account) => {
            crate::audit::record_with(
                "auth.session",
                &account.user_id,
                &account.organization_id,
                "",
                &json!({ "verified": account.email_verified, "provisioned": account.provisioned }),
            );
            for event in &account.events {
                crate::audit::record_outcome(
                    event.action,
                    event.outcome,
                    &event.actor,
                    &event.organization_id,
                    "",
                    &event.detail,
                );
            }
            python_api::json(
                StatusCode::OK,
                &json!({
                    "user_id": account.user_id,
                    "owner_id": token.email,
                    "organization_id": account.organization_id,
                    "email_verified": token.email_verified,
                    "name": account.name,
                }),
            )
        }
        Err(Stop::LinkRefused) => {
            refused_audit("link_refused");
            refused(StatusCode::UNAUTHORIZED, REFUSAL)
        }
        Err(Stop::SignupDisabled) => {
            refused_audit("signup_disabled");
            refused(StatusCode::FORBIDDEN, CLOSED)
        }
        Err(Stop::Db(e)) => python_api::server_error(ROUTE, e),
    }
}

fn refused_audit(cause: &str) {
    crate::audit::record_outcome(
        "auth.session",
        "refused",
        "",
        "",
        "",
        &json!({ "cause": cause }),
    );
}

/// Whether the account service's writes and lookups keep these values as this port sends them: a uid
/// lowercased for the slug (`str.lower()`) only in ASCII, and no NUL, which Postgres text refuses.
fn stored_as_sent(t: &Verified, organization_name: &str) -> bool {
    t.uid.is_ascii()
        && ![t.uid.as_str(), &t.email, &t.name, organization_name]
            .iter()
            .any(|s| s.contains('\0'))
}

enum Stop {
    LinkRefused,
    SignupDisabled,
    Db(String),
}

impl From<sqlx::Error> for Stop {
    fn from(e: sqlx::Error) -> Self {
        Stop::Db(e.to_string())
    }
}

/// An audit event the resolution earned, emitted after the commit.
struct Event {
    action: &'static str,
    outcome: &'static str,
    actor: String,
    organization_id: String,
    detail: Value,
}

struct Account {
    user_id: String,
    organization_id: String,
    email_verified: bool,
    name: String,
    provisioned: bool,
    events: Vec<Event>,
}

/// A `users` row as the ORM object holds it when loaded.
struct User {
    id: Uuid,
    firebase_uid: Option<String>,
    email: String,
    name: String,
    verified: bool,
    pending: Option<String>,
}

const USER_COLUMNS: &str = "users.id, users.firebase_uid, users.email, users.name, \
     users.email_verified_at IS NOT NULL AS verified, users.pending_organization_name";

fn user_of(row: &sqlx::postgres::PgRow) -> Result<User, Stop> {
    Ok(User {
        id: row.try_get("id")?,
        firebase_uid: row.try_get("firebase_uid")?,
        email: row.try_get("email")?,
        name: row.try_get("name")?,
        verified: row.try_get("verified")?,
        pending: row.try_get("pending_organization_name")?,
    })
}

/// `user_repo.get_by_firebase_uid`.
async fn by_uid(db: &mut PgConnection, uid: &str) -> Result<Option<User>, Stop> {
    let row = sqlx::query(&format!(
        "SELECT {USER_COLUMNS} FROM users WHERE users.firebase_uid = $1"
    ))
    .bind(uid)
    .fetch_optional(db)
    .await?;
    row.as_ref().map(user_of).transpose()
}

/// `user_repo.get_by_email` (lowercased in the predicate, as the repository does).
async fn by_email(db: &mut PgConnection, email: &str) -> Result<Option<User>, Stop> {
    let row = sqlx::query(&format!(
        "SELECT {USER_COLUMNS} FROM users WHERE users.email = lower($1)"
    ))
    .bind(py_compat::strip(email))
    .fetch_optional(db)
    .await?;
    row.as_ref().map(user_of).transpose()
}

/// `membership_repo.organization_id_for_email`.
async fn organization_for(db: &mut PgConnection, email: &str) -> Result<Option<Uuid>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(py_compat::strip(email))
    .fetch_optional(db)
    .await?)
}

/// `account_service.resolve_or_provision` in one transaction, committed here.
async fn resolve_or_provision(
    s: &Settings,
    token: &Verified,
    organization_name: &str,
) -> Result<Account, Stop> {
    let pool = crate::db::pool().ok_or(Stop::Db("database settings unreadable".into()))?;
    let at = Utc::now().trunc_subsecs(6);
    let mut events = Vec::new();
    let mut tx = pool.begin().await?;
    let mut provisioned = false;
    let user = match by_uid(&mut tx, &token.uid).await? {
        // THE ADDRESS IS THE TENANT KEY: a token whose address no longer matches the row its uid is linked to is
        // refused, verified or not (`_normalized`: `strip().lower()`), as any other link the service will not make
        Some(user) if normalized(&user.email) != normalized(&token.email) => {
            eprintln!(
                "WARNING sign-in refused: the token's address differs from the address its account is linked to"
            );
            return Err(Stop::LinkRefused);
        }
        Some(user) => user,
        None => match by_email(&mut tx, &token.email).await? {
            Some(existing) => link(&mut tx, existing, token, &mut events).await?,
            None => {
                if !s.signup_enabled {
                    return Err(Stop::SignupDisabled);
                }
                let pending = py_compat::strip(organization_name);
                let pending = (!pending.is_empty()).then(|| py_compat::head(pending, 256));
                let user = User {
                    id: Uuid::new_v4(),
                    firebase_uid: Some(token.uid.clone()),
                    email: py_compat::head(py_compat::strip(&token.email), 256),
                    name: py_compat::head(&token.name, 256),
                    verified: false,
                    pending,
                };
                let inserted = sqlx::query(
                    "INSERT INTO users (id, firebase_uid, email, name, pending_organization_name) \
                     VALUES ($1, $2, $3, $4, $5)",
                )
                .bind(user.id)
                .bind(&user.firebase_uid)
                .bind(&user.email)
                .bind(&user.name)
                .bind(&user.pending)
                .execute(&mut *tx)
                .await;
                match inserted {
                    Ok(_) => user,
                    // a concurrent first sign-in won a unique index: the whole transaction is rolled
                    // back and the winner's row read in a new one
                    Err(sqlx::Error::Database(e))
                        if e.code().is_some_and(|c| c.starts_with("23")) =>
                    {
                        let original = e.to_string();
                        tx.rollback().await?;
                        tx = pool.begin().await?;
                        match by_uid(&mut tx, &token.uid).await? {
                            Some(user) => user,
                            None => match by_email(&mut tx, &token.email).await? {
                                Some(existing) => {
                                    link(&mut tx, existing, token, &mut events).await?
                                }
                                None => return Err(Stop::Db(original)),
                            },
                        }
                    }
                    Err(e) => return Err(e.into()),
                }
            }
        },
    };
    record_login(&mut tx, user.id, at, token).await?;
    let mut organization = organization_for(&mut tx, &token.email).await?;
    if organization.is_none() && token.email_verified && s.signup_enabled {
        organization = Some(provision(&mut tx, s, &user, token, &mut events).await?);
        provisioned = true;
    }
    tx.commit().await?;
    let name = [&token.name, &user.name, &token.email]
        .into_iter()
        .find(|n| !n.is_empty())
        .cloned()
        .unwrap_or_default();
    Ok(Account {
        user_id: user.id.to_string(),
        organization_id: organization.map(|o| o.to_string()).unwrap_or_default(),
        email_verified: token.email_verified,
        name,
        provisioned,
        events,
    })
}

/// `account_service._normalized`: `(email or "").strip().lower()`, CPython 3.12's `str.strip` and `str.lower`.
fn normalized(email: &str) -> String {
    display_names_rs::port::lower(py_compat::strip(email))
}

/// `account_service._link`: attach the uid to an existing row for the address, or refuse.
async fn link(
    db: &mut PgConnection,
    existing: User,
    token: &Verified,
    events: &mut Vec<Event>,
) -> Result<User, Stop> {
    if let Some(held) = &existing.firebase_uid {
        if *held == token.uid {
            return Ok(existing);
        }
        // a squatted address: unverified and unprovisioned, so a token proving the mailbox takes it
        if token.email_verified
            && !existing.verified
            && organization_for(db, &existing.email).await?.is_none()
        {
            let moved = sqlx::query(
                "UPDATE users SET firebase_uid = $3, pending_organization_name = NULL \
                 WHERE users.id = $1 AND users.firebase_uid = $2 AND users.email_verified_at IS NULL",
            )
            .bind(existing.id)
            .bind(held)
            .bind(&token.uid)
            .execute(&mut *db)
            .await?
            .rows_affected();
            if moved > 0 {
                events.push(Event {
                    action: "account.unverified_registration_replaced",
                    outcome: "success",
                    actor: existing.id.to_string(),
                    organization_id: String::new(),
                    detail: json!({}),
                });
                // `None` here is an AttributeError on `user.id` in the original: a 500
                return by_uid(db, &token.uid)
                    .await?
                    .ok_or_else(|| Stop::Db("the replaced registration vanished".into()));
            }
        }
        return Err(Stop::LinkRefused);
    }
    if !token.email_verified {
        return Err(Stop::LinkRefused);
    }
    let attached = sqlx::query(
        "UPDATE users SET firebase_uid = $2 WHERE users.id = $1 AND users.firebase_uid IS NULL",
    )
    .bind(existing.id)
    .bind(&token.uid)
    .execute(&mut *db)
    .await?
    .rows_affected();
    if attached == 0 {
        return match by_uid(db, &token.uid).await? {
            Some(winner) if winner.id == existing.id => Ok(winner),
            _ => Err(Stop::LinkRefused),
        };
    }
    Ok(existing)
}

/// `user_repo.record_login`.
async fn record_login(
    db: &mut PgConnection,
    user: Uuid,
    at: DateTime<Utc>,
    token: &Verified,
) -> Result<(), Stop> {
    let name = py_compat::head(py_compat::strip(&token.name), 256);
    if token.email_verified {
        sqlx::query(
            "UPDATE users SET email_verified_at = $2 WHERE users.id = $1 AND users.email_verified_at IS NULL",
        )
        .bind(user)
        .bind(at)
        .execute(&mut *db)
        .await?;
    }
    if name.is_empty() {
        sqlx::query("UPDATE users SET last_login_at = $2 WHERE users.id = $1")
            .bind(user)
            .bind(at)
            .execute(&mut *db)
            .await?;
    } else {
        sqlx::query("UPDATE users SET last_login_at = $2, name = $3 WHERE users.id = $1")
            .bind(user)
            .bind(at)
            .bind(&name)
            .execute(&mut *db)
            .await?;
    }
    Ok(())
}

/// `account_service._slug_for`.
fn slug_for(uid: &str) -> String {
    let digest: String = Sha256::digest(uid.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    format!(
        "org-{}-{}",
        py_compat::head(&uid.to_ascii_lowercase(), 40),
        &digest[..8]
    )
}

/// `account_service._provision_organization`: the organisation, the owner's membership and the grant.
async fn provision(
    db: &mut PgConnection,
    s: &Settings,
    user: &User,
    token: &Verified,
    events: &mut Vec<Event>,
) -> Result<Uuid, Stop> {
    sqlx::query("SELECT users.id FROM users WHERE users.id = $1 FOR UPDATE")
        .bind(user.id)
        .execute(&mut *db)
        .await?;
    if let Some(existing) = organization_for(db, &token.email).await? {
        return Ok(existing);
    }
    let typed = py_compat::strip(user.pending.as_deref().unwrap_or(""));
    let name = if typed.is_empty() {
        token.email.as_str()
    } else {
        typed
    };
    let organization = Uuid::new_v4();
    sqlx::query("INSERT INTO organizations (id, name, slug) VALUES ($1, $2, $3)")
        .bind(organization)
        .bind(py_compat::head(name, 256))
        .bind(py_compat::head(&slug_for(&token.uid), 64))
        .execute(&mut *db)
        .await?;
    sqlx::query(
        "INSERT INTO memberships (id, user_id, organization_id, role) VALUES ($1, $2, $3, 'owner')",
    )
    .bind(Uuid::new_v4())
    .bind(user.id)
    .bind(organization)
    .execute(&mut *db)
    .await?;
    grant_signup_credits(db, s, organization, &token.email, events).await?;
    sqlx::query("UPDATE users SET pending_organization_name = NULL WHERE users.id = $1")
        .bind(user.id)
        .execute(&mut *db)
        .await?;
    Ok(organization)
}

/// `str.rpartition("@")`: (head, found, tail).
fn rpartition_at(s: &str) -> (&str, bool, &str) {
    match s.rfind('@') {
        Some(i) => (&s[..i], true, &s[i + 1..]),
        None => ("", false, s),
    }
}

/// `signup_claims.normalized_mailbox` (the address is ASCII here).
fn normalized_mailbox(email: &str) -> String {
    let address = py_compat::strip(email).to_ascii_lowercase();
    let (local, sep, domain) = rpartition_at(&address);
    if !sep || local.is_empty() {
        return address;
    }
    let mut local = local.split('+').next().unwrap_or_default().to_owned();
    let mut domain = domain;
    if domain == "gmail.com" || domain == "googlemail.com" {
        local = local.replace('.', "");
        domain = "gmail.com";
    }
    format!("{local}@{domain}")
}

/// `signup_claims.grant_withheld_domain` (setting and address are ASCII here).
fn grant_withheld_domain(withheld: &str, email: &str) -> bool {
    let address = py_compat::strip(email).to_ascii_lowercase();
    let (_, sep, domain) = rpartition_at(&address);
    if !sep || domain.is_empty() {
        return true;
    }
    withheld
        .split(',')
        .map(|d| py_compat::strip(d).to_ascii_lowercase())
        .filter(|d| !d.is_empty())
        .any(|d| domain == d || domain.ends_with(&format!(".{d}")))
}

/// `credit_service.grant_signup_credits`: what was granted, its audit event carried.
async fn grant_signup_credits(
    db: &mut PgConnection,
    s: &Settings,
    organization: Uuid,
    email: &str,
    events: &mut Vec<Event>,
) -> Result<i64, Stop> {
    let event = |outcome: &'static str, detail: Value| Event {
        action: "credits.signup_grant",
        outcome,
        actor: "system".into(),
        organization_id: organization.to_string(),
        detail,
    };
    let amount = s.grant;
    if amount <= 0 {
        return Ok(0);
    }
    if grant_withheld_domain(&s.withheld, email) {
        events.push(event("withheld", json!({ "cause": "withheld_domain" })));
        return Ok(0);
    }
    let mut digest = Sha256::new();
    digest.update(DIGEST_CONTEXT);
    digest.update(normalized_mailbox(email).as_bytes());
    let digest: String = digest
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let claimed: Option<String> = sqlx::query_scalar(
        "INSERT INTO signup_grant_claims (email_digest) VALUES ($1) \
         ON CONFLICT (email_digest) DO NOTHING RETURNING signup_grant_claims.email_digest",
    )
    .bind(&digest)
    .fetch_optional(&mut *db)
    .await?;
    if claimed.is_none() {
        events.push(event("withheld", json!({ "cause": "already_claimed" })));
        return Ok(0);
    }
    // `credit_service.grant` with the deterministic entry id
    let entry = Uuid::new_v5(&SIGNUP_GRANT_NAMESPACE, organization.to_string().as_bytes());
    let existing = sqlx::query(
        "SELECT organization_id, entry_type::text AS entry_type, amount, reason FROM credit_ledger \
         WHERE credit_ledger.id = $1",
    )
    .bind(entry)
    .fetch_optional(&mut *db)
    .await?;
    match existing {
        Some(row) => {
            let same = row.try_get::<Uuid, _>("organization_id")? == organization
                && row.try_get::<String, _>("entry_type")? == "grant"
                && row.try_get::<i64, _>("amount")? == amount
                && row.try_get::<String, _>("reason")? == SIGNUP_REASON;
            if !same {
                return Err(Stop::Db(
                    "credit grant operation id was already used".into(),
                ));
            }
        }
        None => {
            sqlx::query(
                "INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, overage) \
                 VALUES ($1, $2, 'grant', $3, $4, 0)",
            )
            .bind(entry)
            .bind(organization)
            .bind(amount)
            .bind(SIGNUP_REASON)
            .execute(&mut *db)
            .await?;
        }
    }
    events.push(event("success", json!({ "amount": amount })));
    Ok(amount)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mailbox_and_slug_as_python() {
        assert_eq!(
            normalized_mailbox(" J.Doe+x@GoogleMail.com "),
            "jdoe@gmail.com"
        );
        assert_eq!(normalized_mailbox("@x.com"), "@x.com");
        assert_eq!(normalized_mailbox("nobody"), "nobody");
        assert!(grant_withheld_domain(
            DEFAULT_WITHHELD_DOMAINS,
            "a@sub.mailinator.com"
        ));
        assert!(!grant_withheld_domain(
            DEFAULT_WITHHELD_DOMAINS,
            "a@notmailinator.com"
        ));
        assert!(grant_withheld_domain(DEFAULT_WITHHELD_DOMAINS, "a@"));
        assert_eq!(
            slug_for("AbC"),
            format!("org-abc-{}", &format!("{:x}", Sha256::digest(b"AbC"))[..8])
        );
        use crate::auth::secrets_equal;
        assert!(secrets_equal("abc", "abc"));
        assert!(!secrets_equal("abc", "abd"));
        assert!(!secrets_equal("ab", "abc"));
        assert!(!secrets_equal("abc", "ab"));
        assert!(!secrets_equal("", "a"));
        // a latin-1 header byte against a setting beyond ASCII: the same character is the same key
        assert!(secrets_equal("w\u{e9}", "w\u{e9}"));
        assert!(!secrets_equal("w\u{c3}\u{a9}", "w\u{e9}"));
    }
}
