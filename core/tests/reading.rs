use confpapers_core::Session;
use serde_json::{Value, json};

fn find(text: &str, query: &str, limit: usize) -> Value {
    let command = json!({"op":"find_text","text":query,"limit":limit});
    let raw = Session::default().run(&serde_json::to_vec(&command).unwrap(), text.as_bytes());
    let result: Value = serde_json::from_slice(&raw).unwrap();
    assert!(result["result"].is_array(), "{result}");
    result["result"].clone()
}

fn previews(text: &str, term: &str) -> Vec<Value> {
    preview_limit(text, term, 512)
}

fn preview_limit(text: &str, term: &str, limit: usize) -> Vec<Value> {
    let req = json!({"op":"find_text","text":term,"limit":limit,"previews":true});
    let raw = Session::default().run(&serde_json::to_vec(&req).unwrap(), text.as_bytes());
    let result: Value = serde_json::from_slice(&raw).unwrap();
    result["result"]
        .as_array()
        .expect("search with previews")
        .clone()
}

#[test]
fn previews_show_original_glyphs_and_only_join_attested_neighbours() {
    let page = "检\n索 re-\ntriever. Ｃafe\u{301}  diﬃcult\u{ad}\nies of an Open-\ndomain retriever. x² − x";
    let hit = &previews(page, "café difficulties")[0];
    assert_eq!(
        hit["snippet"],
        json!({
            "before":"检索 retriever. ", "hit":"Ｃafe\u{301} diﬃculties", "after":" of an Open-domain retriever. x² − x"
        })
    );
    // The page still selects and copies the printed line endings.
    let lo = hit["start_utf16"].as_u64().unwrap() as usize;
    let hi = hit["end_utf16"].as_u64().unwrap() as usize;
    assert_eq!(
        String::from_utf16(&page.encode_utf16().collect::<Vec<_>>()[lo..hi]).unwrap(),
        "Ｃafe\u{301}  diﬃcult\u{ad}\nies"
    );
    for (other, display) in [
        ("", "re-triever"),
        ("retriever re-triever", "re-triever"),
        ("retriever", "retriever"),
    ] {
        let s = format!("re-\ntriever example {other}");
        assert_eq!(
            previews(&s, "example")[0]["snippet"]["before"],
            format!("{display} ")
        );
        assert_eq!(
            previews(&s, "re-triever")[0]["snippet"]["hit"],
            "re-triever"
        );
        assert_eq!(previews(&s, "retriever")[0]["snippet"]["hit"], "retriever");
    }
    assert_eq!(
        previews("x-\ny xy 3-\nD 3D α−β data", "data")[0]["snippet"]["before"],
        "x-y xy 3-D 3D α−β "
    );
}

#[test]
fn full_graphemes_in_context_and_in_anchored_previews() {
    let cluster = "👩🏾‍🔬";
    let page = format!("{} {cluster} + 👩‍👩‍👧‍👦. {}", "北".repeat(56), "京".repeat(74));
    let rows = previews(&page, "👩");
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0]["snippet"]["hit"], cluster);
    assert_eq!(rows[0]["end_utf16"], 57 + cluster.encode_utf16().count());
    assert_eq!(rows[1]["snippet"]["hit"], "👩‍👩‍👧‍👦");
    let limited = preview_limit("👩‍👩‍👧‍👦👩🏾‍🔬👩", "👩", 2);
    assert_eq!(limited.len(), 2);
    assert_eq!(limited[1]["snippet"]["hit"], cluster);
    assert!(
        rows[0]["snippet"]["before"]
            .as_str()
            .unwrap()
            .starts_with('…')
    );
    assert!(rows[1]["snippet"]["after"].as_str().unwrap().ends_with('…'));
    let text = format!("a{}{}", "\u{301}".repeat(100000), "d".repeat(512));
    let matches = previews(&text, "d");
    assert_eq!(matches.len(), 512);
    assert!(
        matches
            .iter()
            .all(|m| m["snippet"]["before"].as_str().unwrap().len() < 512)
    );
}

