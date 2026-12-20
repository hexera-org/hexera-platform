//! The Postgres pool, from the settings `settings/providers.py` reads (ADR-003: the same database
//! and schema the Python API uses; the Alembic migrations stay in charge of it).

use std::sync::OnceLock;

use sqlx::PgPool;
use sqlx::postgres::{PgConnectOptions, PgPoolOptions, PgSslMode};

use crate::python_api::{int_env, optional_env};

/// `None` when the settings cannot be read; callers then hand the request to Python.
pub fn pool() -> Option<&'static PgPool> {
    static POOL: OnceLock<Option<PgPool>> = OnceLock::new();
    POOL.get_or_init(|| {
        let options = connect_options()?;
        let size = int_env("DB_POOL_SIZE", "5").ok()? + int_env("DB_MAX_OVERFLOW", "5").ok()?;
        let timeout = int_env("DB_POOL_TIMEOUT", "30").ok()?;
        Some(
            PgPoolOptions::new()
                .max_connections(u32::try_from(size.max(1)).ok()?)
                .acquire_timeout(std::time::Duration::from_secs(
                    u64::try_from(timeout.max(1)).ok()?,
                ))
                .test_before_acquire(true) // pool_pre_ping
                .connect_lazy_with(options),
        )
    })
    .as_ref()
}

/// `DATABASE_URL` when set (normalised from `postgresql+asyncpg://`), else the `POSTGRES_*` parts.
fn connect_options() -> Option<PgConnectOptions> {
    let url = optional_env("DATABASE_URL", "");
    if !url.is_empty() {
        let url = url.replacen("postgresql+asyncpg://", "postgres://", 1);
        return url.parse::<PgConnectOptions>().ok();
    }
    Some(
        PgConnectOptions::new()
            .host(&optional_env("POSTGRES_HOST", "localhost"))
            .port(u16::try_from(int_env("POSTGRES_PORT", "5432").ok()?).ok()?)
            .database(&optional_env("POSTGRES_DB", "meshpipeline"))
            .username(&optional_env("POSTGRES_USER", "meshpipeline"))
            .password(&optional_env("POSTGRES_PASSWORD", ""))
            .ssl_mode(PgSslMode::Prefer),
    )
}
