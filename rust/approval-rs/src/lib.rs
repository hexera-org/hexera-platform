//! Python bindings for `src/meshpipeline/agents/intake/approval.py`: generated from the signatures in `port.rs` by rust-anything.
//! Regenerate with `rust-anything refresh` after changing them.

#![allow(clippy::too_many_arguments)]
// Without the module (a front door links the crate as a plain library) nothing calls these.
#![cfg_attr(not(feature = "python-module"), allow(dead_code, unused_imports))]

use pyo3::prelude::*;

pub mod js;
pub mod port;

/// mimalloc: faster than the system allocator per call, and batches on all cores do not
/// serialize on it.
#[cfg(feature = "global-allocator")]
#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

pub mod pyconv;
pub mod pynum;

#[allow(unused_imports)]
use pynum::Num;

/// The subclass that prints the message, made once per original class and kept, so every raise
/// of the class gives the same type. It pickles through `_unpickled_error`, since pickle looks the
/// name up and finds the original.
fn printing<'py>(
    py: Python<'py>,
    class: &Bound<'py, pyo3::types::PyType>,
) -> Option<Bound<'py, pyo3::types::PyType>> {
    static MADE: pyo3::sync::PyOnceLock<Py<pyo3::types::PyDict>> = pyo3::sync::PyOnceLock::new();
    let made = MADE
        .get_or_init(py, || pyo3::types::PyDict::new(py).unbind())
        .bind(py);
    if let Ok(Some(found)) = made.get_item(class) {
        return found.cast_into().ok();
    }
    let attrs = pyo3::types::PyDict::new(py);
    for key in ["__module__", "__qualname__", "__doc__"] {
        attrs.set_item(key, class.getattr(key).ok()?).ok()?;
    }
    // A bypassed initializer may leave the original __str__ without
    // fields it needs. Keep the recorded rendering independent of args.
    let globals = pyo3::types::PyDict::new(py);
    globals.set_item("native", NATIVE.get(py)?.bind(py)).ok()?;
    py.run(
        cr"
def render(self):
    state = BaseException.__dict__['__dict__'].__get__(self)
    if '_rust_anything_message' in state:
        return state['_rust_anything_message']
    return BaseException.__str__(self)

def reduce(self):
    state = BaseException.__dict__['__dict__'].__get__(self)
    if '_rust_anything_payload' in state:
        return (native._replay_error, (state['_rust_anything_payload'],), state)
    kind = f'{type(self).__module__}.{type(self).__name__}'
    return (native._unpickled_error, (kind, str(self)), state)
",
        Some(&globals),
        None,
    )
    .ok()?;
    attrs
        .set_item("__str__", globals.get_item("render").ok()??)
        .ok()?;
    attrs
        .set_item("__reduce__", globals.get_item("reduce").ok()??)
        .ok()?;
    let built = py
        .import("builtins")
        .ok()?
        .getattr("type")
        .ok()?
        .call1((class.name().ok()?, (class,), attrs))
        .ok()?;
    let kept = made
        .call_method1("setdefault", (class, &built))
        .unwrap_or(built);
    kept.cast_into().ok()
}

