import re
import unicodedata

from ..contracts import Rejected, words
from .contracts import Token

_WORD = re.compile(r"[^\W_]+(?:[\u0300-\u036f]+|[-’'./][^\W_]+)*", re.UNICODE)


def fold(value):
    return unicodedata.normalize('NFKC', value).casefold()


def lex(text):
    return tuple(Token(fold(match.group()), match.start(), match.end())
                 for match in _WORD.finditer(text))


def site_tokens(text):
    return tuple(site_token.text for site_token in lex(text))


def site_span(tokens, original, selected, replacement):
    left, right = tokens[0].start, tokens[-1].end
    return {'span': [left, right], 'before': original[left:right],
            'after': ' '.join(replacement), 'rule': selected}


def dictionary(site_rules):
    entries = site_rules.get('public_access_need_aliases', {})
    if not isinstance(entries, dict) or len(entries) > 1000:
        raise Rejected('invalid-dictionary', 'aliases must be a bounded map')
    site_cleaned_aliases = {}
    for source, site_target in entries.items():
        if not isinstance(site_target, str) or len(source) > 120 or len(site_target) > 120:
            raise Rejected('invalid-dictionary', 'each alias and expansion must be short text')
        original, replacement = site_tokens(source), site_tokens(site_target)
        if not original or not replacement or (original in site_cleaned_aliases and site_cleaned_aliases[original] != replacement):
            raise Rejected('invalid-dictionary', 'normalized alias keys must be nonempty and unambiguous')
        if any(any(ch.isdigit() for ch in word) for word in original) and not set(original) <= set(replacement):
            raise Rejected('protected-model-code', 'numeric identifiers must be preserved by alias expansion')
        site_cleaned_aliases[original] = replacement
    return site_cleaned_aliases


def expand(text, site_dictionary):
    tokens = lex(text)
    site_terms = tuple(site_token.text for site_token in tokens)
    site_maximum_terms = max(map(len, site_dictionary), default=0)
    site_result, site_changes = [], []
    offset = 0
    while offset < len(tokens):
        for site_width in range(min(site_maximum_terms, len(tokens) - offset), 0, -1):
            phrase = site_terms[offset:offset + site_width]
            if phrase in site_dictionary:
                expansion = site_dictionary[phrase]
                site_result.extend(expansion)
                site_changes.append(site_span(tokens[offset:offset + site_width], text, 'published-alias', expansion))
                offset += site_width
                break
        else:
            site_result.append(site_terms[offset])
            offset += 1
    return tuple(site_result), site_changes


def exact_limits(text, site_terms, markers):
    tokens = lex(text)
    query_model = {site_token.text for site_token in tokens if any(char.isdigit() for char in site_token.text)}
    if not query_model <= set(site_terms):
        raise Rejected('model-not-preserved', 'query rewriting lost a model identifier')
    groups = {fold(value) for value in markers}
    if groups and len(query_model & groups) > 1:
        raise Rejected('ambiguous-model', 'choose a single requested model')
    return query_model


from .contracts import AREA


def apply(site_draft, public_access_need, site_rules):
    marker = re.compile(r'(?<!\S)' + re.escape(AREA) + r':(?:"([^"]+)"|([^\s"]+))', re.I)
    site_matches_in_scope = list(marker.finditer(site_draft.text))
    areas = {fold(match[1] or match[2]).strip() for match in site_matches_in_scope}
    if len(areas) > 1 or (AREA in public_access_need.options and areas - {site_draft.site_area}):
        raise Rejected('conflicting-area', f'{AREA} values disagree')
    blanked = list(site_draft.text)
    for match in site_matches_in_scope:
        blanked[match.start():match.end()] = ' ' * len(match.group())
    if areas:
        site_draft.site_area = areas.pop()
    site_draft.site_terms, site_draft.site_changes = expand(''.join(blanked), dictionary(site_rules))
    leftovers = AREA + ':'
    if re.search(r'(?<!\S)' + re.escape(leftovers), ''.join(blanked), re.I):
        raise Rejected('invalid-facet', f'{AREA} requires a value')
    predicates = public_access_need.options.get('public_access_need_additional_terms', [])
    for word in words(predicates, 'public_access_need_additional_terms'):
        added = site_tokens(word)
        if len(added) != 1:
            raise Rejected('compound-include-term', 'each include_terms item must name one term')
        site_draft.site_terms += added
