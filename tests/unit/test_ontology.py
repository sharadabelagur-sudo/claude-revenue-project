"""Unit tests for the ontology loader (spec 09 FR-3)."""

import pytest

from ontology.seed import ontology_seed
from src.utils import ontology
from src.utils.ontology import (
    META_LABELS,
    OntologyError,
    load_ontology_context,
    load_ontology_schema,
)

EXPECTED_ENUMS = {
    ("Deal", "status"): ("Open", "Won", "Lost"),
    ("Employee", "employment_status"): ("Active", "Bench", "Exited"),
    ("DeliveryIssue", "severity"): ("Low", "Medium", "High", "Critical"),
    ("Project", "health_status"): ("Green", "Amber", "Red"),
}
EXPECTED_REL_ENUMS = {
    ("Deal", "PASSED_THROUGH", "PipelineStage", "exit_outcome"): ("Advanced", "Lost", "Stalled"),
    ("Employee", "HAS_SKILL", "Skill", "proficiency"): ("Beginner", "Intermediate", "Expert"),
}


def test_schema_has_all_data_labels_and_triples() -> None:
    schema = load_ontology_schema()
    assert len(schema.labels) == 17
    assert not META_LABELS & set(schema.labels)
    assert len(schema.relationships) == len(ontology_seed.RELATIONSHIP_TYPES) == 32
    assert schema.labels["Deal"].key == "deal_id"
    assert schema.labels["Deal"].properties["deal_id"].required
    # The same verb from two source classes stays two triples.
    assert schema.relationship("Deal", "USES_TECHNOLOGY", "Technology") is not None
    assert schema.relationship("Project", "USES_TECHNOLOGY", "Technology") is not None
    assert schema.relationship("Account", "TARGETS_ACCOUNT", "Deal") is None


def test_enum_table_matches_spec() -> None:
    schema = load_ontology_schema()
    enums = {(label, p.name): p.enum_values for label, spec in schema.labels.items()
             for p in spec.properties.values() if p.enum_values}
    assert enums == EXPECTED_ENUMS
    rel_enums = {(*key, p.name): p.enum_values for key, rel in schema.relationships.items()
                 for p in rel.properties.values() if p.enum_values}
    assert rel_enums == EXPECTED_REL_ENUMS


def test_open_lists_are_not_enums() -> None:
    labels = load_ontology_schema().labels
    for label, name in [("Account", "tier"), ("Deal", "deal_type"), ("Project", "status"),
                        ("DeliveryIssue", "issue_type")]:
        assert labels[label].properties[name].enum_values is None


def test_seed_validation_still_passes_and_checks_enums() -> None:
    ontology_seed.validate_ontology()
    assert ontology_seed._enum_errors("x", {"data_type": "INTEGER", "enum_values": ["1"]})
    assert ontology_seed._enum_errors("x", {"data_type": "STRING", "enum_values": [""]})
    assert ontology_seed._enum_errors("x", {"data_type": "STRING", "enum_values": []})
    assert not ontology_seed._enum_errors("x", {"data_type": "STRING", "enum_values": None})


def test_prompt_appendix_is_deterministic_and_complete() -> None:
    schema = load_ontology_schema()
    text = schema.prompt_appendix()
    assert text == schema.prompt_appendix()
    assert "- Deal key=deal_id required=[deal_id,name,status,deal_value,created_date]" in text
    assert "status:[Open,Won,Lost]" in text
    assert "(Deal)-[:PASSED_THROUGH]->(PipelineStage) props=[entered_date*,exited_date,exit_outcome,days_in_stage]" \
        in text
    assert "NodeClass" not in text


def test_context_is_the_markdown_file() -> None:
    assert load_ontology_context() == ontology.ONTOLOGY_CONTEXT_PATH.read_text(encoding="utf-8")
    assert "Knowledge Graph Ontology" in load_ontology_context()


def test_missing_context_file_raises(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(ontology, "ONTOLOGY_CONTEXT_PATH", tmp_path / "missing.md")
    load_ontology_context.cache_clear()
    try:
        with pytest.raises(OntologyError):
            load_ontology_context()
    finally:
        monkeypatch.undo()
        load_ontology_context.cache_clear()
