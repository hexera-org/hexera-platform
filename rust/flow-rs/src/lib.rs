//! Python bindings for `src/meshpipeline/agents/intake/flow.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.agents.intake",
            "meshpipeline.agents.intake.approval",
            "meshpipeline.application",
            "meshpipeline.application.geometry_check",
            "meshpipeline.application.geometry_confirmation",
            "meshpipeline.application.geometry_declaration",
            "meshpipeline.application.geometry_hold",
            "meshpipeline.application.purpose_map",
            "meshpipeline.contracts",
            "meshpipeline.engines",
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
        "meshpipeline.agents.intake",
        "meshpipeline.agents.intake.approval",
        "meshpipeline.application",
        "meshpipeline.application.geometry_check",
        "meshpipeline.application.geometry_confirmation",
        "meshpipeline.application.geometry_declaration",
        "meshpipeline.application.geometry_hold",
        "meshpipeline.application.purpose_map",
        "meshpipeline.contracts",
        "meshpipeline.engines",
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

    pub fn one_line(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "line")
    }

    pub fn one_reply(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "reply")
    }
}

fn conditions_question_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_question(messages)?;
    Ok(out)
}

/// `conditions_question`.
#[pyfunction]
#[pyo3(name = "conditions_question", signature = (messages))]
fn conditions_question_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    conditions_question_inner(messages).map_err(crate::error)
}

fn is_conditions_question_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::is_conditions_question(text)?;
    Ok(out)
}

/// `is_conditions_question`.
#[pyfunction]
#[pyo3(name = "is_conditions_question", signature = (text))]
fn is_conditions_question_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    is_conditions_question_inner(text).map_err(crate::error)
}

fn step_choices_inner(reply: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let reply: serde_json::Value = crate::pyconv::FromPy::from_py(&reply)?;
    let out = port::step_choices(reply)?;
    Ok(out)
}

/// `step_choices`.
#[pyfunction]
#[pyo3(name = "step_choices", signature = (reply))]
fn step_choices_py(py: Python<'_>, reply: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    step_choices_inner(reply)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn is_upload_greeting_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::is_upload_greeting(text)?;
    Ok(out)
}

/// `is_upload_greeting`.
#[pyfunction]
#[pyo3(name = "is_upload_greeting", signature = (text))]
fn is_upload_greeting_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    is_upload_greeting_inner(text).map_err(crate::error)
}

fn plan_line_inner(
    messages: Option<Bound<'_, PyAny>>,
    payload: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let messages: Option<serde_json::Value> = match &messages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let payload: Option<serde_json::Value> = match &payload {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::plan_line(messages, payload)?;
    Ok(out)
}

/// `plan_line`.
#[pyfunction]
#[pyo3(name = "plan_line", signature = (messages=None, payload=None))]
fn plan_line_py(
    #[pyo3(from_py_with = crate::pyconv::given)] messages: Option<Bound<'_, PyAny>>,
    payload: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    plan_line_inner(messages, payload).map_err(crate::error)
}

fn step_of_inner(text: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::step_of(text)?;
    Ok(out)
}

/// `step_of`.
#[pyfunction]
#[pyo3(name = "step_of", signature = (text))]
fn step_of_py(py: Python<'_>, text: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    step_of_inner(text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn latest_declaration_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::latest_declaration(messages)?;
    Ok(out)
}

/// `latest_declaration`.
#[pyfunction]
#[pyo3(name = "latest_declaration", signature = (messages))]
fn latest_declaration_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    latest_declaration_inner(messages).map_err(crate::error)
}

fn route_of_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::route_of(messages)?;
    Ok(out)
}

/// `route_of`.
#[pyfunction]
#[pyo3(name = "route_of", signature = (messages))]
fn route_of_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    route_of_inner(messages).map_err(crate::error)
}

fn read_messages_inner(messages: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::read_messages(messages)?;
    Ok(out)
}

