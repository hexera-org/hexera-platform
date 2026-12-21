//! Python bindings for `src/meshpipeline/agents/intake/unit_clarification.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.agents.intake.consent",
            "meshpipeline.contracts.geometry_units",
            "meshpipeline.contracts.unit_plausibility",
            "meshpipeline.persistence.repositories.geometry_interpretation_repository",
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
        "meshpipeline.agents.intake",
        "meshpipeline.agents.intake.consent",
        "meshpipeline.contracts.geometry_units",
        "meshpipeline.contracts.unit_plausibility",
        "meshpipeline.persistence.repositories.geometry_interpretation_repository",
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

    pub fn one_file_unit(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "file_unit")
    }

    pub fn one_message(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "message")
    }

    pub fn one_unit(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "unit")
    }

    pub fn optional_proposal(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "proposal")
    }

    pub fn optional_words(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "words")
    }
}

fn size_hint_inner(size_mm: Vec<f64>) -> Result<String, String> {
    let out = port::size_hint(size_mm)?;
    Ok(out)
}

/// `size_hint`.
#[pyfunction]
#[pyo3(name = "size_hint", signature = (size_mm))]
fn size_hint_py(size_mm: Vec<f64>) -> PyResult<String> {
    size_hint_inner(size_mm).map_err(crate::error)
}

fn mentions_unit_inner(message: String) -> Result<bool, String> {
    let out = port::mentions_unit(message)?;
    Ok(out)
}

/// `mentions_unit`.
#[pyfunction]
#[pyo3(name = "mentions_unit", signature = (message))]
fn mentions_unit_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    mentions_unit_inner(message).map_err(crate::error)
}

fn holds_check_inner(intake_gate: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let intake_gate: Option<serde_json::Value> = match &intake_gate {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::holds_check(intake_gate)?;
    Ok(out)
}

/// `holds_check`.
#[pyfunction]
#[pyo3(name = "holds_check", signature = (intake_gate))]
fn holds_check_py(intake_gate: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    holds_check_inner(intake_gate).map_err(crate::error)
}

fn already_asked_inner(intake_gate: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let intake_gate: Option<serde_json::Value> = match &intake_gate {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::already_asked(intake_gate)?;
    Ok(out)
}

/// `already_asked`.
#[pyfunction]
#[pyo3(name = "already_asked", signature = (intake_gate))]
fn already_asked_py(intake_gate: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    already_asked_inner(intake_gate).map_err(crate::error)
}

fn only_states_unit_inner(message: String) -> Result<bool, String> {
    let out = port::only_states_unit(message)?;
    Ok(out)
}

/// `only_states_unit`.
#[pyfunction]
#[pyo3(name = "only_states_unit", signature = (message))]
fn only_states_unit_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<bool> {
    only_states_unit_inner(message).map_err(crate::error)
}

fn answered_inner(intake_gate: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let intake_gate: Option<serde_json::Value> = match &intake_gate {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::answered(intake_gate)?;
    Ok(out)
}

/// `answered`.
#[pyfunction]
#[pyo3(name = "answered", signature = (intake_gate))]
fn answered_py(py: Python<'_>, intake_gate: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    answered_inner(intake_gate)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn believable_data_inner(
    size_mm: Option<Bound<'_, PyAny>>,
    unit: String,
    words: Option<String>,
) -> Result<bool, String> {
    let size_mm: Option<Vec<f64>> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::believable_data(size_mm, unit, words)?;
    Ok(out)
}

/// `believable_data`.
#[pyfunction]
#[pyo3(name = "believable_data", signature = (size_mm, unit, words=String::from("")))]
fn believable_data_py(
    size_mm: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_unit)] unit: String,
    #[pyo3(from_py_with = crate::py_str::optional_words)] words: Option<String>,
) -> PyResult<bool> {
    believable_data_inner(size_mm, unit, words).map_err(crate::error)
}

fn proposal_for_value_inner(
    size_mm: Option<Bound<'_, PyAny>>,
    words: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let size_mm: Option<Vec<f64>> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let inference: Option<serde_json::Value> = match &inference {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::proposal_for_value(size_mm, words, inference)?;
    Ok(out)
}

/// `proposal_for_value`.
#[pyfunction]
#[pyo3(name = "proposal_for_value", signature = (size_mm, words=String::from(""), inference=None))]
fn proposal_for_value_py(
    size_mm: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::optional_words)] words: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    proposal_for_value_inner(size_mm, words, inference).map_err(crate::error)
}

fn question_for_data_inner(
    size_mm: Option<Bound<'_, PyAny>>,
    proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let size_mm: Option<Vec<f64>> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let inference: Option<serde_json::Value> = match &inference {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::question_for_data(size_mm, proposal, inference)?;
    Ok(out)
}

/// `question_for_data`.
#[pyfunction]
#[pyo3(name = "question_for_data", signature = (size_mm, proposal=None, inference=None))]
fn question_for_data_py(
    size_mm: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::optional_proposal)] proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    question_for_data_inner(size_mm, proposal, inference).map_err(crate::error)
}

