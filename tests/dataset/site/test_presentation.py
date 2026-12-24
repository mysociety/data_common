from __future__ import annotations

from pathlib import Path

from data_common.dataset.site import create_app
from data_common.dataset.site.settings import get_site_settings


def test_download_code_example_uses_pinned_theme_presentation(
    model_repository: Path,
) -> None:
    """
    Keep expanded code examples aligned with the former documentation theme.
    """
    app = create_app(settings=get_site_settings(repo_root=model_repository))
    client = app.test_client()

    download = client.get("/model/downloads/people-people-csv/latest")
    assert download.status_code == 200
    assert b'class="language-python"' in download.data
    assert b'class="language-bash"' in download.data
    assert b"/model/assets/css/syntax.css" in download.data
    assert b"/model/assets/js/prism.js" in download.data

    site_css = client.get("/model/assets/css/site.css")
    assert site_css.status_code == 200
    assert b"border-block: 3px solid var(--border)" in site_css.data
    assert b"border-inline-start: 0.3rem" not in site_css.data

    assert client.get("/model/assets/css/syntax.css").status_code == 200
    assert client.get("/model/assets/js/prism.js").status_code == 200


def test_optional_table_guide_and_dictionary(model_repository: Path) -> None:
    """
    Keep recipes in metadata and put table guidance after package downloads.
    """
    import json

    path = (
        model_repository
        / "data/packages/_published/data/people/latest/datapackage.json"
    )
    data = json.loads(path.read_text())
    data["custom"]["recipes"] = [{"question": "Who registered?", "sql": "SELECT 123"}]
    table = data["resources"][0]
    table["custom"] = {"use_for": ["Find people", "Check names & codes"]}
    table["schema"]["primaryKey"] = "id"
    table["schema"]["fields"][0].update(title="Person code", example=0)
    path.write_text(json.dumps(data))
    client = create_app(repo_root=model_repository).test_client()
    page = client.get("/model/datasets/people/latest").get_data(as_text=True)
    guide = page.index("Which table do I need?")
    assert page.index("Download options") < guide < page.index("Individual tables")
    assert 'href="#people">Find people' in page
    guidance = page[guide : page.index("Individual tables")]
    assert "Check names &amp; codes" in guidance
    assert guidance.count("/model/downloads/people-people-csv/latest") == 1
    assert "Who registered?" not in page and "SELECT 123" not in page
    assert "Person code" in page and "Primary key" in page
    assert "Example <code>0</code>" in page
    legacy = client.get("/model/datasets/places/latest").get_data(as_text=True)
    assert "Which table do I need?" not in legacy