#[test]
fn decide_each_line_end_inside_a_single_match() {
    let text = "🧠 inter-\r\npretability. We analyze an alternative PMI-\nbased";
    let query = "interpretability. We analyze an alternative PMI-based";
    let n = text.encode_utf16().count();
    assert_eq!(
        find(text, query, 1),
        json!([{
            "start_utf16":3,"end_utf16":n,"omit_utf16":[[8,11],[n-6,n-5]]
        }])
    );
    // A copied passage can have different breaks on both sides.
    let copy = "Indic-\nColBERT, a collection of 11 distinct Mono-\nlingual";
    let plain = "Indic-ColBERT, a collection of 11 distinct Monolingual";
    for (page, term) in [(copy, plain), (plain, copy), (copy, copy)] {
        assert_eq!(find(page, term, 3)[0]["end_utf16"], page.len());
    }
    assert_eq!(
        find("a-b ≈ ab", "ab", 10),
        json!([{"start_utf16":6,"end_utf16":8}])
    );
    assert_eq!(find("ab α−β a-\n2 3-\nD", "a-b", 2), json!([]));
    assert_eq!(find("ab α−β a-\n2 3-\nD", "α-β", 2), json!([]));
    assert_eq!(find("a-\n2 3-\nD", "a2", 2), json!([]));
    assert_eq!(find("open-\ndomain", "-domain", 2)[0]["start_utf16"], 4);
    assert_eq!(find("M-\n3", "m-3", 2)[0]["end_utf16"], 4);
    assert_eq!(find("M-\n3", "m3", 2), json!([]));
    assert_eq!(find("---", "--", 2)[0]["end_utf16"], 2);
    assert_eq!(find("a-abab", "abab", 2)[0]["start_utf16"], 2);
    assert_eq!(find("Turing’s", "Turing's", 1)[0]["end_utf16"], 8);
}

#[test]
fn repetitive_pages_still_find_a_late_passage() {
    let page = format!("{}a-\nb", "a".repeat(50000));
    let query = format!("{}b", "a".repeat(1024));
    let result = find(&page, &query, 2);
    assert_eq!(result[0]["start_utf16"], 50001 - 1024);
    assert_eq!(result[0]["end_utf16"], 50004);
}

#[test]
fn find_with_pdf_offsets_and_scientific_distinctions() {
    let page = "📖 Ｃafe\u{301}\u{a0}diﬃcult\u{ad}\nies. 检\n索𠮷\u{2028}野家";
    for term in ["café difficulties", "CAFE  difﬁculties", "检索𠮷野家"] {
        let hits = find(page, term, 2);
        assert_eq!(hits.as_array().unwrap().len(), 1);
        let source = page.encode_utf16().collect::<Vec<_>>();
        let lo = hits[0]["start_utf16"].as_u64().unwrap() as usize;
        let hi = hits[0]["end_utf16"].as_u64().unwrap() as usize;
        let slice = String::from_utf16(&source[lo..hi]).unwrap();
        assert_eq!(
            slice,
            if term.starts_with('检') {
                "检\n索𠮷\u{2028}野家"
            } else {
                "Ｃafe\u{301}\u{a0}diﬃcult\u{ad}\nies"
            }
        );
    }
    assert_eq!(find("e\u{301} ß", "é", 2)[0]["end_utf16"], 2);
    assert_eq!(
        find("ﬀ ff", "f", 2),
        json!([
            {"start_utf16":0,"end_utf16":1},{"start_utf16":2,"end_utf16":3}
        ])
    );
    for term in ["x2", "H2", "=", "-", "  ", "\u{ad}", "a b"] {
        assert_eq!(find("x² H₂ ≠ − a\n\nc", term, 3), json!([]));
    }
    assert_eq!(find("a a a", "a", 0), json!([]));
    assert_eq!(find("Ä\nÖ", "a o", 1)[0]["end_utf16"], 3);
}

fn line(text: &str, x: f64, y: f64, w: f64) -> Value {
    json!({"text":text,"size":10,"bold":false,"x":x,"y":y,"width":w})
}

