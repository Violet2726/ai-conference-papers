import subprocess

from tools.should_deploy import should_deploy


def git(root, *args):
    return subprocess.run(
        ("git", *args), cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def repository(tmp_path):
    git(tmp_path, "init", "--quiet", "-b", "frontend")
    git(tmp_path, "config", "user.name", "Acceptance Test")
    git(tmp_path, "config", "user.email", "acceptance@example.invalid")
    (tmp_path / "index.html").write_text("version one", encoding="utf-8")
    git(tmp_path, "add", "index.html")
    git(tmp_path, "commit", "--quiet", "-m", "initial")
    return git(tmp_path, "rev-parse", "HEAD")


def commit(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "--quiet", "-m", f"change {path}")
    return git(root, "rev-parse", "HEAD")


def test_first_deployment_and_missing_shallow_parent_build_safely(tmp_path):
    current = repository(tmp_path)
    assert should_deploy("frontend", "", current, tmp_path)
    assert should_deploy("frontend", "f" * 40, current, tmp_path)
    assert should_deploy("frontend", current, "", tmp_path)


def test_non_product_commit_skips_but_product_build_and_config_deploy(tmp_path):
    previous = repository(tmp_path)
    docs_only = commit(tmp_path, "docs/notes.md", "notes")
    assert not should_deploy("frontend", previous, docs_only, tmp_path)

    english = commit(tmp_path, "README.en.md", "English")
    assert not should_deploy("frontend", docs_only, english, tmp_path)

    data_pin = commit(tmp_path, "data-version.json", '{"revision":"new"}')
    assert should_deploy("frontend", docs_only, data_pin, tmp_path)

    build_script = commit(tmp_path, "tools/package_site.py", "print('new build')")
    assert should_deploy("frontend", data_pin, build_script, tmp_path)

    deployment_config = commit(tmp_path, "vercel.json", '{"outputDirectory":"dist"}')
    assert should_deploy("frontend", build_script, deployment_config, tmp_path)


def test_product_change_in_earlier_commit_is_not_hidden_by_later_docs_commit(tmp_path):
    previous = repository(tmp_path)
    commit(tmp_path, "src/app.js", "new product behavior")
    current = commit(tmp_path, "docs/notes.md", "later documentation")
    assert should_deploy("frontend", previous, current, tmp_path)


def test_data_diff_from_last_success_remains_visible_after_later_docs_commit(tmp_path):
    previous = repository(tmp_path)
    commit(tmp_path, "data-version.json", '{"manifest_sha256":"new"}')
    current = commit(tmp_path, "README.md", "release note")
    assert should_deploy("frontend", previous, current, tmp_path)


def test_other_branches_are_filtered_before_build(tmp_path):
    current = repository(tmp_path)
    assert not should_deploy("dev/feature", "", current, tmp_path)
    assert not should_deploy("main", "", current, tmp_path)
    assert not should_deploy("services", "", current, tmp_path)


def test_development_branch_deploys_preview_only(tmp_path):
    previous = repository(tmp_path)
    current = commit(tmp_path, "src/app.js", "preview behavior")
    assert should_deploy(
        "dev/muse-frontend", previous, current, tmp_path, environment="preview"
    )
    assert not should_deploy(
        "dev/muse-frontend", previous, current, tmp_path, environment="production"
    )
    docs_only = commit(tmp_path, "docs/notes.md", "notes")
    assert not should_deploy(
        "dev/muse-frontend", current, docs_only, tmp_path, environment="preview"
    )


def test_diverged_previous_deployment_builds_instead_of_skipping(tmp_path):
    previous = repository(tmp_path)
    current = commit(tmp_path, "index.html", "second version")
    git(tmp_path, "checkout", "--quiet", previous, "-b", "rewritten")
    rewritten = commit(tmp_path, "README.md", "different history")
    assert should_deploy("frontend", rewritten, current, tmp_path)
