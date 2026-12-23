//! Python bindings for `src/meshpipeline/agents/intake/plan_talk.py`: generated from the signatures in `port.rs` by rust-anything.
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
            "meshpipeline.application",
            "meshpipeline.application.plan_cost",
            "meshpipeline.contracts",
            "meshpipeline.engines.fea_plan",
            "meshpipeline.engines.promises",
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
        "collections.abc",
        "meshpipeline.agents.intake",
        "meshpipeline.application",
        "meshpipeline.application.plan_cost",
        "meshpipeline.contracts",
        "meshpipeline.engines.fea_plan",
        "meshpipeline.engines.promises",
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

    pub fn one_analysis(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "analysis")
    }

    pub fn one_asked_typed(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "asked_typed")
    }

    pub fn one_consent(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "consent")
    }

    pub fn one_engine(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "engine")
    }

    pub fn one_last_line(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "last_line")
    }

    pub fn one_note_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "note_id")
    }

    pub fn one_noun(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "noun")
    }

    pub fn one_text(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "text")
    }
}

fn words_of_inner(text: String) -> Result<String, String> {
    let out = port::words_of(text)?;
    Ok(out)
}

/// `words_of`.
#[pyfunction]
#[pyo3(name = "words_of", signature = (text))]
fn words_of_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<String> {
    words_of_inner(text).map_err(crate::error)
}

fn reading_inner(
    text: String,
    carries: bool,
    asked: bool,
    consent: String,
    engine: String,
) -> Result<String, String> {
    let out = port::reading(text, carries, asked, consent, engine)?;
    Ok(out)
}

/// `reading`.
#[pyfunction]
#[pyo3(name = "reading", signature = (text, *, carries=false, asked=false, consent=String::from(""), engine=String::from("")))]
fn reading_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    carries: bool,
    asked: bool,
    #[pyo3(from_py_with = crate::py_str::one_consent)] consent: String,
    #[pyo3(from_py_with = crate::py_str::one_engine)] engine: String,
) -> PyResult<String> {
    reading_inner(text, carries, asked, consent, engine).map_err(crate::error)
}

fn asks_inner(text: String) -> Result<bool, String> {
    let out = port::asks(text)?;
    Ok(out)
}

/// `asks`.
#[pyfunction]
#[pyo3(name = "asks", signature = (text))]
fn asks_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<bool> {
    asks_inner(text).map_err(crate::error)
}

fn mesh_question_inner(text: String) -> Result<bool, String> {
    let out = port::mesh_question(text)?;
    Ok(out)
}

/// `mesh_question`.
#[pyfunction]
#[pyo3(name = "mesh_question", signature = (text))]
fn mesh_question_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<bool> {
    mesh_question_inner(text).map_err(crate::error)
}

fn about_the_mesh_inner(text: String) -> Result<bool, String> {
    let out = port::about_the_mesh(text)?;
    Ok(out)
}

/// `about_the_mesh`.
#[pyfunction]
#[pyo3(name = "about_the_mesh", signature = (text))]
fn about_the_mesh_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<bool> {
    about_the_mesh_inner(text).map_err(crate::error)
}

fn requirement_content_inner(text: String, carries: bool) -> Result<bool, String> {
    let out = port::requirement_content(text, carries)?;
    Ok(out)
}

/// `requirement_content`.
#[pyfunction]
#[pyo3(name = "requirement_content", signature = (text, *, carries=false))]
fn requirement_content_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    carries: bool,
) -> PyResult<bool> {
    requirement_content_inner(text, carries).map_err(crate::error)
}

fn exact_go_inner(text: String) -> Result<bool, String> {
    let out = port::exact_go(text)?;
    Ok(out)
}

/// `exact_go`.
#[pyfunction]
#[pyo3(name = "exact_go", signature = (text))]
fn exact_go_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<bool> {
    exact_go_inner(text).map_err(crate::error)
}

fn plan_change_inner(text: String) -> Result<bool, String> {
    let out = port::plan_change(text)?;
    Ok(out)
}

/// `plan_change`.
#[pyfunction]
#[pyo3(name = "plan_change", signature = (text))]
fn plan_change_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<bool> {
    plan_change_inner(text).map_err(crate::error)
}

fn never_go_inner(text: String) -> Result<bool, String> {
    let out = port::never_go(text)?;
    Ok(out)
}

/// `never_go`.
#[pyfunction]
#[pyo3(name = "never_go", signature = (text))]
fn never_go_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<bool> {
    never_go_inner(text).map_err(crate::error)
}

