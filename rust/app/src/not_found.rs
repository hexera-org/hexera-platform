//! Python's plain 404 for a path no Python route serves (Starlette's router, `api/app.py`): the
//! request is counted by the rate limiter as the original counts it, then answered
//! `{"detail": "Not Found"}` here. Anything Python might route is passed on: a path matching one
//! of its routes (`python_routes.rs`, generated) with or without a trailing slash (Starlette
//! redirects the other spelling), a WebSocket upgrade, and the methods whose answer the middleware
//! shapes before routing (`OPTIONS`, the CORS preflight; `HEAD`, a body-less reply).

use std::sync::LazyLock;

use axum::extract::Request;
use axum::http::{Method, StatusCode, header};
use axum::middleware::Next;
use axum::response::Response;

static ROUTES: LazyLock<Option<regex::RegexSet>> =
    LazyLock::new(|| regex::RegexSet::new(crate::python_routes::PATTERNS).ok());

/// The path as Starlette matches it: percent-decoded, invalid UTF-8 replaced (`urllib.parse.unquote`).
fn decoded(raw: &str) -> String {
    String::from_utf8_lossy(&percent_encoding::percent_decode_str(raw).collect::<Vec<u8>>())
        .into_owned()
}

/// Whether Python routes this path, or the same path with its trailing slash toggled. `true` when
/// the table did not compile: then nothing is answered here.
fn python_routes(raw: &str) -> bool {
    let Some(routes) = ROUTES.as_ref() else {
        return true;
    };
    let path = decoded(raw);
    if routes.is_match(&path) {
        return true;
    }
    if path == "/" {
        return false;
    }
    let toggled = match path.strip_suffix('/') {
        Some(bare) => bare.to_owned(),
        None => format!("{path}/"),
    };
    routes.is_match(&toggled)
}

pub async fn unknown_path(req: Request, next: Next) -> Response {
    let answered_by_python = matches!(*req.method(), Method::OPTIONS | Method::HEAD)
        || req.headers().contains_key(header::UPGRADE)
        || python_routes(req.uri().path());
    if answered_by_python {
        return next.run(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    crate::python_api::json_dumps(
        StatusCode::NOT_FOUND,
        &serde_json::json!({ "detail": "Not Found" }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_route_table_compiles_and_reads_paths_as_starlette_does() {
        assert!(ROUTES.is_some(), "a generated pattern does not compile");
        assert!(python_routes("/api/v1/projects"));
        assert!(
            python_routes("/api/v1/projects/"),
            "Starlette redirects the other spelling"
        );
        assert!(
            python_routes("/api/v1/projects%0A"),
            "Python's `$` matches before a final newline"
        );
        assert!(python_routes("/api/v1/ws/chat-ticket"));
        assert!(
            python_routes("/static/app.js"),
            "the static UI is routed in some deployments"
        );
        assert!(!python_routes("/api/h%C3%A9llo%20w%C3%B6rld/projects"));
        assert!(!python_routes("/rust-anything-missing"));
        assert!(!python_routes("/api/v1/projects/a/b"));
        assert!(python_routes("/api/v1/projects/a%2Fb") == python_routes("/api/v1/projects/a/b"));
    }
}
