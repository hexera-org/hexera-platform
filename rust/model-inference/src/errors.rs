//! What a failed attempt raised, as the Python layer sees it: the exception's class name, its text, the
//! HTTP status and body an SDK status error carries, and which SDK class it is an instance of. The
//! provider SDKs are not used (ADR-004); their exceptions are reproduced from the HTTP exchange exactly
//! as `openai` 1.109 and `anthropic` 2.14 build them, because the class decides the failure category
//! (`providers.classify`) and the class name and text reach operators (`routing.describe_failure`) and,
//! for the summarizer, the caller (its RouteExhausted text).

use serde_json::Value;

use crate::anthropic_errors::ERROR_CLASSES;
use crate::model_routing::FailureCategory;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sdk {
    Anthropic,
    OpenAi,
}

/// Which exception this is, for the `isinstance` checks the classifier makes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kind {
    /// An SDK status error (`APIStatusError` or a subclass): `standard` names the most specific of the
    /// SDK's standard classes it is (for anthropic's error-code subclasses, the one they subclass).
    Status { sdk: Sdk, standard: &'static str },
    /// `APITimeoutError` (a subclass of `APIConnectionError`).
    ApiTimeout(Sdk),
    /// `APIConnectionError`.
    ApiConnection(Sdk),
    /// `APIResponseValidationError`.
    ResponseValidation(Sdk),
    /// A bare `APIError` (a provider that broke its own stream).
    BareApi(Sdk),
    /// `protocols._EmptyResponse`.
    EmptyResponse,
    /// `protocols._ProviderFailure`.
    ProviderFailure,
    /// `protocols._PolicyRefusal`.
    PolicyRefusal,
    /// `TimeoutError` (asyncio.wait_for's).
    Timeout,
    /// `contracts.model_capacity.CapacityError`.
    Capacity,
    /// Anything else, classified by its class name.
    Other,
}

/// What a failed attempt raised (boxed: it travels in every `Result` of the layer).
#[derive(Clone, Debug)]
pub struct CallError(pub Box<Raised>);

impl std::ops::Deref for CallError {
    type Target = Raised;
    fn deref(&self) -> &Raised {
        &self.0
    }
}

impl std::ops::DerefMut for CallError {
    fn deref_mut(&mut self) -> &mut Raised {
        &mut self.0
    }
}

impl std::fmt::Display for CallError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.class, self.text)
    }
}

impl std::error::Error for CallError {}

#[derive(Clone, Debug)]
pub struct Raised {
    /// `type(exc).__name__`
    pub class: String,
    pub kind: Kind,
    /// `str(exc)`
    pub text: String,
    /// `exc.message` (SDK errors carry one)
    pub message: Option<String>,
    /// `exc.status_code`
    pub status: Option<u16>,
    /// `exc.body`
    pub body: Option<Value>,
    /// `exc.response.headers`, lower-cased names; None when the error carries no response
    pub headers: Option<Vec<(String, String)>>,
    /// set when this is a RouteExhausted (the summarizer raises it)
    pub exhausted: Option<Box<crate::routing::RouteExhausted>>,
}

impl CallError {
    pub fn other(class: &str, text: impl Into<String>) -> Self {
        CallError(Box::new(Raised {
            class: class.to_owned(),
            kind: Kind::Other,
            text: text.into(),
            message: None,
            status: None,
            body: None,
            headers: None,
            exhausted: None,
        }))
    }

    pub fn seam(kind: Kind, text: impl Into<String>) -> Self {
        let class = match kind {
            Kind::EmptyResponse => "_EmptyResponse",
            Kind::ProviderFailure => "_ProviderFailure",
            Kind::PolicyRefusal => "_PolicyRefusal",
            Kind::Capacity => "CapacityError",
            _ => "Exception",
        };
        CallError(Box::new(Raised {
            class: class.to_owned(),
            kind,
            text: text.into(),
            message: None,
            status: None,
            body: None,
            headers: None,
            exhausted: None,
        }))
    }