/// A `$error` message: `{"$error": {"type": "...", "message": ..., "args": [...]}}`. The
/// message is plain text or the lone-surrogate markers (`$utf16`, `$codepoints`), and `args`,
/// when recorded, are the original exception's constructor arguments, so the port raises the
/// class exactly as the original did (`ValueError("negative", -2)`, not one string).
fn encoded_error(message: &str) -> Option<PyErr> {
    let value: serde_json::Value = serde_json::from_str(message).ok()?;
    let error = value.get("$error")?;
    let kind = error.get("type")?.as_str()?;
    let encoded = error.get("message")?;
    let recorded_args = error.get("args").filter(|args| args.is_array());
    Python::attach(|py| {
        use pyo3::types::{PyList, PyString, PyType};

        const IMPORTED_MODULES: &[&str] = &[
            "asyncio",
            "dataclasses",
            "enum",
            "logging",
            "meshpipeline.agents.intake",
            "meshpipeline.agents.intake.question",
            "meshpipeline.application",
            "meshpipeline.application.approved_patch_contract",
            "meshpipeline.application.dispatch_contract",
            "meshpipeline.application.geometry_confirmation",
            "meshpipeline.application.geometry_materializer",
            "meshpipeline.application.intake_brief",
            "meshpipeline.application.job_service",
            "meshpipeline.application.pipeline_run",
            "meshpipeline.contracts.user_notes",
            "meshpipeline.persistence.repositories.geometry_source_repository",
            "meshpipeline.persistence.repositories.job_repository",
            "meshpipeline.persistence.session",
            "meshpipeline.pipeline.repair_goal",
            "time",
            "uuid",
        ];
        const ORIGINAL_PACKAGES: &[&str] = &["meshpipeline"];
        /// The module as the unit's own imports load it (`binascii` through `base64`, `json.decoder`
        /// through `json`): each imported module is imported, then `sys.modules` is read again. The
        /// class's module itself is never imported, so error text reaches only what the original loads.
        fn through_imports<'py>(py: Python<'py>, module: &str) -> Option<Bound<'py, PyAny>> {
            for imported in IMPORTED_MODULES {
                let _ = py.import(*imported);
            }
            py.import("sys")
                .ok()?
                .getattr("modules")
                .ok()?
                .get_item(module)
                .ok()
        }
        let builtins = py.import("builtins").ok()?;
        let text = pyconv::to_py(py, encoded)
            .ok()?
            .into_bound(py)
            .cast_into::<PyString>()
            .ok()?;
        let class = match kind.rsplit_once('.') {
            Some((module, name)) => {
                let loaded = py.import("sys").ok()?.getattr("modules").ok()?;
                let top = module.split('.').next().unwrap_or(module);
                let target = match loaded.get_item(module) {
                    Ok(module) => module,
                    Err(_)
                        if ORIGINAL_PACKAGES.contains(&top)
                            || IMPORTED_MODULES.contains(&module) =>
                    {
                        py.import(module).ok()?.into_any()
                    }
                    Err(_) => through_imports(py, module)?,
                };
                target.getattr(name).ok()?.cast_into::<PyType>().ok()?
            }
            // The recorder qualifies every non-builtin class, even if the
            // source module also defines a TypeError or KeyError.
            None => builtins.getattr(kind).ok()?.cast_into::<PyType>().ok()?,
        };
        if !class
            .is_subclass_of::<pyo3::exceptions::PyException>()
            .ok()?
        {
            return None;
        }
        let value = if let Some(args) = recorded_args {
            let list = PyList::empty(py);
            for argument in args.as_array()? {
                list.append(pyconv::to_py(py, argument).ok()?).ok()?;
            }
            let tuple = pyo3::types::PyTuple::new(py, list.iter()).ok()?;
            // BaseException.args can contain *more* than __init__ accepts.
            // Preserve normal construction (including any extra fields) when
            // possible, else allocate the original class without its initializer.
            let value = match class.call1(&tuple) {
                Ok(value) if value.get_type().is(&class) => value,
                _ => {
                    let base = builtins.getattr("BaseException").ok()?;
                    let needs_text = !class
                        .getattr("__str__")
                        .ok()?
                        .is(&base.getattr("__str__").ok()?);
                    let target = if needs_text {
                        printing(py, &class)?
                    } else {
                        class.clone()
                    };
                    let value = base
                        .call_method1("__new__", (&target,))
                        .or_else(|_| target.call_method1("__new__", (&target,)))
                        .ok()?;
                    if !value.get_type().is(&target) {
                        return None;
                    }
                    if needs_text {
                        let state = base
                            .getattr("__dict__")
                            .ok()?
                            .get_item("__dict__")
                            .ok()?
                            .call_method1("__get__", (&value,))
                            .ok()?;
                        state.set_item("_rust_anything_message", &text).ok()?;
                        state.set_item("_rust_anything_payload", message).ok()?;
                    }
                    value
                }
            };
            builtins
                .getattr("BaseException")
                .ok()?
                .getattr("args")
                .ok()?
                .call_method1("__set__", (&value, &tuple))
                .ok()?;
            if value.is_instance_of::<pyo3::exceptions::PyOSError>() {
                for key in ["filename", "filename2", "winerror"] {
                    if let Some(v) = error.get(key) {
                        // Resolve the actual field without running getters or
                        // __setattr__. A subclass may override a slot with a property.
                        let lookup = py.import("inspect").ok()?.getattr("getattr_static").ok()?;
                        let field = lookup.call1((value.get_type(), key, py.None())).ok()?;
                        let setter = lookup
                            .call1((field.get_type(), "__set__", py.None()))
                            .ok()?;
                        let restored = pyconv::to_py(py, v).ok()?;
                        if setter.is_none() {
                            // On Unix, winerror can be an ordinary instance attribute.
                            builtins
                                .getattr("BaseException")
                                .ok()?
                                .getattr("__dict__")
                                .ok()?
                                .get_item("__dict__")
                                .ok()?
                                .call_method1("__get__", (&value,))
                                .ok()?
                                .set_item(key, restored)
                                .ok()?;
                        } else {
                            setter.call1((&field, &value, restored)).ok()?;
                        }
                    }
                }
            }
            value
        } else if class.is(&builtins.getattr("KeyError").ok()?) {
            let key = py
                .import("ast")
                .ok()?
                .call_method1("literal_eval", (&text,))
                .ok()?;
            class.call1((key,)).ok()?
        } else {
            match class.call1((&text,)) {
                Ok(value) if value.is_instance(&class).ok()? => value,
                _ => {
                    let value = class.call_method1("__new__", (&class, &text)).ok()?;
                    if !value.is_instance(&class).ok()? {
                        return None;
                    }
                    builtins
                        .getattr("BaseException")
                        .ok()?
                        .getattr("args")
                        .ok()?
                        .call_method1("__set__", (&value, (&text,)))
                        .ok()?;
                    value
                }
            }
        };
        Some(PyErr::from_value(value))
    })
}

