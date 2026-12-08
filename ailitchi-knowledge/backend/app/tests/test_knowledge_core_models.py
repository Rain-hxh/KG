from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.db.base import Base
from app.modules.knowledge.models import (
    Document,
    DocumentIndexRecord,
    DocumentVersion,
    KnowledgeBase,
)


def test_knowledge_core_tables_are_registered() -> None:
    expected_tables = {
        "knowledge_bases",
        "documents",
        "document_versions",
        "document_index_records",
    }

    assert expected_tables <= set(Base.metadata.tables)


def test_knowledge_core_tables_have_tenant_id() -> None:
    for model in [KnowledgeBase, Document, DocumentVersion, DocumentIndexRecord]:
        assert "tenant_id" in model.__table__.columns


def test_knowledge_core_soft_delete_columns_exist() -> None:
    assert "deleted_at" in KnowledgeBase.__table__.columns
    assert "deleted_at" in Document.__table__.columns


def test_knowledge_core_unique_constraints_exist() -> None:
    expected = {
        "knowledge_bases": {"uq_knowledge_bases_tenant_name"},
        "documents": {"uq_documents_tenant_knowledge_title"},
        "document_versions": {"uq_document_versions_document_version_no"},
    }

    for table_name, constraint_names in expected.items():
        table = Base.metadata.tables[table_name]
        actual_names = {
            constraint.name
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert constraint_names <= actual_names


def test_knowledge_core_foreign_keys_exist() -> None:
    expected = {
        "knowledge_bases": {"tenants", "users"},
        "documents": {"tenants", "knowledge_bases", "users", "document_versions"},
        "document_versions": {"tenants", "documents", "knowledge_bases", "users"},
        "document_index_records": {
            "tenants",
            "knowledge_bases",
            "documents",
            "document_versions",
        },
    }

    for table_name, referred_tables in expected.items():
        table = Base.metadata.tables[table_name]
        actual_referred_tables = {
            element.column.table.name
            for constraint in table.constraints
            if isinstance(constraint, ForeignKeyConstraint)
            for element in constraint.elements
        }
        assert referred_tables <= actual_referred_tables


def test_knowledge_core_relationships_are_declared() -> None:
    assert KnowledgeBase.documents.property.mapper.class_ is Document
    assert Document.versions.property.mapper.class_ is DocumentVersion
    assert DocumentVersion.index_records.property.mapper.class_ is DocumentIndexRecord