    /// `asyncio.wait_for`'s `TimeoutError()`.
    pub fn timeout() -> Self {
        CallError(Box::new(Raised {
            class: "TimeoutError".to_owned(),
            kind: Kind::Timeout,
            text: String::new(),
            message: None,
            status: None,
            body: None,
            headers: None,
            exhausted: None,
        }))
    }

    /// `KeyError(msg)`: its str is the repr of its argument.
    pub fn key_error(msg: &str) -> Self {
        CallError::other("KeyError", py_compat::repr_str(msg))
    }

    pub fn api_timeout(sdk: Sdk) -> Self {
        let msg = match sdk {
            Sdk::OpenAi => "Request timed out.",
            Sdk::Anthropic => {
                "Request timed out or interrupted. This could be due to a network timeout, dropped \
                 connection, or request cancellation. See \
                 https://docs.anthropic.com/en/api/errors#long-requests for more details."
            }
        };
        CallError(Box::new(Raised {
            class: "APITimeoutError".to_owned(),
            kind: Kind::ApiTimeout(sdk),
            text: msg.to_owned(),
            message: Some(msg.to_owned()),
            status: None,
            body: None,
            headers: None,
            exhausted: None,
        }))
    }

    pub fn api_connection(sdk: Sdk) -> Self {
        CallError(Box::new(Raised {
            class: "APIConnectionError".to_owned(),
            kind: Kind::ApiConnection(sdk),
            text: "Connection error.".to_owned(),
            message: Some("Connection error.".to_owned()),
            status: None,
            body: None,
            headers: None,
            exhausted: None,
        }))
    }

    /// A bare `APIError(message, body=...)` (openai's error inside a stream).
    pub fn bare_api(sdk: Sdk, message: &str, body: Option<Value>) -> Self {
        CallError(Box::new(Raised {
            class: "APIError".to_owned(),
            kind: Kind::BareApi(sdk),
            text: message.to_owned(),
            message: Some(message.to_owned()),
            status: None,
            body,
            headers: None,
            exhausted: None,
        }))
    }

    /// The status error an SDK raises for a response: class by status (and, for anthropic, by
    /// `error.details.error_code`), text `err_msg`, `body` the decoded body.
    pub fn status_error(
        sdk: Sdk,
        status: u16,
        err_msg: String,
        body: Option<Value>,
        headers: Vec<(String, String)>,
    ) -> Self {
        let (class, standard): (String, &'static str) = match sdk {
            Sdk::OpenAi => {
                let s: &'static str = match status {
                    400 => "BadRequestError",
                    401 => "AuthenticationError",
                    403 => "PermissionDeniedError",
                    404 => "NotFoundError",
                    409 => "ConflictError",
                    422 => "UnprocessableEntityError",
                    429 => "RateLimitError",
                    s if s >= 500 => "InternalServerError",
                    _ => "APIStatusError",
                };
                (s.to_owned(), s)
            }
            Sdk::Anthropic => {
                let code = anthropic_error_code(body.as_ref()).unwrap_or_default();
                let found = ERROR_CLASSES
                    .iter()
                    .find(|r| r.0 == status && r.1 == code && !code.is_empty())
                    .or_else(|| {
                        ERROR_CLASSES
                            .iter()
                            .find(|r| r.0 == status && r.1.is_empty())
                    });
                match found {
                    Some(r) => (r.2.to_owned(), r.3),
                    None if status >= 500 => {
                        ("InternalServerError".to_owned(), "InternalServerError")
                    }
                    None => ("APIStatusError".to_owned(), "APIStatusError"),
                }
            }
        };
        // openai keeps `body.get("error", body)` as exc.body; anthropic the whole body
        let body = match (sdk, body) {
            (Sdk::OpenAi, Some(Value::Object(m))) => {
                Some(m.get("error").cloned().unwrap_or(Value::Object(m)))
            }
            (_, b) => b,
        };
        CallError(Box::new(Raised {
            class,
            kind: Kind::Status { sdk, standard },
            text: err_msg.clone(),
            message: Some(err_msg),
            status: Some(status),
            body,
            headers: Some(headers),
            exhausted: None,
        }))
    }

    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .as_ref()?
            .iter()
            .find(|(k, _)| k == name)
            .map(|(_, v)| v.as_str())
    }

    fn is_status(&self, sdk: Sdk, names: &[&str]) -> bool {
        matches!(&self.kind, Kind::Status { sdk: s, standard } if *s == sdk && names.contains(standard))
    }

    fn is_any_status(&self, sdk: Sdk) -> bool {
        matches!(&self.kind, Kind::Status { sdk: s, .. } if *s == sdk)
    }
}

