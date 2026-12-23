//! Python bindings for `src/meshpipeline/application/build_ledger_record.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "math",
            "meshpipeline.application.change_request",
            "meshpipeline.contracts.display_names",
            "meshpipeline.contracts.narration",
            "meshpipeline.contracts.run_outcome",
            "meshpipeline.contracts.workspace",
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
        "collections.abc",
        "math",
        "meshpipeline.application.change_request",
        "meshpipeline.contracts.display_names",
        "meshpipeline.contracts.narration",
        "meshpipeline.contracts.run_outcome",
        "meshpipeline.contracts.workspace",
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

    pub fn one_status(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "status")
    }
}

fn notes_of_inner(final_result: Option<Bound<'_, PyAny>>) -> Result<Vec<String>, String> {
    let final_result: Option<serde_json::Value> = match &final_result {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::notes_of(final_result)?;
    Ok(out)
}

/// `notes_of`.
#[pyfunction]
#[pyo3(name = "notes_of", signature = (final_result))]
fn notes_of_py(final_result: Option<Bound<'_, PyAny>>) -> PyResult<Vec<String>> {
    notes_of_inner(final_result).map_err(crate::error)
}

fn status_of_inner(
    job_status: Bound<'_, PyAny>,
    final_result: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let job_status: serde_json::Value = crate::pyconv::FromPy::from_py(&job_status)?;
    let final_result: Option<serde_json::Value> = match &final_result {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::status_of(job_status, final_result)?;
    Ok(out)
}

/// `status_of`.
#[pyfunction]
#[pyo3(name = "status_of", signature = (job_status, final_result))]
fn status_of_py(
    job_status: Bound<'_, PyAny>,
    final_result: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    status_of_inner(job_status, final_result).map_err(crate::error)
}

fn parent_job_of_inner(
    payload: Option<Bound<'_, PyAny>>,
    own_id: Option<Bound<'_, PyAny>>,
) -> Result<Option<String>, String> {
    let payload: Option<serde_json::Value> = match &payload {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let own_id: Option<serde_json::Value> = match &own_id {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::parent_job_of(payload, own_id)?;
    Ok(out)
}

/// `parent_job_of`.
#[pyfunction]
#[pyo3(name = "parent_job_of", signature = (payload, own_id=None))]
fn parent_job_of_py(
    payload: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] own_id: Option<Bound<'_, PyAny>>,
) -> PyResult<Option<String>> {
    parent_job_of_inner(payload, own_id).map_err(crate::error)
}

fn study_of_inner(payload: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let payload: Option<serde_json::Value> = match &payload {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::study_of(payload)?;
    Ok(out)
}

/// `study_of`.
#[pyfunction]
#[pyo3(name = "study_of", signature = (payload))]
fn study_of_py(py: Python<'_>, payload: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    study_of_inner(payload)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn num_inner(v: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let v: serde_json::Value = crate::pyconv::FromPy::from_py(&v)?;
    let out = port::num(v)?;
    Ok(out)
}

/// `num`.
#[pyfunction]
#[pyo3(name = "num", signature = (v))]
fn num_py(py: Python<'_>, v: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    num_inner(v)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn settings_of_inner(controls: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let controls: Option<serde_json::Value> = match &controls {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::settings_of(controls)?;
    Ok(out)
}

/// `settings_of`.
#[pyfunction]
#[pyo3(name = "settings_of", signature = (controls))]
fn settings_of_py(py: Python<'_>, controls: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    settings_of_inner(controls)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn measured_of_inner(
    numbers: Option<Bound<'_, PyAny>>,
    summary: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let numbers: Option<serde_json::Value> = match &numbers {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let summary: Option<serde_json::Value> = match &summary {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::measured_of(numbers, summary)?;
    Ok(out)
}

/// `measured_of`.
#[pyfunction]
#[pyo3(name = "measured_of", signature = (numbers, summary=None))]
fn measured_of_py(
    py: Python<'_>,
    numbers: Option<Bound<'_, PyAny>>,
    summary: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    measured_of_inner(numbers, summary)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn facts_of_inner(
    engineer: Option<Bound<'_, PyAny>>,
    final_result: Option<Bound<'_, PyAny>>,
    quality: Option<Bound<'_, PyAny>>,
    seconds: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let engineer: Option<serde_json::Value> = match &engineer {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let final_result: Option<serde_json::Value> = match &final_result {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let quality: Option<serde_json::Value> = match &quality {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let seconds: Option<serde_json::Value> = match &seconds {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::facts_of(engineer, final_result, quality, seconds)?;
    Ok(out)
}

/// `facts_of`.
#[pyfunction]
#[pyo3(name = "facts_of", signature = (*, engineer=None, final_result=None, quality=None, seconds=None))]
fn facts_of_py(
    py: Python<'_>,
    engineer: Option<Bound<'_, PyAny>>,
    final_result: Option<Bound<'_, PyAny>>,
    quality: Option<Bound<'_, PyAny>>,
    seconds: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    facts_of_inner(engineer, final_result, quality, seconds)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn speed_of_inner(speed_sample: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let speed_sample: Option<serde_json::Value> = match &speed_sample {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::speed_of(speed_sample)?;
    Ok(out)
}

/// `speed_of`.
#[pyfunction]
#[pyo3(name = "speed_of", signature = (speed_sample))]
fn speed_of_py(py: Python<'_>, speed_sample: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    speed_of_inner(speed_sample)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn clean_facts_inner(facts: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let facts: Option<serde_json::Value> = match &facts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::clean_facts(facts)?;
    Ok(out)
}

/// `clean_facts`.
#[pyfunction]
#[pyo3(name = "clean_facts", signature = (facts))]
fn clean_facts_py(py: Python<'_>, facts: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    clean_facts_inner(facts)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn steps_of_inner(
    stages: Option<Bound<'_, PyAny>>,
    flow: Option<Bound<'_, PyAny>>,
    reused: Option<Bound<'_, PyAny>>,
) -> Result<Vec<serde_json::Value>, String> {
    let stages: Option<serde_json::Value> = match &stages {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let flow: Option<serde_json::Value> = match &flow {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let reused: Option<serde_json::Value> = match &reused {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::steps_of(stages, flow, reused)?;
    Ok(out)
}

/// `steps_of`.
#[pyfunction]
#[pyo3(name = "steps_of", signature = (stages, *, flow=None, reused=None))]
fn steps_of_py(
    py: Python<'_>,
    stages: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] flow: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] reused: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    steps_of_inner(stages, flow, reused)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn tries_of_inner(engineer: Option<Bound<'_, PyAny>>) -> Result<Vec<serde_json::Value>, String> {
    let engineer: Option<serde_json::Value> = match &engineer {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::tries_of(engineer)?;
    Ok(out)
}

/// `tries_of`.
#[pyfunction]
#[pyo3(name = "tries_of", signature = (engineer))]
fn tries_of_py(py: Python<'_>, engineer: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    tries_of_inner(engineer)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn engine_words_inner(engine: Bound<'_, PyAny>) -> Result<String, String> {
    let engine: serde_json::Value = crate::pyconv::FromPy::from_py(&engine)?;
    let out = port::engine_words(engine)?;
    Ok(out)
}

/// `engine_words`.
#[pyfunction]
#[pyo3(name = "engine_words", signature = (engine))]
fn engine_words_py(engine: Bound<'_, PyAny>) -> PyResult<String> {
    engine_words_inner(engine).map_err(crate::error)
}

fn count_words_inner(n: Bound<'_, PyAny>) -> Result<String, String> {
    let n: serde_json::Value = crate::pyconv::FromPy::from_py(&n)?;
    let out = port::count_words(n)?;
    Ok(out)
}

/// `count_words`.
#[pyfunction]
#[pyo3(name = "count_words", signature = (n))]
fn count_words_py(n: Bound<'_, PyAny>) -> PyResult<String> {
    count_words_inner(n).map_err(crate::error)
}

fn summary_of_inner(
    status: String,
    facts: Bound<'_, PyAny>,
    final_result: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let facts: serde_json::Value = crate::pyconv::FromPy::from_py(&facts)?;
    let final_result: Option<serde_json::Value> = match &final_result {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::summary_of(status, facts, final_result)?;
    Ok(out)
}

/// `summary_of`.
#[pyfunction]
#[pyo3(name = "summary_of", signature = (status, facts, final_result=None))]
fn summary_of_py(
    #[pyo3(from_py_with = crate::py_str::one_status)] status: String,
    facts: Bound<'_, PyAny>,
    final_result: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    summary_of_inner(status, facts, final_result).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::notes_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::status_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parent_job_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::study_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::num_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::settings_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::measured_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::facts_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::speed_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::clean_facts_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::steps_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::tries_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engine_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::summary_of_py, m)?)?;
    Ok(())
}
