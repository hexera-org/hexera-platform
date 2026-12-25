//! Python bindings for `src/meshpipeline/contracts/spec_card.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "copy",
            "json",
            "meshpipeline.contracts",
            "meshpipeline.contracts.spec_edits",
            "meshpipeline.contracts.spec_fields",
            "meshpipeline.contracts.spec_file",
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
        "copy",
        "json",
        "meshpipeline.contracts",
        "meshpipeline.contracts.spec_edits",
        "meshpipeline.contracts.spec_fields",
        "meshpipeline.contracts.spec_file",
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

    pub fn one_bid(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "bid")
    }

    pub fn one_key(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "key")
    }
}

fn said_anything_inner(spec: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::said_anything(spec)?;
    Ok(out)
}

/// `said_anything`.
#[pyfunction]
#[pyo3(name = "said_anything", signature = (spec))]
fn said_anything_py(spec: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    said_anything_inner(spec).map_err(crate::error)
}

fn mesh_as_inner(spec: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::mesh_as(spec)?;
    Ok(out)
}

/// `mesh_as`.
#[pyfunction]
#[pyo3(name = "mesh_as", signature = (spec))]
fn mesh_as_py(spec: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    mesh_as_inner(spec).map_err(crate::error)
}

fn kept_solid_inner(spec: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::kept_solid(spec)?;
    Ok(out)
}

/// `kept_solid`.
#[pyfunction]
#[pyo3(name = "kept_solid", signature = (spec))]
fn kept_solid_py(py: Python<'_>, spec: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    kept_solid_inner(spec)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn left_out_inner(spec: Option<Bound<'_, PyAny>>) -> Result<Vec<String>, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::left_out(spec)?;
    Ok(out)
}

/// `left_out`.
#[pyfunction]
#[pyo3(name = "left_out", signature = (spec))]
fn left_out_py(spec: Option<Bound<'_, PyAny>>) -> PyResult<Vec<String>> {
    left_out_inner(spec).map_err(crate::error)
}

fn per_body_inner(
    spec: Option<Bound<'_, PyAny>>,
    key: String,
) -> Result<serde_json::Value, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::per_body(spec, key)?;
    Ok(out)
}

