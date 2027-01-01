use confpapers_core::Session;
use serde_json::{Value, json};

fn core(op: &str, data: Value) -> Value {
    let cmd = serde_json::to_vec(&json!({"op":op})).unwrap();
    let body = serde_json::to_vec(&data).unwrap();
    serde_json::from_slice(&Session::default().run(&cmd, &body)).unwrap()
}

fn copies() -> Value {
    let hash = "e".repeat(64);
    json!([
        {"sha256":hash,"kind":"original","first":1,"last":53},
        {"sha256":hash,"task":"edition-a","kind":"monolingual","first":12,"last":16},
        {"sha256":hash,"task":"edition-a","kind":"bilingual","first":12,"last":16},
        {"sha256":hash,"task":"edition-b","kind":"bilingual","first":10,"last":14},
        {"sha256":hash,"task":"later","kind":"bilingual","first":15,"last":18},
        {"sha256":format!("{}a",&hash[..63]),"task":"edition-a","kind":"bilingual","first":12,"last":16}
    ])
}

fn write(side: &str, text: &str, english: bool) -> String {
    core("pdf_passage", json!({"file":copies()[2],"page":12,"side":side,"text":text,"english":english,"edition":"arXiv v2"}))
        ["result"].as_str().unwrap().into()
}

fn read(text: &str) -> Value {
    let output = core("pdf_excerpts", json!({"note":text,"files":copies()}));
    assert!(output["result"].is_array());
    output["result"].clone()
}

#[test]
fn matches_source_across_jobs_but_only_the_same_translation_and_physical_range() {
    let raw = "multi “word”\n\n〔原文第 2 页〕\nquoted text 𝛼";
    for (side, related) in [
        ("source", json!([0, 2, 3])),
        ("translation", json!([1, 2])),
        ("both", json!([2])),
    ] {
        let note = write(side, raw, true);
        assert!(note.contains("arXiv v2") && note.ends_with(&format!("Source p. 12】\n“{raw}”")));
        assert!(!note.contains("edition-a"));
        let combined = format!("my note\n\n{note}\n\n〔译文第 12 页〕\n保留的笔记");
        let found = read(&combined.replace('\n', "\r\n"));
        assert_eq!(found.as_array().unwrap().len(), 2);
        assert_eq!(
            found[0],
            json!({"id":3,"page":12,"side":side,"files":related,"text":raw,"point":null})
        );
        assert_eq!(found[1]["files"], json!([1, 2, 3, 5]));
    }
}

#[test]
fn a_reading_copy_hides_only_generated_locators_and_preserves_quoted_material() {
    let inner = write("translation", "cost 34%", true);
    let nested = format!("Data 𝛼\n\n{inner}\n$\\sigma$");
    let first = write("translation", &nested, false);
    let second = core(
        "pdf_passage",
        json!({"file":copies()[0],"side":"source","page":4,"point":{"x":0.3,"y":0.5},"text":"A claim"}),
    )["result"].as_str().unwrap().to_owned();
    let plain = "My note #4\n【#S01234567890123456789 · 原文第 4 页】\nNo quotation";
    let raw = format!("{plain}\n{first}\n{second}\n");
    let visible = format!(
        "{plain}\n【机器译文 · arXiv v2 · 原文第 12 页】\n“{nested}”\n【原文第 4 页】\n“A claim”\n"
    );
    for body in [raw.clone(), raw.replace('\n', "\r\n")] {
        assert_eq!(core("pdf_note_preview", json!(body))["result"], visible);
    }
    assert_eq!(read(&raw).as_array().unwrap().len(), 2);
    assert!(
        read("【原文第 4 页】\n“A claim”")
            .as_array()
            .unwrap()
            .is_empty()
    );
    let bad = "【#Sthisisnotasystemcode · 原文第 1 页】\n“Quoted”";
    assert_eq!(core("pdf_note_preview", json!(bad))["result"], bad);
    assert_eq!(
        core("pdf_note_preview", json!(inner))["result"],
        "【Machine translation · arXiv v2 · Source p. 12】\n“cost 34%”"
    );
    assert_eq!(
        core("pdf_note_preview", json!("a".repeat(64_001)))["code"],
        "INVALID_ARGUMENT"
    );
}

#[test]
fn changing_a_quote_or_its_target_cannot_rebind_it_to_another_edition() {
    let note = write("translation", "cost 10%", false);
    assert!(note.starts_with("【机器译文 · arXiv v2 · #T"));
    assert!(note.ends_with("原文第 12 页】\n“cost 10%”"));
    for bad in [
        note.replace("10%", "1%"),
        note.replace("#T", "#S"),
        note.replace(" 12 页", " 13 页"),
        note.replace("#T", "#"),
    ] {
        let other = write("source", "A result", false);
        let anchors = read(&format!("{bad}\n\n{other}"));
        assert_eq!(anchors.as_array().unwrap().len(), 1);
        assert_eq!(anchors[0]["text"], "A result");
    }
}

#[test]
fn locates_a_repeated_phrase_only_at_a_unique_matching_position() {
    let spot = json!({"x":0.25,"y":0.5});
    let other = json!({"x":0.7,"y":0.3});
    let note = core(
        "pdf_passage",
        json!({"file":copies()[2],"page":12,"side":"source","text":"two words","point":spot}),
    );
    let note = note["result"].as_str().unwrap();
    let point = &read(note)[0]["point"];
    assert!(point.is_object());
    let choose = |points: Value| {
        core("pdf_excerpt_hit", json!({"point":point,"matches":points}))["result"].clone()
    };
    assert_eq!(choose(json!([other, spot])), 1);
    assert_eq!(choose(json!([other])), -1);
    assert_eq!(choose(json!([spot,{"x":0.248,"y":0.503}])), -1);
    assert!(
        read(&note.replace("#S4080", "#S4000"))
            .as_array()
            .unwrap()
            .is_empty()
    );
    assert_eq!(
        core("pdf_excerpt_hit", json!({"matches":[other]}))["result"],
        0
    );
    assert_eq!(
        core("pdf_excerpt_hit", json!({"matches":[spot,other]}))["result"],
        -1
    );
}

#[test]
fn refuses_unavailable_sides_and_unknown_fingerprints_without_echoing_private_text() {
    for (file, side, page) in [
        (0, "translation", 12),
        (1, "source", 12),
        (1, "both", 12),
        (2, "translation", 11),
        (0, "source", 0),
    ] {
        let result = core(
            "pdf_passage",
            json!({"file":copies()[file],"text":"private","page":page,"side":side}),
        );
        assert_eq!(result, json!({"code":"INVALID_ARGUMENT","details":{}}));
    }
    for change in [
        json!({"sha256":"0".repeat(64)}),
        json!({"task":null}),
        json!({"sha256":"unknown"}),
    ] {
        let mut file = copies()[2].clone();
        file.as_object_mut()
            .unwrap()
            .extend(change.as_object().unwrap().clone());
        assert_eq!(
            core(
                "pdf_passage",
                json!({"file":file,"text":"private","page":12,"side":"translation"})
            )["code"],
            "INVALID_ARGUMENT"
        );
    }
}