/// `read_messages`.
#[pyfunction]
#[pyo3(name = "read_messages", signature = (messages))]
fn read_messages_py(py: Python<'_>, messages: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    read_messages_inner(messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn steps_inner(messages: Bound<'_, PyAny>) -> Result<Vec<String>, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::steps(messages)?;
    Ok(out)
}

/// `steps`.
#[pyfunction]
#[pyo3(name = "steps", signature = (messages))]
fn steps_py(messages: Bound<'_, PyAny>) -> PyResult<Vec<String>> {
    steps_inner(messages).map_err(crate::error)
}

fn stage_continue_inner() -> Result<String, String> {
    let out = port::stage_continue()?;
    Ok(out)
}

/// `stage_continue`.
#[pyfunction]
#[pyo3(name = "stage_continue", signature = ())]
fn stage_continue_py() -> PyResult<String> {
    stage_continue_inner().map_err(crate::error)
}

fn analysis_buttons_inner() -> Result<serde_json::Value, String> {
    let out = port::analysis_buttons()?;
    Ok(out)
}

/// `analysis_buttons`.
#[pyfunction]
#[pyo3(name = "analysis_buttons", signature = ())]
fn analysis_buttons_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    analysis_buttons_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn purpose_buttons_inner() -> Result<serde_json::Value, String> {
    let out = port::purpose_buttons()?;
    Ok(out)
}

/// `purpose_buttons`.
#[pyfunction]
#[pyo3(name = "purpose_buttons", signature = ())]
fn purpose_buttons_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    purpose_buttons_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn step_buttons_inner() -> Result<serde_json::Value, String> {
    let out = port::step_buttons()?;
    Ok(out)
}

/// `step_buttons`.
#[pyfunction]
#[pyo3(name = "step_buttons", signature = ())]
fn step_buttons_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    step_buttons_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn user_texts_inner(messages: Bound<'_, PyAny>) -> Result<Vec<String>, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::user_texts(messages)?;
    Ok(out)
}

/// `user_texts`.
#[pyfunction]
#[pyo3(name = "user_texts", signature = (messages))]
fn user_texts_py(messages: Bound<'_, PyAny>) -> PyResult<Vec<String>> {
    user_texts_inner(messages).map_err(crate::error)
}

fn latest_user_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::latest_user(messages)?;
    Ok(out)
}

/// `latest_user`.
#[pyfunction]
#[pyo3(name = "latest_user", signature = (messages))]
fn latest_user_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    latest_user_inner(messages).map_err(crate::error)
}

fn asks_something_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::asks_something(text)?;
    Ok(out)
}

/// `asks_something`.
#[pyfunction]
#[pyo3(name = "asks_something", signature = (text))]
fn asks_something_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    asks_something_inner(text).map_err(crate::error)
}

fn analysis_said_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::analysis_said(messages)?;
    Ok(out)
}

/// `analysis_said`.
#[pyfunction]
#[pyo3(name = "analysis_said", signature = (messages))]
fn analysis_said_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    analysis_said_inner(messages).map_err(crate::error)
}

fn analysis_defaulted_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::analysis_defaulted(messages)?;
    Ok(out)
}

/// `analysis_defaulted`.
#[pyfunction]
#[pyo3(name = "analysis_defaulted", signature = (messages))]
fn analysis_defaulted_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    analysis_defaulted_inner(messages).map_err(crate::error)
}

fn plain_step_answer_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::plain_step_answer(text)?;
    Ok(out)
}

/// `plain_step_answer`.
#[pyfunction]
#[pyo3(name = "plain_step_answer", signature = (text))]
fn plain_step_answer_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    plain_step_answer_inner(text).map_err(crate::error)
}

fn flow_kind_of_inner(messages: Bound<'_, PyAny>) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::flow_kind_of(messages)?;
    Ok(out)
}

