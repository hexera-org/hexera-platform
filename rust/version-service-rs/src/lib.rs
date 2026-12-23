//! Python bindings for `src/meshpipeline/application/version_service.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "asyncio",
            "collections.abc",
            "dataclasses",
            "datetime",
            "importlib",
            "json",
            "logging",
            "math",
            "meshpipeline.application",
            "meshpipeline.application.build_mesh",
            "meshpipeline.application.build_slots",
            "meshpipeline.application.card_form",
            "meshpipeline.application.study_workers",
            "meshpipeline.contracts",
            "meshpipeline.contracts.object_storage",
            "meshpipeline.engines.cfd_exports",
            "meshpipeline.engines.fea_writers",
            "meshpipeline.engines.registry",
            "meshpipeline.persistence.models",
            "meshpipeline.persistence.repositories.artifact_repository",
            "meshpipeline.persistence.session",
            "meshpipeline.settings.policy",
            "pathlib",
            "re",
            "sqlalchemy",
            "sqlalchemy.dialects.postgresql",
            "tempfile",
            "threading",
            "typing",
            "uuid",
            "zipfile",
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
        "asyncio",
        "collections.abc",
        "dataclasses",
        "datetime",
        "importlib",
        "json",
        "logging",
        "math",
        "meshpipeline.application",
        "meshpipeline.application.build_mesh",
        "meshpipeline.application.build_slots",
        "meshpipeline.application.card_form",
        "meshpipeline.application.study_workers",
        "meshpipeline.contracts",
        "meshpipeline.contracts.object_storage",
        "meshpipeline.engines.cfd_exports",
        "meshpipeline.engines.fea_writers",
        "meshpipeline.engines.registry",
        "meshpipeline.persistence.models",
        "meshpipeline.persistence.repositories.artifact_repository",
        "meshpipeline.persistence.session",
        "meshpipeline.settings.policy",
        "pathlib",
        "re",
        "sqlalchemy",
        "sqlalchemy.dialects.postgresql",
        "tempfile",
        "threading",
        "typing",
        "uuid",
        "zipfile",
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

    pub fn one_base_as(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "base_as")
    }

    pub fn one_how(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "how")
    }

    pub fn one_key(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "key")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    pub fn one_pid(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "pid")
    }

    pub fn one_version_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "version_id")
    }

    pub fn optional_engine(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "engine")
    }
}

fn count_words_inner(n: f64) -> Result<String, String> {
    let out = port::count_words(n)?;
    Ok(out)
}

/// `count_words`.
#[pyfunction]
#[pyo3(name = "count_words", signature = (n))]
fn count_words_py(n: f64) -> PyResult<String> {
    count_words_inner(n).map_err(crate::error)
}

fn value_words_inner(key: String, value: Bound<'_, PyAny>) -> Result<String, String> {
    let value: serde_json::Value = crate::pyconv::FromPy::from_py(&value)?;
    let out = port::value_words(key, value)?;
    Ok(out)
}

/// `value_words`.
#[pyfunction]
#[pyo3(name = "value_words", signature = (key, value))]
fn value_words_py(
    #[pyo3(from_py_with = crate::py_str::one_key)] key: String,
    value: Bound<'_, PyAny>,
) -> PyResult<String> {
    value_words_inner(key, value).map_err(crate::error)
}

fn parse_number_inner(number: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let number: serde_json::Value = crate::pyconv::FromPy::from_py(&number)?;
    let out = port::parse_number(number)?;
    Ok(out)
}

/// `parse_number`.
#[pyfunction]
#[pyo3(name = "parse_number", signature = (number))]
fn parse_number_py(py: Python<'_>, number: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    parse_number_inner(number)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn next_minor_inner(rows: Bound<'_, PyAny>, name: String) -> Result<String, String> {
    let rows: serde_json::Value = crate::pyconv::FromPy::from_py(&rows)?;
    let out = port::next_minor(rows, name)?;
    Ok(out)
}

/// `next_minor`.
#[pyfunction]
#[pyo3(name = "next_minor", signature = (rows, name))]
fn next_minor_py(
    rows: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
) -> PyResult<String> {
    next_minor_inner(rows, name).map_err(crate::error)
}

fn shape_inner(row: Bound<'_, PyAny>, latest: bool) -> Result<serde_json::Value, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::shape(row, latest)?;
    Ok(out)
}

