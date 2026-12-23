//! Python bindings for `src/meshpipeline/agents/intake/executor_case.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.application",
            "meshpipeline.application.geometry_confirmation",
            "meshpipeline.engines.purposes",
            "types",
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
        "meshpipeline.agents.intake",
        "meshpipeline.application",
        "meshpipeline.application.geometry_confirmation",
        "meshpipeline.engines.purposes",
        "types",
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

fn same_submission_inner(a: Bound<'_, PyAny>, b: Bound<'_, PyAny>) -> Result<bool, String> {
    let a: serde_json::Value = crate::pyconv::FromPy::from_py(&a)?;
    let b: serde_json::Value = crate::pyconv::FromPy::from_py(&b)?;
    let out = port::same_submission(a, b)?;
    Ok(out)
}

/// `same_submission`.
#[pyfunction]
#[pyo3(name = "same_submission", signature = (a, b))]
fn same_submission_py(a: Bound<'_, PyAny>, b: Bound<'_, PyAny>) -> PyResult<bool> {
    same_submission_inner(a, b).map_err(crate::error)
}

fn category_of_inner(tool: Bound<'_, PyAny>) -> Result<String, String> {
    let tool: serde_json::Value = crate::pyconv::FromPy::from_py(&tool)?;
    let out = port::category_of(tool)?;
    Ok(out)
}

/// `category_of`.
#[pyfunction]
#[pyo3(name = "category_of", signature = (tool))]
fn category_of_py(tool: Bound<'_, PyAny>) -> PyResult<String> {
    category_of_inner(tool).map_err(crate::error)
}

fn said_after_stage_inner(conversation: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let out = port::said_after_stage(conversation)?;
    Ok(out)
}

