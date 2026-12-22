//! Python bindings for `src/meshpipeline/application/confirmation_records.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "math",
            "meshpipeline.application.confirmation_openings",
            "meshpipeline.application.confirmation_words",
            "meshpipeline.application.geometry_declaration",
            "meshpipeline.contracts.geometry_fields",
            "re",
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
        "math",
        "meshpipeline.application.confirmation_openings",
        "meshpipeline.application.confirmation_words",
        "meshpipeline.application.geometry_declaration",
        "meshpipeline.contracts.geometry_fields",
        "re",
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

fn check_said_lines_inner(record: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::check_said_lines(record)?;
    Ok(out)
}

/// `check_said_lines`.
#[pyfunction]
#[pyo3(name = "check_said_lines", signature = (record))]
fn check_said_lines_py(py: Python<'_>, record: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    check_said_lines_inner(record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn air_region_said_inner(record: Bound<'_, PyAny>) -> Result<Option<bool>, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::air_region_said(record)?;
    Ok(out)
}

/// `air_region_said`.
#[pyfunction]
#[pyo3(name = "air_region_said", signature = (record))]
fn air_region_said_py(record: Bound<'_, PyAny>) -> PyResult<Option<bool>> {
    air_region_said_inner(record).map_err(crate::error)
}

fn air_region_found_inner(scout: Bound<'_, PyAny>) -> Result<bool, String> {
    let scout: serde_json::Value = crate::pyconv::FromPy::from_py(&scout)?;
    let out = port::air_region_found(scout)?;
    Ok(out)
}

/// `air_region_found`.
#[pyfunction]
#[pyo3(name = "air_region_found", signature = (scout))]
fn air_region_found_py(scout: Bound<'_, PyAny>) -> PyResult<bool> {
    air_region_found_inner(scout).map_err(crate::error)
}

fn repair_goal_of_inner(record: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::repair_goal_of(record)?;
    Ok(out)
}

/// `repair_goal_of`.
#[pyfunction]
#[pyo3(name = "repair_goal_of", signature = (record))]
fn repair_goal_of_py(py: Python<'_>, record: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    repair_goal_of_inner(record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn up_axis_of_inner(record: Bound<'_, PyAny>) -> Result<String, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::up_axis_of(record)?;
    Ok(out)
}

/// `up_axis_of`.
#[pyfunction]
#[pyo3(name = "up_axis_of", signature = (record))]
fn up_axis_of_py(record: Bound<'_, PyAny>) -> PyResult<String> {
    up_axis_of_inner(record).map_err(crate::error)
}

fn reference_length_typed_of_inner(record: Bound<'_, PyAny>) -> Result<Option<bool>, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::reference_length_typed_of(record)?;
    Ok(out)
}

/// `reference_length_typed_of`.
#[pyfunction]
#[pyo3(name = "reference_length_typed_of", signature = (record))]
fn reference_length_typed_of_py(record: Bound<'_, PyAny>) -> PyResult<Option<bool>> {
    reference_length_typed_of_inner(record).map_err(crate::error)
}

fn opening_names_of_inner(record: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::opening_names_of(record)?;
    Ok(out)
}

/// `opening_names_of`.
#[pyfunction]
#[pyo3(name = "opening_names_of", signature = (record))]
fn opening_names_of_py(py: Python<'_>, record: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    opening_names_of_inner(record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn port_locations_of_inner(record: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::port_locations_of(record)?;
    Ok(out)
}

/// `port_locations_of`.
#[pyfunction]
#[pyo3(name = "port_locations_of", signature = (record))]
fn port_locations_of_py(py: Python<'_>, record: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    port_locations_of_inner(record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn sizeless_record_inner(
    record: Bound<'_, PyAny>,
    scale_to_metres: Bound<'_, PyAny>,
    unit: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let scale_to_metres: serde_json::Value = crate::pyconv::FromPy::from_py(&scale_to_metres)?;
    let unit: serde_json::Value = crate::pyconv::FromPy::from_py(&unit)?;
    let out = port::sizeless_record(record, scale_to_metres, unit)?;
    Ok(out)
}

