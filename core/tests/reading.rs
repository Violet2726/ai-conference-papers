use confpapers_core::Session;
use serde_json::{Value, json};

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
    let mut pixels = vec![255; 240 * 120 * 4];
    ink(&mut pixels, 8..232, 8..17);
    ink(&mut pixels, 85..94, 26..31);
    ink(&mut pixels, 14..212, 34..48);
    ink(&mut pixels, 53..162, 50..56);
    ink(&mut pixels, 219..231, 58..66);
    ink(&mut pixels, 8..232, 70..80);
    let frame = &frame(&pixels, 240, 120)["result"]["crop"];
    let start = frame["y"].as_u64().unwrap();
    let end = start + frame["height"].as_u64().unwrap();
    assert!((17..=26).contains(&start));
    assert!((66..=70).contains(&end));
    assert!(frame["x"].as_u64().unwrap() < 14);
    assert!(frame["width"].as_u64().unwrap() > 217);
}

#[test]
fn distinguish_successive_displays_and_decline_unsafe_crops() {
    let mut pixels = vec![255; 240 * 120 * 4];
    assert!(frame(&pixels, 240, 120)["result"]["crop"].is_null());
    ink(&mut pixels, 219..231, 56..65);
    assert!(frame(&pixels, 240, 120)["result"]["crop"].is_null());
    ink(&mut pixels, 23..231, 24..37);
    ink(&mut pixels, 92..114, 39..45);
    ink(&mut pixels, 23..184, 53..66);
    ink(&mut pixels, 92..114, 68..73);
    let both = frame(&pixels, 240, 120);
    let crop = &both["result"]["crop"];
    let top = crop["y"].as_u64().unwrap();
    assert!((45..53).contains(&top));
    assert!(top + crop["height"].as_u64().unwrap() > 73);
    ink(&mut pixels, 0..12, 55..66);
    assert!(frame(&pixels, 240, 120)["result"]["crop"].is_null());
    assert_eq!(frame(&pixels, 240, 119)["code"], "INVALID_ARGUMENT");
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
        assert!((window["height"].as_f64().unwrap() - 0.15).abs() < 1e-8);
    }
}
