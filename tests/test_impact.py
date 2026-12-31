"""Keep release independence and the joint acceptance edges explicit."""

from tools.impact import ALL, plan


def test_release_can_ship_without_rebuilding_an_installed_client():
    data = plan(["paperdata/pin.json", "paperdata/release/manifest.json"])
    assert {"data", "python", "wasm", "interop", "web", "pdf"} <= data
    assert data.isdisjoint({"iphone", "wheels", "translation"})
    assert plan(["paperdata/pipeline/compile.py"]) == {"python", "data", "wasm"}


def test_changes_follow_implementations_and_consumers():
    assert plan(["ios/App/PapersApp.swift"]) == {"iphone"}
    assert plan(["documents/new-interface"]) == {*ALL, "wasm"}
    assert plan(["README.md"]) == set()
    assert plan([], live=True) == {"pdf", "wasm"}
    assert plan([], reader=True) == {"iphone"}
    assert {"web", "accounts", "interop", "pdf"} <= plan(["contracts/position.ts"])
    assert {"iphone", "web", "interop", "wheels", "python", "data", "rust"} <= plan(["core/src/api.rs"])
    assert plan(["translation/src/scisvc/worker.py"]) == {"translation", "accounts", "pdf", "wasm"}
    assert "translation" not in plan(["cloud/db/schema.sql"])
    assert "iphone" not in plan(["web/src/views/Reader.vue"])
    paths = [f"paperdata/release/{i}.gz" for i in range(6000)]
    assert "iphone" in plan(paths + ["ios/App/Reader.swift"])