/// `extract_error_code(body)`: `body["error"]["details"]["error_code"]` when a string.
fn anthropic_error_code(body: Option<&Value>) -> Option<String> {
    body?
        .get("error")?
        .get("details")?
        .get("error_code")?
        .as_str()
        .map(str::to_owned)
}

fn anthropic_error_type(e: &CallError) -> String {
    // APIStatusError.type: body["error"]["type"]; other APIErrors have no `type`
    if !matches!(e.kind, Kind::Status { .. }) {
        return String::new();
    }
    match e
        .body
        .as_ref()
        .and_then(|b| b.get("error"))
        .and_then(|x| x.get("type"))
    {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) | None => String::new(),
        Some(v) => py_compat::to_str(v),
    }
}

const ANTHROPIC_SPEND_CODES: [&str; 1] = ["enforced_spend_limit_reached"];
const QUOTA_429_CODES: [&str; 2] = ["insufficient_quota", "billing_hard_limit_reached"];

const ANTHROPIC_INVALID: [&str; 7] = [
    "BadRequestError",
    "NotFoundError",
    "ContentTooLargeError",
    "UnprocessableEntityError",
    "ConflictError",
    "PreconditionFailedError",
    "RequestHeaderFieldsTooLargeError",
];

fn classify_anthropic(e: &CallError) -> Option<FailureCategory> {
    use FailureCategory as F;
    let sdk = Sdk::Anthropic;
    let is_anthropic = match &e.kind {
        Kind::Status { sdk: s, .. }
        | Kind::ApiTimeout(s)
        | Kind::ApiConnection(s)
        | Kind::ResponseValidation(s)
        | Kind::BareApi(s) => *s == sdk,
        _ => false,
    };
    if !is_anthropic {
        return None;
    }
    let err_type = anthropic_error_type(e);
    let err_code = if matches!(e.kind, Kind::Status { .. }) {
        anthropic_error_code(e.body.as_ref()).unwrap_or_default()
    } else {
        String::new()
    };
    let text = &e.text;
    if e.is_status(sdk, &["AuthenticationError", "PermissionDeniedError"]) {
        return Some(F::Auth);
    }
    if e.is_status(sdk, &["PaymentRequiredError"]) || err_type == "billing_error" {
        return Some(F::InsufficientBalance);
    }
    if e.is_status(sdk, &["RateLimitError"]) {
        if ANTHROPIC_SPEND_CODES.contains(&err_code.as_str())
            || ANTHROPIC_SPEND_CODES.iter().any(|c| text.contains(c))
        {
            return Some(F::InsufficientBalance);
        }
        return Some(F::RateLimit);
    }
    if e.is_status(sdk, &["OverloadedError"]) {
        return Some(F::Overload);
    }
    if e.is_status(sdk, &["GatewayTimeoutError", "RequestTimeoutError"]) {
        return Some(F::Timeout);
    }
    if e.is_status(
        sdk,
        &[
            "InternalServerError",
            "ServiceUnavailableError",
            "HTTPNotImplementedError",
        ],
    ) {
        return Some(F::ServiceUnavailable);
    }
    if matches!(e.kind, Kind::ApiTimeout(_)) {
        return Some(F::Timeout);
    }
    if matches!(e.kind, Kind::ApiConnection(_)) {
        return Some(F::Connection);
    }
    if e.is_status(sdk, &ANTHROPIC_INVALID) {
        if text.to_lowercase().contains("credit balance") {
            return Some(F::InsufficientBalance);
        }
        return Some(F::InvalidRequest);
    }
    if e.is_any_status(sdk) {
        let status = e.status.map(i64::from);
        if err_type == "overloaded_error" || status == Some(529) {
            return Some(F::Overload);
        }
        if err_type == "rate_limit_error" || status == Some(429) {
            return Some(F::RateLimit);
        }
        if [
            "invalid_request_error",
            "not_found_error",
            "request_too_large",
        ]
        .contains(&err_type.as_str())
            || status.is_some_and(|s| (400..500).contains(&s) && s != 408)
        {
            return Some(F::InvalidRequest);
        }
        log::warn!(
            target: "meshpipeline.adapters.model_inference.providers",
            "anthropic stream/status error ({}, type={}, status={}): {}",
            e.class,
            if err_type.is_empty() { "-" } else { &err_type },
            status.map_or_else(|| "None".to_owned(), |s| s.to_string()),
            py_compat::head(text, 300)
        );
        return Some(F::ServiceUnavailable);
    }
    log::warn!(
        target: "meshpipeline.adapters.model_inference.providers",
        "anthropic provider broke its own stream ({}): {}",
        e.class,
        py_compat::head(text, 300)
    );
    Some(F::ServiceUnavailable)
}