fn error(message: String) -> PyErr {
    if let Some(error) = encoded_error(&message) {
        return error;
    }
    use pyo3::exceptions as e;
    const IMPORTED_MODULES: &[&str] = &[
        "asyncio",
        "dataclasses",
        "enum",
        "logging",
        "meshpipeline.agents.intake",
        "meshpipeline.agents.intake.question",
        "meshpipeline.application",
        "meshpipeline.application.approved_patch_contract",
        "meshpipeline.application.dispatch_contract",
        "meshpipeline.application.geometry_confirmation",
        "meshpipeline.application.geometry_materializer",
        "meshpipeline.application.intake_brief",
        "meshpipeline.application.job_service",
        "meshpipeline.application.pipeline_run",
        "meshpipeline.contracts.user_notes",
        "meshpipeline.persistence.repositories.geometry_source_repository",
        "meshpipeline.persistence.repositories.job_repository",
        "meshpipeline.persistence.session",
        "meshpipeline.pipeline.repair_goal",
        "time",
        "uuid",
    ];
    const ORIGINAL_PACKAGES: &[&str] = &["meshpipeline"];
    /// The module as the unit's own imports load it (`binascii` through `base64`, `json.decoder`
    /// through `json`): each imported module is imported, then `sys.modules` is read again. The
    /// class's module itself is never imported, so error text reaches only what the original loads.
    fn through_imports<'py>(py: Python<'py>, module: &str) -> Option<Bound<'py, PyAny>> {
        for imported in IMPORTED_MODULES {
            let _ = py.import(*imported);
        }
        py.import("sys")
            .ok()?
            .getattr("modules")
            .ok()?
            .get_item(module)
            .ok()
    }
    /// The class made without running its `__init__`, for a constructor that takes other arguments
    /// than the message (or none): `__new__` keeps the message as the exception's `args`. A class
    /// whose own `__str__` reads what its `__init__` would have set is raised through a subclass of
    /// the same name and module that prints the message, so `except` on the class still catches it.
    fn without_init<'py>(
        py: Python<'py>,
        class: &Bound<'py, pyo3::types::PyType>,
        text: &str,
    ) -> Option<Bound<'py, PyAny>> {
        let builtins = py.import("builtins").ok()?;
        let base_str = builtins
            .getattr("BaseException")
            .ok()?
            .getattr("__str__")
            .ok()?;
        let target = if class.getattr("__str__").ok()?.is(&base_str) {
            class.clone()
        } else {
            printing(py, class)?
        };
        let value = target.call_method1("__new__", (&target, text)).ok()?;
        // A `__new__` of the class's own may hand back another object: leave that one alone.
        if !value.is_instance(class).ok()? {
            return None;
        }
        // It may also drop its arguments: the message goes in `args` either way, through
        // `BaseException.args` itself, since the class may override `__setattr__`.
        builtins
            .getattr("BaseException")
            .ok()?
            .getattr("args")
            .ok()?
            .call_method1("__set__", (&value, (text,)))
            .ok()?;
        Some(value)
    }
    /// `Err("Kind: text")` for a `Kind` the match below does not know: a built-in exception's name or
    /// `package.module.Class`, called with the text, or made without its `__init__` when that takes
    /// other arguments. None when it names no `Exception` subclass or no instance can be made.
    fn named_error(kind: &str, text: &str) -> Option<PyErr> {
        Python::attach(|py| {
            // Each dotted part must be a Python identifier, by Python's own rules (`str.isidentifier`).
            let identifier = |part: &str| {
                pyo3::types::PyString::new(py, part)
                    .call_method0("isidentifier")
                    .and_then(|ok| ok.extract::<bool>())
                    .unwrap_or(false)
            };
            if !kind.split('.').all(identifier) {
                return None;
            }
            let (module, name) = kind.rsplit_once('.').unwrap_or(("builtins", kind));
            let target_mod = if module == "builtins" {
                py.import("builtins").ok()?.into_any()
            } else {
                let sys_modules = py.import("sys").ok()?.getattr("modules").ok()?;
                let top = module.split('.').next().unwrap_or(module);
                match sys_modules.get_item(module) {
                    Ok(loaded) => loaded,
                    Err(_)
                        if ORIGINAL_PACKAGES.contains(&top)
                            || IMPORTED_MODULES.contains(&module) =>
                    {
                        py.import(module).ok()?.into_any()
                    }
                    Err(_) => through_imports(py, module)?,
                }
            };
            let class = target_mod.getattr(name).ok()?;
            let class = class.cast_into::<pyo3::types::PyType>().ok()?;
            if !class
                .is_subclass_of::<pyo3::exceptions::PyException>()
                .ok()?
            {
                return None;
            }
            let value = match class.call1((text,)) {
                Ok(value) if value.is_instance(&class).ok()? => value,
                _ => without_init(py, &class, text)?,
            };
            Some(PyErr::from_value(value))
        })
    }
    let (kind, text) = message.split_once(": ").unwrap_or(("", message.as_str()));
    let text = text.to_string();
    match kind {
        "TypeError" => e::PyTypeError::new_err(text),
        "KeyError" => key_error(text),
        "IndexError" => e::PyIndexError::new_err(text),
        "OverflowError" => e::PyOverflowError::new_err(text),
        "ZeroDivisionError" => e::PyZeroDivisionError::new_err(text),
        "AttributeError" => e::PyAttributeError::new_err(text),
        "RuntimeError" => e::PyRuntimeError::new_err(text),
        "NotImplementedError" => e::PyNotImplementedError::new_err(text),
        "LookupError" => e::PyLookupError::new_err(text),
        "ArithmeticError" => e::PyArithmeticError::new_err(text),
        "UnicodeError" => e::PyUnicodeError::new_err(text),
        "ValueError" => e::PyValueError::new_err(text),
        _ => named_error(kind, &text).unwrap_or_else(|| e::PyValueError::new_err(message)),
    }
}

