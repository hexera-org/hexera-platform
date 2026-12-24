//! Python bindings for `src/meshpipeline/application/fea_check.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "json",
            "meshpipeline.application",
            "meshpipeline.application.geometry_check",
            "meshpipeline.application.geometry_declaration",
            "meshpipeline.application.plan_cost",
            "meshpipeline.cad",
            "meshpipeline.cad.fea_assembly",
            "meshpipeline.cad.fea_measure",
            "meshpipeline.contracts",
            "meshpipeline.contracts.intake_formats",
            "meshpipeline.contracts.object_storage",
            "meshpipeline.engines.fea_engineer",
            "meshpipeline.engines.fea_part_sizes",
            "meshpipeline.engines.fea_plan_options",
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
        "json",
        "meshpipeline.application",
        "meshpipeline.application.geometry_check",
        "meshpipeline.application.geometry_declaration",
        "meshpipeline.application.plan_cost",
        "meshpipeline.cad",
        "meshpipeline.cad.fea_assembly",
        "meshpipeline.cad.fea_measure",
        "meshpipeline.contracts",
        "meshpipeline.contracts.intake_formats",
        "meshpipeline.contracts.object_storage",
        "meshpipeline.engines.fea_engineer",
        "meshpipeline.engines.fea_part_sizes",
        "meshpipeline.engines.fea_plan_options",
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

fn body_count_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::body_count(facts)?;
    Ok(out)
}

/// `body_count`.
#[pyfunction]
#[pyo3(name = "body_count", signature = (facts))]
fn body_count_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    body_count_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn check_live_inner(stored: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let stored: Option<serde_json::Value> = match &stored {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::check_live(stored)?;
    Ok(out)
}

/// `check_live`.
#[pyfunction]
#[pyo3(name = "check_live", signature = (stored))]
fn check_live_py(py: Python<'_>, stored: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    check_live_inner(stored)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn has_solid_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::has_solid(facts)?;
    Ok(out)
}

/// `has_solid`.
#[pyfunction]
#[pyo3(name = "has_solid", signature = (facts))]
fn has_solid_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    has_solid_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn assembly_codes_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::assembly_codes(facts)?;
    Ok(out)
}

/// `assembly_codes`.
#[pyfunction]
#[pyo3(name = "assembly_codes", signature = (facts))]
fn assembly_codes_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    assembly_codes_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn problem_codes_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::problem_codes(facts)?;
    Ok(out)
}

/// `problem_codes`.
#[pyfunction]
#[pyo3(name = "problem_codes", signature = (facts))]
fn problem_codes_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    problem_codes_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn stage_route_inner(
    stored: Option<Bound<'_, PyAny>>,
    messages: Bound<'_, PyAny>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let stored: Option<serde_json::Value> = match &stored {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::stage_route(stored, messages, opus)?;
    Ok(out)
}

/// `stage_route`.
#[pyfunction]
#[pyo3(name = "stage_route", signature = (stored, messages, *, opus=None))]
fn stage_route_py(
    py: Python<'_>,
    stored: Option<Bound<'_, PyAny>>,
    messages: Bound<'_, PyAny>,
    opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    stage_route_inner(stored, messages, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn sewn_body_count_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::sewn_body_count(facts)?;
    Ok(out)
}

/// `sewn_body_count`.
#[pyfunction]
#[pyo3(name = "sewn_body_count", signature = (facts))]
fn sewn_body_count_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    sewn_body_count_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn clean_words_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::clean_words(facts)?;
    Ok(out)
}

/// `clean_words`.
#[pyfunction]
#[pyo3(name = "clean_words", signature = (facts))]
fn clean_words_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    clean_words_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn declared_clean_inner(
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let messages: Option<serde_json::Value> = match &messages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::declared_clean(facts, messages, opus)?;
    Ok(out)
}

/// `declared_clean`.
#[pyfunction]
#[pyo3(name = "declared_clean", signature = (facts, messages=None, *, opus=None))]
fn declared_clean_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    declared_clean_inner(facts, messages, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn not_solid_message_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::not_solid_message(facts)?;
    Ok(out)
}

/// `not_solid_message`.
#[pyfunction]
#[pyo3(name = "not_solid_message", signature = (facts))]
fn not_solid_message_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    not_solid_message_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn warnings_inner(
    facts: Option<Bound<'_, PyAny>>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::warnings(facts, opus)?;
    Ok(out)
}