/// `providers.classify`.
pub fn classify(e: &CallError) -> FailureCategory {
    use FailureCategory as F;
    if let Some(c) = classify_anthropic(e) {
        return c;
    }
    let sdk = Sdk::OpenAi;
    if e.is_status(sdk, &["AuthenticationError", "PermissionDeniedError"]) {
        return F::Auth;
    }
    if e.is_status(sdk, &["BadRequestError"]) {
        let text = e.text.to_lowercase();
        if text.contains("balance") || text.contains("quota") || text.contains("credit") {
            return F::InsufficientBalance;
        }
        return F::InvalidRequest;
    }
    if e.is_status(sdk, &["NotFoundError"]) {
        return F::InvalidRequest;
    }
    if e.is_any_status(sdk) && e.status == Some(402) {
        return F::InsufficientBalance;
    }
    if e.is_status(sdk, &["RateLimitError"]) {
        let code = e
            .body
            .as_ref()
            .and_then(|b| b.get("code"))
            .and_then(Value::as_str);
        if code.is_some_and(|c| QUOTA_429_CODES.contains(&c))
            || QUOTA_429_CODES.iter().any(|c| e.text.contains(c))
        {
            return F::InsufficientBalance;
        }
        return F::RateLimit;
    }
    if matches!(e.kind, Kind::ApiTimeout(Sdk::OpenAi)) {
        return F::Timeout;
    }
    if matches!(e.kind, Kind::ApiConnection(Sdk::OpenAi)) {
        return F::Connection;
    }
    if e.is_status(sdk, &["InternalServerError"]) {
        return F::ServiceUnavailable;
    }
    if matches!(e.kind, Kind::BareApi(Sdk::OpenAi)) {
        log::warn!(
            target: "meshpipeline.adapters.model_inference.providers",
            "provider broke its own stream ({}): {}",
            e.class,
            py_compat::head(&e.text, 300)
        );
        return F::ServiceUnavailable;
    }
    if matches!(e.kind, Kind::Timeout) {
        return F::Timeout;
    }
    let name = &e.class;
    if name.contains("Timeout") {
        return F::Timeout;
    }
    if ["ConnectError", "ConnectionError", "RemoteProtocol"]
        .iter()
        .any(|k| name.contains(k))
    {
        return F::Connection;
    }
    log::warn!(
        target: "meshpipeline.adapters.model_inference.providers",
        "model call raised an unclassified {} ({}) - treating as an application defect (no failover)",
        name,
        py_compat::head(&e.text, 200)
    );
    F::ApplicationDefect
}

/// `router._classify`: the seam exceptions first, then `providers.classify`.
pub fn router_classify(e: &CallError) -> FailureCategory {
    match e.kind {
        Kind::ProviderFailure => FailureCategory::ServiceUnavailable,
        Kind::EmptyResponse => FailureCategory::EmptyResponse,
        Kind::PolicyRefusal => FailureCategory::PolicyRejection,
        _ => classify(e),
    }
}

/// `router._unexpected_category`.
pub fn unexpected_category(e: &CallError) -> FailureCategory {
    if matches!(e.kind, Kind::Capacity) {
        return FailureCategory::Overload;
    }
    router_classify(e)
}