fn scan(lines: Value, side: Option<&str>) -> Value {
    let mut engine = Session::default();
    let order = json!({"op":"landmarks","page":1,"page_height":800,"side":side});
    let result = engine.run(
        &serde_json::to_vec(&order).unwrap(),
        &serde_json::to_vec(&lines).unwrap(),
    );
    serde_json::from_slice(&result).unwrap()
}

#[test]
fn anchors_are_local_to_the_active_half_of_a_spread() {
    let page = json!([
        line("Figure 2: Transfer results", 0.055, 0.35, 0.183),
        line("图 2：迁移结果", 0.555, 0.359, 0.12),
        line("c(x) ≈ 3", 0.625, 0.51, 0.084),
        line("(B.4)", 0.729, 0.519, 0.012),
        line("(B.4)", 0.229, 0.519, 0.012),
    ]);
    let left = scan(page.clone(), Some("left"));
    let right = scan(page, Some("right"));
    assert_eq!(left["result"].as_array().unwrap().len(), 1);
    assert_eq!(left["result"][0]["kind"], "figure");
    assert_eq!(left["result"][0]["placement"], "lower");
    assert_eq!(right["result"].as_array().unwrap().len(), 2);
    assert_eq!(right["result"][0]["title"], "图 2：迁移结果");
    assert_eq!(right["result"][1]["kind"], "equation");
    assert_eq!(right["result"][1]["title"], "(B.4)");
    assert_eq!(right["result"][1]["point"]["y"], 0.519);
    assert!((0.729..0.741).contains(&right["result"][1]["point"]["x"].as_f64().unwrap()));
}

#[test]
fn separate_caption_runs_table_data_and_body_references() {
    let page = json!([
        line("A comparison is reported in", 0.118, 0.105, 0.35),
        line("Figure 3. We discuss the effect", 0.118, 0.12, 0.36),
        line(
            "Table 1 illustrates a different effect.",
            0.118,
            0.142,
            0.36
        ),
        line("Table", 0.115, 0.35, 0.037),
        line("2:", 0.158, 0.35, 0.015),
        line("Accuracy", 0.182, 0.35, 0.071),
        line("0.89", 0.21, 0.38, 0.03),
        line("0.49", 0.25, 0.38, 0.03),
        line("1", 0.18, 0.39, 0.01),
        line("Table 3: Recall", 0.115, 0.42, 0.17),
        line("We assume equivariance to SE(3)", 0.115, 0.45, 0.36),
        line("Figure 3. Results", 0.517, 0.55, 0.35),
        line("Algorithm 1 reduces latency.", 0.517, 0.66, 0.35),
        line("Algorithm 1 Find Paths", 0.517, 0.73, 0.21),
        line("Input: A rooted tree", 0.517, 0.746, 0.21),
    ]);
    let out = scan(page, None);
    let marks = out["result"].as_array().unwrap();
    assert_eq!(marks.len(), 4);
    assert_eq!(marks[0]["title"], "Table 2: Accuracy");
    assert_eq!(marks[0]["placement"], "upper");
    assert_eq!(marks[1]["placement"], "lower");
    assert_eq!(marks[2]["kind"], "figure");
    assert_eq!(marks[3]["kind"], "algorithm");
}

#[test]
fn heading_face_and_alignment_distinguish_subsections_from_math_variables() {
    let run = |text: &str, x: f64, y: f64, w: f64, font: &str| {
        let mut row = line(text, x, y, w);
        row["font"] = json!(font);
        row
    };
    let page = json!([
        run("1 Research Centre", 0.33, 0.11, 0.31, "alt"),
        run("Abstract", 0.24, 0.16, 0.12, "alt"),
        run("This is the body of a paper.", 0.12, 0.2, 0.34, "normal"),
        run("As a function of the input", 0.12, 0.215, 0.3, "normal"),
        run("K", 0.43, 0.215, 0.02, "alt"),
        run(
            "we measure performance across a range of inputs.",
            0.12,
            0.23,
            0.35,
            "normal"
        ),
        run("7", 0.12, 0.35, 0.01, "mark"),
        run("Has this been documented?", 0.14, 0.35, 0.29, "normal"),
        run("B.3", 0.12, 0.44, 0.03, "alt"),
        run("Individual results", 0.17, 0.44, 0.19, "alt"),
        run("第二节 数据", 0.53, 0.48, 0.11, "alt"),
    ]);
    let out = scan(page, None);
    let marks = out["result"].as_array().unwrap();
    assert_eq!(marks.len(), 3);
    assert_eq!(marks[0]["title"], "Abstract");
    assert_eq!(marks[1]["title"], "B.3 Individual results");
    assert_eq!(marks[1]["level"], 1);
    assert_eq!(marks[2]["title"], "第二节 数据");
}

