use crate::api::Session;
use crate::{error::Failure, identity, text};
use pyo3::{prelude::*, types::PyBytes};

#[pyclass(name = "Session", module = "paperdata._core")]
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
fn title_entry(value: &str) -> (String, Vec<String>) {
    let normalized = text::normalize(value);
    (
        text::title_key(&normalized),
        text::normalized_words(&normalized),
    )
}

#[pyfunction]
fn words(value: &str) -> Vec<String> {
    text::words(value)
}

#[pyfunction]
fn word_count(value: &str) -> usize {
    text::word_count(value)
}

#[pyfunction]
fn paper_key(value: String) -> Option<String> {
    identity::paper_key(value)
}

#[pyfunction]
fn identify(value: &str) -> PyResult<Option<(String, bool)>> {
    identity::identify(value)
        .map(|route| route.map(|r| (r.key, r.optional)))
        .map_err(|error| match error {
            Failure::Error {
                code: "INVALID_QUERY",
                details,
            } => pyo3::exceptions::PyValueError::new_err(
                details["reason"].as_str().unwrap_or("syntax").to_owned(),
            ),
            _ => pyo3::exceptions::PyRuntimeError::new_err("Unexpected identifier failure"),
        })
}

#[pyfunction]
fn spans(value: &str) -> Vec<(String, usize, usize)> {
    text::spans(value)
        .into_iter()
        .map(|t| (t.0, t.1, t.2))
        .collect()
}

#[pyclass(name = "PostingCheck", module = "paperdata._core")]
struct Check(crate::positions::audit::PostingCheck);

#[pymethods]
impl Check {
    #[new]
    fn new(titles: Vec<usize>, abstracts: Vec<usize>) -> Self {
        Self(crate::positions::audit::PostingCheck::new(
            titles, abstracts,
        ))
    }

    fn accept(
        &mut self,
        py: Python<'_>,
        data: &[u8],
        records: usize,
        first: &str,
        last: &str,
    ) -> bool {
        py.detach(|| self.0.accept(data, records, first, last))
    }
}

#[pymodule]
fn _core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(normalize, module)?)?;
    module.add_function(wrap_pyfunction!(title_entry, module)?)?;
    module.add_function(wrap_pyfunction!(words, module)?)?;
    module.add_function(wrap_pyfunction!(word_count, module)?)?;
    module.add_function(wrap_pyfunction!(identify, module)?)?;
    module.add_function(wrap_pyfunction!(paper_key, module)?)?;
    module.add_function(wrap_pyfunction!(spans, module)?)?;
    module.add_class::<Check>()?;
    module.add_class::<Native>()
}
