"""Deploy shared Tavily settings and category filters without changing service variables."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

from prepare_verifier import main as prepare_source
from activate_tavily import PROJECT, ENVIRONMENT, SERVICE, ROOT, WORKSPACE, request_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    prepare_source()
    cached = Path(os.environ.get('LOCALAPPDATA', '')) / 'npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe'
    cli = shutil.which('railway.exe') or (str(cached) if cached.is_file() else None)
    if not cli:
        raise SystemExit('Railway CLI missing. Install with npm.cmd install -g @railway/cli')
    if args.check_only:
        print('PASS: settings, usage display, category filters and helper downloads are staged. No live changes made.')
        return
    auth = subprocess.run([cli, 'whoami', '--json'], capture_output=True)
    if auth.returncode:
        raise SystemExit('Railway login required. Run npx.cmd @railway/cli login, then run this script again.')
    before = request_json(ROOT + '/api/radar')
    if before['state'] == 'running':
        raise SystemExit('Wait for the active scan to finish before deploying.')
    target = ['--project', PROJECT, '--environment', ENVIRONMENT, '--service', SERVICE]
    result = subprocess.run([cli, 'up', str(Path(__file__).parent / 'stage/verifier'), '--path-as-root', '--no-gitignore',
                             *target, '--message', 'Add shared Tavily settings, usage and clickable Radar categories'], cwd=WORKSPACE)
    if result.returncode:
        raise SystemExit('Deployment did not complete. Review Railway deployment status before retrying.')
    status = request_json(ROOT + '/api/settings/search')
    after = request_json(ROOT + '/api/radar')
    if not status.get('shared') or after['source_rows'] != before['source_rows'] or after['settings'] != before['settings']:
        raise SystemExit('Deployment completed but live verification needs review.')
    print('PASS: shared search settings are live at ' + ROOT + '/settings')


if __name__ == '__main__':
    main()