#[test]
fn malformed_geometry_is_not_a_destination_or_an_error_payload() {
    let page = json!([
        line("Table 1: Off page", 1.2, 0.5, 0.2),
        line("图 3：不可见", 0.23, -0.1, 0.2)
    ]);
    assert_eq!(scan(page, None)["result"], json!([]));
    let too_long = line(&"界".repeat(513), 0.1, 0.1, 0.1);
    let error = scan(json!([too_long]), None);
    assert_eq!(error["code"], "INVALID_ARGUMENT");
    assert!(!error.to_string().contains('界'));
    assert_eq!(
        scan(json!(vec![line("a", 0.1, 0.1, 0.01); 2049]), None)["code"],
        "INVALID_ARGUMENT"
    );
    assert_eq!(scan(json!([]), Some("off"))["code"], "INVALID_ARGUMENT");
}
fn frame(pixels: &[u8], width: usize, height: usize) -> Value {
    let order = json!({"op":"equation_crop","width":width,"height":height});
    let result = Session::default().run(&serde_json::to_vec(&order).unwrap(), pixels);
    serde_json::from_slice(&result).unwrap()
}

fn ink(image: &mut [u8], x: std::ops::Range<usize>, y: std::ops::Range<usize>) {
    for row in y {
        image[(240 * row + x.start) * 4..(240 * row + x.end) * 4].fill(0);
    }
}

#[test]
fn detached_number_includes_the_expression_and_stacked_limits_but_not_adjacent_paragraphs() {
    let mut pixels = vec![255; 240 * 200 * 4];
    ink(&mut pixels, 8..232, 88..97);
    ink(&mut pixels, 85..94, 106..111);
    ink(&mut pixels, 14..212, 114..128);
    ink(&mut pixels, 53..162, 130..136);
    ink(&mut pixels, 219..231, 138..146);
    ink(&mut pixels, 8..232, 150..160);
    let frame = &frame(&pixels, 240, 200)["result"]["crop"];
    let start = frame["y"].as_u64().unwrap();
    let end = start + frame["height"].as_u64().unwrap();
    assert!((97..=106).contains(&start));
    assert!((146..=150).contains(&end));
    assert!(frame["x"].as_u64().unwrap() < 14);
    assert!(frame["width"].as_u64().unwrap() > 217);
}

#[test]
fn distinguish_successive_displays_and_decline_unsafe_crops() {
    let mut pixels = vec![255; 240 * 200 * 4];
    assert!(frame(&pixels, 240, 200)["result"]["crop"].is_null());
    ink(&mut pixels, 219..231, 136..145);
    assert!(frame(&pixels, 240, 200)["result"]["crop"].is_null());
    ink(&mut pixels, 23..231, 104..117);
    ink(&mut pixels, 92..114, 119..125);
    ink(&mut pixels, 23..184, 133..146);
    ink(&mut pixels, 92..114, 148..153);
    let both = frame(&pixels, 240, 200);
    let crop = &both["result"]["crop"];
    let top = crop["y"].as_u64().unwrap();
    assert!((125..133).contains(&top));
    assert!(top + crop["height"].as_u64().unwrap() > 153);
    ink(&mut pixels, 0..12, 135..146);
    assert!(frame(&pixels, 240, 200)["result"]["crop"].is_null());
    assert_eq!(frame(&pixels, 240, 199)["code"], "INVALID_ARGUMENT");
    assert_eq!(
        frame(&[], usize::MAX, usize::MAX)["code"],
        "INVALID_ARGUMENT"
    );
}

