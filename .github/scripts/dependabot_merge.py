"""Kleine Python-Updates nach erfolgreichem PR-Test übernehmen."""

import base64
import json
import os
import re
import subprocess
from pathlib import Path


PIN = re.compile(r'([\w.-]+(?:\[\w+\])?==)(\d+(?:\.\d+){1,2})(;.*)?')


def minor_or_patch(before, after):
    """Nur höhere, stabile Versionen derselben Hauptversion erlauben."""
    old, new = before.splitlines(), after.splitlines()
    if len(old) != len(new) or old == new:
        return False
    for left, right in zip(old, new):
        if left == right:
            continue
        a, b = PIN.fullmatch(left), PIN.fullmatch(right)
        if not a or not b or a[1] != b[1] or a[3] != b[3]:
            return False
        previous = tuple(map(int, a[2].split('.')))
        updated = tuple(map(int, b[2].split('.')))
        if updated[0] != previous[0] or updated <= previous:
            return False
    return True


def api(path, *args):
    repo = os.environ['GITHUB_REPOSITORY']
    return json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/{path}', *args]))


def requirements(sha):
    data = api(f'contents/requirements.txt?ref={sha}')
    return base64.b64decode(data['content']).decode()


def merge_update(event):
    run = event['workflow_run']
    repo = event['repository']
    branch = repo['default_branch']
    if len(run['pull_requests']) != 1:
        return False
    tested = run['pull_requests'][0]
    number = tested['number']
    pr = api(f'pulls/{number}')
    head = pr['head']['sha']
    base = pr['base']['sha']
    if not (
        pr['user']['login'] == 'dependabot[bot]'
        and pr['state'] == 'open' and not pr['draft']
        and pr['head']['repo']['id'] == repo['id']
        and pr['head']['ref'] == run['head_branch']
        and pr['base']['ref'] == branch
        and head == tested['head']['sha'] == run['head_sha']
        and base == tested['base']['sha'] == os.environ['GITHUB_SHA']
        and pr['changed_files'] == 1
    ):
        return False

    files = api(f'pulls/{number}/files')
    if len(files) != 1 or files[0]['filename'] != 'requirements.txt' or files[0]['status'] != 'modified':
        return False
    if not minor_or_patch(requirements(base), requirements(head)):
        return False

    # Den geprüften Stand binden. Bei zwischenzeitlichen Änderungen nicht mergen.
    if api(f'branches/{branch}')['commit']['sha'] != base:
        return False
    result = api(f'pulls/{number}/merge', '-X', 'PUT', '-f', f'sha={head}', '-f', 'merge_method=squash')
    if not result['merged']:
        raise RuntimeError('GitHub hat das Update nicht übernommen.')

    # Ein Push mit GITHUB_TOKEN löst keinen weiteren Push-Workflow aus.
    subprocess.run(['gh', 'workflow', 'run', 'publish-images.yml', '--repo', repo['full_name'],
                    '--ref', branch], check=True)
    return True


if __name__ == '__main__':
    if not merge_update(json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())):
        print('Kein passendes Update. Pull Request bleibt unverändert.')