fn answers_another_question_inner(text: String, last_line: String) -> Result<bool, String> {
    let out = port::answers_another_question(text, last_line)?;
    Ok(out)
}

/// `answers_another_question`.
#[pyfunction]
#[pyo3(name = "answers_another_question", signature = (text, last_line))]
fn answers_another_question_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::py_str::one_last_line)] last_line: String,
) -> PyResult<bool> {
    answers_another_question_inner(text, last_line).map_err(crate::error)
}

fn goish_inner(text: String, consent: String) -> Result<bool, String> {
    let out = port::goish(text, consent)?;
    Ok(out)
}

/// `goish`.
#[pyfunction]
#[pyo3(name = "goish", signature = (text, *, consent=String::from("")))]
fn goish_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::py_str::one_consent)] consent: String,
) -> PyResult<bool> {
    goish_inner(text, consent).map_err(crate::error)
}

fn context_statement_inner(text: String, analysis: String) -> Result<bool, String> {
    let out = port::context_statement(text, analysis)?;
    Ok(out)
}

/// `context_statement`.
#[pyfunction]
#[pyo3(name = "context_statement", signature = (text, *, analysis=String::from("")))]
fn context_statement_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::py_str::one_analysis)] analysis: String,
) -> PyResult<bool> {
    context_statement_inner(text, analysis).map_err(crate::error)
}

fn asked_last_inner(messages: Bound<'_, PyAny>) -> Result<bool, String> {
    let messages: serde_json::Value = crate::pyconv::FromPy::from_py(&messages)?;
    let out = port::asked_last(messages)?;
    Ok(out)
}

/// `asked_last`.
#[pyfunction]
#[pyo3(name = "asked_last", signature = (messages))]
fn asked_last_py(messages: Bound<'_, PyAny>) -> PyResult<bool> {
    asked_last_inner(messages).map_err(crate::error)
}

fn asks_of_the_mesh_inner(text: String) -> Result<bool, String> {
    let out = port::asks_of_the_mesh(text)?;
    Ok(out)
}

/// `asks_of_the_mesh`.
#[pyfunction]
#[pyo3(name = "asks_of_the_mesh", signature = (text))]
fn asks_of_the_mesh_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<bool> {
    asks_of_the_mesh_inner(text).map_err(crate::error)
}

fn geometry_edit_inner(text: String) -> Result<bool, String> {
    let out = port::geometry_edit(text)?;
    Ok(out)
}

/// `geometry_edit`.
#[pyfunction]
#[pyo3(name = "geometry_edit", signature = (text))]
fn geometry_edit_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<bool> {
    geometry_edit_inner(text).map_err(crate::error)
}

fn kept_reply_inner(text: String) -> Result<String, String> {
    let out = port::kept_reply(text)?;
    Ok(out)
}

/// `kept_reply`.
#[pyfunction]
#[pyo3(name = "kept_reply", signature = (text))]
fn kept_reply_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<String> {
    kept_reply_inner(text).map_err(crate::error)
}

fn kept_line_inner(text: String, faces: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let faces: Option<serde_json::Value> = match &faces {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::kept_line(text, faces)?;
    Ok(out)
}

/// `kept_line`.
#[pyfunction]
#[pyo3(name = "kept_line", signature = (text, faces=None))]
fn kept_line_py(
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::pyconv::given)] faces: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    kept_line_inner(text, faces).map_err(crate::error)
}

fn count_asks_inner(
    text: String,
    before: Option<Bound<'_, PyAny>>,
) -> Result<Vec<serde_json::Value>, String> {
    let before: Option<serde_json::Value> = match &before {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::count_asks(text, before)?;
    Ok(out)
}

/// `count_asks`.
#[pyfunction]
#[pyo3(name = "count_asks", signature = (text, before=None))]
fn count_asks_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::pyconv::given)] before: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    count_asks_inner(text, before)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn count_rows_inner(
    note: Bound<'_, PyAny>,
    flow: bool,
    note_id: String,
) -> Result<Vec<serde_json::Value>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::count_rows(note, flow, note_id)?;
    Ok(out)
}

