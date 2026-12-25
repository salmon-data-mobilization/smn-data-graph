"""Question packages: one question in, one Salmon Data Package or a refusal out. Local use only.

    python -m question_package check WORKSPACE [QUESTION] --trusted-holds-sha256 DIGEST
    python -m question_package build WORKSPACE QUESTION NEW_PACKAGE --trusted-holds-sha256 DIGEST

Both take --vocabulary main (the default) or --vocabulary snapshot.

Exit 0: done, or refused as the question expects (`none`). Exit 1: a fault, printed on standard error. Exit 2:
refused (`build` only).
A refusal installs nothing.
"""

import argparse
import signal
import sys
import traceback
from pathlib import Path

from question_package import choose, package, workspace
from question_package.terms import Fault, require


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """A wrong command line is a fault (exit 1). Exit 2 means only that a question is refused."""
        raise Fault(f'{message}. The commands are in the head of question_package/__main__.py')


def arguments(argv):
    parser = Parser(prog='python -m question_package', description='Build one traced package for one question.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('check', 'build'):
        command = commands.add_parser(name)
        command.add_argument('workspace')
        if name == 'check':
            command.add_argument('question', nargs='?')
        else:
            command.add_argument('question')
            command.add_argument('new_package')
        command.add_argument('--trusted-holds-sha256', required=True, metavar='DIGEST',
                             help='SHA-256 of holds.toml, from a record outside the workspace')
        command.add_argument('--vocabulary', choices=('main', 'snapshot'), default='main')
    return parser.parse_args(argv)


def checked(args):
    """Load the workspace and stop with every fault, one line for each."""
    ws = workspace.load(args.workspace, args.trusted_holds_sha256, args.vocabulary)
    if not ws.faults:
        choose.examine(ws)
    require(not ws.faults, '\n'.join(ws.faults))
    require(args.question is None or args.question in ws.questions, 'the workspace has no question with this id')
    return ws


def refusal(result):
    """Say why each need without a row has none. Only record text and counts are printed, never a cell."""
    for name in result['refused']:
        print(f'refused: no record answers the need {name}')
    for line in choose.verdict_lines(result):
        print(line)
    return 0 if 'none' in result['question']['expect'] else 2


def run(argv):
    """Do one command and give its exit code. Faults leave as exceptions, so that `main` prints them in one place."""
    args = arguments(argv)
    ws = checked(args)
    if args.command == 'check':
        print(f'checked: {workspace.counts(ws)}')
        if args.question:
            result = choose.select(ws, ws.questions[args.question])
            for line in (*choose.verdict_lines(result), *choose.review_lines(ws, result)):
                print(line)
        return 0
    result = choose.select(ws, ws.questions[args.question])
    if result['refused']:
        return refusal(result)
    choose.check_expectations(ws, result)
    rows = package.build(ws, result, args.new_package)
    print('built: ' + ', '.join(f'{n} rows in {name}' for name, n in rows.items()))
    return 0


def complain(message):
    """Print each line of a fault on standard error, with the name of the program."""
    for line in message.split('\n'):
        print(f'question package: {line}', file=sys.stderr)
    return 1


def main(argv=None):
    """Run a command and return 0 (done), 1 (fault) or 2 (refused). No fault leaves as an exception.

    Only the text of a Fault is printed. The message of any other error can quote a cell of a closed table,
    so it is reduced to its class and place.
    """
    try:
        return run(argv)
    except Fault as error:
        return complain(str(error))
    except OSError as error:
        name = Path(error.filename).name if isinstance(error.filename, str) else 'a file'
        return complain(f'{name}: cannot be read or written ({type(error).__name__})')
    except Exception as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        return complain(f'unexpected {type(error).__name__} at {frame.name}, line {frame.lineno}')


if __name__ == '__main__':
    # A time limit ends a job with SIGTERM. As an exit, it lets a build remove its temporary folder beside the target.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    sys.exit(main())