fn before_run_data_inner(
    size_mm: Option<Bound<'_, PyAny>>,
    proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let size_mm: Option<Vec<f64>> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let inference: Option<serde_json::Value> = match &inference {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::before_run_data(size_mm, proposal, inference)?;
    Ok(out)
}

/// `before_run_data`.
#[pyfunction]
#[pyo3(name = "before_run_data", signature = (size_mm, proposal, inference=None))]
fn before_run_data_py(
    size_mm: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::optional_proposal)] proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    before_run_data_inner(size_mm, proposal, inference).map_err(crate::error)
}

fn holding_data_inner(
    size_mm: Option<Bound<'_, PyAny>>,
    proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let size_mm: Option<Vec<f64>> = match &size_mm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let inference: Option<serde_json::Value> = match &inference {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::holding_data(size_mm, proposal, inference)?;
    Ok(out)
}

/// `holding_data`.
#[pyfunction]
#[pyo3(name = "holding_data", signature = (size_mm, proposal=None, inference=None))]
fn holding_data_py(
    size_mm: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::optional_proposal)] proposal: Option<String>,
    inference: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    holding_data_inner(size_mm, proposal, inference).map_err(crate::error)
}

fn noted_data_inner(unit: String) -> Result<String, String> {
    let out = port::noted_data(unit)?;
    Ok(out)
}

/// `noted_data`.
#[pyfunction]
#[pyo3(name = "noted_data", signature = (unit))]
fn noted_data_py(#[pyo3(from_py_with = crate::py_str::one_unit)] unit: String) -> PyResult<String> {
    noted_data_inner(unit).map_err(crate::error)
}

fn proposed_value_inner(intake_gate: Option<Bound<'_, PyAny>>) -> Result<Option<String>, String> {
    let intake_gate: Option<serde_json::Value> = match &intake_gate {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::proposed_value(intake_gate)?;
    Ok(out)
}

/// `proposed_value`.
#[pyfunction]
#[pyo3(name = "proposed_value", signature = (intake_gate))]
fn proposed_value_py(intake_gate: Option<Bound<'_, PyAny>>) -> PyResult<Option<String>> {
    proposed_value_inner(intake_gate).map_err(crate::error)
}

fn classify_value_inner(
    message: String,
    proposal: Option<String>,
) -> Result<Option<String>, String> {
    let out = port::classify_value(message, proposal)?;
    Ok(out)
}

/// `classify_value`.
#[pyfunction]
#[pyo3(name = "classify_value", signature = (message, proposal=None))]
fn classify_value_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
    #[pyo3(from_py_with = crate::py_str::optional_proposal)] proposal: Option<String>,
) -> PyResult<Option<String>> {
    classify_value_inner(message, proposal).map_err(crate::error)
}

fn stated_unit_value_inner(message: String) -> Result<Option<String>, String> {
    let out = port::stated_unit_value(message)?;
    Ok(out)
}

/// `stated_unit_value`.
#[pyfunction]
#[pyo3(name = "stated_unit_value", signature = (message))]
fn stated_unit_value_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
) -> PyResult<Option<String>> {
    stated_unit_value_inner(message).map_err(crate::error)
}

fn says_file_unit_wrong_data_inner(message: String, file_unit: String) -> Result<bool, String> {
    let out = port::says_file_unit_wrong_data(message, file_unit)?;
    Ok(out)
}

/// `says_file_unit_wrong_data`.
#[pyfunction]
#[pyo3(name = "says_file_unit_wrong_data", signature = (message, file_unit))]
fn says_file_unit_wrong_data_py(
    #[pyo3(from_py_with = crate::py_str::one_message)] message: String,
    #[pyo3(from_py_with = crate::py_str::one_file_unit)] file_unit: String,
) -> PyResult<bool> {
    says_file_unit_wrong_data_inner(message, file_unit).map_err(crate::error)
}

fn asked_data_inner(
    intake_gate: Option<Bound<'_, PyAny>>,
    proposal: Option<String>,
    holds: bool,
) -> Result<serde_json::Value, String> {
    let intake_gate: Option<serde_json::Value> = match &intake_gate {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::asked_data(intake_gate, proposal, holds)?;
    Ok(out)
}

/// `asked_data`.
#[pyfunction]
#[pyo3(name = "asked_data", signature = (intake_gate, proposal=None, *, holds=false))]
fn asked_data_py(
    py: Python<'_>,
    intake_gate: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::optional_proposal)] proposal: Option<String>,
    holds: bool,
) -> PyResult<Py<PyAny>> {
    asked_data_inner(intake_gate, proposal, holds)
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
    m.add_function(wrap_pyfunction!(crate::size_hint_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mentions_unit_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::holds_check_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::already_asked_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::only_states_unit_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::answered_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::believable_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::proposal_for_value_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::question_for_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::before_run_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::holding_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::noted_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::proposed_value_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::classify_value_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stated_unit_value_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::says_file_unit_wrong_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asked_data_py, m)?)?;
    Ok(())
}
