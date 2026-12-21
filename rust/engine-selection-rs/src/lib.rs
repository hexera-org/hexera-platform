//! Python bindings for `src/meshpipeline/agents/intake/engine_selection.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.agents.intake",
            "meshpipeline.agents.intake.turn",
            "meshpipeline.contracts.engineering_text",
            "meshpipeline.engines.registry",
            "re",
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
        "meshpipeline.agents.intake",
        "meshpipeline.agents.intake.turn",
        "meshpipeline.contracts.engineering_text",
        "meshpipeline.engines.registry",
        "re",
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

    pub fn one_current(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "current")
    }

    pub fn one_engine(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "engine")
    }

    pub fn one_latest_user_message(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "latest_user_message")
    }

    pub fn one_message(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "message")
    }

    pub fn one_new_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "new_id")
    }

    pub fn one_note(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "note")
    }

    pub fn one_owner_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "owner_id")
    }

    pub fn one_quote(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "quote")
    }

    pub fn one_reason(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "reason")
    }

    pub fn one_revision(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "revision")
    }

    pub fn one_session_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "session_id")
    }

    pub fn one_text(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "text")
    }
}

fn plain_assent_inner(engine: String, message: String) -> Result<bool, String> {
    let out = port::plain_assent(engine, message)?;
    Ok(out)
}

/// `plain_assent`.
#[pyfunction]
#[pyo3(name = "plain_assent", signature = (engine, message))]
fn plain_assent_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    plain_assent_inner(engine, message).map_err(crate::error)
}

fn declines_inner(engine: String, message: String) -> Result<bool, String> {
    let out = port::declines(engine, message)?;
    Ok(out)
}

/// `declines`.
#[pyfunction]
#[pyo3(name = "declines", signature = (engine, message))]
fn declines_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    declines_inner(engine, message).map_err(crate::error)
}

fn short_siblings_inner(engine: String) -> Result<serde_json::Value, String> {
    let out = port::short_siblings(engine)?;
    Ok(out)
}

/// `short_siblings`.
#[pyfunction]
#[pyo3(name = "short_siblings", signature = (engine))]
fn short_siblings_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
) -> PyResult<Py<PyAny>> {
    short_siblings_inner(engine)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn names_another_engine_inner(engine: String, message: String) -> Result<bool, String> {
    let out = port::names_another_engine(engine, message)?;
    Ok(out)
}

/// `names_another_engine`.
#[pyfunction]
#[pyo3(name = "names_another_engine", signature = (engine, message))]
fn names_another_engine_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    names_another_engine_inner(engine, message).map_err(crate::error)
}

fn user_chose_inner(engine: String, user_texts: Bound<'_, PyAny>) -> Result<bool, String> {
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let out = port::user_chose(engine, user_texts)?;
    Ok(out)
}

/// `user_chose`.
#[pyfunction]
#[pyo3(name = "user_chose", signature = (engine, user_texts))]
fn user_chose_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    user_texts: Bound<'_, PyAny>,
) -> PyResult<bool> {
    user_chose_inner(engine, user_texts).map_err(crate::error)
}

fn user_leans_to_inner(engine: String, user_texts: Bound<'_, PyAny>) -> Result<bool, String> {
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let out = port::user_leans_to(engine, user_texts)?;
    Ok(out)
}

/// `user_leans_to`.
#[pyfunction]
#[pyo3(name = "user_leans_to", signature = (engine, user_texts))]
fn user_leans_to_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    user_texts: Bound<'_, PyAny>,
) -> PyResult<bool> {
    user_leans_to_inner(engine, user_texts).map_err(crate::error)
}

fn state_at_inner(sel: Option<Bound<'_, PyAny>>, now: f64) -> Result<String, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::state_at(sel, now)?;
    Ok(out)
}

/// `state_at`.
#[pyfunction]
#[pyo3(name = "state_at", signature = (sel, *, now))]
fn state_at_py(sel: Option<Bound<'_, PyAny>>, now: f64) -> PyResult<String> {
    state_at_inner(sel, now).map_err(crate::error)
}