/// `flow_kind_of`.
#[pyfunction]
#[pyo3(name = "flow_kind_of", signature = (messages))]
fn flow_kind_of_py(messages: Bound<'_, PyAny>) -> PyResult<String> {
    flow_kind_of_inner(messages).map_err(crate::error)
}

fn flow_conditions_inner(
    messages: Bound<'_, PyAny>,
    answered_only: bool,
) -> Result<serde_json::Value, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::flow_conditions(messages, answered_only)?;
    Ok(out)
}

/// `flow_conditions`.
#[pyfunction]
#[pyo3(name = "flow_conditions", signature = (messages, *, answered_only=true))]
fn flow_conditions_py(
    py: Python<'_>,
    messages: Bound<'_, PyAny>,
    answered_only: bool,
) -> PyResult<Py<PyAny>> {
    flow_conditions_inner(messages, answered_only)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn conditions_given_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::conditions_given(text)?;
    Ok(out)
}

/// `conditions_given`.
#[pyfunction]
#[pyo3(name = "conditions_given", signature = (text))]
fn conditions_given_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_given_inner(text).map_err(crate::error)
}

fn conditions_only_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::conditions_only(text)?;
    Ok(out)
}

/// `conditions_only`.
#[pyfunction]
#[pyo3(name = "conditions_only", signature = (text))]
fn conditions_only_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_only_inner(text).map_err(crate::error)
}

fn conditions_changed_at_plan_inner(
    text: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_changed_at_plan(text, messages)?;
    Ok(out)
}

/// `conditions_changed_at_plan`.
#[pyfunction]
#[pyo3(name = "conditions_changed_at_plan", signature = (text, messages))]
fn conditions_changed_at_plan_py(
    text: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> PyResult<bool> {
    conditions_changed_at_plan_inner(text, messages).map_err(crate::error)
}

fn conditions_asked_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_asked(messages)?;
    Ok(out)
}

/// `conditions_asked`.
#[pyfunction]
#[pyo3(name = "conditions_asked", signature = (messages))]
fn conditions_asked_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_asked_inner(messages).map_err(crate::error)
}

fn conditions_open_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_open(messages)?;
    Ok(out)
}

/// `conditions_open`.
#[pyfunction]
#[pyo3(name = "conditions_open", signature = (messages))]
fn conditions_open_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_open_inner(messages).map_err(crate::error)
}

fn conditions_kept_at_plan_inner(
    text: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_kept_at_plan(text, messages)?;
    Ok(out)
}

/// `conditions_kept_at_plan`.
#[pyfunction]
#[pyo3(name = "conditions_kept_at_plan", signature = (text, messages))]
fn conditions_kept_at_plan_py(
    text: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> PyResult<bool> {
    conditions_kept_at_plan_inner(text, messages).map_err(crate::error)
}

fn asked_after_plan_inner(messages: Bound<'_, PyAny>, at: i64) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::asked_after_plan(messages, at)?;
    Ok(out)
}

/// `asked_after_plan`.
#[pyfunction]
#[pyo3(name = "asked_after_plan", signature = (messages, at))]
fn asked_after_plan_py(messages: Bound<'_, PyAny>, at: i64) -> PyResult<bool> {
    asked_after_plan_inner(messages, at).map_err(crate::error)
}

fn conditions_ask_after_plan_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_ask_after_plan(messages)?;
    Ok(out)
}

/// `conditions_ask_after_plan`.
#[pyfunction]
#[pyo3(name = "conditions_ask_after_plan", signature = (messages))]
fn conditions_ask_after_plan_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_ask_after_plan_inner(messages).map_err(crate::error)
}

fn conditions_answered_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_answered(messages)?;
    Ok(out)
}

/// `conditions_answered`.
#[pyfunction]
#[pyo3(name = "conditions_answered", signature = (messages))]
fn conditions_answered_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_answered_inner(messages).map_err(crate::error)
}

fn conditions_due_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::conditions_due(messages)?;
    Ok(out)
}

