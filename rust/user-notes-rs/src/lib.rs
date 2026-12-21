//! Python bindings for `src/meshpipeline/contracts/user_notes.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "collections.abc",
            "datetime",
            "json",
            "logging",
            "meshpipeline.contracts",
            "pathlib",
            "re",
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
        "collections.abc",
        "datetime",
        "json",
        "logging",
        "meshpipeline.contracts",
        "pathlib",
        "re",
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

    pub fn one_answers(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "answers")
    }

    pub fn one_at(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "at")
    }

    pub fn one_change_of(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "change_of")
    }

    pub fn one_consumer(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "consumer")
    }

    pub fn one_note_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "note_id")
    }

    pub fn one_source(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "source")
    }

    pub fn one_text(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "text")
    }
}

fn system_written_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::system_written(text)?;
    Ok(out)
}

/// `system_written`.
#[pyfunction]
#[pyo3(name = "system_written", signature = (text))]
fn system_written_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    system_written_inner(text).map_err(crate::error)
}

fn without_lead_inner(text: Bound<'_, PyAny>) -> Result<String, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::without_lead(text)?;
    Ok(out)
}

/// `without_lead`.
#[pyfunction]
#[pyo3(name = "without_lead", signature = (text))]
fn without_lead_py(text: Bound<'_, PyAny>) -> PyResult<String> {
    without_lead_inner(text).map_err(crate::error)
}

fn asked_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::asked(messages)?;
    Ok(out)
}

/// `asked`.
#[pyfunction]
#[pyo3(name = "asked", signature = (messages))]
fn asked_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    asked_inner(messages).map_err(crate::error)
}

fn answer_inner(messages: Bound<'_, PyAny>) -> Result<Option<serde_json::Value>, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::answer(messages)?;
    Ok(out)
}

/// `answer`.
#[pyfunction]
#[pyo3(name = "answer", signature = (messages))]
fn answer_py(py: Python<'_>, messages: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    answer_inner(messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn answers_now_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::answers_now(messages)?;
    Ok(out)
}

/// `answers_now`.
#[pyfunction]
#[pyo3(name = "answers_now", signature = (messages))]
fn answers_now_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    answers_now_inner(messages).map_err(crate::error)
}

fn is_skip_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::is_skip(text)?;
    Ok(out)
}

/// `is_skip`.
#[pyfunction]
#[pyo3(name = "is_skip", signature = (text))]
fn is_skip_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    is_skip_inner(text).map_err(crate::error)
}

fn carried_inner(note: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::carried(note)?;
    Ok(out)
}

/// `carried`.
#[pyfunction]
#[pyo3(name = "carried", signature = (note))]
fn carried_py(py: Python<'_>, note: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    carried_inner(note)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn shown_inner(note: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::shown(note)?;
    Ok(out)
}

/// `shown`.
#[pyfunction]
#[pyo3(name = "shown", signature = (note))]
fn shown_py(py: Python<'_>, note: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    shown_inner(note)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn check_mark_inner(text: Bound<'_, PyAny>) -> Result<String, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::check_mark(text)?;
    Ok(out)
}

/// `check_mark`.
#[pyfunction]
#[pyo3(name = "check_mark", signature = (text))]
fn check_mark_py(text: Bound<'_, PyAny>) -> PyResult<String> {
    check_mark_inner(text).map_err(crate::error)
}

fn for_browser_inner(message: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let message: serde_json::Value = crate::pyconv::FromPy::from_py(&message)?;
    let out = port::for_browser(message)?;
    Ok(out)
}

/// `for_browser`.
#[pyfunction]
#[pyo3(name = "for_browser", signature = (message))]
fn for_browser_py(py: Python<'_>, message: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    for_browser_inner(message)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn mark_of_inner(note: Bound<'_, PyAny>) -> Result<Option<serde_json::Value>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::mark_of(note)?;
    Ok(out)
}

/// `mark_of`.
#[pyfunction]
#[pyo3(name = "mark_of", signature = (note))]
fn mark_of_py(py: Python<'_>, note: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    mark_of_inner(note)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn counts_said_inner(text: Bound<'_, PyAny>) -> Result<Vec<f64>, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::counts_said(text)?;
    Ok(out)
}

/// `counts_said`.
#[pyfunction]
#[pyo3(name = "counts_said", signature = (text))]
fn counts_said_py(text: Bound<'_, PyAny>) -> PyResult<Vec<f64>> {
    counts_said_inner(text).map_err(crate::error)
}

