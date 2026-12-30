import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest
from reflex_base.plugins.sitemap import generate_links_for_sitemap

pytestmark = pytest.mark.smoke


def test_project_dependencies_are_pinned(pyproject_data: dict[str, object]) -> None:
    project = pyproject_data["project"]
    dependencies = project["dependencies"]

    assert project["requires-python"] == ">=3.14,<3.15"
    assert "reflex>=0.9.6.post1,<0.10.0" in dependencies
    assert not any(dependency.startswith("reflex-components-") for dependency in dependencies)
    assert "sqlmodel==0.0.38" in dependencies
    assert "alembic==1.18.4" in dependencies
    assert not any(dependency.startswith("xian-tech-contracting") for dependency in dependencies)
    assert "xian-tech-linter>=0.7.0,<1" in dependencies
    assert "xian-tech-py>=0.9.0,<1" in dependencies


def test_reflex_configuration_uses_package_name(rxconfig_module: dict[str, object]) -> None:
    assert rxconfig_module["config"].app_name == "contracting_hub"


def test_the_sitemap_uses_the_public_address(monkeypatch, project_root: Path) -> None:
    monkeypatch.setenv("CONTRACTING_HUB_PUBLIC_URL", "https://hub.example.test")
    config = runpy.run_path(str(project_root / "rxconfig.py"))["config"]
    monkeypatch.setattr("reflex_base.config.get_config", lambda: config)

    [link] = generate_links_for_sitemap([SimpleNamespace(route="browse", context={})], "preserve")

    assert link["loc"] == "https://hub.example.test/browse"
