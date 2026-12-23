//! Python bindings for `src/meshpipeline/application/card_rules.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "hashlib",
            "json",
            "meshpipeline.application.card_form_edit",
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
        "hashlib",
        "json",
        "meshpipeline.application.card_form_edit",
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

    pub fn one_kind(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "kind")
    }

    pub fn one_new_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "new_id")
    }
}

fn title_inner(kind: String, rest: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let rest: Option<serde_json::Value> = match &rest {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::title(kind, rest)?;
    Ok(out)
}

/// `title`.
#[pyfunction]
#[pyo3(name = "title", signature = (kind, rest=None))]
fn title_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_kind)] kind: String,
    #[pyo3(from_py_with = crate::pyconv::given)] rest: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    title_inner(kind, rest)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn repair_of_inner(row: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::repair_of(row)?;
    Ok(out)
}

/// `repair_of`.
#[pyfunction]
#[pyo3(name = "repair_of", signature = (row))]
fn repair_of_py(py: Python<'_>, row: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    repair_of_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn shown_inner(
    row: Option<Bound<'_, PyAny>>,
    missing: Option<Bound<'_, PyAny>>,
    missing_row: Option<Bound<'_, PyAny>>,
    note: Option<Bound<'_, PyAny>>,
    changeable: Option<Bound<'_, PyAny>>,
    suggest: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let missing: Option<serde_json::Value> = match &missing {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let missing_row: Option<serde_json::Value> = match &missing_row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let note: Option<serde_json::Value> = match &note {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let changeable: Option<serde_json::Value> = match &changeable {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let suggest: Option<serde_json::Value> = match &suggest {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::shown(row, missing, missing_row, note, changeable, suggest)?;
    Ok(out)
}

/// `shown`.
#[pyfunction]
#[pyo3(name = "shown", signature = (row, *, missing=None, missing_row=None, note=None, changeable=None, suggest=None))]
fn shown_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] missing: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] missing_row: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] note: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] changeable: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] suggest: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    shown_inner(row, missing, missing_row, note, changeable, suggest)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn finger_of_inner(what: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let what: serde_json::Value = crate::pyconv::FromPy::from_py(&what)?;
    let out = port::finger_of(what)?;
    Ok(out)
}