/// `count_rows`.
#[pyfunction]
#[pyo3(name = "count_rows", signature = (note, *, flow, note_id=String::from("")))]
fn count_rows_py(
    py: Python<'_>,
    note: Bound<'_, PyAny>,
    flow: bool,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
) -> PyResult<Py<PyAny>> {
    count_rows_inner(note, flow, note_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn count_line_inner(row: Bound<'_, PyAny>, total: bool) -> Result<String, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::count_line(row, total)?;
    Ok(out)
}

/// `count_line`.
#[pyfunction]
#[pyo3(name = "count_line", signature = (row, *, total=false))]
fn count_line_py(row: Bound<'_, PyAny>, total: bool) -> PyResult<String> {
    count_line_inner(row, total).map_err(crate::error)
}

fn count_clash_inner(
    view: Option<Bound<'_, PyAny>>,
    rows: Bound<'_, PyAny>,
) -> Result<String, String> {
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let rows: serde_json::Value = crate::pyconv::FromPy::from_py(&rows)?;
    let out = port::count_clash(view, rows)?;
    Ok(out)
}

/// `count_clash`.
#[pyfunction]
#[pyo3(name = "count_clash", signature = (view, rows))]
fn count_clash_py(view: Option<Bound<'_, PyAny>>, rows: Bound<'_, PyAny>) -> PyResult<String> {
    count_clash_inner(view, rows).map_err(crate::error)
}

fn count_words_inner(n: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let n: Option<serde_json::Value> = match &n {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::count_words(n)?;
    Ok(out)
}

/// `count_words`.
#[pyfunction]
#[pyo3(name = "count_words", signature = (n))]
fn count_words_py(n: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    count_words_inner(n).map_err(crate::error)
}

fn cost_mine_inner(
    view: Option<Bound<'_, PyAny>>,
    rows: Bound<'_, PyAny>,
) -> Result<Option<serde_json::Value>, String> {
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let rows: serde_json::Value = crate::pyconv::FromPy::from_py(&rows)?;
    let out = port::cost_mine(view, rows)?;
    Ok(out)
}

/// `cost_mine`.
#[pyfunction]
#[pyo3(name = "cost_mine", signature = (view, rows))]
fn cost_mine_py(
    py: Python<'_>,
    view: Option<Bound<'_, PyAny>>,
    rows: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    cost_mine_inner(view, rows)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn count_reached_inner(t: Bound<'_, PyAny>, planned: i64) -> Result<bool, String> {
    let t: serde_json::Value = crate::pyconv::FromPy::from_py(&t)?;
    let out = port::count_reached(t, planned)?;
    Ok(out)
}

/// `count_reached`.
#[pyfunction]
#[pyo3(name = "count_reached", signature = (t, planned))]
fn count_reached_py(t: Bound<'_, PyAny>, planned: i64) -> PyResult<bool> {
    count_reached_inner(t, planned).map_err(crate::error)
}

fn target_cost_line_inner(
    after: Bound<'_, PyAny>,
    asked_typed: String,
    bigger: bool,
) -> Result<String, String> {
    let after: serde_json::Value = crate::pyconv::FromPy::from_py(&after)?;
    let out = port::target_cost_line(after, asked_typed, bigger)?;
    Ok(out)
}

/// `target_cost_line`.
#[pyfunction]
#[pyo3(name = "target_cost_line", signature = (after, *, asked_typed=String::from(""), bigger=false))]
fn target_cost_line_py(
    after: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_asked_typed)] asked_typed: String,
    bigger: bool,
) -> PyResult<String> {
    target_cost_line_inner(after, asked_typed, bigger).map_err(crate::error)
}

fn cost_line_inner(cost: Bound<'_, PyAny>, asked_typed: String) -> Result<String, String> {
    let cost: serde_json::Value = crate::pyconv::FromPy::from_py(&cost)?;
    let out = port::cost_line(cost, asked_typed)?;
    Ok(out)
}

/// `cost_line`.
#[pyfunction]
#[pyo3(name = "cost_line", signature = (cost, *, asked_typed=String::from("")))]
fn cost_line_py(
    cost: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_asked_typed)] asked_typed: String,
) -> PyResult<String> {
    cost_line_inner(cost, asked_typed).map_err(crate::error)
}

fn plan_facts_line_inner(f: Bound<'_, PyAny>) -> Result<String, String> {
    let f: serde_json::Value = crate::pyconv::FromPy::from_py(&f)?;
    let out = port::plan_facts_line(f)?;
    Ok(out)
}

/// `plan_facts_line`.
#[pyfunction]
#[pyo3(name = "plan_facts_line", signature = (f))]
fn plan_facts_line_py(f: Bound<'_, PyAny>) -> PyResult<String> {
    plan_facts_line_inner(f).map_err(crate::error)
}

fn face_words_inner(faces: Bound<'_, PyAny>) -> Result<String, String> {
    let faces: serde_json::Value = crate::pyconv::FromPy::from_py(&faces)?;
    let out = port::face_words(faces)?;
    Ok(out)
}

