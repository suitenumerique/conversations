"""Tests for the run_evals management command helpers."""
# pylint: disable=protected-access

import json
from io import StringIO

from django.core.management.base import CommandError

import pytest

from chat.evals.configs import REGISTRY
from chat.llm_configuration import load_llm_configuration
from chat.management.commands import run_evals
from chat.management.commands.run_evals import Command


def test_dataset_case_names_lists_declared_cases():
    """_dataset_case_names returns the case names declared in the dataset YAML."""
    names = Command._dataset_case_names(REGISTRY["url_hallucination"])

    assert "easy_docs_link" in names


def test_case_filter_selects_only_datasets_containing_the_case():
    """A --case filter without --dataset keeps only datasets that define the case,
    silently skipping the others (instead of aborting on the first mismatch)."""
    case_name = "easy_docs_link"

    matching = [
        config for config in REGISTRY.values() if case_name in Command._dataset_case_names(config)
    ]

    assert [config.name for config in matching] == ["url_hallucination"]


def _configure_models(settings, *hrids, default):
    configs = dict(settings.LLM_CONFIGURATIONS)
    reference = next(iter(configs.values()))
    for hrid in hrids:
        configs.setdefault(hrid, reference)
    settings.LLM_CONFIGURATIONS = configs
    settings.LLM_DEFAULT_MODEL_HRID = default


def test_resolve_tested_model_defaults_to_llm_default_model(settings):
    """Without --model, the tested model is LLM_DEFAULT_MODEL_HRID."""
    _configure_models(settings, "model-a", default="model-a")

    assert Command._resolve_tested_model_hrid(None) == "model-a"


def test_resolve_tested_model_uses_model_flag(settings):
    """--model overrides LLM_DEFAULT_MODEL_HRID."""
    _configure_models(settings, "model-a", "model-b", default="model-a")

    assert Command._resolve_tested_model_hrid("model-b") == "model-b"


def test_resolve_tested_model_rejects_unknown_hrid(settings):
    """--model with an hrid missing from LLM_CONFIGURATIONS is rejected."""
    _configure_models(settings, "model-a", default="model-a")

    with pytest.raises(CommandError, match="Unknown model 'nope'"):
        Command._resolve_tested_model_hrid("nope")


def test_saved_run_records_tested_model(settings, monkeypatch):
    """The saved run's params record the model passed to --model."""
    _configure_models(settings, "model-a", "model-b", default="model-a")
    settings.LLM_EVAL_JUDGE_MODEL_HRID = ""
    captured = {}

    def fake_build_run_record(**kwargs):
        captured.update(kwargs)
        return {"summary": {"overall_pass_rate": 1.0}}

    monkeypatch.setattr(run_evals, "build_run_record", fake_build_run_record)
    monkeypatch.setattr(run_evals, "save_run", lambda record: "run.json")

    command = Command(stdout=StringIO())
    command.model_hrid = "model-b"
    command._save_reports(
        [], {"include_outputs": False, "runs": 1, "case": None, "comment": None}, True
    )

    assert captured["params"]["model_hrid"] == "model-b"
    assert captured["params"]["judge_model_hrid"] == "model-a"


@pytest.mark.parametrize(
    ("tested", "warned"),
    [("model-a", True), ("model-b", False)],
)
def test_judge_warning_when_judge_is_tested_model(settings, monkeypatch, tested, warned):
    """A warning is printed only when the judge model is the tested model."""
    _configure_models(settings, "model-a", "model-b", default="model-a")
    settings.LLM_EVAL_JUDGE_MODEL_HRID = "model-a"
    monkeypatch.setattr(run_evals, "set_default_judge_model", lambda model: None)
    monkeypatch.setattr(run_evals, "prepare_custom_model", lambda configuration: None)

    stderr = StringIO()
    command = Command(stdout=StringIO(), stderr=stderr)
    command.model_hrid = tested
    command._configure_judge(use_llm_judge=True)

    assert ("Judge model == tested model" in stderr.getvalue()) is warned


def _write_eval_config(path, *hrids):
    path.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "hrid": hrid,
                        "model_name": f"{hrid}-name",
                        "human_readable_name": hrid,
                        "provider_name": "eval-provider",
                        "is_active": True,
                        "system_prompt": "You are an eval model.",
                        "tools": [],
                    }
                    for hrid in hrids
                ],
                "providers": [
                    {"hrid": "eval-provider", "base_url": "https://llm.test/v1", "api_key": "k"}
                ],
            }
        )
    )
    return str(path)


def test_register_eval_models_adds_them_to_app_models(settings, tmp_path):
    """Models of the eval config are added next to the app's models."""
    _configure_models(settings, "model-a", default="model-a")
    settings.LLM_EVAL_CONFIGURATION_FILE_PATH = _write_eval_config(
        tmp_path / "evals.json", "eval-model"
    )

    Command(stdout=StringIO(), stderr=StringIO())._register_eval_models()

    assert "model-a" in settings.LLM_CONFIGURATIONS
    assert settings.LLM_CONFIGURATIONS["eval-model"].model_name == "eval-model-name"
    assert Command._resolve_tested_model_hrid("eval-model") == "eval-model"


def test_register_eval_models_rejects_hrid_conflicts(settings, tmp_path):
    """An eval model may not silently replace an app model."""
    _configure_models(settings, "model-a", default="model-a")
    settings.LLM_EVAL_CONFIGURATION_FILE_PATH = _write_eval_config(
        tmp_path / "evals.json", "model-a"
    )

    with pytest.raises(CommandError, match="reuse hrids of the app configuration: model-a"):
        Command(stdout=StringIO(), stderr=StringIO())._register_eval_models()


def test_register_eval_models_warns_when_file_cannot_be_loaded(settings, tmp_path):
    """A missing or invalid eval config only warns: app models still work."""
    _configure_models(settings, "model-a", default="model-a")
    before = dict(settings.LLM_CONFIGURATIONS)
    settings.LLM_EVAL_CONFIGURATION_FILE_PATH = str(tmp_path / "missing.json")
    stderr = StringIO()

    Command(stdout=StringIO(), stderr=stderr)._register_eval_models()

    assert "Eval models from" in stderr.getvalue()
    assert dict(settings.LLM_CONFIGURATIONS) == before


def test_register_eval_models_disabled_with_empty_path(settings):
    """An empty LLM_EVAL_CONFIGURATION_FILE_PATH loads nothing."""
    _configure_models(settings, "model-a", default="model-a")
    before = dict(settings.LLM_CONFIGURATIONS)
    settings.LLM_EVAL_CONFIGURATION_FILE_PATH = ""

    Command(stdout=StringIO(), stderr=StringIO())._register_eval_models()

    assert dict(settings.LLM_CONFIGURATIONS) == before


def test_repo_eval_configuration_is_valid(settings):
    """The committed evals.json parses and doesn't clash with the app models."""
    eval_models = load_llm_configuration(settings.LLM_EVAL_CONFIGURATION_FILE_PATH)

    assert eval_models
    assert not eval_models.keys() & dict(settings.LLM_CONFIGURATIONS).keys()
