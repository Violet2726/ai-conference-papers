use confpapers_core::Session;
use serde_json::{Value, json};

fn merge(input: Value) -> Value {
    let data = serde_json::to_vec(&input).unwrap();
    let output = Session::default().run(br#"{"op":"reconcile"}"#, &data);
    serde_json::from_slice(&output).unwrap()
}

fn resolve(input: Value) -> Value {
    let data = serde_json::to_vec(&input).unwrap();
    let output = Session::default().run(br#"{"op":"resolve_conflict"}"#, &data);
    serde_json::from_slice(&output).unwrap()
}

#[test]
fn resolving_a_note_rechecks_the_field_and_preserves_later_reading_and_tags() {
    let mut edit = json!({
        "table":"papers","local":{"version":7,"note":"local","tags":["old"]},
        "remote":{"version":3,"note":"web"},"current":{"version":4,"note":"web","tags":["new"],"opened":91},
        "at":98,"choice":"combine_notes"
    });
    for (choice, note) in [("combine_notes", "web\n\nlocal"), ("use_local", "local")] {
        edit["choice"] = json!(choice);
        assert_eq!(
            resolve(edit.clone())["result"],
            json!({
                "conflict":false,"changed":true,
                "value":{"version":8,"note":note,"tags":["new"],"opened":91,"modified":98}
            })
        );
        for stale in [Value::Null, json!({"note":"newer","version":5})] {
            let mut request = edit.clone();
            request["current"] = stale.clone();
            assert_eq!(
                resolve(request)["result"],
                json!({"conflict":true,"changed":false,"value":stale})
            );
        }
    }
}

#[test]
fn only_replace_or_delete_the_reviewed_record() {
    for table in ["papers", "queries", "translations"] {
        let saved = json!({"title":"A","at":5});
        let new = json!({"title":"B","at":6});
        for (local, remote) in [(Value::Null, saved.clone()), (saved.clone(), Value::Null)] {
            let mut edit = json!({
                "table":table,"local":local,"remote":remote,"current":remote,"at":9,"choice":"use_local"
            });
            assert_eq!(
                resolve(edit.clone())["result"],
                json!({"value":local,"conflict":false,"changed":true})
            );
            edit["current"] = new.clone();
            assert_eq!(
                resolve(edit.clone())["result"],
                json!({"value":new,"conflict":true,"changed":false})
            );
            for key in ["local", "remote", "current"] {
                let mut missing = edit.clone();
                missing.as_object_mut().unwrap().remove(key);
                assert_eq!(resolve(missing)["code"], "INVALID_SYNC");
            }
        }
    }
}

#[test]
fn combining_notes_obeys_utf16_and_wire_integer_limits() {
    let mut edit = json!({
        "table":"papers","local":{"version":1,"note":"📝".repeat(31998)},
        "remote":{"version":3,"note":"📝"},"current":{"version":3,"note":"📝"},
        "at":8,"choice":"combine_notes"
    });
    assert_eq!(resolve(edit.clone())["result"]["changed"], true);
    edit["local"]["note"] = json!("📝".repeat(31999));
    assert_eq!(resolve(edit.clone())["code"], "INVALID_SYNC");
    edit["local"]["note"] = json!("A");
    edit["local"]["version"] = json!(9_007_199_254_740_991_u64);
    assert_eq!(resolve(edit)["code"], "INVALID_SYNC");
}

#[test]
fn an_unconfirmed_upload_can_hide_a_local_undo_behind_a_later_edit() {
    let base = json!({"version":1,"note":"published"});
    let restored = json!({"version":3,"note":"published"});
    let different = json!({"version":2,"note":"withdrawn"});
    for (local, unconfirmed) in [
        (&restored, true),
        (&restored, false),
        (&base, true),
        (&different, true),
    ] {
        let result = merge(json!({
            "table":"papers","base":base,"local":local,"remote":different,"unconfirmed":unconfirmed
        }));
        assert_eq!(
            result["result"],
            json!({
                "conflict":local == &restored && unconfirmed,"changed":false,"value":different
            })
        );
    }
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

#[test]
fn the_same_event_cannot_change_its_note_or_move_to_a_new_revision() {
    let edit = json!({
        "table":"papers","key":"acl-2023-short.133","base":0,
        "mutation":"53d24530-df0f-4b31-893b-10129c474c21",
        "value":{"note":"保留原笔记","tags":["read"],"position":{"ratio":0.625}}
    });
    let page = |revision, value: Value, conflict: bool| {
        let mut row = json!({
            "table":edit["table"], "key":edit["key"], "revision":1,
            "mutation":edit["mutation"], "value":edit["value"]
        });
        let mut reply = json!({
            "cursor": revision, "more":false,
            "accepted":[{"mutation":edit["mutation"],"revision":1}], "conflicts":[]
        });
        if conflict {
            row["mutation"] = json!("ab9a9f88-05da-408e-bec9-28b046d9fdc2");
            reply["accepted"] = json!([]);
            reply["conflicts"] = json!([row]);
        }
        row["revision"] = json!(revision);
        row["value"] = value;
        reply["changes"] = json!([row]);
        let data = serde_json::to_vec(&json!({
            "sent":{"cursor":0,"edits":[edit]},"reply":reply
        }))
        .unwrap();
        let output = Session::default().run(br#"{"op":"sync_page"}"#, &data);
        serde_json::from_slice::<Value>(&output).unwrap()
    };
    let reordered = json!({"position":{"ratio":0.625},"tags":["read"],"note":"保留原笔记"});
    for conflict in [true, false] {
        assert_eq!(
            page(1, reordered.clone(), conflict)["result"][0]["value"],
            edit["value"]
        );
        let mut modified = reordered.clone();
        modified["note"] = json!("changed");
        let invalid = json!({"code":"INVALID_SYNC","details":{}});
        assert_eq!(page(1, modified, conflict), invalid);
        assert_eq!(page(2, reordered.clone(), conflict), invalid);
    }
}

#[test]
fn an_implicit_receipt_after_the_upload_cut_is_bound_to_the_original_edit() {
    let a = json!({
        "table":"papers","key":"acl-2023-short.44","base":0,
        "mutation":"53d24530-df0f-4b31-893b-10129c474c21","value":null
    });
    let b = json!({
        "table":"papers","key":"acl-2023-short.133","base":1,
        "mutation":"ab9a9f88-05da-408e-bec9-28b046d9fdc2","value":{"note":"draft"}
    });
    let conflict = json!({
        "table":a["table"],"key":a["key"],"revision":2,
        "mutation":"60194a8a-8c30-49f6-8fae-69766e208207","value":null
    });
    let second = json!({
        "table":b["table"],"key":b["key"],"mutation":b["mutation"],
        "revision":3,"value":b["value"]
    });
    let run = |edit: &Value, row: &Value| {
        let data = serde_json::to_vec(&json!({
            "sent":{"cursor":1,"edits":[a,edit]},
            "reply":{"cursor":3,"more":false,"accepted":[],
                "conflicts":[conflict],"changes":[conflict,row]}
        }))
        .unwrap();
        let output = Session::default().run(br#"{"op":"sync_page"}"#, &data);
        serde_json::from_slice::<Value>(&output).unwrap()
    };
    assert_eq!(run(&b, &second)["result"][0], second);
    let invalid = json!({"code":"INVALID_SYNC","details":{}});
    for (field, value) in [("key", json!("acl-2024-other.3")), ("value", Value::Null)] {
        let mut changed = second.clone();
        changed[field] = value;
        assert_eq!(run(&b, &changed), invalid);
    }
    for (field, value) in [
        ("base", json!(3)),
        ("key", a["key"].clone()),
        ("mutation", a["mutation"].clone()),
    ] {
        let mut changed = b.clone();
        changed[field] = value;
        assert_eq!(run(&changed, &second), invalid);
    }
}

#[test]
fn a_new_visit_cannot_resurrect_other_scopes_after_a_history_reset() {
    let mut full = json!({"sha256":"a","page":9,"at":12});
    let range = json!({"sha256":"a","first":2,"last":5,"page":4,"at":15});
    let other = json!({"sha256":"b","page":10,"at":14});
    let mut initial = range.clone();
    initial["others"] = json!([other, full]);
    let base = json!({"opened":15,"pdfPosition":initial,"note":"notes"});
    let cleared = json!({"opened":0,"note":"notes"});
    let check = |local: Value, remote: &Value| {
        merge(json!({
            "table":"papers","base":base,
            "local":{"opened":20,"note":"notes","pdfPosition":local},
            "remote":remote
        }))["result"]["value"]
            .clone()
    };
    // Reordering only does not count, even when the old head gained siblings.
    let mut reordered = full.clone();
    reordered["others"] = json!([range, other]);
    assert_eq!(
        check(reordered, &cleared),
        json!({"opened":20,"note":"notes"})
    );
    full["page"] = json!(11);
    full["at"] = json!(20);
    let mut current = full.clone();
    current["others"] = json!([range, other]);
    assert_eq!(
        check(current.clone(), &cleared),
        json!({
            "opened":20,"note":"notes","pdfPosition":full
        })
    );
    let later = json!({"sha256":"a","first":2,"last":5,"page":5,"at":21});
    let remote = json!({"opened":21,"note":"edited","pdfPosition":later});
    let mut expected = remote.clone();
    expected["pdfPosition"]["others"] = json!([full]);
    assert_eq!(check(current, &remote), expected);
}

#[test]
fn pending_field_changes_survive_lost_replies_without_replaying_a_draft() {
    fn submitted(input: Value) -> Value {
        let data = serde_json::to_vec(&input).unwrap();
        let result = Session::default().run(br#"{"op":"sync_fields"}"#, &data);
        serde_json::from_slice::<Value>(&result).unwrap()["result"].clone()
    }
    let base = json!({"tags":["kept","restored"],"read":false,"saved":0,"opened":0});
    let transient = json!({"tags":["kept","temporary"],"read":true,"saved":12,
                           "opened":13,"note":"discarded local contents"});
    let fields = submitted(json!({"table":"papers","base":base,"local":transient}));
    assert!(fields.is_array());
    assert!(!fields.to_string().contains("temporary"));
    assert!(!fields.to_string().contains("discarded"));
    // An intermediate upload failed before reaching the server.
    let union = submitted(json!({"table":"papers","base":base,
        "local":{"tags":["kept","restored","trial"]},"attempted":fields}));
    assert_eq!(
        submitted(json!({"table":"papers","base":base,"local":base,"attempted":union})),
        union
    );
    let remote = json!({"tags":["temporary","elsewhere"],"read":true,"saved":12,"opened":13,
                        "position":{"at":14},"note":"a different device"});
    let mut edit = json!({"table":"papers","base":base,"local":base,"remote":remote,
                          "unconfirmed":true,"attempted":union});
    assert_eq!(
        merge(edit.clone())["result"],
        json!({
            "value":{"tags":["elsewhere","restored"],"read":false,"saved":0,"opened":0,
                     "note":"a different device"},"conflict":false,"changed":true
        })
    );
    // Old clients only recorded mutation IDs. Never infer a field edit from
    // an unknown receipt, or reapply a footprint after the base advanced.
    edit["unconfirmed"] = json!(false);
    assert_eq!(merge(edit.clone())["result"]["value"], remote);
    edit["unconfirmed"] = json!(true);
    edit.as_object_mut().unwrap().remove("attempted");
    assert_eq!(merge(edit)["result"]["value"], remote);
    // After undoing our own deletion, an intervening tombstone should
    // give the reader a choice. A genuine remote delete still wins when
    // the local value was untouched.
    let deleted = submitted(json!({"table":"papers","base":base,"local":null}));
    for (uncertain, conflict) in [(true, true), (false, false)] {
        assert_eq!(
            merge(json!({"table":"papers","base":base,"local":base,
                "remote":null,"attempted":deleted,"unconfirmed":uncertain}))["result"],
            json!({"value":null,"conflict":conflict,"changed":false})
        );
    }
    let query = json!({"pinned":false,"at":1});
    let sent = submitted(json!({"table":"queries","base":query,"local":{"pinned":true,"at":1}}));
    assert_eq!(
        merge(json!({"table":"queries","base":query,"local":query,
        "remote":{"pinned":true,"at":3},"attempted":sent,"unconfirmed":true}))["result"]["value"],
        json!({"pinned":false,"at":3})
    );
}