#[test]
fn equation_windows_follow_local_columns_across_a_bilingual_spread() {
    let rows = json!([
        line("In the left column", 0.56, 0.245, 0.18),
        line("x + y = 3", 0.8, 0.25, 0.12),
        line("(3)", 0.928, 0.25, 0.012),
        line(
            "With an appendix that spans the entire page",
            0.57,
            0.628,
            0.37
        ),
        line("Notation for a full width derivation", 0.57, 0.648, 0.37),
        line("z = x + y", 0.63, 0.7, 0.25),
        line("(4)", 0.928, 0.701, 0.012),
    ]);
    let out = scan(rows, Some("right"));
    let [first, second] = out["result"].as_array().unwrap().as_slice() else {
        panic!("{out}")
    };
    assert!(first["window"]["x"].as_f64().unwrap() >= 0.75);
    assert!((0.50..0.61).contains(&second["window"]["x"].as_f64().unwrap()));
    for m in [first, second] {
        let window = &m["window"];
        assert!(window["x"].as_f64().unwrap() + window["width"].as_f64().unwrap() <= 1.);
        assert!((window["height"].as_f64().unwrap() - 0.25).abs() < 1e-8);
    }
}
#[test]
fn full_width_derivations_keep_the_left_operand_when_the_middle_is_split_into_runs() {
    let rows = json!([
        line("We have the following bound", 0.10, 0.225, 0.354),
        line("for the difference", 0.459, 0.225, 0.135),
        line("in these distributions.", 0.598, 0.225, 0.282),
        line("X", 0.40, 0.27, 0.024),
        line("≤", 0.43, 0.27, 0.024),
        line("Z", 0.49, 0.27, 0.025),
        line("(14)", 0.85, 0.27, 0.033)
    ]);
    let out = scan(rows, None);
    assert_eq!(out["result"][0]["title"], "(14)");
    assert!(out["result"][0]["window"]["x"].as_f64().unwrap() < 0.2);
}

#[test]
fn parenthesized_arguments_and_superscript_references_are_not_equation_numbers() {
    let rows = json!([
        line("For the following function", 0.10, 0.13, 0.72),
        line("the error term is negligible", 0.10, 0.15, 0.73),
        line("for a sufficiently large sample.", 0.10, 0.17, 0.67),
        line("Z = g", 0.342, 0.2, 0.08),
        line("(1)", 0.422, 0.2, 0.023),
        line("k + h(2)", 0.377, 0.25, 0.087),
        line("e − x", 0.369, 0.305, 0.063),
        {"text":"(9)", "x":0.458, "y":0.30, "width":0.017, "size":7, "bold":false},
        line("(10)", 0.85, 0.305, 0.033)
    ]);
    let out = scan(rows, None);
    assert_eq!(out["result"].as_array().unwrap().len(), 1);
    assert_eq!(out["result"][0]["title"], "(10)");
}
#[test]
fn the_number_on_the_last_row_also_names_the_derivation_above_it() {
    let mut image = vec![255; 240 * 200 * 4];
    ink(&mut image, 9..225, 4..14);
    ink(&mut image, 32..190, 39..61);
    ink(&mut image, 69..190, 65..85);
    ink(&mut image, 69..190, 90..115);
    ink(&mut image, 69..190, 120..148);
    ink(&mut image, 220..231, 136..145);
    ink(&mut image, 8..232, 157..167);
    let out = frame(&image, 240, 200);
    let crop = &out["result"]["crop"];
    let top = crop["y"].as_u64().unwrap();
    assert!((14..=39).contains(&top));
    assert!((148..=157).contains(&(top + crop["height"].as_u64().unwrap())));
}

