//! Python bindings for `src/meshpipeline/application/engineer_owner.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "dataclasses",
            "logging",
            "meshpipeline.application",
            "meshpipeline.application.card_rules",
            "meshpipeline.application.card_view",
            "meshpipeline.application.plan_record",
            "meshpipeline.contracts.intake_formats",
            "meshpipeline.engines",
            "types",
            "typing",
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
        "dataclasses",
        "logging",
        "meshpipeline.application",
        "meshpipeline.application.card_rules",
        "meshpipeline.application.card_view",
        "meshpipeline.application.plan_record",
        "meshpipeline.contracts.intake_formats",
        "meshpipeline.engines",
        "types",
        "typing",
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

fn route_read_fields_inner(session: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let out = port::route_read_fields(session)?;
    Ok(out)
}

/// `route_read_fields`.
#[pyfunction]
#[pyo3(name = "route_read_fields", signature = (session))]
fn route_read_fields_py(py: Python<'_>, session: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    route_read_fields_inner(session)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn route_state_data_inner(session: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let out = port::route_state_data(session)?;
    Ok(out)
}

/// `route_state_data`.
#[pyfunction]
#[pyo3(name = "route_state_data", signature = (session))]
fn route_state_data_py(py: Python<'_>, session: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    route_state_data_inner(session)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn owns_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let settled: serde_json::Value = crate::pyconv::FromPy::from_py(&settled)?;
    let out = port::owns_data(session, source, choice, settled)?;
    Ok(out)
}

/// `owns_data`.
#[pyfunction]
#[pyo3(name = "owns_data", signature = (session, source, choice, settled))]
fn owns_data_py(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> PyResult<bool> {
    owns_data_inner(session, source, choice, settled).map_err(crate::error)
}

fn unknown_owner_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::unknown_owner_data(session, source)?;
    Ok(out)
}

/// `unknown_owner_data`.
#[pyfunction]
#[pyo3(name = "unknown_owner_data", signature = (session, source))]
fn unknown_owner_data_py(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
) -> PyResult<bool> {
    unknown_owner_data_inner(session, source).map_err(crate::error)
}

fn applies_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let settled: serde_json::Value = crate::pyconv::FromPy::from_py(&settled)?;
    let out = port::applies_data(session, source, choice, settled)?;
    Ok(out)
}

/// `applies_data`.
#[pyfunction]
#[pyo3(name = "applies_data", signature = (session, source, choice, settled))]
fn applies_data_py(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> PyResult<bool> {
    applies_data_inner(session, source, choice, settled).map_err(crate::error)
}

fn handed_off_data_inner(
    session: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let settled: serde_json::Value = crate::pyconv::FromPy::from_py(&settled)?;
    let out = port::handed_off_data(session, settled)?;
    Ok(out)
}

/// `handed_off_data`.
#[pyfunction]
#[pyo3(name = "handed_off_data", signature = (session, settled))]
fn handed_off_data_py(session: Bound<'_, PyAny>, settled: Bound<'_, PyAny>) -> PyResult<bool> {
    handed_off_data_inner(session, settled).map_err(crate::error)
}

fn solid_path_data_inner(
    session: Bound<'_, PyAny>,
    choice: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let out = port::solid_path_data(session, choice)?;
    Ok(out)
}

/// `solid_path_data`.
#[pyfunction]
#[pyo3(name = "solid_path_data", signature = (session, choice))]
fn solid_path_data_py(session: Bound<'_, PyAny>, choice: Bound<'_, PyAny>) -> PyResult<bool> {
    solid_path_data_inner(session, choice).map_err(crate::error)
}

fn cfd_path_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::cfd_path_data(session, source)?;
    Ok(out)
}

/// `cfd_path_data`.
#[pyfunction]
#[pyo3(name = "cfd_path_data", signature = (session, source))]
fn cfd_path_data_py(session: Bound<'_, PyAny>, source: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    cfd_path_data_inner(session, source).map_err(crate::error)
}

fn flow_through_data_inner(session: Bound<'_, PyAny>) -> Result<bool, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let out = port::flow_through_data(session)?;
    Ok(out)
}

/// `flow_through_data`.
#[pyfunction]
#[pyo3(name = "flow_through_data", signature = (session))]
fn flow_through_data_py(session: Bound<'_, PyAny>) -> PyResult<bool> {
    flow_through_data_inner(session).map_err(crate::error)
}

fn purpose_of_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> Result<String, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let settled: serde_json::Value = crate::pyconv::FromPy::from_py(&settled)?;
    let out = port::purpose_of_data(session, source, choice, settled)?;
    Ok(out)
}

/// `purpose_of_data`.
#[pyfunction]
#[pyo3(name = "purpose_of_data", signature = (session, source, choice, settled))]
fn purpose_of_data_py(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> PyResult<String> {
    purpose_of_data_inner(session, source, choice, settled).map_err(crate::error)
}

fn generic_upload_inner(source: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::generic_upload(source)?;
    Ok(out)
}

/// `generic_upload`.
#[pyfunction]
#[pyo3(name = "generic_upload", signature = (source))]
fn generic_upload_py(source: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    generic_upload_inner(source).map_err(crate::error)
}

fn stage_says_solid_inner(choice: Bound<'_, PyAny>) -> Result<bool, String> {
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let out = port::stage_says_solid(choice)?;
    Ok(out)
}

/// `stage_says_solid`.
#[pyfunction]
#[pyo3(name = "stage_says_solid", signature = (choice))]
fn stage_says_solid_py(choice: Bound<'_, PyAny>) -> PyResult<bool> {
    stage_says_solid_inner(choice).map_err(crate::error)
}

fn early_route_data_inner(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> Result<Option<String>, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let settled: serde_json::Value = crate::pyconv::FromPy::from_py(&settled)?;
    let out = port::early_route_data(session, source, choice, settled)?;
    Ok(out)
}

/// `early_route_data`.
#[pyfunction]
#[pyo3(name = "early_route_data", signature = (session, source, choice, settled))]
fn early_route_data_py(
    session: Bound<'_, PyAny>,
    source: Option<Bound<'_, PyAny>>,
    choice: Bound<'_, PyAny>,
    settled: Bound<'_, PyAny>,
) -> PyResult<Option<String>> {
    early_route_data_inner(session, source, choice, settled).map_err(crate::error)
}

fn missing_of_inner(
    row: Option<Bound<'_, PyAny>>,
    facts: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let facts: serde_json::Value = crate::pyconv::FromPy::from_py(&facts)?;
    let out = port::missing_of(row, facts)?;
    Ok(out)
}

/// `missing_of`.
#[pyfunction]
#[pyo3(name = "missing_of", signature = (row, facts))]
fn missing_of_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    facts: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    missing_of_inner(row, facts)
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
    m.add_function(wrap_pyfunction!(crate::route_read_fields_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::route_state_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::owns_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unknown_owner_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::applies_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::handed_off_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::solid_path_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cfd_path_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::flow_through_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::purpose_of_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::generic_upload_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_says_solid_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::early_route_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::missing_of_py, m)?)?;
    Ok(())
}
