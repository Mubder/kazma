"""A document indexed into a Knowledge library asks the library's admission.

Pages and crawls were refused once a space's Knowledge libraries held its
share; a document published from Documents checked only the documents'
own blob quota and the library's tenant, so a space at its limit kept
adding passages. Now new document text is admitted by the same rule
(``KnowledgeStore.admit_new_text``), while a replay of the version held,
an unindex and the put-back of a failed publication are never refused.
"""

from __future__ import annotations

import pytest
from kazma_core.documents.models import BlockType, DocumentBlock, DocumentPage
from kazma_core.spaces import scope, space_limits
from kazma_core.stores.knowledge import KnowledgeSpaceFull

from tests.test_document_knowledge_phase6 import _ir, _setup, _version


@pytest.fixture()
def at_share(tmp_path, monkeypatch):
    """Documents and a library in space ``tenant-a``, Spaces enforced, the
    space's Knowledge limit settable."""
    repository, store, index, adapter, document = _setup(tmp_path)
    limit = [10**9]
    monkeypatch.setattr(scope, "spaces_enforced", lambda: True)
    monkeypatch.setattr(space_limits, "knowledge_bytes", lambda space, default: limit[0])
    yield repository, store, adapter, document, limit
    store.close()


def _document_ir(repository, document, text: str, tag: str):
    version, digest = _version(repository, document, tag)
    return _ir(document.id, version.id, digest,
               [DocumentPage(1, (DocumentBlock(f"b-{tag}", BlockType.TEXT, text),))])


def _index(adapter, ir):
    return adapter.index_document_ir(ir, tenant_id="tenant-a", actor_id="owner", library_id="docs")


def test_a_new_document_is_refused_once_the_space_holds_its_share(at_share):
    repository, store, adapter, document, limit = at_share
    first = _document_ir(repository, document, "rotating credentials safely", "v1")
    assert _index(adapter, first).ok
    held = store.count_chunks("docs")
    limit[0] = store.space_used_bytes("tenant-a")  # the space is at its share now

    other = repository.create_document(tenant_id="tenant-a", owner_id="owner", title="Arabic runbook")
    arabic = _document_ir(repository, other, "تدوير بيانات الاعتماد بأمان", "v-ar")
    refused = _index(adapter, arabic)
    assert refused.ok is False and refused.code == "knowledge_storage_full"
    assert store.count_chunks("docs") == held  # nothing written
    with pytest.raises(KnowledgeSpaceFull):
        store.admit_new_text("tenant-a")

    # A replay of the version held adds nothing and is never refused.
    replay = _index(adapter, first)
    assert replay.ok and replay.data.published is False
    # Taking a document out is never refused either.
    assert adapter.unindex_document(tenant_id="tenant-a", actor_id="owner", library_id="docs",
                                    document_id=document.id).ok

    # The control: with room in the space, the same document goes in.
    limit[0] = 10**9
    assert _index(adapter, arabic).ok


def test_putting_back_the_replaced_version_is_never_refused(at_share):
    """The publication that restores what a failed one replaced adds
    nothing; it is published at capacity (``admit=False``)."""
    _repository, store, _adapter, _document, limit = at_share
    import hashlib

    chunks = [{"id": "kept-0", "library_id": "docs", "source_url": "document://d1/v1",
               "document_id": "d1", "version_id": "v1", "chunk_index": 0, "content": "kept text",
               "content_hash": hashlib.sha256(b"kept text").hexdigest()}]
    limit[0] = 0  # at its share whatever it holds
    with pytest.raises(KnowledgeSpaceFull):
        store.publish_document_version(tenant_id="tenant-a", library_id="docs", document_id="d1",
                                       version_id="v1", source_sha256="a" * 64, chunks=chunks)
    result = store.publish_document_version(tenant_id="tenant-a", library_id="docs", document_id="d1",
                                            version_id="v1", source_sha256="a" * 64, chunks=chunks,
                                            admit=False)
    assert result["published"] is True


def test_a_second_document_at_the_limit_is_refused_by_what_is_committed(at_share):
    """The space's use is read in the transaction that would publish, from
    what is committed then: the first document filling the share is seen
    by the next at once (a measure kept for a minute admitted a second
    document past a full limit)."""
    repository, store, adapter, document, limit = at_share
    text = "signed contract"
    limit[0] = len(text.encode())
    assert store.space_used_bytes("tenant-a") == 0  # measured before the first publication
    assert _index(adapter, _document_ir(repository, document, text, "a1")).ok
    assert store.space_used_bytes("tenant-a") == limit[0]
    held = store.count_chunks("docs")

    another = repository.create_document(tenant_id="tenant-a", owner_id="owner", title="Second")
    refused = _index(adapter, _document_ir(repository, another, "بيانات جديدة", "a2"))
    assert refused.ok is False and refused.code == "knowledge_storage_full"
    assert store.count_chunks("docs") == held and store.space_used_bytes("tenant-a") == limit[0]

    # The control: one byte more of share, and the same document goes in.
    limit[0] += 1
    assert _index(adapter, _document_ir(repository, another, "بيانات جديدة", "a3")).ok
