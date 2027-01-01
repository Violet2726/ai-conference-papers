use confpapers_core::Session;
use serde_json::{Value, json};

fn reading(text: &str) -> Value {
    let cmd = serde_json::to_vec(&json!({"op":"reading_spans", "text":text})).unwrap();
    let response: Value = serde_json::from_slice(&Session::default().run(&cmd, &[])).unwrap();
    assert!(response["result"].is_object(), "{response}");
    response["result"].clone()
}

fn read_range(text: &str, item: &Value) -> String {
    let source: Vec<_> = text.encode_utf16().collect();
    let start = item["start_utf16"].as_u64().unwrap() as usize;
    let end = item["end_utf16"].as_u64().unwrap() as usize;
    assert!(start < end);
    String::from_utf16(&source[start..end]).unwrap()
}

#[test]
fn typography_is_separate_from_math_and_traces_each_piece_of_printed_text() {
    let text = r"🧑🏽‍🔬 $\textit{A $\underline{G}$raph étude}$, $x_i$ and \textbf{90\%} then \(\text{Test data} (\textbf{D})\).";
    let result = reading(text);
    let math = result["formulas"].as_array().unwrap();
    assert_eq!(math.len(), 1);
    assert_eq!(read_range(text, &math[0]), "$x_i$");
    let groups = result["prose"].as_array().unwrap();
    let raw: Vec<_> = groups.iter().map(|g| read_range(text, g)).collect();
    assert_eq!(
        raw,
        [
            r"$\textit{A $\underline{G}$raph étude}$",
            r"\textbf{90\%}",
            r"\(\text{Test data} (\textbf{D})\)",
        ]
    );
    let printed: Vec<_> = groups
        .iter()
        .map(|g| {
            g["pieces"]
                .as_array()
                .unwrap()
                .iter()
                .map(|p| read_range(text, p))
                .collect::<String>()
        })
        .collect();
    assert_eq!(printed, ["A Graph étude", "90%", "Test data (D)"]);
    assert_eq!(
        groups[0]["pieces"][1]["styles"],
        json!(["textit", "underline"])
    );
    assert_eq!(groups[1]["pieces"][1]["styles"], json!(["textbf"]));
    assert_eq!(groups[2]["pieces"][1]["styles"], json!([]));
    assert_eq!(
        reading(r"{\em a {\bf title}}")["prose"][0]["pieces"][1]["styles"],
        json!(["emph", "textbf"])
    );
}

#[test]
fn preserve_operators_unknown_commands_links_and_unbalanced_markup() {
    for value in [
        r"$\text{energy}+\text{bias}$",
        r"$\text{rank}(\textbf{A})$",
        r"$\texttt{Connected}(\texttt{X},\texttt{Y})$",
        r"$\textbf{10\%}, \textbf{11\%}$",
        r"$\text{score}_{i}$",
        r"$\text{group}(\alpha)$",
        r"$\text{piece $A$ goes here}$",
        r"$$\textbf{display}$$",
        r"$\text{group}(\text{bad}$",
        r"$\text{missing $\underline{A}}$",
        r"\textbf{https://example.org}",
        r"\textit{keep \unknown{raw}}",
        r"\textit{no close",
        r"\\textit{literal}",
        r"\text{a_b}",
        r"Code: \x{literal}",
        r"`\textbf{code}`",
        r"\textbf{\href{https://example.org}{X}}",
        r"\begin{equation*} \frac{\textrm{max}}{\textrm{min}} \end{equation*}",
        r"\unknown{\textit{nested}}",
    ] {
        let result = reading(value);
        assert_eq!(result["prose"], json!([]), "{value}");
        assert_eq!(
            result["formulas"].as_array().unwrap().len(),
            spans(value).len(),
            "{value}"
        );
    }
    assert_eq!(reading(&r"\textbf{a}".repeat(1300))["prose"], json!([]));
    assert_eq!(
        reading(&format!("{}{}", " ".repeat(100_000), r"\textbf{a}"))["prose"],
        json!([])
    );
}

#[test]
fn a_literal_token_does_not_hide_the_next_group_or_cross_tex_quotes() {
    let text = "\x60\\text{source}\x60 \\textit{first}, \x60\\emph{one}' and \x60\\emph{two}'";
    let result = reading(text);
    let groups: Vec<_> = result["prose"]
        .as_array()
        .unwrap()
        .iter()
        .map(|g| read_range(text, g))
        .collect();
    assert_eq!(groups, [r"\textit{first}", r"\emph{one}", r"\emph{two}"]);
}

#[test]
fn protect_math_environments_but_keep_prose_in_lists_readable() {
    let raw = r"\begin{enumerate*}\item \textbf{Approach} \begin{align}x = \text{score}\end{align}\item \emph{Evaluation}\end{enumerate*}";
    let result = reading(raw);
    let groups: Vec<_> = result["prose"]
        .as_array()
        .unwrap()
        .iter()
        .map(|g| read_range(raw, g))
        .collect();
    assert_eq!(groups, [r"\textbf{Approach}", r"\emph{Evaluation}"]);
}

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