/// `per_body`.
#[pyfunction]
#[pyo3(name = "per_body", signature = (spec, key))]
fn per_body_py(
    py: Python<'_>,
    spec: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_key)] key: String,
) -> PyResult<Py<PyAny>> {
    per_body_inner(spec, key)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn face_sizes_inner(spec: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let spec: Option<serde_json::Value> = match &spec {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::face_sizes(spec)?;
    Ok(out)
}

/// `face_sizes`.
#[pyfunction]
#[pyo3(name = "face_sizes", signature = (spec))]
fn face_sizes_py(py: Python<'_>, spec: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    face_sizes_inner(spec)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn body_line_inner(bid: String, b: Bound<'_, PyAny>) -> Result<String, String> {
    let b: serde_json::Value = crate::pyconv::FromPy::from_py(&b)?;
    let out = port::body_line(bid, b)?;
    Ok(out)
}

/// `body_line`.
#[pyfunction]
#[pyo3(name = "body_line", signature = (bid, b))]
fn body_line_py(
    #[pyo3(from_py_with = crate::py_str::one_bid)] bid: String,
    b: Bound<'_, PyAny>,
) -> PyResult<String> {
    body_line_inner(bid, b).map_err(crate::error)
}

fn name_of_inner(
    bid: String,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::name_of(bid, spec, names)?;
    Ok(out)
}

/// `name_of`.
#[pyfunction]
#[pyo3(name = "name_of", signature = (bid, spec, names=None))]
fn name_of_py(
    #[pyo3(from_py_with = crate::py_str::one_bid)] bid: String,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    name_of_inner(bid, spec, names).map_err(crate::error)
}

fn connection_line_inner(
    c: Bound<'_, PyAny>,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let c: serde_json::Value = crate::pyconv::FromPy::from_py(&c)?;
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::connection_line(c, spec, names)?;
    Ok(out)
}

/// `connection_line`.
#[pyfunction]
#[pyo3(name = "connection_line", signature = (c, spec, names=None))]
fn connection_line_py(
    c: Bound<'_, PyAny>,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    connection_line_inner(c, spec, names).map_err(crate::error)
}

fn constraint_line_inner(
    c: Bound<'_, PyAny>,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let c: serde_json::Value = crate::pyconv::FromPy::from_py(&c)?;
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::constraint_line(c, spec, names)?;
    Ok(out)
}

/// `constraint_line`.
#[pyfunction]
#[pyo3(name = "constraint_line", signature = (c, spec, names=None))]
fn constraint_line_py(
    c: Bound<'_, PyAny>,
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    constraint_line_inner(c, spec, names).map_err(crate::error)
}

fn load_line_inner(load: Bound<'_, PyAny>) -> Result<String, String> {
    let load: serde_json::Value = crate::pyconv::FromPy::from_py(&load)?;
    let out = port::load_line(load)?;
    Ok(out)
}

/// `load_line`.
#[pyfunction]
#[pyo3(name = "load_line", signature = (load))]
fn load_line_py(load: Bound<'_, PyAny>) -> PyResult<String> {
    load_line_inner(load).map_err(crate::error)
}

fn analysis_line_inner(spec: Bound<'_, PyAny>) -> Result<String, String> {
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let out = port::analysis_line(spec)?;
    Ok(out)
}

/// `analysis_line`.
#[pyfunction]
#[pyo3(name = "analysis_line", signature = (spec))]
fn analysis_line_py(spec: Bound<'_, PyAny>) -> PyResult<String> {
    analysis_line_inner(spec).map_err(crate::error)
}

fn deck_lines_inner(
    spec: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<Vec<String>, String> {
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::deck_lines(spec, names)?;
    Ok(out)
}

/// `deck_lines`.
#[pyfunction]
#[pyo3(name = "deck_lines", signature = (spec, names=None))]
fn deck_lines_py(spec: Bound<'_, PyAny>, names: Option<Bound<'_, PyAny>>) -> PyResult<Vec<String>> {
    deck_lines_inner(spec, names).map_err(crate::error)
}

fn requirements_inner(
    spec: Bound<'_, PyAny>,
    parts: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
    edited: Option<Bound<'_, PyAny>>,
    centres: Option<Bound<'_, PyAny>>,
    boxes: Option<Bound<'_, PyAny>>,
    outcome: Option<Bound<'_, PyAny>>,
) -> Result<Vec<serde_json::Value>, String> {
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let parts: Option<serde_json::Value> = match &parts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let edited: Option<Vec<String>> = match &edited {
        None => None,
        Some(v) => Some(
            crate::pyconv::FromPy::from_py(v).map_err(|e| crate::pyconv::argument("edited", e))?,
        ),
    };
    let centres: Option<serde_json::Value> = match &centres {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let boxes: Option<serde_json::Value> = match &boxes {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let outcome: Option<serde_json::Value> = match &outcome {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::requirements(spec, parts, names, edited, centres, boxes, outcome)?;
    Ok(out)
}

/// `requirements`.
#[pyfunction]
#[pyo3(name = "requirements", signature = (spec, *, parts=None, names=None, edited=None, centres=None, boxes=None, outcome=None))]
fn requirements_py(
    py: Python<'_>,
    spec: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] parts: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] edited: Option<Bound<'_, PyAny>>,
    centres: Option<Bound<'_, PyAny>>,
    boxes: Option<Bound<'_, PyAny>>,
    outcome: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    requirements_inner(spec, parts, names, edited, centres, boxes, outcome)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn view_inner(
    spec: Bound<'_, PyAny>,
    parts: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
    edited: Option<Bound<'_, PyAny>>,
    centres: Option<Bound<'_, PyAny>>,
    boxes: Option<Bound<'_, PyAny>>,
    outcome: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let spec: serde_json::Value = crate::pyconv::FromPy::from_py(&spec)?;
    let parts: Option<serde_json::Value> = match &parts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let edited: Option<Vec<String>> = match &edited {
        None => None,
        Some(v) => Some(
            crate::pyconv::FromPy::from_py(v).map_err(|e| crate::pyconv::argument("edited", e))?,
        ),
    };
    let centres: Option<serde_json::Value> = match &centres {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let boxes: Option<serde_json::Value> = match &boxes {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let outcome: Option<serde_json::Value> = match &outcome {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::view(spec, parts, names, edited, centres, boxes, outcome)?;
    Ok(out)
}

/// `view`.
#[pyfunction]
#[pyo3(name = "view", signature = (spec, *, parts=None, names=None, edited=None, centres=None, boxes=None, outcome=None))]
fn view_py(
    py: Python<'_>,
    spec: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] parts: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] edited: Option<Bound<'_, PyAny>>,
    centres: Option<Bound<'_, PyAny>>,
    boxes: Option<Bound<'_, PyAny>>,
    outcome: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    view_inner(spec, parts, names, edited, centres, boxes, outcome)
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
    m.add_function(wrap_pyfunction!(crate::said_anything_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mesh_as_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kept_solid_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::left_out_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::per_body_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::face_sizes_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::body_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::name_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::connection_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::constraint_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::analysis_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::deck_lines_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::requirements_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::view_py, m)?)?;
    Ok(())
}