fn credential_shaped() -> &'static regex::Regex {
    static RE: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    RE.get_or_init(|| {
        regex::Regex::new(
            r"\b(?:sk|pk|rk)-[A-Za-z0-9*._\-]{8,}|(?i:bearer)\s+[A-Za-z0-9*._\-]{8,}|[A-Za-z0-9_\-]{32,}",
        )
        .unwrap_or_else(|_| regex::Regex::new("$^").unwrap_or_else(|_| unreachable!()))
    })
}

/// `routing.describe_failure(exc)`.
pub fn describe_failure(e: &CallError) -> String {
    describe_failure_limit(e, 240)
}

pub fn describe_failure_limit(e: &CallError, limit: usize) -> String {
    let name = &e.class;
    let head = match e.status {
        Some(s) => format!("{name} {s}"),
        None => name.clone(),
    };
    let source = match &e.message {
        Some(m) if !m.is_empty() => m.as_str(),
        _ => e.text.as_str(),
    };
    let text = py_compat::collapse_ws(source);
    if text.is_empty() || &text == name {
        return head;
    }
    let text = credential_shaped().replace_all(&text, "***").into_owned();
    let text = if text.chars().count() > limit {
        format!("{}...", py_compat::head(&text, limit - 3))
    } else {
        text
    };
    format!("{head}: {text}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn anthropic_classes_follow_the_sdk_table() {
        let e = CallError::status_error(
            Sdk::Anthropic,
            429,
            "x".into(),
            Some(
                json!({"type": "error", "error": {"type": "rate_limit_error", "message": "m",
                         "details": {"error_code": "enforced_spend_limit_reached"}}}),
            ),
            vec![],
        );
        assert_eq!(e.class, "EnforcedSpendLimitReachedError");
        assert_eq!(classify(&e), FailureCategory::InsufficientBalance);
        let e = CallError::status_error(Sdk::Anthropic, 529, "x".into(), Some(json!({})), vec![]);
        assert_eq!(classify(&e), FailureCategory::Overload);
        let e = CallError::status_error(
            Sdk::Anthropic,
            200,
            "{'type': 'error'}".into(),
            Some(json!({"type": "error", "error": {"type": "overloaded_error"}})),
            vec![],
        );
        assert_eq!(e.class, "APIStatusError");
        assert_eq!(classify(&e), FailureCategory::Overload);
    }

    #[test]
    fn openai_classes_and_quota() {
        let e = CallError::status_error(
            Sdk::OpenAi,
            429,
            "Error code: 429".into(),
            Some(json!({"error": {"code": "insufficient_quota"}})),
            vec![],
        );
        assert_eq!(classify(&e), FailureCategory::InsufficientBalance);
        let e = CallError::status_error(Sdk::OpenAi, 402, "x".into(), None, vec![]);
        assert_eq!(e.class, "APIStatusError");
        assert_eq!(classify(&e), FailureCategory::InsufficientBalance);
        let e = CallError::status_error(Sdk::OpenAi, 409, "x".into(), None, vec![]);
        assert_eq!(classify(&e), FailureCategory::ApplicationDefect);
        assert_eq!(
            classify(&CallError::other("ReadTimeout", "")),
            FailureCategory::Timeout
        );
        assert_eq!(
            classify(&CallError::other("RemoteProtocolError", "x")),
            FailureCategory::Connection
        );
    }

    #[test]
    fn describe_masks_and_trims() {
        let e = CallError::status_error(
            Sdk::OpenAi,
            400,
            "Error code: 400 - {'error': 'key sk-abcdefghijklmnop leaked'}".into(),
            None,
            vec![],
        );
        assert_eq!(
            describe_failure(&e),
            "BadRequestError 400: Error code: 400 - {'error': 'key *** leaked'}"
        );
        assert_eq!(describe_failure(&CallError::timeout()), "TimeoutError");
        let long = CallError::other("ValueError", "x ".repeat(200));
        assert!(describe_failure(&long).ends_with("..."));
        assert_eq!(
            describe_failure(&long).chars().count(),
            "ValueError: ".len() + 240
        );
    }
}
