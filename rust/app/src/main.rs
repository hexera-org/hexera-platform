mod audit;
mod auth;
mod control;
mod db;
mod geometry;
mod models;
mod not_found;
mod original;
mod python_api;
mod python_routes;
mod queue;
mod rate_limit;
mod redis_client;
mod storage;
mod stored_json;
mod units;
mod validation;

use std::net::SocketAddr;

use axum::serve::ListenerExt;
use original::shutdown_signal;

#[tokio::main]
async fn main() {
    original::report_fallbacks();
    models::install();
    let original = original::Original::start().await;
    python_api::set_original(original.clone());
    let app = units::router()
        .layer(axum::middleware::from_fn_with_state(
            original.clone(),
            redis_client::python_when_unsupported,
        ))
        .layer(axum::middleware::from_fn(not_found::unknown_path))
        .layer(axum::middleware::from_fn(python_api::gzip_like_starlette))
        .layer(axum::middleware::from_fn(python_api::relay_encoding))
        .layer(axum::middleware::from_fn(python_api::cors_like_starlette))
        .with_state(original.clone());
    let port = std::env::var("PORT")
        .ok()
        .and_then(|p| p.parse().ok())
        .unwrap_or(8080);
    let listener = tokio::net::TcpListener::bind(SocketAddr::from(([0, 0, 0, 0], port)))
        .await
        .expect("binding the port");
    // (a connection the front door may drop unanswered, as Python drops some WebSocket handshakes: original::Cuttable)
    let listener = original::Cuttable(listener).tap_io(|io| {
        let _ = io.tcp().set_nodelay(true);
    });
    let serving = axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown_signal());
    tokio::select! {
        served = std::future::IntoFuture::into_future(serving) => served.expect("serving"),
        () = async {
            shutdown_signal().await;
            tokio::time::sleep(std::time::Duration::from_secs(10)).await;
        } => {}
    }
    original.stop();
}
