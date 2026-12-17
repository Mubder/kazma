"""Each Knowledge library's text is counted by the database, at every commit.

A space's use was a scan of every chunk of the space, kept for a minute,
so admission read a measure taken before the last publication. Now the
database keeps each library's ``text_bytes`` in the same transaction as
any change to its searchable chunks (triggers: no writer can miss it), and
a space's use is the sum over its libraries -- exact, and cheap enough to
read inside the transaction that publishes.
"""

from __future__ import annotations

import hashlib

import pytest
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores.knowledge import KnowledgeStore

URL = "https://docs.example.test/a"


def _scanned(store: KnowledgeStore) -> dict[str, int]:
    """Each library's text measured the slow way: every searchable chunk."""
    rows = store._get_conn().execute(
        "SELECT l.id, COALESCE(SUM(CASE WHEN c.active = 1 AND c.tombstoned = 0 "
        "THEN LENGTH(CAST(c.content AS BLOB)) END), 0) FROM knowledge_libraries l "
        "LEFT JOIN knowledge_chunks c ON c.library_id = l.id GROUP BY l.id").fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


def _counted(store: KnowledgeStore) -> dict[str, int]:
    rows = store._get_conn().execute("SELECT id, text_bytes FROM knowledge_libraries").fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


def _page(library: str, url: str, texts: list[str]) -> list[dict]:
    return [{"library_id": library, "source_url": url, "chunk_index": i, "content": t,
             "content_hash": hashlib.sha256(t.encode()).hexdigest()} for i, t in enumerate(texts)]


def _document(store: KnowledgeStore, version: str, texts: list[str]) -> None:
    source = f"document://d1/{version}"
    chunks = [{"id": f"d1-{version}-{i}", "library_id": "docs", "source_url": source, "document_id": "d1",
               "version_id": version, "chunk_index": i, "content": t,
               "content_hash": hashlib.sha256(t.encode()).hexdigest()} for i, t in enumerate(texts)]
    store.publish_document_version(tenant_id="default", library_id="docs", document_id="d1",
                                   version_id=version, source_sha256="a" * 64, chunks=chunks)


@pytest.fixture()
def store(tmp_path):
    knowledge = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    yield knowledge
    knowledge.close()


def test_every_writer_keeps_the_count_equal_to_the_chunks(store):
    store.create_library("docs", "Docs")
    store.create_library("other", "Other")
    steps = [
        lambda: store.publish_page("docs", URL, _page("docs", URL, ["alpha text", "نص عربي طويل"])),
        lambda: store.publish_page("docs", URL, _page("docs", URL, ["alpha text replaced"])),
        lambda: store.publish_page("other", URL, _page("other", URL, ["other text"])),
        lambda: store.publish_page("docs", URL + "/b", _page("docs", URL + "/b", ["second page"])),
        lambda: store.retire_page("docs", URL + "/b", keeper=URL),
        lambda: _document(store, "v1", ["first version"]),
        lambda: _document(store, "v2", ["the second version, longer"]),
        lambda: store.unindex_document(tenant_id="default", library_id="docs", document_id="d1"),
        lambda: store.page_gone("docs", URL, 410),
        lambda: store.publish_page("docs", URL, _page("docs", URL, ["back again"])),
        lambda: store.delete_library("docs"),
    ]
    for n, step in enumerate(steps):
        step()
        assert _counted(store) == _scanned(store), f"after step {n}"
    assert _counted(store) == {"other": len(b"other text")}


def test_the_check_tells_a_wrong_count(store):
    """The control: a count that drifted from the chunks is told apart."""
    store.create_library("docs", "Docs")
    store.publish_page("docs", URL, _page("docs", URL, ["alpha text"]))
    store._get_conn().execute("UPDATE knowledge_libraries SET text_bytes = 0")
    assert _counted(store) != _scanned(store)


def test_a_store_from_before_the_count_counts_every_library_once(tmp_path):
    path = str(tmp_path / "knowledge.db")
    first = KnowledgeStore(db_path=path)
    first.create_library("docs", "Docs")
    first.publish_page("docs", URL, _page("docs", URL, ["alpha text", "نص عربي طويل"]))
    conn = first._get_conn()
    for trigger in ("knowledge_text_bytes_insert", "knowledge_text_bytes_delete", "knowledge_text_bytes_update"):
        conn.execute(f"DROP TRIGGER {trigger}")
    conn.execute("UPDATE knowledge_libraries SET text_bytes = 0")
    conn.execute("DELETE FROM knowledge_meta WHERE key = ?", (kb_module._TEXT_BYTES_COUNTED,))
    first.close()

    again = KnowledgeStore(db_path=path)
    try:
        assert _counted(again) == _scanned(again) == {"docs": len("alpha text".encode()) + len("نص عربي طويل".encode())}
        again.publish_page("docs", URL + "/b", _page("docs", URL + "/b", ["more"]))
        assert _counted(again) == _scanned(again)
    finally:
        again.close()


def test_a_space_s_use_is_read_without_the_store_lock_and_never_stale(store):
    store.create_library("docs", "Docs")
    assert store.space_used_bytes("default") == 0
    store.publish_page("docs", URL, _page("docs", URL, ["alpha text"]))
    assert store.space_used_bytes("default") == len(b"alpha text")
    with store._lock:  # another call holding the store lock does not hold it up
        assert store.space_used_bytes("default") == len(b"alpha text")