/// `sizeless_record`.
#[pyfunction]
#[pyo3(name = "sizeless_record", signature = (record, *, scale_to_metres, unit))]
fn sizeless_record_py(
    py: Python<'_>,
    record: Bound<'_, PyAny>,
    scale_to_metres: Bound<'_, PyAny>,
    unit: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    sizeless_record_inner(record, scale_to_metres, unit)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn confirmed_record_inner(
    confirmed_at: Bound<'_, PyAny>,
    owner_id: Bound<'_, PyAny>,
    message: Bound<'_, PyAny>,
    patches: Bound<'_, PyAny>,
    body: Bound<'_, PyAny>,
    scale: Bound<'_, PyAny>,
    source_id: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let confirmed_at: serde_json::Value = crate::pyconv::FromPy::from_py(&confirmed_at)?;
    let owner_id: serde_json::Value = crate::pyconv::FromPy::from_py(&owner_id)?;
    let message: serde_json::Value = crate::pyconv::FromPy::from_py(&message)?;
    let patches: serde_json::Value = crate::pyconv::FromPy::from_py(&patches)?;
    let body: serde_json::Value = crate::pyconv::FromPy::from_py(&body)?;
    let scale: serde_json::Value = crate::pyconv::FromPy::from_py(&scale)?;
    let source_id: serde_json::Value = crate::pyconv::FromPy::from_py(&source_id)?;
    let out = port::confirmed_record(
        confirmed_at,
        owner_id,
        message,
        patches,
        body,
        scale,
        source_id,
    )?;
    Ok(out)
}

/// `confirmed_record`.
#[pyfunction]
#[pyo3(name = "confirmed_record", signature = (confirmed_at, owner_id, message, patches, body, scale, source_id))]
fn confirmed_record_py(
    py: Python<'_>,
    confirmed_at: Bound<'_, PyAny>,
    owner_id: Bound<'_, PyAny>,
    message: Bound<'_, PyAny>,
    patches: Bound<'_, PyAny>,
    body: Bound<'_, PyAny>,
    scale: Bound<'_, PyAny>,
    source_id: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    confirmed_record_inner(
        confirmed_at,
        owner_id,
        message,
        patches,
        body,
        scale,
        source_id,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn thermal_fields_inner(
    part: Bound<'_, PyAny>,
    size_mm: Option<Bound<'_, PyAny>>,
    scale_to_m: Option<Bound<'_, PyAny>>,
    stored_check: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let part: serde_json::Value = crate::pyconv::FromPy::from_py(&part)?;
    let size_mm: Option<serde_json::Value> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let scale_to_m: Option<serde_json::Value> = match &scale_to_m {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let stored_check: serde_json::Value = crate::pyconv::FromPy::from_py(&stored_check)?;
    let out = port::thermal_fields(part, size_mm, scale_to_m, stored_check)?;
    Ok(out)
}

/// `thermal_fields`.
#[pyfunction]
#[pyo3(name = "thermal_fields", signature = (part, size_mm, scale_to_m, stored_check))]
fn thermal_fields_py(
    py: Python<'_>,
    part: Bound<'_, PyAny>,
    size_mm: Option<Bound<'_, PyAny>>,
    scale_to_m: Option<Bound<'_, PyAny>>,
    stored_check: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    thermal_fields_inner(part, size_mm, scale_to_m, stored_check)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn source_regions_inner(facts: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let facts: serde_json::Value = crate::pyconv::FromPy::from_py(&facts)?;
    let out = port::source_regions(facts)?;
    Ok(out)
}

/// `source_regions`.
#[pyfunction]
#[pyo3(name = "source_regions", signature = (facts))]
fn source_regions_py(py: Python<'_>, facts: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    source_regions_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn parts_apart_inner(asm: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let asm: Option<serde_json::Value> = match &asm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::parts_apart(asm)?;
    Ok(out)
}

/// `parts_apart`.
#[pyfunction]
#[pyo3(name = "parts_apart", signature = (asm))]
fn parts_apart_py(asm: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    parts_apart_inner(asm).map_err(crate::error)
}

fn unit_corrected_inner(
    interpretation: Option<Bound<'_, PyAny>>,
    unit: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let interpretation: Option<serde_json::Value> = match &interpretation {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let unit: Option<serde_json::Value> = match &unit {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::unit_corrected(interpretation, unit)?;
    Ok(out)
}

/// `unit_corrected`.
#[pyfunction]
#[pyo3(name = "unit_corrected", signature = (interpretation, unit))]
fn unit_corrected_py(
    py: Python<'_>,
    interpretation: Option<Bound<'_, PyAny>>,
    unit: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    unit_corrected_inner(interpretation, unit)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn unit_in_force_inner(
    corrected: Option<Bound<'_, PyAny>>,
    interpretation: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let corrected: Option<serde_json::Value> = match &corrected {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let interpretation: Option<serde_json::Value> = match &interpretation {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::unit_in_force(corrected, interpretation)?;
    Ok(out)
}

/// `unit_in_force`.
#[pyfunction]
#[pyo3(name = "unit_in_force", signature = (corrected, interpretation))]
fn unit_in_force_py(
    py: Python<'_>,
    corrected: Option<Bound<'_, PyAny>>,
    interpretation: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    unit_in_force_inner(corrected, interpretation)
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
    m.add_function(wrap_pyfunction!(crate::check_said_lines_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::air_region_said_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::air_region_found_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_goal_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::up_axis_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reference_length_typed_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::opening_names_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::port_locations_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::sizeless_record_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::confirmed_record_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::thermal_fields_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::source_regions_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parts_apart_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unit_corrected_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unit_in_force_py, m)?)?;
    Ok(())
}
