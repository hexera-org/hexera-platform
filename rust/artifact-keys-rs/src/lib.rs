//! Python bindings for `src/meshpipeline/artifact_keys.py`: generated from the signatures in `port.rs` by rust-anything.
//! Regenerate with `rust-anything refresh` after changing them.

#![allow(clippy::too_many_arguments)]
// Without the module (a front door links the crate as a plain library) nothing calls these.
#![cfg_attr(not(feature = "python-module"), allow(dead_code, unused_imports))]

use pyo3::prelude::*;

pub mod port;

/// mimalloc: faster than the system allocator per call, and batches on all cores do not
/// serialize on it.
#[cfg(feature = "global-allocator")]
#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

mod pyconv {
    use pyo3::prelude::*;
    use pyo3::types::{
        PyBool, PyBytes, PyDict, PyFloat, PyFrozenSet, PyList, PySet, PyString, PyTuple,
    };
    use serde_json::Value;
    fn new_path(py: Python<'_>, text: &str) -> PyResult<Py<PyAny>> {
        Ok(py
            .import("pathlib")?
            .getattr("Path")?
            .call1((text,))?
            .unbind())
    }

    /// The path a `$path` marker stands for: its text, or `{"$bytes": [...]}` for a name that is
    /// not UTF-8.
    fn marked_path(py: Python<'_>, inner: &Value) -> PyResult<Py<PyAny>> {
        match inner.get("$bytes").and_then(Value::as_array) {
            Some(bytes) => {
                let bytes: Vec<u8> = bytes
                    .iter()
                    .filter_map(|b| b.as_u64())
                    .map(|b| b as u8)
                    .collect();
                path_to_py(py, &path_from_bytes(bytes))
            }
            None => new_path(py, inner.as_str().unwrap_or_default()),
        }
    }

    #[cfg(unix)]
    fn path_from_bytes(bytes: Vec<u8>) -> std::path::PathBuf {
        use std::os::unix::ffi::OsStringExt;
        std::ffi::OsString::from_vec(bytes).into()
    }

    #[cfg(not(unix))]
    fn path_from_bytes(bytes: Vec<u8>) -> std::path::PathBuf {
        String::from_utf8_lossy(&bytes).into_owned().into()
    }

    /// A `pathlib.Path` for a Rust path. On Unix the bytes go through `os.fsdecode`, so a name
    /// that is not UTF-8 comes back as the same file name, not with U+FFFD in it.
    #[cfg(unix)]
    fn path_to_py(py: Python<'_>, path: &std::path::Path) -> PyResult<Py<PyAny>> {
        use std::os::unix::ffi::OsStrExt;
        let bytes = PyBytes::new(py, path.as_os_str().as_bytes());
        let text = py.import("os")?.getattr("fsdecode")?.call1((bytes,))?;
        Ok(py
            .import("pathlib")?
            .getattr("Path")?
            .call1((text,))?
            .unbind())
    }

    #[cfg(not(unix))]
    fn path_to_py(py: Python<'_>, path: &std::path::Path) -> PyResult<Py<PyAny>> {
        new_path(py, &path.to_string_lossy())
    }

