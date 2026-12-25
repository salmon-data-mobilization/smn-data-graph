"""The closed list of meanings and the shared vocabularies, and the test that each term is of the right kind."""

import json
import re
import sys
from pathlib import Path

import pyoxigraph as ox
import tomllib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
try:
    from salmongraph.io import det
except ModuleNotFoundError:  # the library is not installed: use the copy in this repository
    sys.path.insert(0, str(ROOT / 'python' / 'src'))
    from salmongraph.io import det
FACETS = ('property', 'stage', 'level', 'sex', 'adjustment', 'origin', 'scale', 'made_by', 'maturity', 'statistic',
          'length_type', 'fishery', 'year_basis', 'unit')
LISTS = (*FACETS, 'species')
# A compound term must not hide these. A statistic other than the total is a limit: a peak count is not all the fish.
LIMITS = ('sex', 'adjustment', 'origin', 'maturity', 'fishery', 'statistic')
SMN, GCDFO = 'https://w3id.org/smn/', 'https://w3id.org/gcdfo/salmon#'
RDFS, SKOS, OWL = ('http://www.w3.org/2000/01/rdf-schema#', 'http://www.w3.org/2004/02/skos/core#',
                   'http://www.w3.org/2002/07/owl#')
RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type'
IADOPT = 'https://w3id.org/iadopt/ont/'
IAO_DEFINITION = 'http://purl.obolibrary.org/obo/IAO_0000115'
SNAPSHOTS = ROOT / 'competency' / 'snapshots'
FORM_ONLY = {'species': r'http://purl\.obolibrary\.org/obo/NCBITaxon_[0-9]+',
             'unit': r'http://qudt\.org/vocab/unit/[A-Za-z0-9_-]+'}
UNDER = f'<{RDFS}subClassOf>+'
# One test for each kind of cell. {t} is the term. An ASK query must answer true.
KIND = {
    'characteristic': f'<{{t}}> {UNDER} <{SMN}Characteristic> . '
    f'FILTER NOT EXISTS {{{{ <{{t}}> {UNDER} <{SMN}SalmonLifeStage> }}}}',
    'length_type': f'<{{t}}> {UNDER} <{SMN}FishLength> . <{{t}}> {UNDER} <{SMN}Characteristic>',
    'measure': f'<{{t}}> {UNDER} <{SMN}ObservedRateOrAbundance>',
    'entity': f'<{{t}}> <{RDFS}subClassOf>* <{SMN}Entity>',
    'stage': f'<{{t}}> <{SKOS}inScheme> <{SMN}MeasurementContextScheme> . '
    f'FILTER NOT EXISTS {{{{ <{{t}}> <{SKOS}broader>* <{GCDFO}AbundanceDataType> }}}}',
    'scale': f'<{{t}}> <{SKOS}broader> <{GCDFO}AbundanceDataType>',
    'origin': f'<{{t}}> <{SKOS}inScheme> <{SMN}SalmonOriginScheme>',
    'year_basis': f'<{{t}}> <{SKOS}inScheme> <{SMN}YearBasisScheme>',
    'statistic': f'<{{t}}> <{RDF_TYPE}> <{IADOPT}StatisticalModifier>',
}
NOT_TESTED = (
    'The addresses of species (NCBITaxon) and units (QUDT) are not in the vocabulary files: only their form was tested.'
)


class Fault(ValueError):
    """A fault that this program found. Only its message is printed: the message of any other error can quote a cell."""


def require(condition, message):
    """Stop with a clear message. Every fault of this program is a Fault (a ValueError), so one handler prints them."""
    if not condition:
        raise Fault(message)


def check_keys(data, allowed, where, needed=()):
    """Refuse a key that the program does not know: a misspelled key must never pass as 'not given'."""
    require(isinstance(data, dict), f'{where}: expected a table')
    for key in sorted(data.keys() - set(allowed)):
        raise Fault(f"{where}: unknown key '{key}'")
    for key in needed:
        require(key in data, f"{where}: the key '{key}' is missing")


