//! Python bindings for `src/meshpipeline/engines/notes_rules.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "bisect",
            "collections.abc",
            "difflib",
            "json",
            "logging",
            "math",
            "meshpipeline.cad.part_words",
            "meshpipeline.contracts",
            "meshpipeline.contracts.user_notes",
            "meshpipeline.engines.notes_question",
            "meshpipeline.engines.shell_requirements",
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
        "bisect",
        "collections.abc",
        "difflib",
        "json",
        "logging",
        "math",
        "meshpipeline.cad.part_words",
        "meshpipeline.contracts",
        "meshpipeline.contracts.user_notes",
        "meshpipeline.engines.notes_question",
        "meshpipeline.engines.shell_requirements",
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

fn notes_text_inner(state: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let state: serde_json::Value = crate::pyconv::FromPy::from_py(&state)?;
    let out = port::notes_text(state)?;
    Ok(out)
}

/// `notes_text`.
#[pyfunction]
#[pyo3(name = "notes_text", signature = (state))]
fn notes_text_py(py: Python<'_>, state: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    notes_text_inner(state)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn instead_for_inner(quote: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let out = port::instead_for(quote)?;
    Ok(out)
}

/// `instead_for`.
#[pyfunction]
#[pyo3(name = "instead_for", signature = (quote))]
fn instead_for_py(py: Python<'_>, quote: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    instead_for_inner(quote)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn replaced_numbers_inner(quote: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let out = port::replaced_numbers(quote)?;
    Ok(out)
}

/// `replaced_numbers`.
#[pyfunction]
#[pyo3(name = "replaced_numbers", signature = (quote))]
fn replaced_numbers_py(py: Python<'_>, quote: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    replaced_numbers_inner(quote)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn asks_nothing_inner(text: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::asks_nothing(text)?;
    Ok(out)
}

/// `asks_nothing`.
#[pyfunction]
#[pyo3(name = "asks_nothing", signature = (text))]
fn asks_nothing_py(py: Python<'_>, text: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    asks_nothing_inner(text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn prefers_quads_inner(text: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::prefers_quads(text)?;
    Ok(out)
}

/// `prefers_quads`.
#[pyfunction]
#[pyo3(name = "prefers_quads", signature = (text))]
fn prefers_quads_py(py: Python<'_>, text: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    prefers_quads_inner(text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn kind_words_inner(
    want: Bound<'_, PyAny>,
    quote: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let want: serde_json::Value = crate::pyconv::FromPy::from_py(&want)?;
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let out = port::kind_words(want, quote)?;
    Ok(out)
}