/// `said_after_stage`.
#[pyfunction]
#[pyo3(name = "said_after_stage", signature = (conversation))]
fn said_after_stage_py(py: Python<'_>, conversation: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    said_after_stage_inner(conversation)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn plan_line_inner(
    conversation: Bound<'_, PyAny>,
    payload: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let payload: Option<serde_json::Value> = match &payload {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::plan_line(conversation, payload)?;
    Ok(out)
}

/// `plan_line`.
#[pyfunction]
#[pyo3(name = "plan_line", signature = (conversation, payload=None))]
fn plan_line_py(
    conversation: Bound<'_, PyAny>,
    payload: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    plan_line_inner(conversation, payload).map_err(crate::error)
}

fn fea_part_kind_inner(given: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let given: serde_json::Value = crate::pyconv::FromPy::from_py(&given)?;
    let out = port::fea_part_kind(given)?;
    Ok(out)
}

/// `fea_part_kind`.
#[pyfunction]
#[pyo3(name = "fea_part_kind", signature = (given))]
fn fea_part_kind_py(py: Python<'_>, given: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    fea_part_kind_inner(given)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn stage_part_kind_inner(
    given: Bound<'_, PyAny>,
    declared_case: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let given: serde_json::Value = crate::pyconv::FromPy::from_py(&given)?;
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let out = port::stage_part_kind(given, declared_case)?;
    Ok(out)
}

/// `stage_part_kind`.
#[pyfunction]
#[pyo3(name = "stage_part_kind", signature = (given, declared_case))]
fn stage_part_kind_py(
    py: Python<'_>,
    given: Bound<'_, PyAny>,
    declared_case: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    stage_part_kind_inner(given, declared_case)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn kind_said_by_user_inner(
    args: Bound<'_, PyAny>,
    declared_case: Bound<'_, PyAny>,
    quote: Bound<'_, PyAny>,
    said_after: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let args: serde_json::Value = crate::pyconv::FromPy::from_py(&args)?;
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let said_after: serde_json::Value = crate::pyconv::FromPy::from_py(&said_after)?;
    let out = port::kind_said_by_user(args, declared_case, quote, said_after)?;
    Ok(out)
}

/// `kind_said_by_user`.
#[pyfunction]
#[pyo3(name = "kind_said_by_user", signature = (args, declared_case, quote, said_after))]
fn kind_said_by_user_py(
    args: Bound<'_, PyAny>,
    declared_case: Bound<'_, PyAny>,
    quote: Bound<'_, PyAny>,
    said_after: Bound<'_, PyAny>,
) -> PyResult<bool> {
    kind_said_by_user_inner(args, declared_case, quote, said_after).map_err(crate::error)
}

fn authorization_signature_of_inner(
    selection: Bound<'_, PyAny>,
    pending: Bound<'_, PyAny>,
    approval: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let selection: serde_json::Value = crate::pyconv::FromPy::from_py(&selection)?;
    let pending: serde_json::Value = crate::pyconv::FromPy::from_py(&pending)?;
    let approval: serde_json::Value = crate::pyconv::FromPy::from_py(&approval)?;
    let out = port::authorization_signature_of(selection, pending, approval)?;
    Ok(out)
}

/// `authorization_signature_of`.
#[pyfunction]
#[pyo3(name = "authorization_signature_of", signature = (selection, pending, approval))]
fn authorization_signature_of_py(
    py: Python<'_>,
    selection: Bound<'_, PyAny>,
    pending: Bound<'_, PyAny>,
    approval: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    authorization_signature_of_inner(selection, pending, approval)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn current_purpose_data_inner(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let out = port::current_purpose_data(declared_case, conversation, user_texts)?;
    Ok(out)
}

/// `current_purpose_data`.
#[pyfunction]
#[pyo3(name = "current_purpose_data", signature = (declared_case, conversation, user_texts))]
fn current_purpose_data_py(
    py: Python<'_>,
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    current_purpose_data_inner(declared_case, conversation, user_texts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn fea_path_data_inner(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let out = port::fea_path_data(declared_case, conversation, user_texts)?;
    Ok(out)
}

/// `fea_path_data`.
#[pyfunction]
#[pyo3(name = "fea_path_data", signature = (declared_case, conversation, user_texts))]
fn fea_path_data_py(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> PyResult<bool> {
    fea_path_data_inner(declared_case, conversation, user_texts).map_err(crate::error)
}

fn case_now_data_inner(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> Result<Option<serde_json::Value>, String> {
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let out = port::case_now_data(declared_case, conversation, user_texts)?;
    Ok(out)
}

/// `case_now_data`.
#[pyfunction]
#[pyo3(name = "case_now_data", signature = (declared_case, conversation, user_texts))]
fn case_now_data_py(
    py: Python<'_>,
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    case_now_data_inner(declared_case, conversation, user_texts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn analysis_changed_since_naming_data_inner(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
    engine: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let declared_case: serde_json::Value = crate::pyconv::FromPy::from_py(&declared_case)?;
    let conversation: serde_json::Value = crate::pyconv::FromPy::from_py(&conversation)?;
    let user_texts: serde_json::Value = crate::pyconv::FromPy::from_py(&user_texts)?;
    let engine: serde_json::Value = crate::pyconv::FromPy::from_py(&engine)?;
    let out =
        port::analysis_changed_since_naming_data(declared_case, conversation, user_texts, engine)?;
    Ok(out)
}

/// `analysis_changed_since_naming_data`.
#[pyfunction]
#[pyo3(name = "analysis_changed_since_naming_data", signature = (declared_case, conversation, user_texts, engine))]
fn analysis_changed_since_naming_data_py(
    declared_case: Bound<'_, PyAny>,
    conversation: Bound<'_, PyAny>,
    user_texts: Bound<'_, PyAny>,
    engine: Bound<'_, PyAny>,
) -> PyResult<bool> {
    analysis_changed_since_naming_data_inner(declared_case, conversation, user_texts, engine)
        .map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::same_submission_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::category_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::said_after_stage_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fea_part_kind_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_part_kind_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kind_said_by_user_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::authorization_signature_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::current_purpose_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fea_path_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::case_now_data_py, m)?)?;
    m.add_function(wrap_pyfunction!(
        crate::analysis_changed_since_naming_data_py,
        m
    )?)?;
    Ok(())
}