def read_toml(file, name):
    """Parse one TOML file. A parser message can show a line of the file, so only the place is given."""
    try:
        return tomllib.loads(Path(file).read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError:
        raise Fault(f'{name}: the file is not valid TOML') from None
    except UnicodeDecodeError:
        raise Fault(f'{name}: the file is not UTF-8 text') from None


def text(value, where):
    """A nonblank string of one line or more; blank text would read as 'not given' without a word."""
    require(isinstance(value, str) and value.strip(), f'{where}: expected text that is not blank')
    require('\0' not in value, f'{where}: the text has a NUL character')  # no path can have one
    return value


def texts(value):
    """True for a list of one text or more, none of them blank. Only a text can be looked up in a closed list."""
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)


sha256_bytes = det.sha256_bytes


def load_meanings():
    """Read the closed list and check its form. The list is part of the program, so a workspace cannot change it."""
    data = (HERE / 'meanings.toml').read_bytes()
    m = tomllib.loads(data.decode('utf-8'))
    tables = {*LISTS, 'applies', 'measure', 'factor'}
    check_keys(m, tables, 'meanings.toml', tables)
    for facet in LISTS:
        for value, entry in m[facet].items():
            where = f'meanings.toml: {facet}.{value}'
            require(re.fullmatch('[a-z][a-z0-9_]*', value), f'{where}: a value is a lower-case word')
            check_keys(entry, {'label', 'term', 'all', 'fit'}, where, {'label'})
            text(entry['label'], where)
            require(('term' in entry) == ('fit' in entry), f'{where}: term and fit go together')
            require(entry.get('fit', 'same') in ('same', 'wider'), f'{where}: fit is "same" or "wider"')
            require(entry.get('all', True) is True, f'{where}: all is true or absent')
    for prop, facets in m['applies'].items():
        where = f'meanings.toml: applies.{prop}'
        require(prop in m['property'], f'{where}: not a property of the list')
        require(isinstance(facets, list) and {'stage', 'level', 'unit'} <= set(facets) <= set(FACETS[1:]),
                f'{where}: expected facets of the list, with stage, level and unit')
    require(m['applies'].keys() == m['property'].keys(), 'meanings.toml: applies needs one entry for each property')
    for n, measure in enumerate(m['measure']):
        where = f'meanings.toml: measure {n + 1}'
        needed = {'property', 'stage', 'characteristic', 'term', 'entity', 'says'}
        check_keys(measure, needed, where, needed)
        require(measure['property'] in m['property'] and measure['stage'] in m['stage'],
                f'{where}: unknown property or stage')
        for facet, value in measure['says'].items():
            require(facet in FACETS and value in m[facet], f'{where}: says.{facet} is not a value of the list')
    for pair, factor in m['factor'].items():
        units = pair.split(' to ')
        require(len(units) == 2 and set(units) <= m['unit'].keys() and re.fullmatch(r'[0-9]+(\.[0-9]+)?', str(factor)),
                f'meanings.toml: factor "{pair}": expected "UNIT to UNIT" with a decimal number as text')
    m['sha256'] = sha256_bytes(data)
    return m