    /// A tuple element, converted as `PyTuple::new` fills the tuple.
    struct Item<'a>(&'a Value, bool);

    impl<'py> IntoPyObject<'py> for Item<'_> {
        type Target = PyAny;
        type Output = Bound<'py, PyAny>;
        type Error = PyErr;

        fn into_pyobject(self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
            to_py_with(py, self.0, self.1).map(|o| o.into_bound(py))
        }
    }

    /// A JSON value as a Python object; markers become the Python types they stand for.
    pub fn to_py(py: Python<'_>, v: &Value) -> PyResult<Py<PyAny>> {
        to_py_with(py, v, false)
    }

    fn to_py_with(py: Python<'_>, v: &Value, hashable: bool) -> PyResult<Py<PyAny>> {
        let list = |items: &[Value]| -> PyResult<Vec<Py<PyAny>>> {
            items.iter().map(|x| to_py_with(py, x, false)).collect()
        };
        Ok(match v {
            Value::Null => py.None(),
            Value::Bool(b) => PyBool::new(py, *b).to_owned().into_any().unbind(),
            Value::Number(n) => match n.as_i64() {
                Some(i) if !n.is_f64() => i.into_pyobject(py)?.into_any().unbind(),
                _ => match n.as_u64() {
                    Some(u) if !n.is_f64() => u.into_pyobject(py)?.into_any().unbind(),
                    _ => PyFloat::new(py, n.as_f64().unwrap_or(f64::NAN))
                        .into_any()
                        .unbind(),
                },
            },
            Value::String(s) => PyString::new(py, s).into_any().unbind(),
            Value::Array(items) => PyList::new(py, list(items)?)?.into_any().unbind(),
            Value::Object(o) if o.len() == 1 => {
                let (key, inner) = o.iter().next().expect("one entry");
                entry(py, key, inner, hashable)?
            }
            Value::Object(o) => {
                let dict = PyDict::new(py);
                for (k, x) in o {
                    dict.set_item(k, to_py(py, x)?)?;
                }
                dict.into_any().unbind()
            }
        })
    }

    /// A one-entry object: a marker's Python value, or a dict with that entry.
    fn entry(py: Python<'_>, key: &str, inner: &Value, hashable: bool) -> PyResult<Py<PyAny>> {
        let items = || inner.as_array().map(Vec::as_slice).unwrap_or_default();
        Ok(match key {
            "$tuple" => PyTuple::new(py, items().iter().map(|x| Item(x, hashable)))?
                .into_any()
                .unbind(),
            "$set" => {
                let values: PyResult<Vec<Py<PyAny>>> =
                    items().iter().map(|x| to_py_with(py, x, true)).collect();
                if hashable {
                    PyFrozenSet::new(py, values?)?.into_any().unbind()
                } else {
                    PySet::new(py, values?)?.into_any().unbind()
                }
            }
            "$bytes" => {
                let bytes: Vec<u8> = items()
                    .iter()
                    .filter_map(|b| b.as_u64())
                    .map(|b| b as u8)
                    .collect();
                PyBytes::new(py, &bytes).into_any().unbind()
            }
            "$path" => marked_path(py, inner)?,
            "$int" => py
                .import("builtins")?
                .getattr("int")?
                .call1((inner.as_str().unwrap_or("0"),))?
                .unbind(),
            "$float" => PyFloat::new(
                py,
                inner
                    .as_str()
                    .and_then(|s| s.parse().ok())
                    .unwrap_or(f64::NAN),
            )
            .into_any()
            .unbind(),
            "$num" => PyFloat::new(
                py,
                match inner.as_str() {
                    Some("Infinity") => f64::INFINITY,
                    Some("-Infinity") => f64::NEG_INFINITY,
                    Some("-0") => -0.0,
                    _ => f64::NAN,
                },
            )
            .into_any()
            .unbind(),
            // These are the standard_value markers in the Python recorder. A
            // literal dictionary with one of these names arrives under $object.
            "$datetime" | "$date" | "$time" if inner.is_string() => py
                .import("datetime")?
                .getattr(&key[1..])?
                .call_method1("fromisoformat", (inner.as_str().expect("string"),))?
                .unbind(),
            "$timedelta" if items().len() == 3 => py
                .import("datetime")?
                .getattr("timedelta")?
                .call1(PyTuple::new(py, items().iter().map(|x| Item(x, false)))?)?
                .unbind(),
            "$decimal" | "$uuid" if inner.is_string() => {
                let (module, class) = if key == "$uuid" {
                    ("uuid", "UUID")
                } else {
                    ("decimal", "Decimal")
                };
                py.import(module)?
                    .getattr(class)?
                    .call1((inner.as_str().expect("string"),))?
                    .unbind()
            }
            "$fraction" | "$range" if items().len() == if key == "$range" { 3 } else { 2 } => {
                // Numerators, denominators and range bounds may exceed i64.
                let builtins = py.import("builtins")?;
                let int = builtins.getattr("int")?;
                let args = items()
                    .iter()
                    .map(|n| int.call1((Item(n, false),)))
                    .collect::<PyResult<Vec<_>>>()?;
                let class = if key == "$range" {
                    builtins.getattr("range")?
                } else {
                    py.import("fractions")?.getattr("Fraction")?
                };
                class.call1(PyTuple::new(py, args)?)?.unbind()
            }
            "$complex" if items().len() == 2 => py
                .import("builtins")?
                .getattr("complex")?
                .call1(PyTuple::new(py, items().iter().map(|x| Item(x, false)))?)?
                .unbind(),
            "$numpy"
                if inner.get("dtype").is_some_and(Value::is_string)
                    && inner.get("shape").is_some_and(Value::is_array)
                    && inner.get("values").is_some() =>
            {
                let array = py.import("numpy")?.call_method1(
                    "array",
                    (Item(&inner["values"], false), Item(&inner["dtype"], false)),
                )?;
                array
                    .call_method1("reshape", (Item(&inner["shape"], false),))?
                    .unbind()
            }
            "$dict" => {
                let dict = PyDict::new(py);
                for pair in items() {
                    if let Some([k, v]) = pair.as_array().map(Vec::as_slice) {
                        dict.set_item(to_py_with(py, k, true)?, to_py(py, v)?)?;
                    }
                }
                dict.into_any().unbind()
            }
            "$object" if inner.is_object() => {
                let dict = PyDict::new(py);
                for (k, x) in inner.as_object().into_iter().flatten() {
                    dict.set_item(k, to_py(py, x)?)?;
                }
                dict.into_any().unbind()
            }
            "$utf16" => match inner.as_array() {
                Some(units)
                    if units
                        .iter()
                        .all(|u| u.as_u64().is_some_and(|u| u <= 0xFFFF)) =>
                {
                    let mut raw = Vec::with_capacity(units.len() * 2);
                    for unit in units {
                        raw.extend_from_slice(
                            &(unit.as_u64().expect("checked") as u16).to_le_bytes(),
                        );
                    }
                    PyBytes::new(py, &raw)
                        .call_method1("decode", ("utf-16-le", "surrogatepass"))?
                        .unbind()
                }
                _ => {
                    let dict = PyDict::new(py);
                    dict.set_item(key, to_py(py, inner)?)?;
                    dict.into_any().unbind()
                }
            },
            "$codepoints" => match inner.as_array() {
                Some(points)
                    if points
                        .iter()
                        .all(|c| c.as_u64().is_some_and(|c| c <= 0x10FFFF)) =>
                {
                    let mut raw = Vec::with_capacity(points.len() * 4);
                    for point in points {
                        raw.extend_from_slice(
                            &(point.as_u64().expect("checked") as u32).to_le_bytes(),
                        );
                    }
                    PyBytes::new(py, &raw)
                        .call_method1("decode", ("utf-32-le", "surrogatepass"))?
                        .unbind()
                }
                _ => {
                    let dict = PyDict::new(py);
                    dict.set_item(key, to_py(py, inner)?)?;
                    dict.into_any().unbind()
                }
            },
            _ => {
                let dict = PyDict::new(py);
                dict.set_item(key, to_py(py, inner)?)?;
                dict.into_any().unbind()
            }
        })
    }
}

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

        const IMPORTED_MODULES: &[&str] = &[];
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
    const IMPORTED_MODULES: &[&str] = &[];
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

    pub fn one_build(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "build")
    }

    pub fn one_digest(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "digest")
    }

    pub fn one_file_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "file_name")
    }

    pub fn one_job(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "job")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    pub fn one_output_object_key(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "output_object_key")
    }

    pub fn one_session(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "session")
    }

    pub fn one_suffix(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "suffix")
    }
}