/// `shape`.
#[pyfunction]
#[pyo3(name = "shape", signature = (row, *, latest))]
fn shape_py(py: Python<'_>, row: Bound<'_, PyAny>, latest: bool) -> PyResult<Py<PyAny>> {
    shape_inner(row, latest)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn version_card_inner(
    pid: String,
    payload: Bound<'_, PyAny>,
    prev: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let payload: serde_json::Value = crate::pyconv::FromPy::from_py(&payload)?;
    let prev: Option<serde_json::Value> = match &prev {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::version_card(pid, payload, prev, names)?;
    Ok(out)
}

/// `version_card`.
#[pyfunction]
#[pyo3(name = "version_card", signature = (pid, payload, prev, names=None))]
fn version_card_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_pid)] pid: String,
    payload: Bound<'_, PyAny>,
    prev: Option<Bound<'_, PyAny>>,
    names: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    version_card_inner(pid, payload, prev, names)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn bundle_prefix_inner(version_id: String) -> Result<String, String> {
    let out = port::bundle_prefix(version_id)?;
    Ok(out)
}

/// `bundle_prefix`.
#[pyfunction]
#[pyo3(name = "bundle_prefix", signature = (version_id))]
fn bundle_prefix_py(
    #[pyo3(from_py_with = crate::py_str::one_version_id)] version_id: String,
) -> PyResult<String> {
    bundle_prefix_inner(version_id).map_err(crate::error)
}

fn family_targets_inner(
    cells: Bound<'_, PyAny>,
    ratio: Bound<'_, PyAny>,
    base_as: String,
    dims: i64,
) -> Result<Vec<serde_json::Value>, String> {
    let cells: serde_json::Value = crate::pyconv::FromPy::from_py(&cells)?;
    let ratio: serde_json::Value = crate::pyconv::FromPy::from_py(&ratio)?;
    let out = port::family_targets(cells, ratio, base_as, dims)?;
    Ok(out)
}