/// `conditions_due`.
#[pyfunction]
#[pyo3(name = "conditions_due", signature = (messages))]
fn conditions_due_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    conditions_due_inner(messages).map_err(crate::error)
}

fn cfd_declared_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::cfd_declared(messages)?;
    Ok(out)
}

/// `cfd_declared`.
#[pyfunction]
#[pyo3(name = "cfd_declared", signature = (messages))]
fn cfd_declared_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    cfd_declared_inner(messages).map_err(crate::error)
}

fn stated_flow_kind_inner(
    facts: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> Result<Option<serde_json::Value>, String> {
    let facts: serde_json::Value = crate::pyconv::FromPy::from_py(&facts)?;
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::stated_flow_kind(facts, messages)?;
    Ok(out)
}

/// `stated_flow_kind`.
#[pyfunction]
#[pyo3(name = "stated_flow_kind", signature = (facts, messages))]
fn stated_flow_kind_py(
    py: Python<'_>,
    facts: Bound<'_, PyAny>,
    messages: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    stated_flow_kind_inner(facts, messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn geometry_flow_kind_inner(
    facts: Bound<'_, PyAny>,
    messages: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let facts: serde_json::Value = crate::pyconv::FromPy::from_py(&facts)?;
    let messages: Option<serde_json::Value> = match &messages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::geometry_flow_kind(facts, messages)?;
    Ok(out)
}

/// `geometry_flow_kind`.
#[pyfunction]
#[pyo3(name = "geometry_flow_kind", signature = (facts, messages=None))]
fn geometry_flow_kind_py(
    py: Python<'_>,
    facts: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] messages: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    geometry_flow_kind_inner(facts, messages)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn stage_flow_inner(record: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::stage_flow(record)?;
    Ok(out)
}

/// `stage_flow`.
#[pyfunction]
#[pyo3(name = "stage_flow", signature = (record))]
fn stage_flow_py(py: Python<'_>, record: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    stage_flow_inner(record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn flow_kind_question_due_inner(
    messages: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::flow_kind_question_due(messages, record)?;
    Ok(out)
}

/// `flow_kind_question_due`.
#[pyfunction]
#[pyo3(name = "flow_kind_question_due", signature = (messages, record))]
fn flow_kind_question_due_py(
    messages: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> PyResult<bool> {
    flow_kind_question_due_inner(messages, record).map_err(crate::error)
}

fn fea_plan_due_inner(messages: Bound<'_, PyAny>, approval_live: bool) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::fea_plan_due(messages, approval_live)?;
    Ok(out)
}

/// `fea_plan_due`.
#[pyfunction]
#[pyo3(name = "fea_plan_due", signature = (messages, *, approval_live))]
fn fea_plan_due_py(messages: Bound<'_, PyAny>, approval_live: bool) -> PyResult<bool> {
    fea_plan_due_inner(messages, approval_live).map_err(crate::error)
}

fn cfd_plan_due_inner(messages: Bound<'_, PyAny>, approval_live: bool) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::cfd_plan_due(messages, approval_live)?;
    Ok(out)
}

/// `cfd_plan_due`.
#[pyfunction]
#[pyo3(name = "cfd_plan_due", signature = (messages, *, approval_live))]
fn cfd_plan_due_py(messages: Bound<'_, PyAny>, approval_live: bool) -> PyResult<bool> {
    cfd_plan_due_inner(messages, approval_live).map_err(crate::error)
}

fn repair_only_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::repair_only(messages)?;
    Ok(out)
}

/// `repair_only`.
#[pyfunction]
#[pyo3(name = "repair_only", signature = (messages))]
fn repair_only_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    repair_only_inner(messages).map_err(crate::error)
}

fn repair_plan_due_inner(messages: Bound<'_, PyAny>, approval_live: bool) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::repair_plan_due(messages, approval_live)?;
    Ok(out)
}

/// `repair_plan_due`.
#[pyfunction]
#[pyo3(name = "repair_plan_due", signature = (messages, *, approval_live))]
fn repair_plan_due_py(messages: Bound<'_, PyAny>, approval_live: bool) -> PyResult<bool> {
    repair_plan_due_inner(messages, approval_live).map_err(crate::error)
}

fn plan_due_inner(messages: Bound<'_, PyAny>, approval_live: bool) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::plan_due(messages, approval_live)?;
    Ok(out)
}

/// `plan_due`.
#[pyfunction]
#[pyo3(name = "plan_due", signature = (messages, *, approval_live))]
fn plan_due_py(messages: Bound<'_, PyAny>, approval_live: bool) -> PyResult<bool> {
    plan_due_inner(messages, approval_live).map_err(crate::error)
}

fn owned_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::owned(messages)?;
    Ok(out)
}

/// `owned`.
#[pyfunction]
#[pyo3(name = "owned", signature = (messages))]
fn owned_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    owned_inner(messages).map_err(crate::error)
}