fn propose_at_inner(
    engine: String,
    session_id: String,
    owner_id: String,
    revision: String,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<serde_json::Value, String> {
    let out = port::propose_at(
        engine,
        session_id,
        owner_id,
        revision,
        user_msg_count,
        now,
        new_id,
    )?;
    Ok(out)
}

/// `propose_at`.
#[pyfunction]
#[pyo3(name = "propose_at", signature = (engine, *, session_id, owner_id, revision, user_msg_count, now, new_id))]
fn propose_at_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    user_msg_count: i64,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    propose_at_inner(
        engine,
        session_id,
        owner_id,
        revision,
        user_msg_count,
        now,
        new_id,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn select_from_structured_input_at_inner(
    engine: String,
    session_id: String,
    owner_id: String,
    revision: String,
    now: f64,
    new_id: String,
) -> Result<serde_json::Value, String> {
    let out =
        port::select_from_structured_input_at(engine, session_id, owner_id, revision, now, new_id)?;
    Ok(out)
}

/// `select_from_structured_input_at`.
#[pyfunction]
#[pyo3(name = "select_from_structured_input_at", signature = (engine, *, session_id, owner_id, revision, now, new_id))]
fn select_from_structured_input_at_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    select_from_structured_input_at_inner(engine, session_id, owner_id, revision, now, new_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn quote_is_from_user_inner(quote: String, latest_user_message: String) -> Result<bool, String> {
    let out = port::quote_is_from_user(quote, latest_user_message)?;
    Ok(out)
}

/// `quote_is_from_user`.
#[pyfunction]
#[pyo3(name = "quote_is_from_user", signature = (quote, latest_user_message))]
fn quote_is_from_user_py(
    #[pyo3(from_py_with = crate::py_str::one_quote)] quote: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
) -> PyResult<bool> {
    quote_is_from_user_inner(quote, latest_user_message).map_err(crate::error)
}

fn user_named_engine_inner(
    engine: String,
    quote: String,
    latest_user_message: String,
) -> Result<bool, String> {
    let out = port::user_named_engine(engine, quote, latest_user_message)?;
    Ok(out)
}

/// `user_named_engine`.
#[pyfunction]
#[pyo3(name = "user_named_engine", signature = (engine, quote, latest_user_message))]
fn user_named_engine_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_quote)] quote: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
) -> PyResult<bool> {
    user_named_engine_inner(engine, quote, latest_user_message).map_err(crate::error)
}

fn confirm_at_inner(
    sel: Option<Bound<'_, PyAny>>,
    session_id: String,
    owner_id: String,
    revision: String,
    quote: String,
    latest_user_message: String,
    user_msg_count: Option<i64>,
    now: f64,
) -> Result<serde_json::Value, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::confirm_at(
        sel,
        session_id,
        owner_id,
        revision,
        quote,
        latest_user_message,
        user_msg_count,
        now,
    )?;
    Ok(out)
}

/// `confirm_at`.
#[pyfunction]
#[pyo3(name = "confirm_at", signature = (sel, *, session_id, owner_id, revision, quote, latest_user_message, user_msg_count=None, now))]
fn confirm_at_py(
    py: Python<'_>,
    sel: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    #[pyo3(from_py_with = crate::py_str::one_quote)] quote: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
    user_msg_count: Option<i64>,
    now: f64,
) -> PyResult<Py<PyAny>> {
    confirm_at_inner(
        sel,
        session_id,
        owner_id,
        revision,
        quote,
        latest_user_message,
        user_msg_count,
        now,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn leaves_it_to_us_inner(engine: String, message: String) -> Result<bool, String> {
    let out = port::leaves_it_to_us(engine, message)?;
    Ok(out)
}

/// `leaves_it_to_us`.
#[pyfunction]
#[pyo3(name = "leaves_it_to_us", signature = (engine, message))]
fn leaves_it_to_us_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    leaves_it_to_us_inner(engine, message).map_err(crate::error)
}

fn confirm_by_assent_at_inner(
    sel: Option<Bound<'_, PyAny>>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    user_msg_count: i64,
    now: f64,
) -> Result<Option<serde_json::Value>, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::confirm_by_assent_at(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        user_msg_count,
        now,
    )?;
    Ok(out)
}