fn input_key_inner(job: String) -> Result<String, String> {
    let out = port::input_key(job)?;
    Ok(out)
}

/// `input_key`.
#[pyfunction]
#[pyo3(name = "input_key", signature = (job))]
fn input_key_py(#[pyo3(from_py_with = crate::py_str::one_job)] job: String) -> PyResult<String> {
    input_key_inner(job).map_err(crate::error)
}

fn output_key_inner(job: String) -> Result<String, String> {
    let out = port::output_key(job)?;
    Ok(out)
}

/// `output_key`.
#[pyfunction]
#[pyo3(name = "output_key", signature = (job))]
fn output_key_py(#[pyo3(from_py_with = crate::py_str::one_job)] job: String) -> PyResult<String> {
    output_key_inner(job).map_err(crate::error)
}

fn result_key_inner(job: String) -> Result<String, String> {
    let out = port::result_key(job)?;
    Ok(out)
}

/// `result_key`.
#[pyfunction]
#[pyo3(name = "result_key", signature = (job))]
fn result_key_py(#[pyo3(from_py_with = crate::py_str::one_job)] job: String) -> PyResult<String> {
    result_key_inner(job).map_err(crate::error)
}

fn mesh_artifact_key_inner(job: String) -> Result<String, String> {
    let out = port::mesh_artifact_key(job)?;
    Ok(out)
}