/// `finger_of`.
#[pyfunction]
#[pyo3(name = "finger_of", signature = (what))]
fn finger_of_py(py: Python<'_>, what: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    finger_of_inner(what)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn as_front_inner(
    session_id: Bound<'_, PyAny>,
    got: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let session_id: serde_json::Value = crate::pyconv::FromPy::from_py(&session_id)?;
    let got: Option<serde_json::Value> = match &got {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::as_front(session_id, got)?;
    Ok(out)
}

/// `as_front`.
#[pyfunction]
#[pyo3(name = "as_front", signature = (session_id, got))]
fn as_front_py(
    py: Python<'_>,
    session_id: Bound<'_, PyAny>,
    got: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    as_front_inner(session_id, got)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn waits_inner(
    row: Option<Bound<'_, PyAny>>,
    kind: Option<Bound<'_, PyAny>>,
    r#ref: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let kind: Option<serde_json::Value> = match &kind {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let r#ref: Option<serde_json::Value> = match &r#ref {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::waits(row, kind, r#ref)?;
    Ok(out)
}

/// `waits`.
#[pyfunction]
#[pyo3(name = "waits", signature = (row, kind=None, r#ref=None))]
fn waits_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    kind: Option<Bound<'_, PyAny>>,
    r#ref: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    waits_inner(row, kind, r#ref)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_rows_inner(rows: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let rows: Option<serde_json::Value> = match &rows {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::put_rows(rows)?;
    Ok(out)
}

/// `put_rows`.
#[pyfunction]
#[pyo3(name = "put_rows", signature = (rows=None))]
fn put_rows_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::pyconv::given)] rows: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    put_rows_inner(rows)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_same_inner(
    prev: Option<Bound<'_, PyAny>>,
    mark: Bound<'_, PyAny>,
    repair: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let prev: Option<serde_json::Value> = match &prev {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let mark: serde_json::Value = crate::pyconv::FromPy::from_py(&mark)?;
    let repair: Option<serde_json::Value> = match &repair {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::put_same(prev, mark, repair)?;
    Ok(out)
}

/// `put_same`.
#[pyfunction]
#[pyo3(name = "put_same", signature = (prev, mark, repair=None))]
fn put_same_py(
    py: Python<'_>,
    prev: Option<Bound<'_, PyAny>>,
    mark: Bound<'_, PyAny>,
    repair: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    put_same_inner(prev, mark, repair)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_refresh_inner(
    prev: Bound<'_, PyAny>,
    turn: Option<Bound<'_, PyAny>>,
    data: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let prev: serde_json::Value = crate::pyconv::FromPy::from_py(&prev)?;
    let turn: Option<serde_json::Value> = match &turn {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let data: Option<serde_json::Value> = match &data {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::put_refresh(prev, turn, data)?;
    Ok(out)
}

/// `put_refresh`.
#[pyfunction]
#[pyo3(name = "put_refresh", signature = (prev, turn=None, data=None))]
fn put_refresh_py(
    py: Python<'_>,
    prev: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] turn: Option<Bound<'_, PyAny>>,
    data: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    put_refresh_inner(prev, turn, data)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_replaced_inner(
    prev: Option<Bound<'_, PyAny>>,
    kind: Bound<'_, PyAny>,
    r#ref: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let prev: Option<serde_json::Value> = match &prev {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let kind: serde_json::Value = crate::pyconv::FromPy::from_py(&kind)?;
    let r#ref: serde_json::Value = crate::pyconv::FromPy::from_py(&r#ref)?;
    let out = port::put_replaced(prev, kind, r#ref)?;
    Ok(out)
}

/// `put_replaced`.
#[pyfunction]
#[pyo3(name = "put_replaced", signature = (prev, kind, r#ref))]
fn put_replaced_py(
    py: Python<'_>,
    prev: Option<Bound<'_, PyAny>>,
    kind: Bound<'_, PyAny>,
    r#ref: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    put_replaced_inner(prev, kind, r#ref)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_row_inner(
    prev: Option<Bound<'_, PyAny>>,
    kind: Bound<'_, PyAny>,
    r#ref: Bound<'_, PyAny>,
    card_title: Bound<'_, PyAny>,
    rows: Bound<'_, PyAny>,
    mark: Bound<'_, PyAny>,
    turn: Option<Bound<'_, PyAny>>,
    data: Option<Bound<'_, PyAny>>,
    form: Option<Bound<'_, PyAny>>,
    repair: Option<Bound<'_, PyAny>>,
    what: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
    new_id: Bound<'_, PyAny>,
    part: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let prev: Option<serde_json::Value> = match &prev {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let kind: serde_json::Value = crate::pyconv::FromPy::from_py(&kind)?;
    let r#ref: serde_json::Value = crate::pyconv::FromPy::from_py(&r#ref)?;
    let card_title: serde_json::Value = crate::pyconv::FromPy::from_py(&card_title)?;
    let rows: serde_json::Value = crate::pyconv::FromPy::from_py(&rows)?;
    let mark: serde_json::Value = crate::pyconv::FromPy::from_py(&mark)?;
    let turn: Option<serde_json::Value> = match &turn {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let data: Option<serde_json::Value> = match &data {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let form: Option<serde_json::Value> = match &form {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let repair: Option<serde_json::Value> = match &repair {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let what: Option<serde_json::Value> = match &what {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let now: serde_json::Value = crate::pyconv::FromPy::from_py(&now)?;
    let new_id: serde_json::Value = crate::pyconv::FromPy::from_py(&new_id)?;
    let part: Option<serde_json::Value> = match &part {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::put_row(
        prev, kind, r#ref, card_title, rows, mark, turn, data, form, repair, what, now, new_id,
        part,
    )?;
    Ok(out)
}

/// `put_row`.
#[pyfunction]
#[pyo3(name = "put_row", signature = (prev, kind, r#ref, card_title, rows, mark, *, turn=None, data=None, form=None, repair=None, what=None, now, new_id, part=None))]
fn put_row_py(
    py: Python<'_>,
    prev: Option<Bound<'_, PyAny>>,
    kind: Bound<'_, PyAny>,
    r#ref: Bound<'_, PyAny>,
    card_title: Bound<'_, PyAny>,
    rows: Bound<'_, PyAny>,
    mark: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] turn: Option<Bound<'_, PyAny>>,
    data: Option<Bound<'_, PyAny>>,
    form: Option<Bound<'_, PyAny>>,
    repair: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] what: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
    new_id: Bound<'_, PyAny>,
    part: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    put_row_inner(
        prev, kind, r#ref, card_title, rows, mark, turn, data, form, repair, what, now, new_id,
        part,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn replaced_push_inner(card: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let card: serde_json::Value = crate::pyconv::FromPy::from_py(&card)?;
    let out = port::replaced_push(card)?;
    Ok(out)
}

/// `replaced_push`.
#[pyfunction]
#[pyo3(name = "replaced_push", signature = (card))]
fn replaced_push_py(py: Python<'_>, card: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    replaced_push_inner(card)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn changed_push_inner(row: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::changed_push(row)?;
    Ok(out)
}

/// `changed_push`.
#[pyfunction]
#[pyo3(name = "changed_push", signature = (row))]
fn changed_push_py(py: Python<'_>, row: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    changed_push_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn withdrawn_inner(row: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::withdrawn(row)?;
    Ok(out)
}

/// `withdrawn`.
#[pyfunction]
#[pyo3(name = "withdrawn", signature = (row))]
fn withdrawn_py(py: Python<'_>, row: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    withdrawn_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn repair_set_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    choice: Bound<'_, PyAny>,
    why: Option<Bound<'_, PyAny>>,
    by: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let revision: serde_json::Value = crate::pyconv::FromPy::from_py(&revision)?;
    let choice: serde_json::Value = crate::pyconv::FromPy::from_py(&choice)?;
    let why: Option<serde_json::Value> = match &why {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let by: Option<serde_json::Value> = match &by {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let now: serde_json::Value = crate::pyconv::FromPy::from_py(&now)?;
    let out = port::repair_set(row, card_id, revision, choice, why, by, now)?;
    Ok(out)
}

/// `repair_set`.
#[pyfunction]
#[pyo3(name = "repair_set", signature = (row, card_id, revision, choice, *, why=None, by=None, now))]
fn repair_set_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    choice: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] why: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] by: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    repair_set_inner(row, card_id, revision, choice, why, by, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn again_row_inner(
    row: Option<Bound<'_, PyAny>>,
    why: Bound<'_, PyAny>,
    job_id: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let why: serde_json::Value = crate::pyconv::FromPy::from_py(&why)?;
    let job_id: Option<serde_json::Value> = match &job_id {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let now: serde_json::Value = crate::pyconv::FromPy::from_py(&now)?;
    let out = port::again_row(row, why, job_id, now)?;
    Ok(out)
}

/// `again_row`.
#[pyfunction]
#[pyo3(name = "again_row", signature = (row, why, *, job_id=None, now))]
fn again_row_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    why: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] job_id: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    again_row_inner(row, why, job_id, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn hold_part_row_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    part: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let revision: serde_json::Value = crate::pyconv::FromPy::from_py(&revision)?;
    let part: serde_json::Value = crate::pyconv::FromPy::from_py(&part)?;
    let out = port::hold_part_row(row, card_id, revision, part)?;
    Ok(out)
}

/// `hold_part_row`.
#[pyfunction]
#[pyo3(name = "hold_part_row", signature = (row, card_id, revision, part))]
fn hold_part_row_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    part: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    hold_part_row_inner(row, card_id, revision, part)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn hold_form_row_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    form: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let revision: serde_json::Value = crate::pyconv::FromPy::from_py(&revision)?;
    let form: serde_json::Value = crate::pyconv::FromPy::from_py(&form)?;
    let out = port::hold_form_row(row, card_id, revision, form)?;
    Ok(out)
}

/// `hold_form_row`.
#[pyfunction]
#[pyo3(name = "hold_form_row", signature = (row, card_id, revision, form))]
fn hold_form_row_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    form: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    hold_form_row_inner(row, card_id, revision, form)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn can_change_inner(row: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::can_change(row)?;
    Ok(out)
}

/// `can_change`.
#[pyfunction]
#[pyo3(name = "can_change", signature = (row))]
fn can_change_py(py: Python<'_>, row: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    can_change_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn again_step_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    part: Bound<'_, PyAny>,
    new_id: String,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let revision: serde_json::Value = crate::pyconv::FromPy::from_py(&revision)?;
    let part: serde_json::Value = crate::pyconv::FromPy::from_py(&part)?;
    let out = port::again_step(row, card_id, revision, part, new_id)?;
    Ok(out)
}

/// `again_step`.
#[pyfunction]
#[pyo3(name = "again_step", signature = (row, card_id, revision, part, new_id))]
fn again_step_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    part: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_new_id)] new_id: String,
) -> PyResult<Py<PyAny>> {
    again_step_inner(row, card_id, revision, part, new_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn over_row_inner(
    row: Option<Bound<'_, PyAny>>,
    why: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let why: serde_json::Value = crate::pyconv::FromPy::from_py(&why)?;
    let out = port::over_row(row, why)?;
    Ok(out)
}

/// `over_row`.
#[pyfunction]
#[pyo3(name = "over_row", signature = (row, why))]
fn over_row_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    why: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    over_row_inner(row, why)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn claim_step_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    now: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let revision: serde_json::Value = crate::pyconv::FromPy::from_py(&revision)?;
    let now: serde_json::Value = crate::pyconv::FromPy::from_py(&now)?;
    let out = port::claim_step(row, card_id, revision, now)?;
    Ok(out)
}

/// `claim_step`.
#[pyfunction]
#[pyo3(name = "claim_step", signature = (row, card_id, revision, now))]
fn claim_step_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    revision: Bound<'_, PyAny>,
    now: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    claim_step_inner(row, card_id, revision, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn started_row_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    what: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let what: Option<serde_json::Value> = match &what {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let now: serde_json::Value = crate::pyconv::FromPy::from_py(&now)?;
    let out = port::started_row(row, card_id, what, now)?;
    Ok(out)
}

/// `started_row`.
#[pyfunction]
#[pyo3(name = "started_row", signature = (row, card_id, what, now))]
fn started_row_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
    what: Option<Bound<'_, PyAny>>,
    now: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    started_row_inner(row, card_id, what, now)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn unstarted_inner(
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let card_id: serde_json::Value = crate::pyconv::FromPy::from_py(&card_id)?;
    let out = port::unstarted(row, card_id)?;
    Ok(out)
}

/// `unstarted`.
#[pyfunction]
#[pyo3(name = "unstarted", signature = (row, card_id))]
fn unstarted_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    card_id: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    unstarted_inner(row, card_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn said_of_inner(row: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::said_of(row)?;
    Ok(out)
}

/// `said_of`.
#[pyfunction]
#[pyo3(name = "said_of", signature = (row))]
fn said_of_py(py: Python<'_>, row: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    said_of_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn gaps_fact_inner(
    found: Bound<'_, PyAny>,
    said: Bound<'_, PyAny>,
    row: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let found: serde_json::Value = crate::pyconv::FromPy::from_py(&found)?;
    let said: serde_json::Value = crate::pyconv::FromPy::from_py(&said)?;
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::gaps_fact(found, said, row)?;
    Ok(out)
}

/// `gaps_fact`.
#[pyfunction]
#[pyo3(name = "gaps_fact", signature = (found, said, row))]
fn gaps_fact_py(
    py: Python<'_>,
    found: Bound<'_, PyAny>,
    said: Bound<'_, PyAny>,
    row: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    gaps_fact_inner(found, said, row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn typed_out_inner(text: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::typed_out(text)?;
    Ok(out)
}

/// `typed_out`.
#[pyfunction]
#[pyo3(name = "typed_out", signature = (text))]
fn typed_out_py(py: Python<'_>, text: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    typed_out_inner(text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn said_refusal_inner(
    text: Bound<'_, PyAny>,
    said: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let said: serde_json::Value = crate::pyconv::FromPy::from_py(&said)?;
    let out = port::said_refusal(text, said)?;
    Ok(out)
}

/// `said_refusal`.
#[pyfunction]
#[pyo3(name = "said_refusal", signature = (text, said))]
fn said_refusal_py(
    py: Python<'_>,
    text: Bound<'_, PyAny>,
    said: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    said_refusal_inner(text, said)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn again_asked_inner(
    row: Option<Bound<'_, PyAny>>,
    key: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let row: Option<serde_json::Value> = match &row {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let key: Option<serde_json::Value> = match &key {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::again_asked(row, key)?;
    Ok(out)
}

/// `again_asked`.
#[pyfunction]
#[pyo3(name = "again_asked", signature = (row, key=None))]
fn again_asked_py(
    py: Python<'_>,
    row: Option<Bound<'_, PyAny>>,
    key: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    again_asked_inner(row, key)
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
    m.add_function(wrap_pyfunction!(crate::title_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::shown_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::finger_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::as_front_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::waits_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_rows_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_same_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_refresh_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_replaced_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replaced_push_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::changed_push_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::withdrawn_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_set_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::again_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::hold_part_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::hold_form_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::can_change_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::again_step_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::over_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::claim_step_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::started_row_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unstarted_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::said_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::gaps_fact_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::typed_out_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::said_refusal_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::again_asked_py, m)?)?;
    Ok(())
}