/// `face_words`.
#[pyfunction]
#[pyo3(name = "face_words", signature = (faces))]
fn face_words_py(faces: Bound<'_, PyAny>) -> PyResult<String> {
    face_words_inner(faces).map_err(crate::error)
}

fn row_what_inner(row: Bound<'_, PyAny>) -> Result<String, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::row_what(row)?;
    Ok(out)
}

/// `row_what`.
#[pyfunction]
#[pyo3(name = "row_what", signature = (row))]
fn row_what_py(row: Bound<'_, PyAny>) -> PyResult<String> {
    row_what_inner(row).map_err(crate::error)
}

fn row_place_inner(row: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let row: serde_json::Value = crate::pyconv::FromPy::from_py(&row)?;
    let out = port::row_place(row)?;
    Ok(out)
}

/// `row_place`.
#[pyfunction]
#[pyo3(name = "row_place", signature = (row))]
fn row_place_py(py: Python<'_>, row: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    row_place_inner(row)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn over_count_inner(rows: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let rows: serde_json::Value = crate::pyconv::FromPy::from_py(&rows)?;
    let out = port::over_count(rows)?;
    Ok(out)
}

/// `over_count`.
#[pyfunction]
#[pyo3(name = "over_count", signature = (rows))]
fn over_count_py(py: Python<'_>, rows: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    over_count_inner(rows)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn lines_mine_inner(view: Option<Bound<'_, PyAny>>, text: String) -> Result<Vec<String>, String> {
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::lines_mine(view, text)?;
    Ok(out)
}

/// `lines_mine`.
#[pyfunction]
#[pyo3(name = "lines_mine", signature = (view, text))]
fn lines_mine_py(
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
) -> PyResult<Vec<String>> {
    lines_mine_inner(view, text).map_err(crate::error)
}

fn plural_inner(noun: String) -> Result<String, String> {
    let out = port::plural(noun)?;
    Ok(out)
}

/// `plural`.
#[pyfunction]
#[pyo3(name = "plural", signature = (noun))]
fn plural_py(#[pyo3(from_py_with = crate::py_str::one_noun)] noun: String) -> PyResult<String> {
    plural_inner(noun).map_err(crate::error)
}

fn which_one_line_inner(u: Bound<'_, PyAny>) -> Result<String, String> {
    let u: serde_json::Value = crate::pyconv::FromPy::from_py(&u)?;
    let out = port::which_one_line(u)?;
    Ok(out)
}

/// `which_one_line`.
#[pyfunction]
#[pyo3(name = "which_one_line", signature = (u))]
fn which_one_line_py(u: Bound<'_, PyAny>) -> PyResult<String> {
    which_one_line_inner(u).map_err(crate::error)
}

fn none_line_inner(u: Bound<'_, PyAny>) -> Result<String, String> {
    let u: serde_json::Value = crate::pyconv::FromPy::from_py(&u)?;
    let out = port::none_line(u)?;
    Ok(out)
}

/// `none_line`.
#[pyfunction]
#[pyo3(name = "none_line", signature = (u))]
fn none_line_py(u: Bound<'_, PyAny>) -> PyResult<String> {
    none_line_inner(u).map_err(crate::error)
}

fn mine_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    note_id: String,
) -> Result<serde_json::Value, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::mine(note, view, note_id)?;
    Ok(out)
}

/// `mine`.
#[pyfunction]
#[pyo3(name = "mine", signature = (note, view, *, note_id=String::from("")))]
fn mine_py(
    py: Python<'_>,
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
) -> PyResult<Py<PyAny>> {
    mine_inner(note, view, note_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn points_only_inner(text: String) -> Result<bool, String> {
    let out = port::points_only(text)?;
    Ok(out)
}

/// `points_only`.
#[pyfunction]
#[pyo3(name = "points_only", signature = (text))]
fn points_only_py(#[pyo3(from_py_with = crate::py_str::one_text)] text: String) -> PyResult<bool> {
    points_only_inner(text).map_err(crate::error)
}

fn waiting_ask_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    note_id: String,
) -> Result<Option<serde_json::Value>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::waiting_ask(note, view, note_id)?;
    Ok(out)
}