/// `warnings`.
#[pyfunction]
#[pyo3(name = "warnings", signature = (facts, *, opus=None))]
fn warnings_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    warnings_inner(facts, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn blocker_inner(
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    live: Option<Bound<'_, PyAny>>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let messages: Option<serde_json::Value> = match &messages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let live: Option<serde_json::Value> = match &live {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::blocker(facts, messages, live, opus)?;
    Ok(out)
}

/// `blocker`.
#[pyfunction]
#[pyo3(name = "blocker", signature = (facts, messages=None, *, live=None, opus=None))]
fn blocker_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] live: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    blocker_inner(facts, messages, live, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn clean_line_inner(
    facts: Option<Bound<'_, PyAny>>,
    clean: Bound<'_, PyAny>,
    blocked: Bound<'_, PyAny>,
    found: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let clean: serde_json::Value = crate::pyconv::FromPy::from_py(&clean)?;
    let blocked: serde_json::Value = crate::pyconv::FromPy::from_py(&blocked)?;
    let found: Option<serde_json::Value> = match &found {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::clean_line(facts, clean, blocked, found)?;
    Ok(out)
}

/// `clean_line`.
#[pyfunction]
#[pyo3(name = "clean_line", signature = (facts, clean, blocked, found=None))]
fn clean_line_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    clean: Bound<'_, PyAny>,
    blocked: Bound<'_, PyAny>,
    found: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    clean_line_inner(facts, clean, blocked, found)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn clean_details_inner(
    said: Bound<'_, PyAny>,
    clean: Bound<'_, PyAny>,
    found: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let said: serde_json::Value = crate::pyconv::FromPy::from_py(&said)?;
    let clean: serde_json::Value = crate::pyconv::FromPy::from_py(&clean)?;
    let found: serde_json::Value = crate::pyconv::FromPy::from_py(&found)?;
    let out = port::clean_details(said, clean, found)?;
    Ok(out)
}

/// `clean_details`.
#[pyfunction]
#[pyo3(name = "clean_details", signature = (said, clean, found))]
fn clean_details_py(
    py: Python<'_>,
    said: Bound<'_, PyAny>,
    clean: Bound<'_, PyAny>,
    found: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    clean_details_inner(said, clean, found)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn fea_view_inner(
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    live: Option<Bound<'_, PyAny>>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let messages: Option<serde_json::Value> = match &messages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let live: Option<serde_json::Value> = match &live {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::fea_view(facts, messages, live, opus)?;
    Ok(out)
}

/// `fea_view`.
#[pyfunction]
#[pyo3(name = "fea_view", signature = (facts, messages=None, *, live=None, opus=None))]
fn fea_view_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    messages: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] live: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    fea_view_inner(facts, messages, live, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn assembly_view_inner(
    facts: Option<Bound<'_, PyAny>>,
    opus: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let opus: Option<serde_json::Value> = match &opus {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::assembly_view(facts, opus)?;
    Ok(out)
}

/// `assembly_view`.
#[pyfunction]
#[pyo3(name = "assembly_view", signature = (facts, *, opus=None))]
fn assembly_view_py(
    py: Python<'_>,
    facts: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] opus: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    assembly_view_inner(facts, opus)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn pair_rows_inner(rec: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let rec: Option<serde_json::Value> = match &rec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::pair_rows(rec)?;
    Ok(out)
}

/// `pair_rows`.
#[pyfunction]
#[pyo3(name = "pair_rows", signature = (rec))]
fn pair_rows_py(py: Python<'_>, rec: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    pair_rows_inner(rec)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn gap_words_inner(
    a: Bound<'_, PyAny>,
    b: Bound<'_, PyAny>,
    gap_mm: Bound<'_, PyAny>,
    line: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let a: serde_json::Value = crate::pyconv::FromPy::from_py(&a)?;
    let b: serde_json::Value = crate::pyconv::FromPy::from_py(&b)?;
    let gap_mm: serde_json::Value = crate::pyconv::FromPy::from_py(&gap_mm)?;
    let line: Option<serde_json::Value> = match &line {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::gap_words(a, b, gap_mm, line)?;
    Ok(out)
}

/// `gap_words`.
#[pyfunction]
#[pyo3(name = "gap_words", signature = (a, b, gap_mm, *, line=None))]
fn gap_words_py(
    py: Python<'_>,
    a: Bound<'_, PyAny>,
    b: Bound<'_, PyAny>,
    gap_mm: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] line: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    gap_words_inner(a, b, gap_mm, line)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn without_flow_openings_inner(proposal: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let proposal: serde_json::Value = crate::pyconv::FromPy::from_py(&proposal)?;
    let out = port::without_flow_openings(proposal)?;
    Ok(out)
}

/// `without_flow_openings`.
#[pyfunction]
#[pyo3(name = "without_flow_openings", signature = (proposal))]
fn without_flow_openings_py(py: Python<'_>, proposal: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    without_flow_openings_inner(proposal)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn joint_counts_inner(interfaces: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let interfaces: serde_json::Value = crate::pyconv::FromPy::from_py(&interfaces)?;
    let out = port::joint_counts(interfaces)?;
    Ok(out)
}

/// `joint_counts`.
#[pyfunction]
#[pyo3(name = "joint_counts", signature = (interfaces))]
fn joint_counts_py(py: Python<'_>, interfaces: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    joint_counts_inner(interfaces)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn joint_phrases_inner(interfaces: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let interfaces: serde_json::Value = crate::pyconv::FromPy::from_py(&interfaces)?;
    let out = port::joint_phrases(interfaces)?;
    Ok(out)
}

/// `joint_phrases`.
#[pyfunction]
#[pyo3(name = "joint_phrases", signature = (interfaces))]
fn joint_phrases_py(py: Python<'_>, interfaces: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    joint_phrases_inner(interfaces)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn joints_words_inner(interfaces: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let interfaces: serde_json::Value = crate::pyconv::FromPy::from_py(&interfaces)?;
    let out = port::joints_words(interfaces)?;
    Ok(out)
}

/// `joints_words`.
#[pyfunction]
#[pyo3(name = "joints_words", signature = (interfaces))]
fn joints_words_py(py: Python<'_>, interfaces: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    joints_words_inner(interfaces)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn parts_words_inner(asm: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let asm: Option<serde_json::Value> = match &asm {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::parts_words(asm)?;
    Ok(out)
}

/// `parts_words`.
#[pyfunction]
#[pyo3(name = "parts_words", signature = (asm))]
fn parts_words_py(py: Python<'_>, asm: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    parts_words_inner(asm)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn measure_view_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::measure_view(facts)?;
    Ok(out)
}

/// `measure_view`.
#[pyfunction]
#[pyo3(name = "measure_view", signature = (facts))]
fn measure_view_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    measure_view_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn hot_spot_words_inner(counts: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let counts: serde_json::Value = crate::pyconv::FromPy::from_py(&counts)?;
    let out = port::hot_spot_words(counts)?;
    Ok(out)
}

/// `hot_spot_words`.
#[pyfunction]
#[pyo3(name = "hot_spot_words", signature = (counts))]
fn hot_spot_words_py(py: Python<'_>, counts: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    hot_spot_words_inner(counts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn in_unit_inner(
    record: Option<Bound<'_, PyAny>>,
    scale_to_m: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let record: Option<serde_json::Value> = match &record {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let scale_to_m: serde_json::Value = crate::pyconv::FromPy::from_py(&scale_to_m)?;
    let out = port::in_unit(record, scale_to_m)?;
    Ok(out)
}

/// `in_unit`.
#[pyfunction]
#[pyo3(name = "in_unit", signature = (record, scale_to_m))]
fn in_unit_py(
    py: Python<'_>,
    record: Option<Bound<'_, PyAny>>,
    scale_to_m: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    in_unit_inner(record, scale_to_m)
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
    m.add_function(wrap_pyfunction!(crate::body_count_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::check_live_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::has_solid_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::assembly_codes_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::problem_codes_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_route_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::sewn_body_count_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clean_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::declared_clean_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::not_solid_message_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::warnings_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::blocker_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clean_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clean_details_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fea_view_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::assembly_view_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::pair_rows_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::gap_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::without_flow_openings_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::joint_counts_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::joint_phrases_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::joints_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parts_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::measure_view_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::hot_spot_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::in_unit_py, m)?)?;
    Ok(())
}
