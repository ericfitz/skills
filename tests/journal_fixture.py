"""A crafted SQLite rollback journal, for the tests of the checks made before a database is opened."""

import struct

JOURNAL_MAGIC = bytes.fromhex("d9d505f920a163d7")


def plant_journal(database, victim):
    """A hot journal for ``database`` with no page records that names ``victim`` as its super-journal."""
    page = 4096
    name = str(victim).encode()
    pages = database.stat().st_size // page if database.exists() else 1
    header = JOURNAL_MAGIC + struct.pack(">IIIII", 0, 0x1234, pages, 512, page)
    record = struct.pack(">I", 0x40000000 // page + 1) + name + struct.pack(">II", len(name), sum(name)) + JOURNAL_MAGIC
    database.with_name(database.name + "-journal").write_bytes(header.ljust(512, b"\0") + record)