/// `waiting_ask`.
#[pyfunction]
#[pyo3(name = "waiting_ask", signature = (note, view, *, note_id=String::from("")))]
fn waiting_ask_py(
    py: Python<'_>,
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
) -> PyResult<Py<PyAny>> {
    waiting_ask_inner(note, view, note_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn after_turn_inner(
    waiting: Option<Bound<'_, PyAny>>,
    text: String,
    faces: bool,
) -> Result<serde_json::Value, String> {
    let waiting: Option<serde_json::Value> = match &waiting {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::after_turn(waiting, text, faces)?;
    Ok(out)
}

/// `after_turn`.
#[pyfunction]
#[pyo3(name = "after_turn", signature = (waiting, *, text, faces))]
fn after_turn_py(
    py: Python<'_>,
    waiting: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    faces: bool,
) -> PyResult<Py<PyAny>> {
    after_turn_inner(waiting, text, faces)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn pictures_of_inner(note: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::pictures_of(note)?;
    Ok(out)
}

/// `pictures_of`.
#[pyfunction]
#[pyo3(name = "pictures_of", signature = (note))]
fn pictures_of_py(py: Python<'_>, note: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    pictures_of_inner(note)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn asks_mine_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    note_id: String,
    rows: Option<Bound<'_, PyAny>>,
) -> Result<Vec<serde_json::Value>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let rows: Option<serde_json::Value> = match &rows {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::asks_mine(note, view, note_id, rows)?;
    Ok(out)
}

/// `asks_mine`.
#[pyfunction]
#[pyo3(name = "asks_mine", signature = (note, view, *, note_id=String::from(""), rows=None))]
fn asks_mine_py(
    py: Python<'_>,
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
    #[pyo3(from_py_with = crate::pyconv::given)] rows: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    asks_mine_inner(note, view, note_id, rows)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn ask_said_inner(a: Bound<'_, PyAny>) -> Result<String, String> {
    let a: serde_json::Value = crate::pyconv::FromPy::from_py(&a)?;
    let out = port::ask_said(a)?;
    Ok(out)
}

/// `ask_said`.
#[pyfunction]
#[pyo3(name = "ask_said", signature = (a))]
fn ask_said_py(a: Bound<'_, PyAny>) -> PyResult<String> {
    ask_said_inner(a).map_err(crate::error)
}

fn fixed_reply_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
) -> Result<String, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::fixed_reply(note, view)?;
    Ok(out)
}

/// `fixed_reply`.
#[pyfunction]
#[pyo3(name = "fixed_reply", signature = (note, view))]
fn fixed_reply_py(note: Bound<'_, PyAny>, view: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    fixed_reply_inner(note, view).map_err(crate::error)
}

fn reply_for_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    note_id: String,
) -> Result<String, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::reply_for(note, view, note_id)?;
    Ok(out)
}

/// `reply_for`.
#[pyfunction]
#[pyo3(name = "reply_for", signature = (note, view, *, note_id=String::from("")))]
fn reply_for_py(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
) -> PyResult<String> {
    reply_for_inner(note, view, note_id).map_err(crate::error)
}

fn took_nothing_inner(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    note_id: String,
) -> Result<bool, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let view: Option<serde_json::Value> = match &view {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::took_nothing(note, view, note_id)?;
    Ok(out)
}

/// `took_nothing`.
#[pyfunction]
#[pyo3(name = "took_nothing", signature = (note, view, *, note_id=String::from("")))]
fn took_nothing_py(
    note: Bound<'_, PyAny>,
    view: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_note_id)] note_id: String,
) -> PyResult<bool> {
    took_nothing_inner(note, view, note_id).map_err(crate::error)
}

fn plain_face_rows_promised_inner(
    note: Bound<'_, PyAny>,
) -> Result<Option<Vec<serde_json::Value>>, String> {
    let note: serde_json::Value = crate::pyconv::FromPy::from_py(&note)?;
    let out = port::plain_face_rows_promised(note)?;
    Ok(out)
}

/// `plain_face_rows_promised`.
#[pyfunction]
#[pyo3(name = "plain_face_rows_promised", signature = (note))]
fn plain_face_rows_promised_py(py: Python<'_>, note: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    plain_face_rows_promised_inner(note)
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
    m.add_function(wrap_pyfunction!(crate::words_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reading_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asks_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mesh_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::about_the_mesh_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::requirement_content_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::exact_go_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_change_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::never_go_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::answers_another_question_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::goish_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::context_statement_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asked_last_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asks_of_the_mesh_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::geometry_edit_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kept_reply_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::kept_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_asks_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_rows_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_clash_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cost_mine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::count_reached_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::target_cost_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cost_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_facts_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::face_words_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::row_what_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::row_place_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::over_count_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::lines_mine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plural_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::which_one_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::none_line_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::points_only_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::waiting_ask_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::after_turn_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::pictures_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::asks_mine_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ask_said_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fixed_reply_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::reply_for_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::took_nothing_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plain_face_rows_promised_py, m)?)?;
    Ok(())
}