fn key_error(text: String) -> PyErr {
    if text.is_empty() {
        return pyo3::exceptions::PyKeyError::new_err(());
    }
    let key = Python::attach(|py| {
        let literal = py
            .import("ast")
            .ok()?
            .call_method1("literal_eval", (&text,))
            .ok()
            .filter(|key| {
                key.repr()
                    .and_then(|r| r.extract::<String>())
                    .is_ok_and(|r| r == text)
            });
        if let Some(key) = literal {
            return Some(key.unbind());
        }
        static PRINTED: pyo3::sync::PyOnceLock<Option<Py<PyAny>>> = pyo3::sync::PyOnceLock::new();
        let printed = PRINTED.get_or_init(py, || {
            let globals = pyo3::types::PyDict::new(py);
            py.run(
                cr"
class KeyText(str):
    __slots__ = ()
    def __repr__(self):
        return str.__str__(self)
    def __reduce__(self):
        return (str, (str.__str__(self),))
",
                Some(&globals),
                None,
            )
            .ok()?;
            Some(globals.get_item("KeyText").ok()??.unbind())
        });
        Some(printed.as_ref()?.bind(py).call1((&text,)).ok()?.unbind())
    });
    match key {
        Some(key) => pyo3::exceptions::PyKeyError::new_err((key,)),
        None => pyo3::exceptions::PyKeyError::new_err(text),
    }
}

/// Batch verification needs the exception the scalar binding actually raises.
#[pyfunction]
#[pyo3(name = "_replay_error")]
fn replay_error(py: Python<'_>, payload: String) -> Py<PyAny> {
    error(payload).into_value(py).into_any()
}

