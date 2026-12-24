import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url

from app import provision_stage_judge


@pytest.mark.parametrize(
    "url",
    [
        "mysql+pymysql://operator:secret@localhost:3306/hidden_scroll_stage_existing",
        "mysql+pymysql://operator:secret@127.0.0.1:3307/hidden_scroll_stage_existing",
        "mysql+pymysql://operator:secret@127.0.0.1:3306/hidden_scroll",
        "sqlite:///./hidden_scroll_stage_existing.db",
    ],
)
def test_stage_target_guard_rejects_incorrect_urls(url):
    with pytest.raises(provision_stage_judge.UnsafeStageTargetError):
        provision_stage_judge._validate_stage_url(make_url(url))


@pytest.mark.parametrize(
    "engine_url",
    [
        "mysql+pymysql://operator:secret@localhost:3306/hidden_scroll_stage_existing",
        "mysql+pymysql://operator:secret@127.0.0.1:3307/hidden_scroll_stage_existing",
        "mysql+pymysql://operator:secret@127.0.0.1:3306/hidden_scroll",
    ],
)
def test_main_does_not_invoke_provisioner_for_mismatched_engine(
    monkeypatch, capsys, engine_url
):
    monkeypatch.setattr(
        provision_stage_judge,
        "dotenv_values",
        lambda _path: {
            "DATABASE_URL": "mysql+pymysql://operator:secret@localhost:3306/other_db"
        },
    )
    provision_called = False

    def load_module(module_name):
        nonlocal provision_called
        if module_name == "app.database":
            return SimpleNamespace(engine=SimpleNamespace(url=make_url(engine_url)))
        if module_name == "app.provision_judge":
            provision_called = True
            return SimpleNamespace(main=lambda: 0)
        raise AssertionError("Unexpected application import")

    monkeypatch.setattr(provision_stage_judge, "_load_application_module", load_module)

    assert provision_stage_judge.main() == 1
    assert provision_called is False
    assert "Refusing to provision" in capsys.readouterr().err


def test_import_does_not_load_or_invoke_provisioning_module():
    source_path = Path(provision_stage_judge.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    top_level_application_imports = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and node.module
        and node.module.startswith("app.")
    ]
    top_level_calls = [
        node
        for node in tree.body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
    ]
    main_guard = [
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    ]

    assert top_level_application_imports == []
    assert top_level_calls == []
    assert main_guard