/// `mesh_artifact_key`.
#[pyfunction]
#[pyo3(name = "mesh_artifact_key", signature = (job))]
fn mesh_artifact_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
) -> PyResult<String> {
    mesh_artifact_key_inner(job).map_err(crate::error)
}

fn review_seed_key_inner(job: String) -> Result<String, String> {
    let out = port::review_seed_key(job)?;
    Ok(out)
}

/// `review_seed_key`.
#[pyfunction]
#[pyo3(name = "review_seed_key", signature = (job))]
fn review_seed_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
) -> PyResult<String> {
    review_seed_key_inner(job).map_err(crate::error)
}

fn engineer_record_key_inner(session: String) -> Result<String, String> {
    let out = port::engineer_record_key(session)?;
    Ok(out)
}

/// `engineer_record_key`.
#[pyfunction]
#[pyo3(name = "engineer_record_key", signature = (session))]
fn engineer_record_key_py(
    #[pyo3(from_py_with = crate::py_str::one_session)] session: String,
) -> PyResult<String> {
    engineer_record_key_inner(session).map_err(crate::error)
}

fn engineer_timings_key_inner(session: String) -> Result<String, String> {
    let out = port::engineer_timings_key(session)?;
    Ok(out)
}

/// `engineer_timings_key`.
#[pyfunction]
#[pyo3(name = "engineer_timings_key", signature = (session))]
fn engineer_timings_key_py(
    #[pyo3(from_py_with = crate::py_str::one_session)] session: String,
) -> PyResult<String> {
    engineer_timings_key_inner(session).map_err(crate::error)
}

fn engineer_midrun_key_inner(session: String, name: String) -> Result<String, String> {
    let out = port::engineer_midrun_key(session, name)?;
    Ok(out)
}

/// `engineer_midrun_key`.
#[pyfunction]
#[pyo3(name = "engineer_midrun_key", signature = (session, name))]
fn engineer_midrun_key_py(
    #[pyo3(from_py_with = crate::py_str::one_session)] session: String,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
) -> PyResult<String> {
    engineer_midrun_key_inner(session, name).map_err(crate::error)
}

fn build_trace_key_inner(job: String) -> Result<String, String> {
    let out = port::build_trace_key(job)?;
    Ok(out)
}

/// `build_trace_key`.
#[pyfunction]
#[pyo3(name = "build_trace_key", signature = (job))]
fn build_trace_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
) -> PyResult<String> {
    build_trace_key_inner(job).map_err(crate::error)
}

fn stage_view_key_inner(job: String, build: String, name: String) -> Result<String, String> {
    let out = port::stage_view_key(job, build, name)?;
    Ok(out)
}

