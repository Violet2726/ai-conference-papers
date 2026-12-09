from tools.package_site import package_site


def test_package_site_contains_only_runtime_files_and_replaces_stale_output(tmp_path):
    root = tmp_path / "repository"
    for directory in ("assets/data", "assets/.update-staging", "src", "vendor/katex"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    for name in (
        "index.html",
        "LICENSE",
        "data-version.json",
        "README.md",
        "tools/update_data.py",
        "tests/test.py",
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    for name in (
        "assets/icons.svg",
        "assets/manifest.json",
        "assets/data/shard.json.gz",
        "assets/.sync.lock",
        "assets/.update.lock",
        "assets/.update-staging/tmp",
        "src/app.js",
        "vendor/katex/katex.min.js",
        "vendor/katex/LICENSE",
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    stale = root / "dist/stale.js"
    stale.parent.mkdir(parents=True)
    stale.write_text("old build", encoding="utf-8")

    output = package_site(root)

    assert output == root / "dist"
    assert (output / "index.html").is_file()
    assert (output / "LICENSE").is_file()
    assert (output / "data-version.json").is_file()
    assert (output / "assets/data/shard.json.gz").is_file()
    assert (output / "src/app.js").is_file()
    assert (output / "vendor/katex/LICENSE").is_file()
    assert not (output / "README.md").exists()
    assert not (output / "tools").exists()
    assert not (output / "tests").exists()
    assert not (output / "assets/.sync.lock").exists()
    assert not (output / "assets/.update.lock").exists()
    assert not (output / "assets/.update-staging").exists()
    assert not stale.exists()
