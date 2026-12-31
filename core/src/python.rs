use crate::api::Session;
use crate::text;
use pyo3::{prelude::*, types::PyBytes};

#[pyclass(name = "Session", module = "confpapers._core")]
struct Native {
    session: Session,
}

#[pymethods]
impl Native {
    #[new]
    fn new() -> Self {
        Self {
            session: Session::default(),
        }
    }

    fn run<'py>(&mut self, py: Python<'py>, command: &[u8], payload: &[u8]) -> Bound<'py, PyBytes> {
        let out = py.detach(|| self.session.run(command, payload));
        PyBytes::new(py, &out)
    }
}

// Index construction runs these operations millions of times. Python can
// borrow a UTF-8 str and collect typed values without framing a JSON command.
#[pyfunction]
fn normalize(value: &str) -> String {
    text::normalize(value)
}

#[pyfunction]
fn words(value: &str) -> Vec<String> {
    text::words(value)
}

#[pyfunction]
fn spans(value: &str) -> Vec<(String, usize, usize)> {
    text::spans(value)
        .into_iter()
        .map(|t| (t.0, t.1, t.2))
        .collect()
}

#[pymodule]
fn _core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(normalize, module)?)?;
    module.add_function(wrap_pyfunction!(words, module)?)?;
    module.add_function(wrap_pyfunction!(spans, module)?)?;
    module.add_class::<Native>()
}