/// `stage_view_key`.
#[pyfunction]
#[pyo3(name = "stage_view_key", signature = (job, build, name))]
fn stage_view_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_build)] build: String,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
) -> PyResult<String> {
    stage_view_key_inner(job, build, name).map_err(crate::error)
}

fn stage_views_index_key_inner(job: String) -> Result<String, String> {
    let out = port::stage_views_index_key(job)?;
    Ok(out)
}

/// `stage_views_index_key`.
#[pyfunction]
#[pyo3(name = "stage_views_index_key", signature = (job))]
fn stage_views_index_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
) -> PyResult<String> {
    stage_views_index_key_inner(job).map_err(crate::error)
}

fn stage_looks_key_inner(job: String) -> Result<String, String> {
    let out = port::stage_looks_key(job)?;
    Ok(out)
}

/// `stage_looks_key`.
#[pyfunction]
#[pyo3(name = "stage_looks_key", signature = (job))]
fn stage_looks_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
) -> PyResult<String> {
    stage_looks_key_inner(job).map_err(crate::error)
}

fn engineer_chat_key_inner(session: String, name: String) -> Result<String, String> {
    let out = port::engineer_chat_key(session, name)?;
    Ok(out)
}

/// `engineer_chat_key`.
#[pyfunction]
#[pyo3(name = "engineer_chat_key", signature = (session, name))]
fn engineer_chat_key_py(
    #[pyo3(from_py_with = crate::py_str::one_session)] session: String,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
) -> PyResult<String> {
    engineer_chat_key_inner(session, name).map_err(crate::error)
}

fn export_key_inner(job: String, file_name: String) -> Result<String, String> {
    let out = port::export_key(job, file_name)?;
    Ok(out)
}

/// `export_key`.
#[pyfunction]
#[pyo3(name = "export_key", signature = (job, file_name))]
fn export_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_file_name)] file_name: String,
) -> PyResult<String> {
    export_key_inner(job, file_name).map_err(crate::error)
}

fn repair_report_key_inner(job: String, digest: String) -> Result<String, String> {
    let out = port::repair_report_key(job, digest)?;
    Ok(out)
}

/// `repair_report_key`.
#[pyfunction]
#[pyo3(name = "repair_report_key", signature = (job, digest=String::from("")))]
fn repair_report_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
) -> PyResult<String> {
    repair_report_key_inner(job, digest).map_err(crate::error)
}

fn signoff_report_key_inner(job: String, digest: String) -> Result<String, String> {
    let out = port::signoff_report_key(job, digest)?;
    Ok(out)
}

/// `signoff_report_key`.
#[pyfunction]
#[pyo3(name = "signoff_report_key", signature = (job, digest))]
fn signoff_report_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
) -> PyResult<String> {
    signoff_report_key_inner(job, digest).map_err(crate::error)
}

fn investigation_trace_key_inner(job: String, digest: String) -> Result<String, String> {
    let out = port::investigation_trace_key(job, digest)?;
    Ok(out)
}

/// `investigation_trace_key`.
#[pyfunction]
#[pyo3(name = "investigation_trace_key", signature = (job, digest))]
fn investigation_trace_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
) -> PyResult<String> {
    investigation_trace_key_inner(job, digest).map_err(crate::error)
}

fn repaired_cad_key_inner(job: String, digest: String, suffix: String) -> Result<String, String> {
    let out = port::repaired_cad_key(job, digest, suffix)?;
    Ok(out)
}

/// `repaired_cad_key`.
#[pyfunction]
#[pyo3(name = "repaired_cad_key", signature = (job, digest, suffix=String::from(".step")))]
fn repaired_cad_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
    #[pyo3(from_py_with = crate::py_str::one_suffix)] suffix: String,
) -> PyResult<String> {
    repaired_cad_key_inner(job, digest, suffix).map_err(crate::error)
}

