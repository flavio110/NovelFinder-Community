from __future__ import annotations

from pathlib import Path

from lxml import etree


def parse_untrusted_xml(path: str | Path) -> etree._ElementTree:
    """Parse local XML without loading external resources or resolving entities.

    JUnit reports and producer receipts cross file boundaries, so DTDs are
    rejected even when parsing itself completed successfully.
    """
    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
        recover=False,
    )
    tree = etree.parse(str(path), parser=parser)
    if tree.docinfo.doctype:
        raise ValueError("DOCTYPE declarations are not accepted")
    return tree