class Vocabulary:
    """The smn and gcdfo files of one stated commit each. `sources` records which files, for build.json.

    `mode` is kept so that the reading sheet can give the command that repeats the build.
    """

    def __init__(self, mode):
        self.mode, self.store, self.sources = mode, ox.Store(), []
        for source, address, commit, data in self._main() if mode == 'main' else self._snapshot():
            self.store.load(data, format=ox.RdfFormat.TURTLE)
            self.sources.append(dict(source=source, address=address, commit=commit, sha256=sha256_bytes(data)))
        self.sources.sort(key=lambda s: s['source'])

    @staticmethod
    def _snapshot():
        """The pinned files in the repository. No network: tests and CI use this."""
        pins = json.loads((SNAPSHOTS / 'class-hierarchy.json').read_text(encoding='utf-8'))
        for pin in pins:
            data = (SNAPSHOTS / pin['commit'] / f'{pin["source"]}.ttl').read_bytes()
            require(sha256_bytes(data) == pin['sha256'],
                    f'vocabulary snapshot {pin["source"]}: the file is not the pinned one')
            repository = pin['repository'].replace('https://github.com/', 'https://raw.githubusercontent.com/')
            yield pin['source'], f'{repository}/{pin["commit"]}/{pin["file"]}', pin['commit'], data

    @staticmethod
    def _main():
        """The present commit of `main`. If the network fails, the build stops.

        An old file must not pass as the present one.
        """
        try:
            from pipelines.corpuslib import VocabIndex

            index = VocabIndex()
        except (SystemExit, Exception) as error:
            raise Fault(f'the vocabularies of main could not be read ({type(error).__name__}); '
                        'try again, or use --vocabulary snapshot') from None
        for source, entry in index.sources.items():
            commit = entry['url'].split('/')[5]
            yield source, entry['url'], commit, index.paths[source].read_bytes()

    def ask(self, pattern):
        return bool(self.store.query(f'ASK {{ {pattern} }}'))

    def facts(self, term):
        """Address, label and definition of a term: the part of the vocabulary that a record digest depends on.

        A concept has its definition under skos:definition and a class under IAO_0000115. All values are kept, so
        that a change of any of them changes the digest.
        """
        found = {}
        for key, predicates in (('label', (f'{SKOS}prefLabel', f'{RDFS}label')),
                                ('definition', (f'{SKOS}definition', IAO_DEFINITION))):
            values = {q.object.value for p in predicates
                      for q in self.store.quads_for_pattern(ox.NamedNode(term), ox.NamedNode(p), None, None)}
            found[key] = ' | '.join(sorted(values))
        return dict(address=term, **found)

    def term_type(self, term):
        """The SDP name of the kind of a term. A class of an outside vocabulary (a taxon) is an OWL class."""
        return 'skos_concept' if self.ask(f'<{term}> <{RDF_TYPE}> <{SKOS}Concept>') else 'owl_class'


def cells(meanings):
    """Every term of the closed list with the kind of cell that holds it: (kind, where, address)."""
    for facet in LISTS:
        for value, entry in meanings[facet].items():
            if 'term' in entry:
                yield facet, f'{facet}.{value}', entry['term']
    for n, measure in enumerate(meanings['measure']):
        for cell in ('characteristic', 'entity'):
            yield cell, f'measure {n + 1}: {cell}', measure[cell]
        yield 'measure', f'measure {n + 1}: term', measure['term']


def check_terms(meanings, vocabulary):
    """Test every term of the list, also unused ones.

    A term of the wrong kind in the list is a fault waiting for a question.
    """
    faults = []
    for kind, where, term in cells(meanings):
        if kind in FORM_ONLY:
            if not re.fullmatch(FORM_ONLY[kind], term):
                faults.append(f'meanings.toml: {where}: the address does not have the form of its vocabulary')
            continue
        v, t = vocabulary, f'<{term}>'
        top = f'{{ {t} <{SKOS}topConceptOf> ?s }} UNION {{ ?s <{SKOS}hasTopConcept> {t} }}'
        if not re.fullmatch(r'https?://[^\s<>"{}|\\^`]+', term) or not v.ask(f'{t} ?p ?o'):
            faults.append(f'meanings.toml: {where}: the term is not in the vocabulary files')
        elif v.ask(f'{t} <{OWL}deprecated> true'):
            faults.append(f'meanings.toml: {where}: the term is deprecated')
        elif v.ask(f'{t} <{RDF_TYPE}> <{SKOS}ConceptScheme>') or (kind != 'statistic' and v.ask(top)):
            faults.append(f'meanings.toml: {where}: the term is a scheme or the top concept of a scheme')
        elif not v.ask(KIND[kind].format(t=term)):
            faults.append(f'meanings.toml: {where}: the term is not of the kind that a {kind} cell needs')
    require(not faults, '\n'.join(faults))


def factor(meanings, printed, wanted):
    """The exact factor from the printed unit to the wanted unit, as text, or None.

    An unlisted pair is never factor 1.
    """
    return '1' if printed == wanted else meanings['factor'].get(f'{printed} to {wanted}')