fn make_at_inner(
    text: String,
    source: String,
    turn: Option<i64>,
    at: String,
    attachments: Option<Bound<'_, PyAny>>,
    faces: Option<Bound<'_, PyAny>>,
    answers: String,
    change_of: String,
    mark: Option<Bound<'_, PyAny>>,
    counts_before: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let attachments: Option<serde_json::Value> = match &attachments {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let faces: Option<serde_json::Value> = match &faces {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let mark: Option<serde_json::Value> = match &mark {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let counts_before: Option<serde_json::Value> = match &counts_before {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::make_at(
        text,
        source,
        turn,
        at,
        attachments,
        faces,
        answers,
        change_of,
        mark,
        counts_before,
    )?;
    Ok(out)
}

/// `make_at`.
#[pyfunction]
#[pyo3(name = "make_at", signature = (text, *, source, turn, at, attachments=None, faces=None, answers=String::from(""), change_of=String::from(""), mark=None, counts_before=None))]
fn make_at_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::py_str::one_source)] source: String,
    turn: Option<i64>,
    #[pyo3(from_py_with = crate::py_str::one_at)] at: String,
    #[pyo3(from_py_with = crate::pyconv::given)] attachments: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] faces: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_answers)] answers: String,
    #[pyo3(from_py_with = crate::py_str::one_change_of)] change_of: String,
    mark: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] counts_before: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    make_at_inner(
        text,
        source,
        turn,
        at,
        attachments,
        faces,
        answers,
        change_of,
        mark,
        counts_before,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn said_inner(note: Bound<'_, PyAny>) -> Result<String, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::said(note)?;
    Ok(out)
}

/// `said`.
#[pyfunction]
#[pyo3(name = "said", signature = (note))]
fn said_py(note: Bound<'_, PyAny>) -> PyResult<String> {
    said_inner(note).map_err(crate::error)
}

fn clicked_among_inner(text: Bound<'_, PyAny>, choices: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let choices: serde_json::Value = crate::pyconv::FromPy::from_py(&choices)?;
    let out = port::clicked_among(text, choices)?;
    Ok(out)
}

/// `clicked_among`.
#[pyfunction]
#[pyo3(name = "clicked_among", signature = (text, choices))]
fn clicked_among_py(text: Bound<'_, PyAny>, choices: Bound<'_, PyAny>) -> PyResult<bool> {
    clicked_among_inner(text, choices).map_err(crate::error)
}

fn user_turns_inner(messages: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::user_turns(messages)?;
    Ok(out)
}

/// `user_turns`.
#[pyfunction]
#[pyo3(name = "user_turns", signature = (messages))]
fn user_turns_py(py: Python<'_>, messages: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    user_turns_inner(messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn capture_at_inner(
    messages: Bound<'_, PyAny>,
    quotes: Bound<'_, PyAny>,
    turns: Bound<'_, PyAny>,
    at: String,
) -> Result<serde_json::Value, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let quotes: serde_json::Value = crate::pyconv::FromPy::from_py(&quotes)?;
    let turns: serde_json::Value = crate::pyconv::FromPy::from_py(&turns)?;
    let out = port::capture_at(messages, quotes, turns, at)?;
    Ok(out)
}

/// `capture_at`.
#[pyfunction]
#[pyo3(name = "capture_at", signature = (messages, quotes, *, turns, at))]
fn capture_at_py(
    py: Python<'_>,
    messages: Bound<'_, PyAny>,
    quotes: Bound<'_, PyAny>,
    turns: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_at)] at: String,
) -> PyResult<Py<PyAny>> {
    capture_at_inner(messages, quotes, turns, at)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn clean_inner(raw: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let raw: serde_json::Value = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::clean(raw)?;
    Ok(out)
}

/// `clean`.
#[pyfunction]
#[pyo3(name = "clean", signature = (raw))]
fn clean_py(py: Python<'_>, raw: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    clean_inner(raw)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn merge_inner(
    existing: Bound<'_, PyAny>,
    new: Bound<'_, PyAny>,
) -> Result<Vec<serde_json::Value>, String> {
    let existing: serde_json::Value = crate::pyconv::FromPy::from_py(&existing)?;
    let new: serde_json::Value = crate::pyconv::FromPy::from_py(&new)?;
    let out = port::merge(existing, new)?;
    Ok(out)
}

/// `merge`.
#[pyfunction]
#[pyo3(name = "merge", signature = (existing, new))]
fn merge_py(
    py: Python<'_>,
    existing: Bound<'_, PyAny>,
    new: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    merge_inner(existing, new)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn without_inner(
    existing: Bound<'_, PyAny>,
    note_id: String,
    text: String,
) -> Result<serde_json::Value, String> {
    let existing: serde_json::Value = crate::pyconv::FromPy::from_py(&existing)?;
    let out = port::without(existing, note_id, text)?;
    Ok(out)
}

/// `without`.
#[pyfunction]
#[pyo3(name = "without", signature = (existing, note_id, text=String::from("")))]
fn without_py(
    py: Python<'_>,
    existing: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<Py<PyAny>> {
    without_inner(existing, note_id, text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn own_notes_inner(notes: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let out = port::own_notes(notes)?;
    Ok(out)
}

/// `own_notes`.
#[pyfunction]
#[pyo3(name = "own_notes", signature = (notes))]
fn own_notes_py(py: Python<'_>, notes: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    own_notes_inner(notes)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn render_inner(notes: Bound<'_, PyAny>, limit: Option<i64>) -> Result<String, String> {
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let out = port::render(notes, limit)?;
    Ok(out)
}

/// `render`.
#[pyfunction]
#[pyo3(name = "render", signature = (notes, *, limit=None))]
fn render_py(notes: Bound<'_, PyAny>, limit: Option<i64>) -> PyResult<String> {
    render_inner(notes, limit).map_err(crate::error)
}

fn prompt_block_inner(
    notes: Bound<'_, PyAny>,
    consumer: String,
    limit: Option<i64>,
) -> Result<String, String> {
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let out = port::prompt_block(notes, consumer, limit)?;
    Ok(out)
}

/// `prompt_block`.
#[pyfunction]
#[pyo3(name = "prompt_block", signature = (notes, *, consumer, limit=None))]
fn prompt_block_py(
    notes: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_consumer)] consumer: String,
    limit: Option<i64>,
) -> PyResult<String> {
    prompt_block_inner(notes, consumer, limit).map_err(crate::error)
}

fn context_block_inner(
    notes: Bound<'_, PyAny>,
    consumer: String,
    limit: Option<i64>,
) -> Result<String, String> {
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let out = port::context_block(notes, consumer, limit)?;
    Ok(out)
}

/// `context_block`.
#[pyfunction]
#[pyo3(name = "context_block", signature = (notes, *, consumer, limit=None))]
fn context_block_py(
    notes: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_consumer)] consumer: String,
    limit: Option<i64>,
) -> PyResult<String> {
    context_block_inner(notes, consumer, limit).map_err(crate::error)
}

fn chat_block_inner(
    notes: Bound<'_, PyAny>,
    consumer: String,
    limit: Option<i64>,
) -> Result<String, String> {
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let out = port::chat_block(notes, consumer, limit)?;
    Ok(out)
}

/// `chat_block`.
#[pyfunction]
#[pyo3(name = "chat_block", signature = (notes, *, consumer=String::from("chat"), limit=None))]
fn chat_block_py(
    notes: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_consumer)] consumer: String,
    limit: Option<i64>,
) -> PyResult<String> {
    chat_block_inner(notes, consumer, limit).map_err(crate::error)
}