#[test]
fn algorithm_headers_use_spatial_evidence_independent_of_font_run_count() {
    let mut rows = vec![line("Algorithm 2 Spectral fitting", 0.55, 0.145, 0.23)];
    for i in 0..17 {
        rows.push(line("x", 0.12 + i as f64 * 0.012, 0.148, 0.01));
    }
    rows.push(line("1: Input: observed signal", 0.56, 0.162, 0.29));
    let out = scan(json!(rows), None);
    assert_eq!(out["result"][0]["kind"], "algorithm");
    rows.last_mut().unwrap()["x"] = json!(0.1);
    assert_eq!(scan(json!(rows), None)["result"], json!([]));
}
#[test]
fn a_detached_label_can_be_narrower_than_the_expression_above_it() {
    let lines = json!([
        line("R(S) = (A ∪ B) ∩ C,", 0.10, 0.471, 0.392),
        line("(5)", 0.456, 0.49, 0.02),
        line("where the value", 0.51, 0.471, 0.19),
    ]);
    let out = scan(lines, None);
    let frame = &out["result"][0]["window"];
    let right = frame["x"].as_f64().unwrap() + frame["width"].as_f64().unwrap();
    assert!(right > 0.492 && right <= 0.5);
}

#[test]
fn disjoint_text_near_the_top_of_an_operator_is_not_a_script() {
    let mut image = vec![255; 480 * 400 * 4];
    for y in 242..255 {
        image[(y * 480 + 14) * 4..(y * 480 + 39) * 4].fill(0);
    }
    for y in 256..310 {
        image[(y * 480 + 90) * 4..(y * 480 + 460) * 4].fill(0);
    }
    let out = frame(&image, 480, 400);
    let rect = &out["result"]["crop"];
    assert!(rect["x"].as_u64().unwrap() > 39);
    assert!(rect["y"].as_u64().unwrap() >= 255);
}
#[test]
fn unnumbered_headings_need_a_paragraph_but_not_a_keyword() {
    let heading = |text: &str, x: f64, y: f64, w: f64| json!({"text":text,"x":x,"y":y,"width":w,"bold":true,"size":12});
    let page = json!([
        heading("Perturbation analysis", 0.12, 0.15, 0.22),
        line("11", 0.45, 0.15, 0.02),
        heading("Time complexity", 0.12, 0.18, 0.21),
        line("16", 0.45, 0.18, 0.02),
        heading("Results . . . . . . . . . 20", 0.12, 0.21, 0.35),
        heading("Method", 0.12, 0.25, 0.08),
        heading("Results", 0.22, 0.25, 0.08),
        heading("Average", 0.33, 0.25, 0.08),
        heading("Perturbation analysis", 0.12, 0.31, 0.21),
        line("We fix the ", 0.12, 0.34, 0.10),
        line("norm", 0.22, 0.34, 0.05),
        line(" and estimate its value", 0.28, 0.34, 0.19),
        line("across a range of learning rates.", 0.12, 0.356, 0.33),
        json!({"text":"1. Evaluate the output","x":0.12,"y":0.40,"width":0.30,"size":10,"bold":true}),
        line("with three independent runs.", 0.145, 0.416, 0.30),
        heading("低资源机器翻译", 0.52, 0.30, 0.18),
        line("我们在多个语言对上分别评估翻译质量，", 0.52, 0.33, 0.34),
        line("考察上下文长度和词汇量的影响。", 0.52, 0.346, 0.30),
    ]);
    let out = scan(page, None);
    let titles = out["result"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| m["title"].as_str().unwrap())
        .collect::<Vec<_>>();
    assert_eq!(titles, ["Perturbation analysis", "低资源机器翻译"]);
}

#[test]
fn punctuation_can_share_a_run_with_the_printed_number_in_a_sparse_column() {
    let page = json!([
        line("The energy of a configuration.", 0.12, 0.21, 0.35),
        line("These two constraints are used", 0.12, 0.225, 0.35),
        line("in the second experiment", 0.12, 0.24, 0.33),
        line("The next update is", 0.52, 0.12, 0.23),
        line("G = D", 0.54, 0.75, 0.08),
        line("d)). (2)", 0.72, 0.75, 0.15),
        line("Refer to the proof, equation (3)", 0.52, 0.78, 0.35),
        line("g(x)", 0.54, 0.81, 0.08),
        line(", (4)", 0.77, 0.81, 0.10),
        line("H + S", 0.12, 0.90, 0.12),
        line("(5)", 0.83, 0.90, 0.04),
    ]);
    let out = scan(page, None);
    let marks = out["result"].as_array().unwrap();
    assert_eq!(marks.len(), 1, "{out}");
    assert_eq!(marks[0]["title"], "(2)");
    assert!(marks[0]["window"]["x"].as_f64().unwrap() >= 0.5);
}
#[test]
fn full_width_fraction_continues_above_the_number_not_into_the_next_superscript() {
    let mut pixels = vec![255; 240 * 200 * 4];
    ink(&mut pixels, 9..232, 88..98);
    ink(&mut pixels, 10..218, 104..124);
    ink(&mut pixels, 62..160, 128..147);
    ink(&mut pixels, 220..231, 136..145);
    ink(&mut pixels, 105..151, 152..155);
    ink(&mut pixels, 87..231, 156..166);
    let out = frame(&pixels, 240, 200);
    let crop = &out["result"]["crop"];
    let top = crop["y"].as_u64().unwrap();
    assert!((98..=104).contains(&top));
    assert!(crop["x"].as_u64().unwrap() < 10);
    assert!((147..=152).contains(&(top + crop["height"].as_u64().unwrap())));
}