/// The native module, kept so `error()` can name `_unpickled_error` for pickle.
static NATIVE: pyo3::sync::PyOnceLock<Py<PyModule>> = pyo3::sync::PyOnceLock::new();

/// What unpickling (or copying) an error of an original class calls: the error `error()` raises
/// for `kind: text`.
#[pyfunction]
#[pyo3(name = "_unpickled_error")]
fn unpickled_error(py: Python<'_>, kind: &str, text: &str) -> Py<PyAny> {
    error(format!("{kind}: {text}"))
        .value(py)
        .clone()
        .into_any()
        .unbind()
}

mod py_str {
    use pyo3::prelude::*;
    use pyo3::types::PyString;

    fn lone(obj: &Bound<'_, PyAny>) -> bool {
        obj.is_instance_of::<PyString>() && obj.extract::<String>().is_err()
    }

    fn refused(name: &str) -> PyErr {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "argument '{name}': str holds a lone surrogate, which a Rust String cannot hold"
        ))
    }

    #[allow(dead_code)]
    fn one(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<String> {
        obj.extract::<String>()
            .map_err(|e| if lone(obj) { refused(name) } else { e })
    }

    #[allow(dead_code)]
    fn optional(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<Option<String>> {
        if obj.is_none() {
            Ok(None)
        } else {
            one(obj, name).map(Some)
        }
    }

    #[allow(dead_code)]
    fn list(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<Vec<String>> {
        obj.extract::<Vec<String>>().map_err(|e| {
            let holds_lone = !obj.is_instance_of::<PyString>()
                && obj
                    .try_iter()
                    .is_ok_and(|items| items.flatten().any(|x| lone(&x)));
            if holds_lone { refused(name) } else { e }
        })
    }

    pub fn list_changes(obj: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
        list(obj, "changes")
    }

    pub fn one_domain(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "domain")
    }

    pub fn one_engine(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "engine")
    }

    pub fn one_filename(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "filename")
    }

    pub fn one_fingerprint(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "fingerprint")
    }

    pub fn one_input_kind(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "input_kind")
    }

    pub fn one_intent_fingerprint(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "intent_fingerprint")
    }

    pub fn one_message(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "message")
    }

    pub fn one_new_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "new_id")
    }

    pub fn one_owner_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "owner_id")
    }

    pub fn one_proposal_revision(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "proposal_revision")
    }

    pub fn one_reason(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "reason")
    }

    pub fn one_route(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "route")
    }

    pub fn one_selection_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "selection_id")
    }

    pub fn one_session_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "session_id")
    }

    pub fn one_summary(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "summary")
    }

    pub fn one_token_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "token_id")
    }

    pub fn optional_chosen(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "chosen")
    }
}

fn is_question_inner(message: String, engine: String) -> Result<bool, String> {
    let out = port::is_question(message, engine)?;
    Ok(out)
}

/// `is_question`.
#[pyfunction]
#[pyo3(name = "is_question", signature = (message, engine=String::from("")))]
fn is_question_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
) -> PyResult<bool> {
    is_question_inner(message, engine).map_err(crate::error)
}

fn classify_inner(message: String, engine: String) -> Result<String, String> {
    let out = port::classify(message, engine)?;
    Ok(out)
}

/// `classify`.
#[pyfunction]
#[pyo3(name = "classify", signature = (message, engine=String::from("")))]
fn classify_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
) -> PyResult<String> {
    classify_inner(message, engine).map_err(crate::error)
}

fn ends_with_proceed_ask_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::ends_with_proceed_ask(text)?;
    Ok(out)
}

/// `ends_with_proceed_ask`.
#[pyfunction]
#[pyo3(name = "ends_with_proceed_ask", signature = (text))]
fn ends_with_proceed_ask_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    ends_with_proceed_ask_inner(text).map_err(crate::error)
}