fn says_internal_ids_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::says_internal_ids(text)?;
    Ok(out)
}

/// `says_internal_ids`.
#[pyfunction]
#[pyo3(name = "says_internal_ids", signature = (text))]
fn says_internal_ids_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    says_internal_ids_inner(text).map_err(crate::error)
}

fn given_remark_inner(engines: Bound<'_, PyAny>) -> Result<String, String> {
    let engines: serde_json::Value = crate::pyconv::FromPy::from_py(&engines)?;
    let out = port::given_remark(engines)?;
    Ok(out)
}

/// `given_remark`.
#[pyfunction]
#[pyo3(name = "given_remark", signature = (engines))]
fn given_remark_py(engines: Bound<'_, PyAny>) -> PyResult<String> {
    given_remark_inner(engines).map_err(crate::error)
}

fn result_lines_inner(remarks: Bound<'_, PyAny>, consumer: String) -> Result<Vec<String>, String> {
    let remarks: serde_json::Value = crate::pyconv::FromPy::from_py(&remarks)?;
    let out = port::result_lines(remarks, consumer)?;
    Ok(out)
}

/// `result_lines`.
#[pyfunction]
#[pyo3(name = "result_lines", signature = (remarks, *, consumer=String::from("delivery")))]
fn result_lines_py(
    remarks: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_consumer)] consumer: String,
) -> PyResult<Vec<String>> {
    result_lines_inner(remarks, consumer).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::system_written_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::without_lead_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asked_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::answer_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::answers_now_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_skip_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::carried_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::shown_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::check_mark_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::for_browser_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mark_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::counts_said_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::make_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::said_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clicked_among_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::user_turns_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::capture_at_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clean_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::merge_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::without_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::own_notes_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::render_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::prompt_block_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::context_block_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::chat_block_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::says_internal_ids_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::given_remark_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::result_lines_py, m)?)?;
    Ok(())
}