#[test]
fn detached_number_overlapping_the_next_paragraph_does_not_select_the_paragraph() {
    let mut pixels = vec![255; 240 * 200 * 4];
    ink(&mut pixels, 22..222, 111..133);
    ink(&mut pixels, 220..231, 135..145);
    ink(&mut pixels, 8..232, 141..152);
    let out = frame(&pixels, 240, 200);
    let crop = &out["result"]["crop"];
    let top = crop["y"].as_u64().unwrap();
    assert!(top < 111);
    assert!((133..=135).contains(&(top + crop["height"].as_u64().unwrap())));
}
#[test]
fn substitute_faces_require_hierarchy_spacing_and_a_real_body_line() {
    let page = json!([
        line("2.3 Joint Training", 0.12, 0.15, 0.2),
        line("We jointly train both encoders.", 0.12, 0.172, 0.3),
        line("3.6 million additional parameters", 0.12, 0.22, 0.30),
        line("We report the remaining parameters.", 0.12, 0.242, 0.33),
        line("3.6% of the total", 0.12, 0.29, 0.2),
        line("We test each method separately.", 0.12, 0.312, 0.32),
        line("7.2 Digit Accuracy", 0.12, 0.36, 0.21),
        line("8.5%", 0.12, 0.382, 0.11),
        line("9.5 Other Methods", 0.12, 0.49, 0.17),
        line("We evaluate these models on images.", 0.12, 0.505, 0.34),
        line("D.1", 0.12, 0.62, 0.027),
        line("Experimental Setup", 0.16, 0.62, 0.20),
        line("The training configurations follow.", 0.12, 0.643, 0.34),
    ]);
    let marks = scan(page, None)["result"].as_array().unwrap().clone();
    assert_eq!(
        marks
            .iter()
            .map(|v| v["title"].as_str().unwrap())
            .collect::<Vec<_>>(),
        ["2.3 Joint Training", "D.1 Experimental Setup"]
    );
    assert!(marks.iter().all(|x| x["level"] == 1));
}

#[test]
fn joined_letters_need_witnesses_and_a_clear_gutter_recovers_column_order() {
    let title =
        |s: &str, x: f64, y: f64| json!({"text":s,"x":x,"y":y,"width":0.22,"size":11,"bold":false});
    let mut rows = vec![
        title("A Training Details", 0.12, 0.2),
        title("C Benchmark Metrics", 0.52, 0.2),
        title("B Tuning Results", 0.12, 0.42),
        title("I Study Graphs", 0.52, 0.6),
    ];
    for i in 0..4 {
        for x in [0.12, 0.52] {
            rows.push(line(
                "We report every measured configuration.",
                x,
                0.23 + i as f64 * 0.016,
                0.35,
            ));
        }
    }
    let scan_order = |rows: &Vec<Value>| {
        scan(json!(rows), None)["result"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["title"].as_str().unwrap().chars().next().unwrap())
            .collect::<String>()
    };
    assert_eq!(scan_order(&rows), "ABC");
    rows.push(line("An illustration across both columns", 0.1, 0.355, 0.8));
    assert_eq!(scan_order(&rows), "ACB");
}
