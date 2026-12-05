"""Wrap a *trusted, pre-reviewed* command. Never forward subprocess output.

This is a log boundary, not a sandbox for hostile code. In particular, never
run a predicate on one private cell: even its exit status would be a leak.
"""
import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path


def frames(error):
    # Only frames in this reviewed file. Never use source lines or exception text.
    names = {n.name for n in ast.walk(ast.parse(Path(__file__).read_bytes())) if isinstance(n, ast.FunctionDef)}
    return [[Path(__file__).name, line.lineno, line.name] for line in traceback.extract_tb(error.__traceback__)
            if line.filename == __file__ and line.name in names]


def child_frames(path, sources):
    """Match only traceback locations that exist in pre-reviewed Python code.

    Treat the subprocess as trusted; still never return its message, source
    line, dynamically generated filename, or user-controlled exception name.
    """
    import re
    catalog = {}
    for source in sources:
        for node in ast.walk(ast.parse(source.read_bytes())):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
                catalog.setdefault(str(source.resolve()), {})[getattr(node,'name','<module>')] = (
                    getattr(node,'lineno',1),getattr(node,'end_lineno',len(source.read_bytes().splitlines())))
    found=[]; kind=None
    with path.open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            match = re.fullmatch(r'  File "([^"]+)", line (\d+), in (\S+)\n',line)
            if match:
                filename, n, func = match.groups(); bounds=catalog.get(filename,{}).get(func)
                if bounds and bounds[0]<=int(n)<=bounds[1]: found.append([Path(filename).name,int(n),func])
            match=re.match(r'^(AssertionError|FileNotFoundError|ValueError|KeyError|PermissionError|TypeError|CalledProcessError)(?::|\s*$)',line)
            if match: kind=match[1]
    return dict(exception=kind,frames=found) if found and kind else {}


def run(directory, command, cwd=None, sources=()):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:
        raise PermissionError('private log directory required')
    fd, path = tempfile.mkstemp(prefix='run-', suffix='.log', dir=directory)
    result = {'log': Path(path).name}
    with os.fdopen(fd, 'wb') as log:
        try:
            proc = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1'}, check=False)
            result['exit'] = proc.returncode
        except Exception as error:
            log.write(traceback.format_exc().encode())
            result.update(exit=1, exception=type(error).__name__, frames=frames(error))
    if sources and result['exit'] and 'exception' not in result:
        result.update(child_frames(Path(path),sources))
    return result


def reviewed_packet(candidate, reviewed, binding, review_binding):
    """Exact packet, not a per-field wildcard. Caller supplies trusted review.

    Binding covers recipient/use, input pins, comparator and disclosure history.
    No review (including a stale or partial review) means no diagnostic fields.
    Reviewed packets must themselves contain only approved grains and fields.
    """
    required = {'recipient_use','inputs','comparator','prior_reports'}
    if (not reviewed or binding.keys()!=required or not all(binding.values())
            or binding != review_binding or json.dumps(candidate, sort_keys=True)!=json.dumps(reviewed, sort_keys=True)):
        return {}
    return reviewed


def disclosure(review, pin, facts, context):
    """Local operator pins a whole pre-reviewed export and disclosure context.

    Compare exact selected facts locally (no oracle accepting model queries).
    The operator controls all paths and the expected pin, never the requester.
    Use this only inside an already-wrapped job; paths/parse errors stay local.
    """
    data=review.read_bytes()
    if hashlib.sha256(data).hexdigest()!=pin: return {}
    policy=json.loads(data); packet=policy['packet']; kind=policy['kind']
    # No unreviewed metadata, arbitrary names, exception text or parameter IDs.
    if kind=='profile':
        if set(packet)-{'file','series'}: return {}
        if set(packet.get('file',{}))-{'sha256','rows','columns'}: return {}
        if any(set(row)!={'stock','column','first','last','gaps','present'} or row['first']>=row['last'] for row in packet.get('series',[])): return {}
        if packet.get('file') and facts['file'].get('rows',0)<2: return {}
        actual={}
        if 'file' in packet: actual['file']={k:facts['file'].get(k) for k in packet['file']}
        if 'series' in packet: actual['series']=[row for row in packet['series'] if row in facts['series']]
    elif kind=='classify':
        classes={'row missing','row extra','state differs','format differs','number differs'}
        if set(packet)-{'differences','counts'} or set(packet.get('counts',{}))-classes: return {}
        if any(set(row)!={'file','stock','year','age','column','kind'} or row['kind'] not in classes for row in packet.get('differences',[])): return {}
        if any(n<2 for n in packet.get('counts',{}).values()): return {}
        actual={}
        if 'counts' in packet: actual['counts']={k:facts['counts'].get(k) for k in packet['counts']}
        if 'differences' in packet: actual['differences']=[row for row in packet['differences'] if row in facts['differences'] and facts['counts'][row['kind']]>1]
    else: return {}
    return reviewed_packet(actual,packet,context,policy['binding'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--logs', type=Path, required=True); p.add_argument('--cwd', type=Path)
    p.add_argument('--reviewed-code',type=Path,action='append',default=[])
    p.add_argument('--facts',type=Path); p.add_argument('--review',type=Path); p.add_argument('--review-pin'); p.add_argument('--binding',type=Path)
    p.add_argument('--release-manifest',type=Path,action='append',default=[],help='operator-selected complete, verified D1/RC2 manifest')
    p.add_argument('--suite-label',choices=('invented-disclosure','invented-recipe','invented-ledger','repository-suite','sdk-acceptance'))
    p.add_argument('command', nargs=argparse.REMAINDER)
    args = p.parse_args()
    cmd = args.command[1:] if args.command[:1]==['--'] else args.command
    try:
        result = run(args.logs, cmd, args.cwd,args.reviewed_code)
        if result['exit']==0:
            suites={'invented-disclosure':['tests/test_private_tools.py'],'invented-recipe':['tests/test_recipe.py'],
                    'invented-ledger':['tests/test_round_ledger.py'],'repository-suite':['tests']}
            approved=(cmd==[sys.executable,'-m','pytest','-q','-p','no:cacheprovider',*suites.get(args.suite_label,[])])
            if args.suite_label=='sdk-acceptance':
                approved=cmd==[sys.executable,'-m','unittest','discover','-s','tests','-p','sdk_cohort_acceptance.py']
            if args.suite_label and approved: result['test']={args.suite_label:'passed'}
            if args.release_manifest:
                hashes=[]
                for path in args.release_manifest:
                    manifest=json.loads(path.read_bytes())
                    d1={'observations.csv','coverage.csv','reference_checks.csv','pse_comparison.csv'}
                    rc={'observations.parquet','exposures.parquet'}
                    if (path.name!='manifest.json' or not manifest.get('inputs') or not
                        (set(manifest['outputs'])==d1 or rc<=manifest['outputs'].keys())):
                        raise ValueError('not a recognized product manifest')
                    with path.open('rb') as f: hashes.append(hashlib.file_digest(f,'sha256').hexdigest())
                result['sha256']=hashes
        if result['exit']==0 and all((args.facts,args.review,args.review_pin,args.binding)):
            packet=disclosure(args.review,args.review_pin,json.loads(args.facts.read_bytes()),json.loads(args.binding.read_bytes()))
            if packet: result['reviewed']=packet
    except Exception as error:
        result = dict(exit=1, exception=type(error).__name__, frames=frames(error))
    print(json.dumps(result))
    return int(result['exit'] != 0)


if __name__ == '__main__':
    sys.exit(main())