fn create_at_inner(
    owner_id: String,
    session_id: String,
    selection_id: String,
    token_id: String,
    canonical: Bound<'_, PyAny>,
    fingerprint: String,
    payload: Bound<'_, PyAny>,
    summary: String,
    proposal_revision: String,
    proposal_msg_count: i64,
    intent_canonical: Option<Bound<'_, PyAny>>,
    intent_fingerprint: String,
    now: f64,
    new_id: String,
) -> Result<serde_json::Value, String> {
    let canonical: serde_json::Value = crate::pyconv::FromPy::from_py(&canonical)?;
    let payload: serde_json::Value = crate::pyconv::FromPy::from_py(&payload)?;
    let intent_canonical: Option<serde_json::Value> = match &intent_canonical {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::create_at(
        owner_id,
        session_id,
        selection_id,
        token_id,
        canonical,
        fingerprint,
        payload,
        summary,
        proposal_revision,
        proposal_msg_count,
        intent_canonical,
        intent_fingerprint,
        now,
        new_id,
    )?;
    Ok(out)
}

/// `create_at`.
#[pyfunction]
#[pyo3(name = "create_at", signature = (*, owner_id, session_id, selection_id, token_id, canonical, fingerprint, payload, summary, proposal_revision, proposal_msg_count, intent_canonical=None, intent_fingerprint=String::from(""), now, new_id))]
fn create_at_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_selection_id)] selection_id: String,
    #[pyo3(from_py_with = crate::py_str::one_token_id)] token_id: String,
    canonical: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_fingerprint)] fingerprint: String,
    payload: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_summary)] summary: String,
    #[pyo3(from_py_with = crate::py_str::one_proposal_revision)] proposal_revision: String,
    proposal_msg_count: i64,
    intent_canonical: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_intent_fingerprint)] intent_fingerprint: String,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    create_at_inner(
        owner_id,
        session_id,
        selection_id,
        token_id,
        canonical,
        fingerprint,
        payload,
        summary,
        proposal_revision,
        proposal_msg_count,
        intent_canonical,
        intent_fingerprint,
        now,
        new_id,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn engineer_payload_inner(
    route: String,
    domain: String,
    patches: Option<Bound<'_, PyAny>>,
    through: bool,
    input_kind: String,
) -> Result<serde_json::Value, String> {
    let patches: Option<serde_json::Value> = match &patches {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::engineer_payload(route, domain, patches, through, input_kind)?;
    Ok(out)
}

/// `engineer_payload`.
#[pyfunction]
#[pyo3(name = "engineer_payload", signature = (route, *, domain=String::from(""), patches=None, through=false, input_kind=String::from("")))]
fn engineer_payload_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_route)] route: String,
    #[pyo3(from_py_with = crate::py_str::one_domain)] domain: String,
    patches: Option<Bound<'_, PyAny>>,
    through: bool,
    #[pyo3(from_py_with = crate::py_str::one_input_kind)] input_kind: String,
) -> PyResult<Py<PyAny>> {
    engineer_payload_inner(route, domain, patches, through, input_kind)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn is_live_at_inner(approval: Option<Bound<'_, PyAny>>, now: f64) -> Result<bool, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::is_live_at(approval, now)?;
    Ok(out)
}

/// `is_live_at`.
#[pyfunction]
#[pyo3(name = "is_live_at", signature = (approval, *, now))]
fn is_live_at_py(approval: Option<Bound<'_, PyAny>>, now: f64) -> PyResult<bool> {
    is_live_at_inner(approval, now).map_err(crate::error)
}

fn verify_at_inner(
    approval: Option<Bound<'_, PyAny>>,
    owner_id: String,
    session_id: String,
    selection: Option<Bound<'_, PyAny>>,
    user_msg_count: i64,
    now: f64,
) -> Result<serde_json::Value, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let selection: Option<serde_json::Value> = match &selection {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::verify_at(
        approval,
        owner_id,
        session_id,
        selection,
        user_msg_count,
        now,
    )?;
    Ok(out)
}

/// `verify_at`.
#[pyfunction]
#[pyo3(name = "verify_at", signature = (approval, *, owner_id, session_id, selection, user_msg_count, now))]
fn verify_at_py(
    py: Python<'_>,
    approval: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    selection: Option<Bound<'_, PyAny>>,
    user_msg_count: i64,
    now: f64,
) -> PyResult<Py<PyAny>> {
    verify_at_inner(
        approval,
        owner_id,
        session_id,
        selection,
        user_msg_count,
        now,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn defer_inner(approval: Option<Bound<'_, PyAny>>) -> Result<Option<serde_json::Value>, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::defer(approval)?;
    Ok(out)
}

/// `defer`.
#[pyfunction]
#[pyo3(name = "defer", signature = (approval))]
fn defer_py(py: Python<'_>, approval: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    defer_inner(approval)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn invalidate_at_inner(
    approval: Option<Bound<'_, PyAny>>,
    reason: String,
    now: f64,
) -> Result<Option<serde_json::Value>, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::invalidate_at(approval, reason, now)?;
    Ok(out)
}

/// `invalidate_at`.
#[pyfunction]
#[pyo3(name = "invalidate_at", signature = (approval, reason, *, now))]
fn invalidate_at_py(
    py: Python<'_>,
    approval: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_reason)] reason: String,
    now: f64,
) -> PyResult<Py<PyAny>> {
    invalidate_at_inner(approval, reason, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn part_reopened_inner(
    approval: Option<Bound<'_, PyAny>>,
) -> Result<Option<serde_json::Value>, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::part_reopened(approval)?;
    Ok(out)
}

/// `part_reopened`.
#[pyfunction]
#[pyo3(name = "part_reopened", signature = (approval))]
fn part_reopened_py(py: Python<'_>, approval: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    part_reopened_inner(approval)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn revivable_at_inner(
    approval: Option<Bound<'_, PyAny>>,
    user_msg_count: i64,
    now: f64,
) -> Result<bool, String> {
    let approval: Option<serde_json::Value> = match &approval {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::revivable_at(approval, user_msg_count, now)?;
    Ok(out)
}

/// `revivable_at`.
#[pyfunction]
#[pyo3(name = "revivable_at", signature = (approval, *, user_msg_count, now))]
fn revivable_at_py(
    approval: Option<Bound<'_, PyAny>>,
    user_msg_count: i64,
    now: f64,
) -> PyResult<bool> {
    revivable_at_inner(approval, user_msg_count, now).map_err(crate::error)
}

fn revive_inner(
    approval: Bound<'_, PyAny>,
    user_msg_count: i64,
) -> Result<serde_json::Value, String> {
    let approval: serde_json::Value = crate::pyconv::FromPy::from_py(&approval)?;
    let out = port::revive(approval, user_msg_count)?;
    Ok(out)
}

/// `revive`.
#[pyfunction]
#[pyo3(name = "revive", signature = (approval, *, user_msg_count))]
fn revive_py(
    py: Python<'_>,
    approval: Bound<'_, PyAny>,
    user_msg_count: i64,
) -> PyResult<Py<PyAny>> {
    revive_inner(approval, user_msg_count)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn rearm_at_inner(
    approval: Bound<'_, PyAny>,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<serde_json::Value, String> {
    let approval: serde_json::Value = crate::pyconv::FromPy::from_py(&approval)?;
    let out = port::rearm_at(approval, user_msg_count, now, new_id)?;
    Ok(out)
}

/// `rearm_at`.
#[pyfunction]
#[pyo3(name = "rearm_at", signature = (approval, *, user_msg_count, now, new_id))]
fn rearm_at_py(
    py: Python<'_>,
    approval: Bound<'_, PyAny>,
    user_msg_count: i64,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    rearm_at_inner(approval, user_msg_count, now, new_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn changes_between_inner(
    before: Option<Bound<'_, PyAny>>,
    after: Option<Bound<'_, PyAny>>,
    limit: i64,
) -> Result<Vec<String>, String> {
    let before: Option<serde_json::Value> = match &before {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let after: Option<serde_json::Value> = match &after {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::changes_between(before, after, limit)?;
    Ok(out)
}

/// `changes_between`.
#[pyfunction]
#[pyo3(name = "changes_between", signature = (before, after, *, limit=6))]
fn changes_between_py(
    before: Option<Bound<'_, PyAny>>,
    after: Option<Bound<'_, PyAny>>,
    limit: i64,
) -> PyResult<Vec<String>> {
    changes_between_inner(before, after, limit).map_err(crate::error)
}

fn changed_line_inner(changes: Vec<String>, since_run: bool) -> Result<String, String> {
    let out = port::changed_line(changes, since_run)?;
    Ok(out)
}

/// `changed_line`.
#[pyfunction]
#[pyo3(name = "changed_line", signature = (changes, *, since_run=false))]
fn changed_line_py(
    #[pyo3(from_py_with = crate::py_str::list_changes)] changes: Vec<String>,
    since_run: bool,
) -> PyResult<String> {
    changed_line_inner(changes, since_run).map_err(crate::error)
}

fn builder_payload_inner(approval: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let approval: serde_json::Value = crate::pyconv::FromPy::from_py(&approval)?;
    let out = port::builder_payload(approval)?;
    Ok(out)
}

/// `builder_payload`.
#[pyfunction]
#[pyo3(name = "builder_payload", signature = (approval))]
fn builder_payload_py(py: Python<'_>, approval: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    builder_payload_inner(approval)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn dispatched_card_inner(gate: Bound<'_, PyAny>) -> Result<Option<serde_json::Value>, String> {
    let gate: serde_json::Value = crate::pyconv::FromPy::from_py(&gate)?;
    let out = port::dispatched_card(gate)?;
    Ok(out)
}

/// `dispatched_card`.
#[pyfunction]
#[pyo3(name = "dispatched_card", signature = (gate))]
fn dispatched_card_py(py: Python<'_>, gate: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    dispatched_card_inner(gate)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn engine_provenance_event_inner(approved: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let approved: serde_json::Value = crate::pyconv::FromPy::from_py(&approved)?;
    let out = port::engine_provenance_event(approved)?;
    Ok(out)
}

/// `engine_provenance_event`.
#[pyfunction]
#[pyo3(name = "engine_provenance_event", signature = (approved))]
fn engine_provenance_event_py(py: Python<'_>, approved: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    engine_provenance_event_inner(approved)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn payload_mismatch_data_inner(
    payload: Bound<'_, PyAny>,
    snapshot: Bound<'_, PyAny>,
    source_identity: Option<Bound<'_, PyAny>>,
) -> Result<Option<serde_json::Value>, String> {
    let payload: serde_json::Value = crate::pyconv::FromPy::from_py(&payload)?;
    let snapshot: serde_json::Value = crate::pyconv::FromPy::from_py(&snapshot)?;
    let source_identity: Option<serde_json::Value> = match &source_identity {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::payload_mismatch_data(payload, snapshot, source_identity)?;
    Ok(out)
}

/// `payload_mismatch_data`.
#[pyfunction]
#[pyo3(name = "payload_mismatch_data", signature = (payload, snapshot, source_identity=None))]
fn payload_mismatch_data_py(
    py: Python<'_>,
    payload: Bound<'_, PyAny>,
    snapshot: Bound<'_, PyAny>,
    source_identity: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    payload_mismatch_data_inner(payload, snapshot, source_identity)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn repair_goal_for_inner(
    approved: Bound<'_, PyAny>,
    confirmed: Bound<'_, PyAny>,
    bypass_allowed: bool,
    chosen: Option<String>,
) -> Result<serde_json::Value, String> {
    let approved: serde_json::Value = crate::pyconv::FromPy::from_py(&approved)?;
    let confirmed: serde_json::Value = crate::pyconv::FromPy::from_py(&confirmed)?;
    let out = port::repair_goal_for(approved, confirmed, bypass_allowed, chosen)?;
    Ok(out)
}

/// `repair_goal_for`.
#[pyfunction]
#[pyo3(name = "repair_goal_for", signature = (approved, confirmed, *, bypass_allowed, chosen=None))]
fn repair_goal_for_py(
    py: Python<'_>,
    approved: Bound<'_, PyAny>,
    confirmed: Bound<'_, PyAny>,
    bypass_allowed: bool,
    #[pyo3(from_py_with = crate::py_str::optional_chosen)] chosen: Option<String>,
) -> PyResult<Py<PyAny>> {
    repair_goal_for_inner(approved, confirmed, bypass_allowed, chosen)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn accepted_line_inner(
    filename: String,
    job_id: Bound<'_, PyAny>,
    repair_goal: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let job_id: serde_json::Value = crate::pyconv::FromPy::from_py(&job_id)?;
    let repair_goal: Option<serde_json::Value> = match &repair_goal {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::accepted_line(filename, job_id, repair_goal)?;
    Ok(out)
}

/// `accepted_line`.
#[pyfunction]
#[pyo3(name = "accepted_line", signature = (filename, job_id, repair_goal))]
fn accepted_line_py(
    #[pyo3(from_py_with = crate::py_str::one_filename)] filename: String,
    job_id: Bound<'_, PyAny>,
    repair_goal: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    accepted_line_inner(filename, job_id, repair_goal).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::classify_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ends_with_proceed_ask_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::create_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engineer_payload_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_live_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::verify_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::defer_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::invalidate_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::part_reopened_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::revivable_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::revive_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::rearm_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::changes_between_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::changed_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::builder_payload_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::dispatched_card_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engine_provenance_event_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::payload_mismatch_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_goal_for_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::accepted_line_py, m)?)?;
    Ok(())
}