fn returned_cad_key_inner(job: String, digest: String, suffix: String) -> Result<String, String> {
    let out = port::returned_cad_key(job, digest, suffix)?;
    Ok(out)
}

/// `returned_cad_key`.
#[pyfunction]
#[pyo3(name = "returned_cad_key", signature = (job, digest, suffix=String::from(".step")))]
fn returned_cad_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
    #[pyo3(from_py_with = crate::py_str::one_suffix)] suffix: String,
) -> PyResult<String> {
    returned_cad_key_inner(job, digest, suffix).map_err(crate::error)
}

fn held_cad_key_inner(job: String, generation: i64) -> Result<String, String> {
    let out = port::held_cad_key(job, generation)?;
    Ok(out)
}

/// `held_cad_key`.
#[pyfunction]
#[pyo3(name = "held_cad_key", signature = (job, generation=0))]
fn held_cad_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    generation: i64,
) -> PyResult<String> {
    held_cad_key_inner(job, generation).map_err(crate::error)
}

fn held_record_key_inner(job: String, generation: i64) -> Result<String, String> {
    let out = port::held_record_key(job, generation)?;
    Ok(out)
}

/// `held_record_key`.
#[pyfunction]
#[pyo3(name = "held_record_key", signature = (job, generation=0))]
fn held_record_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    generation: i64,
) -> PyResult<String> {
    held_record_key_inner(job, generation).map_err(crate::error)
}

fn mesh_hints_key_inner(job: String, digest: String) -> Result<String, String> {
    let out = port::mesh_hints_key(job, digest)?;
    Ok(out)
}

/// `mesh_hints_key`.
#[pyfunction]
#[pyo3(name = "mesh_hints_key", signature = (job, digest))]
fn mesh_hints_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
) -> PyResult<String> {
    mesh_hints_key_inner(job, digest).map_err(crate::error)
}

fn repair_viewer_key_inner(job: String, digest: String) -> Result<String, String> {
    let out = port::repair_viewer_key(job, digest)?;
    Ok(out)
}

/// `repair_viewer_key`.
#[pyfunction]
#[pyo3(name = "repair_viewer_key", signature = (job, digest))]
fn repair_viewer_key_py(
    #[pyo3(from_py_with = crate::py_str::one_job)] job: String,
    #[pyo3(from_py_with = crate::py_str::one_digest)] digest: String,
) -> PyResult<String> {
    repair_viewer_key_inner(job, digest).map_err(crate::error)
}

fn result_key_beside_inner(output_object_key: String) -> Result<String, String> {
    let out = port::result_key_beside(output_object_key)?;
    Ok(out)
}

/// `result_key_beside`.
#[pyfunction]
#[pyo3(name = "result_key_beside", signature = (output_object_key))]
fn result_key_beside_py(
    #[pyo3(from_py_with = crate::py_str::one_output_object_key)] output_object_key: String,
) -> PyResult<String> {
    result_key_beside_inner(output_object_key).map_err(crate::error)
}

fn progress_key_beside_inner(output_object_key: String) -> Result<String, String> {
    let out = port::progress_key_beside(output_object_key)?;
    Ok(out)
}

/// `progress_key_beside`.
#[pyfunction]
#[pyo3(name = "progress_key_beside", signature = (output_object_key))]
fn progress_key_beside_py(
    #[pyo3(from_py_with = crate::py_str::one_output_object_key)] output_object_key: String,
) -> PyResult<String> {
    progress_key_beside_inner(output_object_key).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::replay_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::input_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::output_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::result_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mesh_artifact_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::review_seed_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engineer_record_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engineer_timings_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engineer_midrun_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::build_trace_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_view_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_views_index_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stage_looks_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::engineer_chat_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::export_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_report_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::signoff_report_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::investigation_trace_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repaired_cad_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::returned_cad_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::held_cad_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::held_record_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::mesh_hints_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::repair_viewer_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::result_key_beside_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::progress_key_beside_py, m)?)?;
    Ok(())
}
