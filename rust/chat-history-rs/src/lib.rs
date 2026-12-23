//! Python bindings for `src/meshpipeline/application/chat_history.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.agents.intake.message_runs",
            "meshpipeline.application.engineer_state",
            "meshpipeline.contracts.engine_text",
            "meshpipeline.contracts.user_notes",
            "meshpipeline.persistence.job_state",
            "typing",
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
        // The builtin Unicode error class a value is one of: its slots are what str() reads.
        let unicode_base = |value: &Bound<'_, PyAny>| {
            [
                "UnicodeDecodeError",
                "UnicodeEncodeError",
                "UnicodeTranslateError",
            ]
            .into_iter()
            .find_map(|name| {
                let base = builtins.getattr(name).ok()?;
                value.is_instance(&base).ok()?.then_some(base)
            })
        };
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
                    // A Unicode error made without its initializer has empty slots: the builtin
                    // class's own initializer fills them from args.
                    if let Some(unicode) = unicode_base(&value) {
                        let mut items = vec![value.clone()];
                        items.extend(tuple.iter());
                        let init = unicode.getattr("__init__").ok()?;
                        let _ = init.call1(pyo3::types::PyTuple::new(py, items).ok()?);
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
            // A codec's error handler may move a Unicode error's start, end and reason after its
            // args were set, and str() renders the fields. Each is set through the builtin
            // class's own slot, never a subclass's property; one the class cannot hold is an
            // error that says so, not a ValueError of the raw text.
            if let Some(unicode) = unicode_base(&value) {
                let decode = unicode.is(&builtins.getattr("UnicodeDecodeError").ok()?);
                let lookup = py.import("inspect").ok()?.getattr("getattr_static").ok()?;
                for key in ["encoding", "object", "start", "end", "reason"] {
                    let Some(v) = error.get(key) else { continue };
                    let restored = pyconv::to_py(py, v).ok()?.into_bound(py);
                    // (only the slots str() reads as a type are checked: start and end are ints, the object
                    // bytes for a decode error and a str otherwise; CPython takes any reason or encoding and
                    // renders it, so those pass as they are)
                    let (fits, want) = match key {
                        "start" | "end" => {
                            (restored.is_instance_of::<pyo3::types::PyInt>(), "an int")
                        }
                        "object" if decode => {
                            (restored.is_instance_of::<pyo3::types::PyBytes>(), "bytes")
                        }
                        "object" => (restored.is_instance_of::<PyString>(), "a str"),
                        _ => (true, "any value"),
                    };
                    let refused = if fits {
                        lookup
                            .call1((&unicode, key))
                            .and_then(|field| field.call_method1("__set__", (&value, &restored)))
                            .err()
                            .map(|e| e.to_string())
                    } else {
                        Some(format!("{key} must be {want}"))
                    };
                    if let Some(why) = refused {
                        let shown = restored.repr().map(|r| r.to_string()).unwrap_or_default();
                        return Some(pyo3::exceptions::PyTypeError::new_err(format!(
                            "rust-anything: the port raised {kind} with {key}={shown}, which it cannot hold: {why}"
                        )));
                    }
                }
                // A field JSON cannot carry back as it was (an object the recorder kept as its repr or
                // attrs) renders as something else: where the builtin str() renders the fields, the
                // exception must read as the recorded message, or it says so.
                let restored_any = ["encoding", "object", "start", "end", "reason"]
                    .into_iter()
                    .any(|key| error.get(key).is_some());
                let own_str = value
                    .get_type()
                    .getattr("__str__")
                    .ok()?
                    .is(&unicode.getattr("__str__").ok()?);
                if restored_any && own_str {
                    let now = value.str().map(|s| s.to_string()).unwrap_or_default();
                    if now != text.to_string() {
                        return Some(pyo3::exceptions::PyTypeError::new_err(format!(
                            "rust-anything: the port raised {kind} whose fields render as {now:?}, not as the recorded message {:?}",
                            text.to_string()
                        )));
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
        "meshpipeline.agents.intake.message_runs",
        "meshpipeline.application.engineer_state",
        "meshpipeline.contracts.engine_text",
        "meshpipeline.contracts.user_notes",
        "meshpipeline.persistence.job_state",
        "typing",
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

fn waits_inner(card: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let card: Option<serde_json::Value> = match &card {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::waits(card)?;
    Ok(out)
}

/// `waits`.
#[pyfunction]
#[pyo3(name = "waits", signature = (card))]
fn waits_py(card: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    waits_inner(card).map_err(crate::error)
}

fn opus_brief_inner() -> Result<serde_json::Value, String> {
    let out = port::opus_brief()?;
    Ok(out)
}

/// `opus_brief`.
#[pyfunction]
#[pyo3(name = "opus_brief", signature = ())]
fn opus_brief_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    opus_brief_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn history_messages_inner(messages: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::history_messages(messages)?;
    Ok(out)
}

/// `history_messages`.
#[pyfunction]
#[pyo3(name = "history_messages", signature = (messages))]
fn history_messages_py(py: Python<'_>, messages: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    history_messages_inner(messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn history_body_inner(
    session_id: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
    choices: Bound<'_, PyAny>,
    brief: Option<Bound<'_, PyAny>>,
    filename: Bound<'_, PyAny>,
    card: Option<Bound<'_, PyAny>>,
    job_id: Option<Bound<'_, PyAny>>,
    last_job_id: Option<Bound<'_, PyAny>>,
    engineer_reply: Option<Bound<'_, PyAny>>,
    restage: Bound<'_, PyAny>,
    opus: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let session_id: serde_json::Value = crate::pyconv::FromPy::from_py(&session_id)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let choices: serde_json::Value = crate::pyconv::FromPy::from_py(&choices)?;
    let brief: Option<serde_json::Value> = match &brief {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let filename: serde_json::Value = crate::pyconv::FromPy::from_py(&filename)?;
    let card: Option<serde_json::Value> = match &card {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let job_id: Option<serde_json::Value> = match &job_id {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let last_job_id: Option<serde_json::Value> = match &last_job_id {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let engineer_reply: Option<serde_json::Value> = match &engineer_reply {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let restage: serde_json::Value = crate::pyconv::FromPy::from_py(&restage)?;
    let opus: serde_json::Value = crate::pyconv::FromPy::from_py(&opus)?;
    let out = port::history_body(
        session_id,
        messages,
        choices,
        brief,
        filename,
        card,
        job_id,
        last_job_id,
        engineer_reply,
        restage,
        opus,
    )?;
    Ok(out)
}

/// `history_body`.
#[pyfunction]
#[pyo3(name = "history_body", signature = (session_id, messages, choices, brief, filename, card, job_id, last_job_id, engineer_reply, restage, opus))]
fn history_body_py(
    py: Python<'_>,
    session_id: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
    choices: Bound<'_, PyAny>,
    brief: Option<Bound<'_, PyAny>>,
    filename: Bound<'_, PyAny>,
    card: Option<Bound<'_, PyAny>>,
    job_id: Option<Bound<'_, PyAny>>,
    last_job_id: Option<Bound<'_, PyAny>>,
    engineer_reply: Option<Bound<'_, PyAny>>,
    restage: Bound<'_, PyAny>,
    opus: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    history_body_inner(
        session_id,
        messages,
        choices,
        brief,
        filename,
        card,
        job_id,
        last_job_id,
        engineer_reply,
        restage,
        opus,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn last_job_of_inner(
    job_id: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
    gate: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let job_id: serde_json::Value = crate::pyconv::FromPy::from_py(&job_id)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let gate: serde_json::Value = crate::pyconv::FromPy::from_py(&gate)?;
    let out = port::last_job_of(job_id, messages, gate)?;
    Ok(out)
}

/// `last_job_of`.
#[pyfunction]
#[pyo3(name = "last_job_of", signature = (job_id, messages, gate))]
fn last_job_of_py(
    py: Python<'_>,
    job_id: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
    gate: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    last_job_of_inner(job_id, messages, gate)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn open_again_inner(
    row: Option<Bound<'_, PyAny>>,
    declared: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let declared: serde_json::Value = crate::pyconv::FromPy::from_py(&declared)?;
    let out = port::open_again(row, declared)?;
    Ok(out)
}

/// `open_again`.
#[pyfunction]
#[pyo3(name = "open_again", signature = (row, declared))]
fn open_again_py(row: Option<Bound<'_, PyAny>>, declared: Bound<'_, PyAny>) -> PyResult<bool> {
    open_again_inner(row, declared).map_err(crate::error)
}

fn owed_keys_inner(
    owed: Option<Bound<'_, PyAny>>,
    messages: Bound<'_, PyAny>,
    keys: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let owed: Option<serde_json::Value> = match &owed {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let keys: serde_json::Value = crate::pyconv::FromPy::from_py(&keys)?;
    let out = port::owed_keys(owed, messages, keys)?;
    Ok(out)
}

/// `owed_keys`.
#[pyfunction]
#[pyo3(name = "owed_keys", signature = (owed, messages, keys))]
fn owed_keys_py(
    py: Python<'_>,
    owed: Option<Bound<'_, PyAny>>,
    messages: Bound<'_, PyAny>,
    keys: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    owed_keys_inner(owed, messages, keys)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn owed_result_inner(collected: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let collected: serde_json::Value = crate::pyconv::FromPy::from_py(&collected)?;
    let out = port::owed_result(collected)?;
    Ok(out)
}

/// `owed_result`.
#[pyfunction]
#[pyo3(name = "owed_result", signature = (collected))]
fn owed_result_py(py: Python<'_>, collected: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    owed_result_inner(collected)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn unasked_kept_inner(
    done: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let done: serde_json::Value = crate::pyconv::FromPy::from_py(&done)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::unasked_kept(done, messages)?;
    Ok(out)
}

/// `unasked_kept`.
#[pyfunction]
#[pyo3(name = "unasked_kept", signature = (done, messages))]
fn unasked_kept_py(
    py: Python<'_>,
    done: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    unasked_kept_inner(done, messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn reply_kept_inner(messages: Bound<'_, PyAny>, key: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let key: serde_json::Value = crate::pyconv::FromPy::from_py(&key)?;
    let out = port::reply_kept(messages, key)?;
    Ok(out)
}

/// `reply_kept`.
#[pyfunction]
#[pyo3(name = "reply_kept", signature = (messages, key))]
fn reply_kept_py(messages: Bound<'_, PyAny>, key: Bound<'_, PyAny>) -> PyResult<bool> {
    reply_kept_inner(messages, key).map_err(crate::error)
}

fn doing_of_inner(
    got: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let key: serde_json::Value = crate::pyconv::FromPy::from_py(&key)?;
    let out = port::doing_of(got, key)?;
    Ok(out)
}

/// `doing_of`.
#[pyfunction]
#[pyo3(name = "doing_of", signature = (got, key))]
fn doing_of_py(
    py: Python<'_>,
    got: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    doing_of_inner(got, key)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn collect_step_inner(
    key: Bound<'_, PyAny>,
    got: Option<Bound<'_, PyAny>>,
    un: Option<Bound<'_, PyAny>>,
    now: f64,
) -> Result<serde_json::Value, String> {
    let key: serde_json::Value = crate::pyconv::FromPy::from_py(&key)?;
    let got: Option<serde_json::Value> = match &got {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let un: Option<serde_json::Value> = match &un {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::collect_step(key, got, un, now)?;
    Ok(out)
}

/// `collect_step`.
#[pyfunction]
#[pyo3(name = "collect_step", signature = (key, got, un, now))]
fn collect_step_py(
    py: Python<'_>,
    key: Bound<'_, PyAny>,
    got: Option<Bound<'_, PyAny>>,
    un: Option<Bound<'_, PyAny>>,
    now: f64,
) -> PyResult<Py<PyAny>> {
    collect_step_inner(key, got, un, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn with_doing_inner(
    answer: Bound<'_, PyAny>,
    words: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let answer: serde_json::Value = crate::pyconv::FromPy::from_py(&answer)?;
    let words: serde_json::Value = crate::pyconv::FromPy::from_py(&words)?;
    let out = port::with_doing(answer, words)?;
    Ok(out)
}

/// `with_doing`.
#[pyfunction]
#[pyo3(name = "with_doing", signature = (answer, words))]
fn with_doing_py(
    py: Python<'_>,
    answer: Bound<'_, PyAny>,
    words: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    with_doing_inner(answer, words)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn ended_reply_inner(
    status: Bound<'_, PyAny>,
    got: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let status: serde_json::Value = crate::pyconv::FromPy::from_py(&status)?;
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let out = port::ended_reply(status, got)?;
    Ok(out)
}

/// `ended_reply`.
#[pyfunction]
#[pyo3(name = "ended_reply", signature = (status, got))]
fn ended_reply_py(
    py: Python<'_>,
    status: Bound<'_, PyAny>,
    got: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    ended_reply_inner(status, got)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn planless_reply_inner(
    reply: Bound<'_, PyAny>,
    plan: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let reply: serde_json::Value = crate::pyconv::FromPy::from_py(&reply)?;
    let plan: serde_json::Value = crate::pyconv::FromPy::from_py(&plan)?;
    let out = port::planless_reply(reply, plan)?;
    Ok(out)
}

/// `planless_reply`.
#[pyfunction]
#[pyo3(name = "planless_reply", signature = (reply, plan))]
fn planless_reply_py(
    py: Python<'_>,
    reply: Bound<'_, PyAny>,
    plan: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    planless_reply_inner(reply, plan)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn collect_answer_inner(
    status: Bound<'_, PyAny>,
    reply: Bound<'_, PyAny>,
    got: Bound<'_, PyAny>,
    extras: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let status: serde_json::Value = crate::pyconv::FromPy::from_py(&status)?;
    let reply: serde_json::Value = crate::pyconv::FromPy::from_py(&reply)?;
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let extras: serde_json::Value = crate::pyconv::FromPy::from_py(&extras)?;
    let out = port::collect_answer(status, reply, got, extras)?;
    Ok(out)
}

/// `collect_answer`.
#[pyfunction]
#[pyo3(name = "collect_answer", signature = (status, reply, got, extras))]
fn collect_answer_py(
    py: Python<'_>,
    status: Bound<'_, PyAny>,
    reply: Bound<'_, PyAny>,
    got: Bound<'_, PyAny>,
    extras: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    collect_answer_inner(status, reply, got, extras)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn answer_asked_inner(rec: Bound<'_, PyAny>) -> Result<bool, String> {
    let rec: serde_json::Value = crate::pyconv::FromPy::from_py(&rec)?;
    let out = port::answer_asked(rec)?;
    Ok(out)
}

/// `answer_asked`.
#[pyfunction]
#[pyo3(name = "answer_asked", signature = (rec))]
fn answer_asked_py(rec: Bound<'_, PyAny>) -> PyResult<bool> {
    answer_asked_inner(rec).map_err(crate::error)
}

fn again_due_inner(row: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::again_due(row)?;
    Ok(out)
}

/// `again_due`.
#[pyfunction]
#[pyo3(name = "again_due", signature = (row))]
fn again_due_py(row: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    again_due_inner(row).map_err(crate::error)
}

fn pending_of_inner(
    row: Option<Bound<'_, PyAny>>,
    key: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let key: Option<serde_json::Value> = match &key {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::pending_of(row, key)?;
    Ok(out)
}

/// `pending_of`.
#[pyfunction]
#[pyo3(name = "pending_of", signature = (row, key=None))]
fn pending_of_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    key: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    pending_of_inner(row, key)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn again_answer_inner(row: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::again_answer(row)?;
    Ok(out)
}

/// `again_answer`.
#[pyfunction]
#[pyo3(name = "again_answer", signature = (row))]
fn again_answer_py(py: Python<'_>, row: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    again_answer_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn after_reply_of_inner(
    route: Option<Bound<'_, PyAny>>,
    again: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let route: Option<serde_json::Value> = match &route {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let again: Option<serde_json::Value> = match &again {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::after_reply_of(route, again)?;
    Ok(out)
}

/// `after_reply_of`.
#[pyfunction]
#[pyo3(name = "after_reply_of", signature = (route, again))]
fn after_reply_of_py(
    py: Python<'_>,
    route: Option<Bound<'_, PyAny>>,
    again: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    after_reply_of_inner(route, again)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn with_more_inner(
    got: Bound<'_, PyAny>,
    more: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let more: serde_json::Value = crate::pyconv::FromPy::from_py(&more)?;
    let out = port::with_more(got, more)?;
    Ok(out)
}

/// `with_more`.
#[pyfunction]
#[pyo3(name = "with_more", signature = (got, more))]
fn with_more_py(
    py: Python<'_>,
    got: Bound<'_, PyAny>,
    more: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    with_more_inner(got, more)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn reply_ended_inner(got: Bound<'_, PyAny>) -> Result<bool, String> {
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let out = port::reply_ended(got)?;
    Ok(out)
}

/// `reply_ended`.
#[pyfunction]
#[pyo3(name = "reply_ended", signature = (got))]
fn reply_ended_py(got: Bound<'_, PyAny>) -> PyResult<bool> {
    reply_ended_inner(got).map_err(crate::error)
}

fn reply_head_inner(
    got: Bound<'_, PyAny>,
    brief: Option<Bound<'_, PyAny>>,
    card: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let brief: Option<serde_json::Value> = match &brief {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card: Option<serde_json::Value> = match &card {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::reply_head(got, brief, card)?;
    Ok(out)
}

/// `reply_head`.
#[pyfunction]
#[pyo3(name = "reply_head", signature = (got, brief, card))]
fn reply_head_py(
    py: Python<'_>,
    got: Bound<'_, PyAny>,
    brief: Option<Bound<'_, PyAny>>,
    card: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    reply_head_inner(got, brief, card)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn followup_start_inner(
    got: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let got: serde_json::Value = crate::pyconv::FromPy::from_py(&got)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::followup_start(got, messages)?;
    Ok(out)
}

/// `followup_start`.
#[pyfunction]
#[pyo3(name = "followup_start", signature = (got, messages))]
fn followup_start_py(
    py: Python<'_>,
    got: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    followup_start_inner(got, messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn followup_asked_inner(
    opus: Option<Bound<'_, PyAny>>,
    note: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::followup_asked(opus, note)?;
    Ok(out)
}

/// `followup_asked`.
#[pyfunction]
#[pyo3(name = "followup_asked", signature = (opus, note))]
fn followup_asked_py(
    py: Python<'_>,
    opus: Option<Bound<'_, PyAny>>,
    note: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    followup_asked_inner(opus, note)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn followup_ended_inner(
    status: Bound<'_, PyAny>,
    at: Option<f64>,
    now: f64,
) -> Result<serde_json::Value, String> {
    let status: serde_json::Value = crate::pyconv::FromPy::from_py(&status)?;
    let out = port::followup_ended(status, at, now)?;
    Ok(out)
}

/// `followup_ended`.
#[pyfunction]
#[pyo3(name = "followup_ended", signature = (status, at, now))]
fn followup_ended_py(
    py: Python<'_>,
    status: Bound<'_, PyAny>,
    at: Option<f64>,
    now: f64,
) -> PyResult<Py<PyAny>> {
    followup_ended_inner(status, at, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::waits_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::opus_brief_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::history_messages_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::history_body_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::last_job_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::open_again_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::owed_keys_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::owed_result_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unasked_kept_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reply_kept_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::doing_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::collect_step_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::with_doing_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ended_reply_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::planless_reply_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::collect_answer_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::answer_asked_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::again_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::pending_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::again_answer_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::after_reply_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::with_more_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reply_ended_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reply_head_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::followup_start_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::followup_asked_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::followup_ended_py, m)?)?;
    Ok(())
}