fn return_line_inner(
    messages: Bound<'_, PyAny>,
    approval_live: bool,
    silent: bool,
) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::return_line(messages, approval_live, silent)?;
    Ok(out)
}

/// `return_line`.
#[pyfunction]
#[pyo3(name = "return_line", signature = (messages, *, approval_live, silent=false))]
fn return_line_py(
    messages: Bound<'_, PyAny>,
    approval_live: bool,
    silent: bool,
) -> PyResult<String> {
    return_line_inner(messages, approval_live, silent).map_err(crate::error)
}

fn closed_with_inner(reply: String, line: String) -> Result<String, String> {
    let out = port::closed_with(reply, line)?;
    Ok(out)
}

/// `closed_with`.
#[pyfunction]
#[pyo3(name = "closed_with", signature = (reply, line))]
fn closed_with_py(
    #[pyo3(from_py_with = crate::py_str::one_reply)] reply: String,
    #[pyo3(from_py_with = crate::py_str::one_line)] line: String,
) -> PyResult<String> {
    closed_with_inner(reply, line).map_err(crate::error)
}

fn route_question_inner(text: Bound<'_, PyAny>) -> Result<bool, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::route_question(text)?;
    Ok(out)
}

/// `route_question`.
#[pyfunction]
#[pyo3(name = "route_question", signature = (text))]
fn route_question_py(text: Bound<'_, PyAny>) -> PyResult<bool> {
    route_question_inner(text).map_err(crate::error)
}

fn turn_mode_inner(
    messages: Bound<'_, PyAny>,
    approval_live: bool,
    plan_was_shown: bool,
) -> Result<String, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::turn_mode(messages, approval_live, plan_was_shown)?;
    Ok(out)
}

/// `turn_mode`.
#[pyfunction]
#[pyo3(name = "turn_mode", signature = (messages, *, approval_live, plan_was_shown))]
fn turn_mode_py(
    messages: Bound<'_, PyAny>,
    approval_live: bool,
    plan_was_shown: bool,
) -> PyResult<String> {
    turn_mode_inner(messages, approval_live, plan_was_shown).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_conditions_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::step_choices_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_upload_greeting_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::step_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::latest_declaration_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::route_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::read_messages_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::steps_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_continue_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::analysis_buttons_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::purpose_buttons_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::step_buttons_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::user_texts_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::latest_user_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asks_something_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::analysis_said_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::analysis_defaulted_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plain_step_answer_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::flow_kind_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::flow_conditions_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_given_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_only_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_changed_at_plan_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_asked_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_open_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_kept_at_plan_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asked_after_plan_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_ask_after_plan_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_answered_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::conditions_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cfd_declared_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stated_flow_kind_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::geometry_flow_kind_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_flow_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::flow_kind_question_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fea_plan_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cfd_plan_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_only_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_plan_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_due_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::owned_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::return_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::closed_with_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::route_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::turn_mode_py, m)?)?;
    Ok(())
}