/// `confirm_by_assent_at`.
#[pyfunction]
#[pyo3(name = "confirm_by_assent_at", signature = (sel, *, session_id, owner_id, revision, latest_user_message, user_msg_count, now))]
fn confirm_by_assent_at_py(
    py: Python<'_>,
    sel: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
    user_msg_count: i64,
    now: f64,
) -> PyResult<Py<PyAny>> {
    confirm_by_assent_at_inner(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        user_msg_count,
        now,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn choose_listed_at_inner(
    sel: Option<Bound<'_, PyAny>>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<Option<serde_json::Value>, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::choose_listed_at(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        user_msg_count,
        now,
        new_id,
    )?;
    Ok(out)
}

/// `choose_listed_at`.
#[pyfunction]
#[pyo3(name = "choose_listed_at", signature = (sel, *, session_id, owner_id, revision, latest_user_message, user_msg_count, now, new_id))]
fn choose_listed_at_py(
    py: Python<'_>,
    sel: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
    user_msg_count: i64,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    choose_listed_at_inner(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        user_msg_count,
        now,
        new_id,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn switch_by_words_at_inner(
    sel: Option<Bound<'_, PyAny>>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    now: f64,
    new_id: String,
) -> Result<Option<serde_json::Value>, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::switch_by_words_at(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        now,
        new_id,
    )?;
    Ok(out)
}

/// `switch_by_words_at`.
#[pyfunction]
#[pyo3(name = "switch_by_words_at", signature = (sel, *, session_id, owner_id, revision, latest_user_message, now, new_id))]
fn switch_by_words_at_py(
    py: Python<'_>,
    sel: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    #[pyo3(from_py_with = crate::py_str::one_revision)] revision: String,
    #[pyo3(from_py_with = crate::py_str::one_latest_user_message)] latest_user_message: String,
    now: f64,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    switch_by_words_at_inner(
        sel,
        session_id,
        owner_id,
        revision,
        latest_user_message,
        now,
        new_id,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn engine_chosen_in_inner(text: String, with_words: bool) -> Result<String, String> {
    let out = port::engine_chosen_in(text, with_words)?;
    Ok(out)
}

/// `engine_chosen_in`.
#[pyfunction]
#[pyo3(name = "engine_chosen_in", signature = (text, *, with_words=false))]
fn engine_chosen_in_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    with_words: bool,
) -> PyResult<String> {
    engine_chosen_in_inner(text, with_words).map_err(crate::error)
}

fn note_chooses_engine_inner(note: String, current: String) -> Result<String, String> {
    let out = port::note_chooses_engine(note, current)?;
    Ok(out)
}

/// `note_chooses_engine`.
#[pyfunction]
#[pyo3(name = "note_chooses_engine", signature = (note, current))]
fn note_chooses_engine_py(
    #[pyo3(from_py_with = crate::py_str::one_note)] note: String,
    #[pyo3(from_py_with = crate::py_str::one_current)] current: String,
) -> PyResult<String> {
    note_chooses_engine_inner(note, current).map_err(crate::error)
}

fn verify_confirmed_at_inner(
    sel: Option<Bound<'_, PyAny>>,
    engine: String,
    session_id: String,
    owner_id: String,
    now: f64,
) -> Result<serde_json::Value, String> {
    let sel: Option<serde_json::Value> = match &sel {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::verify_confirmed_at(sel, engine, session_id, owner_id, now)?;
    Ok(out)
}

/// `verify_confirmed_at`.
#[pyfunction]
#[pyo3(name = "verify_confirmed_at", signature = (sel, engine, *, session_id, owner_id, now))]
fn verify_confirmed_at_py(
    py: Python<'_>,
    sel: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_session_id)] session_id: String,
    #[pyo3(from_py_with = crate::py_str::one_owner_id)] owner_id: String,
    now: f64,
) -> PyResult<Py<PyAny>> {
    verify_confirmed_at_inner(sel, engine, session_id, owner_id, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn proposal_reason_inner(engine: String, reason: Bound<'_, PyAny>) -> Result<String, String> {
    let reason: serde_json::Value = crate::pyconv::FromPy::from_py(&reason)?;
    let out = port::proposal_reason(engine, reason)?;
    Ok(out)
}

/// `proposal_reason`.
#[pyfunction]
#[pyo3(name = "proposal_reason", signature = (engine, reason))]
fn proposal_reason_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    reason: Bound<'_, PyAny>,
) -> PyResult<String> {
    proposal_reason_inner(engine, reason).map_err(crate::error)
}

fn render_selection_statement_inner(engine: String, reason: String) -> Result<String, String> {
    let out = port::render_selection_statement(engine, reason)?;
    Ok(out)
}

/// `render_selection_statement`.
#[pyfunction]
#[pyo3(name = "render_selection_statement", signature = (engine, reason=String::from("")))]
fn render_selection_statement_py(
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
    #[pyo3(from_py_with = crate::py_str::one_reason)] reason: String,
) -> PyResult<String> {
    render_selection_statement_inner(engine, reason).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plain_assent_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::declines_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::short_siblings_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::names_another_engine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::user_chose_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::user_leans_to_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::state_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::propose_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(
        crate::select_from_structured_input_at_py,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(crate::quote_is_from_user_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::user_named_engine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::confirm_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::leaves_it_to_us_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::confirm_by_assent_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::choose_listed_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::switch_by_words_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engine_chosen_in_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::note_chooses_engine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::verify_confirmed_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::proposal_reason_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::render_selection_statement_py, m)?)?;
    Ok(())
}
