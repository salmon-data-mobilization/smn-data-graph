"""Wrap a *trusted, pre-reviewed* command. Never forward subprocess output.

This is a log boundary, not a sandbox for hostile code. In particular, never
run a predicate on one private cell: even its exit status would be a leak.
"""
import argparse
import ast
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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--logs', type=Path, required=True); p.add_argument('--cwd', type=Path)
    p.add_argument('--reviewed-code',type=Path,action='append',default=[])
    p.add_argument('command', nargs=argparse.REMAINDER)
    args = p.parse_args()
    cmd = args.command[1:] if args.command[:1]==['--'] else args.command
    try:
        result = run(args.logs, cmd, args.cwd,args.reviewed_code)
    except Exception as error:
        result = dict(exit=1, exception=type(error).__name__, frames=frames(error))
    print(json.dumps(result))
    return int(result['exit'] != 0)


if __name__ == '__main__':
    sys.exit(main())