"""Keep release independence and the joint acceptance edges explicit."""

from tools.impact import ALL, plan


def test_release_can_ship_without_rebuilding_an_installed_client():
    data = plan(["paperdata/pin.json", "paperdata/release/manifest.json"])
    assert {"data", "python", "wasm", "interop", "web", "pdf"} <= data
    assert "swift" in data
    assert plan(["ios/Tests/PapersCoreTests/CatalogTests.swift"]) == {"swift"}
    assert data.isdisjoint({"iphone", "wheels", "translation"})
    assert plan(["paperdata/pipeline/compile.py"]) == {"python", "data", "wasm"}


def test_changes_follow_implementations_and_consumers():
    assert plan(["ios/App/PapersApp.swift"]) == {"iphone"}
    assert plan(["documents/new-interface"]) == {*ALL, "wasm"}
    assert plan(["README.md"]) == set()
    assert plan([], live=True) == {"pdf", "wasm"}
    assert plan([], reader=True) == {"iphone"}
    assert {"translation", "pdf", "interop", "iphone"} <= plan(["tests/translation-papers.json"])
    assert {"web", "accounts", "interop", "pdf"} <= plan(["contracts/position.ts"])
    assert {"iphone", "web", "interop", "wheels", "python", "data", "rust"} <= plan(["core/src/api.rs"])
    assert plan(["translation/src/scisvc/worker.py"]) == {"translation", "accounts", "pdf", "wasm"}
    assert "translation" not in plan(["cloud/db/schema.sql"])
    assert "iphone" not in plan(["web/src/views/Reader.vue"])
    paths = [f"paperdata/release/{i}.gz" for i in range(6000)]
    assert "iphone" in plan(paths + ["ios/App/Reader.swift"])


def test_documentation_and_published_notices_have_different_consumers():
    assert not plan(["web/docs/design-system.md", "cloud/README.md", "translation/docs/operations.md"])
    assert plan(["docs/data-disclaimer.md"]) == {"web", "wasm"}
    assert "web" in plan(["web/docs/third-party-notices.md"])


def test_consumer_workflows_are_not_global_triggers():
    assert plan([".github/workflows/web.yml"]) == {"web", "interop", "accounts", "wasm"}
    assert plan([".github/workflows/translation.yml"]) == {"translation"}
    assert plan([".github/workflows/ios.yml"]) == {"iphone"}
    assert plan(["cloud/tools/image.ts"]) == {"interop", "pdf", "accounts", "wasm"}
    assert plan([".github/workflows/ci.yml"]) == {*ALL, "wasm"}
    assert {"web", "swift", "python"} <= plan(["tools/handoff.py"])