/// `family_targets`.
#[pyfunction]
#[pyo3(name = "family_targets", signature = (cells, ratio, *, base_as=String::from("medium"), dims=3))]
fn family_targets_py(
    py: Python<'_>,
    cells: Bound<'_, PyAny>,
    ratio: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_base_as)] base_as: String,
    dims: i64,
) -> PyResult<Py<PyAny>> {
    family_targets_inner(cells, ratio, base_as, dims)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn level_band_inner(ratio: f64) -> Result<f64, String> {
    let out = port::level_band(ratio)?;
    Ok(out)
}

/// `level_band`.
#[pyfunction]
#[pyo3(name = "level_band", signature = (ratio))]
fn level_band_py(ratio: f64) -> PyResult<f64> {
    level_band_inner(ratio).map_err(crate::error)
}

fn family_budget_words_inner(pay: Bound<'_, PyAny>) -> Result<String, String> {
    let pay: serde_json::Value = crate::pyconv::FromPy::from_py(&pay)?;
    let out = port::family_budget_words(pay)?;
    Ok(out)
}

/// `family_budget_words`.
#[pyfunction]
#[pyo3(name = "family_budget_words", signature = (pay))]
fn family_budget_words_py(pay: Bound<'_, PyAny>) -> PyResult<String> {
    family_budget_words_inner(pay).map_err(crate::error)
}

fn level_scaled_inner(
    commands: Bound<'_, PyAny>,
    scale: f64,
    how: String,
    dims: i64,
    engine: Option<String>,
) -> Result<serde_json::Value, String> {
    let commands: serde_json::Value = crate::pyconv::FromPy::from_py(&commands)?;
    let out = port::level_scaled(commands, scale, how, dims, engine)?;
    Ok(out)
}

/// `level_scaled`.
#[pyfunction]
#[pyo3(name = "level_scaled", signature = (commands, scale, how, *, dims=3, engine=None))]
fn level_scaled_py(
    py: Python<'_>,
    commands: Bound<'_, PyAny>,
    scale: f64,
    #[pyo3(from_py_with = crate::py_str::one_how)] how: String,
    dims: i64,
    #[pyo3(from_py_with = crate::py_str::optional_engine)] engine: Option<String>,
) -> PyResult<Py<PyAny>> {
    level_scaled_inner(commands, scale, how, dims, engine)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn with_fix_inner(
    commands: Bound<'_, PyAny>,
    fix: Bound<'_, PyAny>,
) -> Result<Vec<serde_json::Value>, String> {
    let commands: serde_json::Value = crate::pyconv::FromPy::from_py(&commands)?;
    let fix: serde_json::Value = crate::pyconv::FromPy::from_py(&fix)?;
    let out = port::with_fix(commands, fix)?;
    Ok(out)
}

/// `with_fix`.
#[pyfunction]
#[pyo3(name = "with_fix", signature = (commands, fix))]
fn with_fix_py(
    py: Python<'_>,
    commands: Bound<'_, PyAny>,
    fix: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    with_fix_inner(commands, fix)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn level_fix_inner(
    brief_commands: Bound<'_, PyAny>,
    delivered: Bound<'_, PyAny>,
    scale: f64,
) -> Result<serde_json::Value, String> {
    let brief_commands: serde_json::Value = crate::pyconv::FromPy::from_py(&brief_commands)?;
    let delivered: serde_json::Value = crate::pyconv::FromPy::from_py(&delivered)?;
    let out = port::level_fix(brief_commands, delivered, scale)?;
    Ok(out)
}

/// `level_fix`.
#[pyfunction]
#[pyo3(name = "level_fix", signature = (brief_commands, delivered, scale=1.0))]
fn level_fix_py(
    py: Python<'_>,
    brief_commands: Bound<'_, PyAny>,
    delivered: Bound<'_, PyAny>,
    scale: f64,
) -> PyResult<Py<PyAny>> {
    level_fix_inner(brief_commands, delivered, scale)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn shared_fix_inner(
    levels: Bound<'_, PyAny>,
    before: Option<Bound<'_, PyAny>>,
    dropped: Option<Bound<'_, PyAny>>,
) -> Result<Vec<serde_json::Value>, String> {
    let levels: serde_json::Value = crate::pyconv::FromPy::from_py(&levels)?;
    let before: Option<serde_json::Value> = match &before {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let dropped: Option<serde_json::Value> = match &dropped {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::shared_fix(levels, before, dropped)?;
    Ok(out)
}

/// `shared_fix`.
#[pyfunction]
#[pyo3(name = "shared_fix", signature = (levels, before=None, dropped=None))]
fn shared_fix_py(
    py: Python<'_>,
    levels: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] before: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] dropped: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    shared_fix_inner(levels, before, dropped)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn fix_words_inner(fix: Bound<'_, PyAny>) -> Result<String, String> {
    let fix: serde_json::Value = crate::pyconv::FromPy::from_py(&fix)?;
    let out = port::fix_words(fix)?;
    Ok(out)
}

/// `fix_words`.
#[pyfunction]
#[pyo3(name = "fix_words", signature = (fix))]
fn fix_words_py(fix: Bound<'_, PyAny>) -> PyResult<String> {
    fix_words_inner(fix).map_err(crate::error)
}

fn fix_card_words_inner(fix: Bound<'_, PyAny>) -> Result<String, String> {
    let fix: serde_json::Value = crate::pyconv::FromPy::from_py(&fix)?;
    let out = port::fix_card_words(fix)?;
    Ok(out)
}

/// `fix_card_words`.
#[pyfunction]
#[pyo3(name = "fix_card_words", signature = (fix))]
fn fix_card_words_py(fix: Bound<'_, PyAny>) -> PyResult<String> {
    fix_card_words_inner(fix).map_err(crate::error)
}

fn family_table_inner(members: Bound<'_, PyAny>, dims: i64) -> Result<serde_json::Value, String> {
    let members: serde_json::Value = crate::pyconv::FromPy::from_py(&members)?;
    let out = port::family_table(members, dims)?;
    Ok(out)
}

/// `family_table`.
#[pyfunction]
#[pyo3(name = "family_table", signature = (members, dims))]
fn family_table_py(py: Python<'_>, members: Bound<'_, PyAny>, dims: i64) -> PyResult<Py<PyAny>> {
    family_table_inner(members, dims)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn member_commands_inner(
    commands: Bound<'_, PyAny>,
    cells: i64,
    how: String,
    engine: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let commands: serde_json::Value = crate::pyconv::FromPy::from_py(&commands)?;
    let out = port::member_commands(commands, cells, how, engine)?;
    Ok(out)
}

/// `member_commands`.
#[pyfunction]
#[pyo3(name = "member_commands", signature = (commands, cells, how, engine=None))]
fn member_commands_py(
    py: Python<'_>,
    commands: Bound<'_, PyAny>,
    cells: i64,
    #[pyo3(from_py_with = crate::py_str::one_how)] how: String,
    #[pyo3(from_py_with = crate::py_str::optional_engine)] engine: Option<String>,
) -> PyResult<Py<PyAny>> {
    member_commands_inner(commands, cells, how, engine)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn has_size_inner(commands: Bound<'_, PyAny>) -> Result<bool, String> {
    let commands: serde_json::Value = crate::pyconv::FromPy::from_py(&commands)?;
    let out = port::has_size(commands)?;
    Ok(out)
}

/// `has_size`.
#[pyfunction]
#[pyo3(name = "has_size", signature = (commands))]
fn has_size_py(commands: Bound<'_, PyAny>) -> PyResult<bool> {
    has_size_inner(commands).map_err(crate::error)
}

fn scaled_commands_inner(
    commands: Bound<'_, PyAny>,
    scale: f64,
    how: String,
    dims: i64,
    engine: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let commands: serde_json::Value = crate::pyconv::FromPy::from_py(&commands)?;
    let out = port::scaled_commands(commands, scale, how, dims, engine)?;
    Ok(out)
}

/// `scaled_commands`.
#[pyfunction]
#[pyo3(name = "scaled_commands", signature = (commands, scale, how, *, dims=3, engine=None))]
fn scaled_commands_py(
    py: Python<'_>,
    commands: Bound<'_, PyAny>,
    scale: f64,
    #[pyo3(from_py_with = crate::py_str::one_how)] how: String,
    dims: i64,
    #[pyo3(from_py_with = crate::py_str::optional_engine)] engine: Option<String>,
) -> PyResult<Py<PyAny>> {
    scaled_commands_inner(commands, scale, how, dims, engine)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn family_round_inner(pay: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let pay: serde_json::Value = crate::pyconv::FromPy::from_py(&pay)?;
    let out = port::family_round(pay)?;
    Ok(out)
}

/// `family_round`.
#[pyfunction]
#[pyo3(name = "family_round", signature = (pay))]
fn family_round_py(py: Python<'_>, pay: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    family_round_inner(pay)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn family_why_inner(
    pay: Bound<'_, PyAny>,
    todo: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let pay: serde_json::Value = crate::pyconv::FromPy::from_py(&pay)?;
    let todo: serde_json::Value = crate::pyconv::FromPy::from_py(&todo)?;
    let names: Option<serde_json::Value> = match &names {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::family_why(pay, todo, names)?;
    Ok(out)
}

/// `family_why`.
#[pyfunction]
#[pyo3(name = "family_why", signature = (pay, todo, names=None))]
fn family_why_py(
    pay: Bound<'_, PyAny>,
    todo: Bound<'_, PyAny>,
    names: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    family_why_inner(pay, todo, names).map_err(crate::error)
}

fn added_round_inner(pay: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let pay: serde_json::Value = crate::pyconv::FromPy::from_py(&pay)?;
    let out = port::added_round(pay)?;
    Ok(out)
}

/// `added_round`.
#[pyfunction]
#[pyo3(name = "added_round", signature = (pay))]
fn added_round_py(py: Python<'_>, pay: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    added_round_inner(pay)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn added_why_inner(adds: Bound<'_, PyAny>) -> Result<String, String> {
    let adds: serde_json::Value = crate::pyconv::FromPy::from_py(&adds)?;
    let out = port::added_why(adds)?;
    Ok(out)
}

/// `added_why`.
#[pyfunction]
#[pyo3(name = "added_why", signature = (adds))]
fn added_why_py(adds: Bound<'_, PyAny>) -> PyResult<String> {
    added_why_inner(adds).map_err(crate::error)
}

fn extended_inner(
    pay: Bound<'_, PyAny>,
    adds: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let pay: serde_json::Value = crate::pyconv::FromPy::from_py(&pay)?;
    let adds: serde_json::Value = crate::pyconv::FromPy::from_py(&adds)?;
    let out = port::extended(pay, adds)?;
    Ok(out)
}

/// `extended`.
#[pyfunction]
#[pyo3(name = "extended", signature = (pay, adds))]
fn extended_py(
    py: Python<'_>,
    pay: Bound<'_, PyAny>,
    adds: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    extended_inner(pay, adds)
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
    m.add_function(wrap_pyfunction!(crate::count_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::value_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_number_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::next_minor_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::shape_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::version_card_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::bundle_prefix_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::family_targets_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::level_band_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::family_budget_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::level_scaled_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::with_fix_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::level_fix_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::shared_fix_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fix_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fix_card_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::family_table_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::member_commands_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::has_size_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::scaled_commands_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::family_round_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::family_why_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::added_round_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::added_why_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::extended_py, m)?)?;
    Ok(())
}