/// `kind_words`.
#[pyfunction]
#[pyo3(name = "kind_words", signature = (want, quote))]
fn kind_words_py(
    py: Python<'_>,
    want: Bound<'_, PyAny>,
    quote: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    kind_words_inner(want, quote)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn kind_in_words_inner(text: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let text: serde_json::Value = crate::pyconv::FromPy::from_py(&text)?;
    let out = port::kind_in_words(text)?;
    Ok(out)
}

/// `kind_in_words`.
#[pyfunction]
#[pyo3(name = "kind_in_words", signature = (text))]
fn kind_in_words_py(py: Python<'_>, text: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    kind_in_words_inner(text)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn limit_words_inner(lim: Bound<'_, PyAny>, cells: bool) -> Result<serde_json::Value, String> {
    let lim: serde_json::Value = crate::pyconv::FromPy::from_py(&lim)?;
    let out = port::limit_words(lim, cells)?;
    Ok(out)
}

/// `limit_words`.
#[pyfunction]
#[pyo3(name = "limit_words", signature = (lim, *, cells=false))]
fn limit_words_py(py: Python<'_>, lim: Bound<'_, PyAny>, cells: bool) -> PyResult<Py<PyAny>> {
    limit_words_inner(lim, cells)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn empty_inner() -> Result<serde_json::Value, String> {
    let out = port::empty()?;
    Ok(out)
}

/// `empty`.
#[pyfunction]
#[pyo3(name = "empty", signature = ())]
fn empty_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    empty_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn check_inner(
    arguments: Bound<'_, PyAny>,
    notes: Bound<'_, PyAny>,
    route: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let arguments: serde_json::Value = crate::pyconv::FromPy::from_py(&arguments)?;
    let notes: serde_json::Value = crate::pyconv::FromPy::from_py(&notes)?;
    let route: Option<serde_json::Value> = match &route {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::check(arguments, notes, route)?;
    Ok(out)
}

/// `check`.
#[pyfunction]
#[pyo3(name = "check", signature = (arguments, notes, route=None))]
fn check_py(
    py: Python<'_>,
    arguments: Bound<'_, PyAny>,
    notes: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] route: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    check_inner(arguments, notes, route)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn counts_before_in_inner(block: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let block: serde_json::Value = crate::pyconv::FromPy::from_py(&block)?;
    let out = port::counts_before_in(block)?;
    Ok(out)
}

/// `counts_before_in`.
#[pyfunction]
#[pyo3(name = "counts_before_in", signature = (block))]
fn counts_before_in_py(py: Python<'_>, block: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    counts_before_in_inner(block)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn read_by_turn_before_inner(
    value: Option<f64>,
    quote: Bound<'_, PyAny>,
    before: Vec<f64>,
) -> Result<serde_json::Value, String> {
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let out = port::read_by_turn_before(value, quote, before)?;
    Ok(out)
}

/// `read_by_turn_before`.
#[pyfunction]
#[pyo3(name = "read_by_turn_before", signature = (value, quote, before))]
fn read_by_turn_before_py(
    py: Python<'_>,
    value: Option<f64>,
    quote: Bound<'_, PyAny>,
    before: Vec<f64>,
) -> PyResult<Py<PyAny>> {
    read_by_turn_before_inner(value, quote, before)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn section_inner(
    status: Bound<'_, PyAny>,
    requirements: Option<Bound<'_, PyAny>>,
    dropped: Option<Bound<'_, PyAny>>,
    not_applied: Option<Bound<'_, PyAny>>,
    note: Option<Bound<'_, PyAny>>,
    key: Option<Bound<'_, PyAny>>,
    source: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let status: serde_json::Value = crate::pyconv::FromPy::from_py(&status)?;
    let requirements: Option<serde_json::Value> = match &requirements {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let dropped: Option<serde_json::Value> = match &dropped {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let not_applied: Option<serde_json::Value> = match &not_applied {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let note: Option<serde_json::Value> = match &note {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let key: Option<serde_json::Value> = match &key {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let source: Option<serde_json::Value> = match &source {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::section(
        status,
        requirements,
        dropped,
        not_applied,
        note,
        key,
        source,
    )?;
    Ok(out)
}

/// `section`.
#[pyfunction]
#[pyo3(name = "section", signature = (status, *, requirements=None, dropped=None, not_applied=None, note=None, key=None, source=None))]
fn section_py(
    py: Python<'_>,
    status: Bound<'_, PyAny>,
    requirements: Option<Bound<'_, PyAny>>,
    dropped: Option<Bound<'_, PyAny>>,
    not_applied: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] note: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] key: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] source: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    section_inner(
        status,
        requirements,
        dropped,
        not_applied,
        note,
        key,
        source,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn not_applied_line_inner(quote: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let quote: serde_json::Value = crate::pyconv::FromPy::from_py(&quote)?;
    let out = port::not_applied_line(quote)?;
    Ok(out)
}

/// `not_applied_line`.
#[pyfunction]
#[pyo3(name = "not_applied_line", signature = (quote))]
fn not_applied_line_py(py: Python<'_>, quote: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    not_applied_line_inner(quote)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn not_mesh_words_inner(entries: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let entries: serde_json::Value = crate::pyconv::FromPy::from_py(&entries)?;
    let out = port::not_mesh_words(entries)?;
    Ok(out)
}

/// `not_mesh_words`.
#[pyfunction]
#[pyo3(name = "not_mesh_words", signature = (entries))]
fn not_mesh_words_py(py: Python<'_>, entries: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    not_mesh_words_inner(entries)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn apply_strictness_inner(py: Python<'_>, req: Bound<'_, PyAny>) -> Result<Py<PyAny>, String> {
    let mut req: serde_json::Value = crate::pyconv::FromPy::from_py(&req)?;
    let (ret, failure): (Py<PyAny>, Option<String>) = match port::apply_strictness(&mut req) {
        Ok(out) => (
            crate::pyconv::ToPy::into_py(out, py).map_err(|e| e.to_string())?,
            None,
        ),
        Err(e) => (py.None(), Some(e)),
    };
    let after: Vec<Py<PyAny>> =
        vec![crate::pyconv::ToPy::into_py(req, py).map_err(|e| e.to_string())?];
    let exception: Py<PyAny> = match failure {
        Some(e) => crate::error(e).into_value(py).into_any(),
        None => py.None(),
    };
    let items = [
        ret,
        pyo3::types::PyList::new(py, after)
            .map_err(|e| e.to_string())?
            .into_any()
            .unbind(),
        pyo3::types::PyString::new(py, "").into_any().unbind(),
        exception,
    ];
    pyo3::types::PyTuple::new(py, items)
        .map(|t| t.into_any().unbind())
        .map_err(|e| e.to_string())
}

/// `apply_strictness`.
#[pyfunction]
#[pyo3(name = "apply_strictness", signature = (req))]
fn apply_strictness_py(py: Python<'_>, req: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    apply_strictness_inner(py, req).map_err(crate::error)
}

fn strictness_words_inner(req: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let req: Option<serde_json::Value> = match &req {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::strictness_words(req)?;
    Ok(out)
}

/// `strictness_words`.
#[pyfunction]
#[pyo3(name = "strictness_words", signature = (req))]
fn strictness_words_py(py: Python<'_>, req: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    strictness_words_inner(req)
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
    m.add_function(wrap_pyfunction!(crate::notes_text_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::instead_for_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replaced_numbers_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asks_nothing_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::prefers_quads_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kind_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kind_in_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::limit_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::empty_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::check_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::counts_before_in_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::read_by_turn_before_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::section_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::not_applied_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::not_mesh_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::apply_strictness_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::strictness_words_py, m)?)?;
    Ok(())
}
