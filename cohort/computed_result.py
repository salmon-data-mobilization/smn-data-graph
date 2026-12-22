"""Record one computed result as a local graph statement with its pins. See docs/computed-result.md."""

import argparse
import datetime
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from salmongraph import iri, provenance
from salmongraph.graph import GraphBuilder, L
from salmongraph.io import det

from cohort.slice import read_record, require

KIND = 'computed-result'
STATUSES = ('exploratory',)  # a stronger label needs its own gate before this command may write it
FILES = ('result', 'bundle_contract', 'release_manifest')
CODE = ('bundle_exporter', 'model_runner', 'members')
TEXT = ('statement', 'approved_by')
FIELDS = {'question', 'claim_status', 'approved_on', 'code_commits', *TEXT, *(f'{role}_sha256' for role in FILES)}


def check(record):
    """Refuse a record that lacks a pin, names another claim status or has an unknown field."""
    require(isinstance(record, dict) and record.keys() == FIELDS, f'expected exactly the fields {sorted(FIELDS)}')
    require(isinstance(record['question'], str) and re.fullmatch('[a-z0-9]+(-[a-z0-9]+)*', record['question']),
            'question: expected a lower-case identifier such as some-question')
    require(record['claim_status'] in STATUSES, f'claim_status: only {" or ".join(STATUSES)} can be recorded')
    for key in TEXT:
        require(isinstance(record[key], str) and record[key].strip() and record[key] == record[key].strip(),
                f'{key}: expected non-empty text')
    day = record['approved_on']
    require(isinstance(day, str) and re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}', day), 'approved_on: expected YYYY-MM-DD')
    try:
        datetime.date.fromisoformat(day)
    except ValueError:
        raise ValueError('approved_on: not a calendar date') from None
    for role in FILES:
        pin = record[f'{role}_sha256']
        require(isinstance(pin, str) and re.fullmatch('[0-9a-f]{64}', pin), f'{role}_sha256: expected a SHA-256')
    commits = record['code_commits']
    require(isinstance(commits, dict) and commits.keys() == set(CODE), f'code_commits: expected exactly {sorted(CODE)}')
    for role in CODE:
        require(isinstance(commits[role], str) and re.fullmatch('[0-9a-f]{40}', commits[role]),
                f'code_commits.{role}: expected a 40-character commit')


def build(record, result_file):
    """Return the statement IRI and its quads. The result file must be the one that the record pins."""
    check(record)
    # A device or a pipe has no lasting bytes to pin: /dev/null hashes as an empty file.
    require(Path(result_file).is_file(), 'the result file is missing or is not a regular file')
    require(det.sha256_file(result_file) == record['result_sha256'], 'the result file differs from result_sha256')
    key = det.sha256_bytes(det.json_bytes(record))[:32]
    graph = GraphBuilder()
    g = iri.named_graph(KIND, record['question'], 'provenance')
    statement, run = iri.ident(KIND, 'cohort', key), iri.activity('build', KIND, key)

    def use(role, node):
        # The role belongs to this run's use of the pin. Another statement can use the same pin in another role.
        usage = iri.ident('usage', 'cohort', f'{key}-{role}')
        graph.add(run, 'prov:used', node, g)
        graph.add(run, 'prov:qualifiedUsage', usage, g)
        graph.add(usage, 'prov:entity', node, g)
        graph.add(usage, 'prov:hadRole', iri.code('pin-role', role), g)

    graph.add(statement, 'dcterms:type', iri.code('statement-kind', KIND), g)
    graph.add(statement, 'dcterms:type', iri.code('claim-status', record['claim_status']), g)
    graph.add(statement, 'dcterms:subject', iri.ident('question', 'cohort', record['question']), g)
    graph.add(statement, 'dcterms:description', L(record['statement']), g)
    # The result file is the evidence. The computation used the other pinned files and the code.
    graph.add(statement, 'prov:wasDerivedFrom', f"urn:sha256:{record['result_sha256']}", g)
    graph.add(statement, 'prov:wasGeneratedBy', run, g)
    graph.add(run, 'rdf:type', 'prov:Activity', g)
    for role in FILES[1:]:
        use(role, f"urn:sha256:{record[f'{role}_sha256']}")
    for role in CODE:
        commit = iri.ident('commit', 'git', record['code_commits'][role])
        use(role, commit)
        graph.add(commit, 'dcterms:identifier', L(record['code_commits'][role]), g)
    # The record's claim that a person approved the text. It is not a review decision or a verification.
    # The exact recorded name is the key: two spellings are two nodes, and this command merges no names.
    approver = iri.agent('person', 'name-sha256', det.sha256_bytes(record['approved_by'].encode('utf-8')))
    graph.add(approver, 'rdf:type', 'prov:Person', g)
    graph.add(approver, 'foaf:name', L(record['approved_by']), g)
    approval = provenance.activity_node(
        graph, iri.activity('review', KIND, key), graph=g, label='Approval of the statement text',
        date=record['approved_on'], used=[statement], associated_with=[approver])
    graph.add(approval, 'dcterms:type', iri.code('approval', 'statement-text'), g)
    return statement, graph


def publish(data, output):
    """Write the complete file or nothing. An existing file is never replaced."""
    tmp = Path(tempfile.mkdtemp(dir=output.parent))
    try:
        ready = tmp / output.name
        ready.write_bytes(data)
        os.link(ready, output)  # atomic; fails when the output exists
    finally:
        # Best effort: after the link the file is published, so a cleanup error must not report a failure.
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path, help='JSON record of the statement and its pins')
    parser.add_argument('result_file', type=Path, help='the result file that the record pins')
    parser.add_argument('output', type=Path, help='new N-Quads file; an existing file is never replaced')
    args = parser.parse_args()
    try:
        statement, graph = build(read_record(args.record.read_bytes()), args.result_file)
    except ValueError as error:
        raise SystemExit(f'refused: {error}') from None
    publish(graph.nquads(), args.output)
    # The statement text stays in the file; print only where it went.
    print(json.dumps(dict(statement=statement, quads=len(graph), output=str(args.output)), sort_keys=True))


if __name__ == '__main__':
    main()
