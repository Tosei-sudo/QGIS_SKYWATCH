"""The classification a test's records are of (分類の必須化, 2026-12-24: a record is of a class of the classification)."""
from dataclasses import replace

from mikage.core.obs.model import ObservationVocabulary, default_taxonomy
from mikage.core.obs.taxonomy import with_ids, with_kinds


def vocabulary_with(*kinds: str) -> ObservationVocabulary:
    """The configured words with these classes added to the classes offered at first (船舶, 航空機…)."""
    return ObservationVocabulary(taxonomy=with_kinds(default_taxonomy(), kinds))


def offer(book, *kinds: str) -> None:
    """These classes added to the ones a book offers (the settings file's, before a classification is kept)."""
    book.vocabulary = replace(book.vocabulary, taxonomy=with_kinds(book.vocabulary.taxonomy, kinds))
    book._taxonomy = with_ids(with_kinds(book.kept_taxonomy(), kinds))
