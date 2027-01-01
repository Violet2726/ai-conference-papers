use confpapers_core::Session;
use serde_json::{Value, json};

fn merge(input: Value) -> Value {
    let data = serde_json::to_vec(&input).unwrap();
    let output = Session::default().run(br#"{"op":"reconcile"}"#, &data);
    serde_json::from_slice(&output).unwrap()
}

#[test]
fn competing_notes_never_hide_independent_tag_or_reading_changes() {
    for local in ["", "initial", "a", "b"] {
        for remote in ["", "initial", "a", "b"] {
            let reply = merge(json!({
                "table":"papers",
                "base":{"version":1,"note":"initial","tags":["old"]},
                "local":{"version":2,"note":local,"modified":8,"tags":["offline"],"read":true},
                "remote":{"version":7,"note":remote,"modified":9,"tags":["new","old"],"saved":42}
            }));
            let result = &reply["result"];
            let disputed = local != remote && local != "initial" && remote != "initial";
            let wrote = local != remote && remote == "initial";
            assert_eq!(result["conflict"], disputed);
            assert_eq!(
                result["value"],
                json!({
                    "version": if wrote { 8 } else { 7 },
                    "modified": if wrote { 8 } else { 9 },
                    "note": if wrote { local } else { remote },
                    "tags":["new","offline"], "saved":42, "read":true
                })
            );
        }
    }
}

#[test]
fn identical_renderings_do_not_merge_model_or_timestamp_metadata() {
    let remote = json!({"title":"t","abstract":"译文","created":7,"signals":[{"code":"review"}]});
    let reply = merge(json!({
        "table":"translations","local":{"title":"t","abstract":"译文","created":500},"remote":remote
    }));
    assert_eq!(
        reply["result"],
        json!({"changed":false,"conflict":false,"value":remote})
    );
    let different = merge(json!({
        "table":"translations","local":{"title":"title","abstract":"译文"},"remote":remote
    }));
    assert_eq!(
        different["result"],
        json!({"changed":false,"conflict":true,"value":remote})
    );
}

#[test]
fn stale_search_pins_merge_independently_of_latest_use() {
    let result = merge(json!({
        "table":"queries","base":{"pinned":true,"at":1},
        "local":{"pinned":false,"at":4},"remote":{"pinned":true,"at":9}
    }));
    assert_eq!(result["result"]["value"], json!({"at":9,"pinned":false}));
}

#[test]
fn an_unrepresentable_version_reports_no_record_content() {
    let result = merge(json!({
        "table":"papers","local":{"note":"private"},"remote":{"note":"","version":9007199254740991u64}
    }));
    assert_eq!(result, json!({"code":"INVALID_SYNC","details":{}}));
}
