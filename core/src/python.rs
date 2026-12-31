use crate::api::Session;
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

#[pymodule]
fn _core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Native>()
}
