use confpapers_core::Session;
use serde_json::{Value, json};

fn spans(text: &str) -> Vec<(String, String, bool)> {
    let cmd = serde_json::to_vec(&json!({"op":"math_spans", "text":text})).unwrap();
    let response = Session::default().run(&cmd, &[]);
    let result: Value = serde_json::from_slice(&response).unwrap();
    let source: Vec<_> = text.encode_utf16().collect();
    let mut last = 0;
    result["result"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| {
            let start = item["start_utf16"].as_u64().unwrap() as usize;
            let end = item["end_utf16"].as_u64().unwrap() as usize;
            assert!(last <= start && start < end);
            last = end;
            (
                String::from_utf16(&source[start..end]).unwrap(),
                item["latex"].as_str().unwrap().to_string(),
                item["display"].as_bool().unwrap(),
            )
        })
        .collect()
}

#[test]
fn math_preserves_utf16_and_balanced_nested_text() {
    let input = "🧑🏽‍🔬 𝒙e\u{301} $a_{\\text{low $x$}}$ 量表 \\(z^2\\)\n\\[\\alpha\\] $$T$$";
    let values = spans(input);
    assert_eq!(
        values,
        vec![
            (
                r"$a_{\text{low $x$}}$".into(),
                r"a_{\text{low $x$}}".into(),
                false
            ),
            (r"\(z^2\)".into(), "z^2".into(), false),
            (r"\[\alpha\]".into(), r"\alpha".into(), true),
            ("$$T$$".into(), "T".into(), true)
        ]
    );
}

#[test]
fn money_damaged_markup_and_escaped_delimiters_remain_literal() {
    let input = r"$15 billion in fees, often in $35 increments. $18/hour vs $60. $8 trillion. ($<$100m) and $\texttt{$A^2$Bench}$, \$1.60. \(x^2\)";
    assert_eq!(
        spans(input)
            .iter()
            .map(|v| v.0.as_str())
            .collect::<Vec<_>>(),
        [r"$<$", r"$\texttt{$A^2$Bench}$", r"\(x^2\)"]
    );
    assert_eq!(
        spans(r"$20 – $30, then $\geq$720p and $ 1.7\times$").len(),
        2
    );
    for input in [
        "$u\nv$", "$}x$", "$bad{z$", "$ $", r"\$a\$", r"$$\\$$", "$u\\\nv$",
    ] {
        assert!(spans(input).is_empty(), "{input}");
    }
}

#[test]
fn double_escape_repair_never_changes_original_rows_or_environments() {
    let values =
        spans(r"$\\alpha + \\beta$ $a\\ b$ $\\begin{matrix} a & b \\end{matrix}$ $$x\\y$$ $\{n\}$");
    assert_eq!(values.len(), 5);
    assert_eq!(
        values[0],
        (
            r"$\\alpha + \\beta$".into(),
            r"\alpha + \beta".into(),
            false
        )
    );
    assert_eq!(values[1].1, r"a\\ b");
    assert_eq!(values[2].1, r"\\begin{matrix} a & b \\end{matrix}");
    assert_eq!(values[3].1, r"x\\y");
    assert_eq!(values[4].1, r"\{n\}");
}

#[test]
fn bounds_are_utf16_and_rescans_have_a_fixed_budget() {
    for (delimiter, max) in [("$", 450), ("$$", 900)] {
        assert_eq!(
            spans(&format!("{delimiter}{}{delimiter}", "𝛿".repeat(max))).len(),
            1
        );
        assert!(spans(&format!("{delimiter}{}{delimiter}", "𝛿".repeat(max + 1))).is_empty());
    }
    assert!(spans(&("$x$".repeat(1025))).is_empty());
    assert!(spans(&("x".repeat(100_000) + "$a$")).is_empty());
    assert!(spans(&("$a$ ".to_owned() + &r"\[{".repeat(20_000))).is_empty());
}

#[test]
fn only_unambiguous_inline_percentages_are_escaped_for_rendering() {
    let input = r"$11.25%$ $20% – 30%$ $\sim\!\textbf{6%}$ $9\%$ $%$ \(5% note\) $$2%$$";
    let values = spans(input);
    assert_eq!(
        values.iter().map(|v| v.1.as_str()).collect::<Vec<_>>(),
        [
            r"11.25\%",
            r"20\% – 30\%",
            r"\sim\!\textbf{6\%}",
            r"9\%",
            r"\%",
            r"5% note",
            r"2%"
        ]
    );
    assert_eq!(values[0].0, "$11.25%$");
    assert!(spans("$5% note$").is_empty());
}
