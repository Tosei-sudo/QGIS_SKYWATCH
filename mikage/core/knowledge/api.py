"""ナレッジ as the rest of MIKAGE uses it (docs/features/knowledge.md 「核」): the page's addresses and QGIS's windows."""
from __future__ import annotations

from .classes import CLASS, Classes, MEMBER
from .desk import FILE_MAX, HEADS, is_rule, KnowledgeDesk, KnowledgeError
from .find import ABOVE, BOTH, fitting, ITS_CLASS, ITS_MEMBER, rules, uncovered
from .markdown import ARTICLE, blocks_of, escaped, FIGURE, figures_of, html_of, plain, with_example
from .records import of_record, place_of, sensor_of, span_of
from .tables import KnowledgeSettings
from .words import citation, cited, DRAFT, KINDS, PUBLISHED, RETURNED, WAITING

__all__ = ["ABOVE", "ARTICLE", "BOTH", "CLASS", "Classes", "DRAFT", "FIGURE", "FILE_MAX", "HEADS", "ITS_CLASS", "ITS_MEMBER", "KINDS", "KnowledgeDesk", "KnowledgeError",
           "KnowledgeSettings", "MEMBER", "PUBLISHED", "RETURNED", "WAITING", "blocks_of",
           "citation", "cited", "escaped", "figures_of", "fitting", "html_of", "is_rule", "of_record", "place_of", "plain",
           "rules", "sensor_of", "span_of", "uncovered", "with_example"]
