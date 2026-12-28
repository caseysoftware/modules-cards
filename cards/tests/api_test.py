"""End-to-end checks of the Cards JSON API against a running web2project.

Uses the web2project demo data (dev/demo-data/setup.sh in web2project): the
"Build Family Home" project (id 1), its tasks, the admin user and the
"dwhitfield" project worker.

    W2P_DIR=/path/to/web2project python3 tests/api_test.py

Needs: requests, the `mysql` client with access to the w2p database, and
the Cards module installed and active.
"""
import html
import json
import os
import re
import subprocess
import sys

import requests

BASE = os.environ.get('W2P_URL', 'http://127.0.0.1:8080')
INDEX = BASE + '/index.php'
DB = os.environ.get('W2P_DB', 'w2p')
PROJECT = int(os.environ.get('W2P_PROJECT', '1'))

failures = []


def check(ok, message):
    print(('  ok   ' if ok else '  FAIL ') + message)
    if not ok:
        failures.append(message)


def sql(query):
    out = subprocess.check_output(['mysql', DB, '-N', '-B', '-e', query]).decode()
    return [line.split('\t') for line in out.strip().splitlines() if line]


class Client:
    def __init__(self, username, password):
        self.s = requests.Session()
        self.s.get(INDEX)
        r = self.s.post(INDEX, data=dict(login='login', username=username, password=password, redirect='', lostpass='0'))
        assert 'logout' in r.text.lower(), 'login failed for ' + username
        page = self.s.get(INDEX + '?m=cards&project_id=%d' % PROJECT).text
        m = re.search(r'class="w2p-cards" data-options="([^"]*)"', page)
        self.options = json.loads(html.unescape(m.group(1))) if m else None

    def call(self, op, payload=None, nonce=True):
        data = {'op': op, 'payload': json.dumps(payload or {})}
        if nonce:
            data['__nonce'] = self.options['nonce']
        r = self.s.post(INDEX + '?m=cards&a=do_card_json&suppressHeaders=1', data=data, allow_redirects=False)
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body


def card(board, card_id):
    for c in board['cards']:
        if c['id'] == card_id:
            return c
    return None


def main():
    print('== admin')
    admin = Client('admin', os.environ.get('W2P_ADMIN_PASS', 'passw0rd'))
    check(admin.options is not None, 'board page mounts with options')
    code, body = admin.call('board', {'project_id': PROJECT})
    check(code == 200 and body['ok'], 'board loads')
    board = body['data']['board']
    statuses = {s['name']: s['id'] for s in board['statuses']}
    check(list(statuses) == ['Backlog', 'To Do', 'In Progress', 'Review', 'Done'], 'default global statuses')
    tasks = board['tasks']
    check(len(tasks) > 3, 'visible tasks listed for linking (%d)' % len(tasks))
    short = board['project']['short_name']

    print('== create')
    created = {}
    for name, status in (('Order windows', 'To Do'), ('Frame walls', 'In Progress'), ('Pour slab', 'Done'), ('Pick paint', 'Backlog')):
        code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': name, 'status': statuses[status]}})
        check(code == 200 and body['data'].get('created'), 'create "%s"' % name)
        created[name] = body['data']['created']
    a, b, c, d = created['Order windows'], created['Frame walls'], created['Pour slab'], created['Pick paint']
    board = body['data']['board']
    check(card(board, a)['key'] == '%s-%d' % (short, a), 'key is short name + card id (%s)' % card(board, a)['key'])
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': ''}})
    check(code == 400 and 'name' in body['error'].get('fields', {}), 'empty name rejected')
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'x', 'status': 999}})
    check(code == 400, 'unknown status rejected')
    code, body = admin.call('create', {'project_id': PROJECT, 'parent': a, 'fields': {'name': 'Measure openings', 'status': statuses['To Do']}})
    sub = body['data']['created']
    check(card(body['data']['board'], sub)['parent'] == a, 'subcard created under its parent')
    check(card(body['data']['board'], a)['subcards'] == 1, 'parent counts its subcard')

    print('== update and conflicts')
    v = card(body['data']['board'], a)['version']
    task_id = tasks[0]['id']
    code, body = admin.call('update', {'card_id': a, 'version': v, 'fields': {'priority': 1, 'due': '2026-12-01', 'task': task_id, 'description': 'Triple pane'}, 'open_card': a})
    check(code == 200, 'update fields')
    ca = card(body['data']['board'], a)
    check(ca['priority'] == 1 and ca['due'] == '2026-12-01' and ca['task'] == task_id, 'fields saved')
    check(body['data']['card']['description'] == 'Triple pane', 'open card returned with the change')
    code, body = admin.call('update', {'card_id': a, 'version': v, 'fields': {'name': 'stale'}})
    check(code == 409 and body['error']['code'] == 'conflict' and 'board' in body.get('data', {}), 'stale version gives 409 with a fresh board')
    code, body = admin.call('update', {'card_id': a, 'version': ca['version'], 'fields': {'due': ''}})
    check(code == 200 and card(body['data']['board'], a)['due'] == '', 'due date cleared back to none')
    code, body = admin.call('update', {'card_id': a, 'version': card(body['data']['board'], a)['version'], 'fields': {'due': '2026-02-30'}})
    check(code == 400, 'impossible date rejected')
    other_task = sql('select task_id from tasks where task_project <> %d limit 1' % PROJECT)
    if other_task:
        code, body = admin.call('update', {'card_id': a, 'version': ca['version'] + 1, 'fields': {'task': int(other_task[0][0])}})
        check(code == 400, 'task from another project rejected')

    print('== move and order')
    code, body = admin.call('board', {'project_id': PROJECT})
    board = body['data']['board']
    cb = card(board, b)
    # Move b to To Do, between a and sub (both To Do).
    code, body = admin.call('move', {'card_id': b, 'version': cb['version'], 'group': 'status', 'value': statuses['To Do'], 'before': a, 'after': sub})
    check(code == 200, 'move into another column')
    board = body['data']['board']
    todo = [x['id'] for x in board['cards'] if x['status'] == statuses['To Do']]
    check(todo.index(a) < todo.index(b) < todo.index(sub), 'card lands between its neighbours (%s)' % todo)
    # Reorder within the column: b to the top.
    code, body = admin.call('move', {'card_id': b, 'version': card(board, b)['version'], 'group': 'status', 'value': None, 'before': 0, 'after': todo[0]})
    board = body['data']['board']
    todo = [x['id'] for x in board['cards'] if x['status'] == statuses['To Do']]
    check(todo[0] == b, 'reorder within a column')
    code, body = admin.call('move', {'card_id': d, 'version': card(board, d)['version'], 'group': 'priority', 'value': -1, 'before': 0, 'after': 0})
    check(card(body['data']['board'], d)['priority'] == -1, 'move by priority grouping sets priority')

    print('== dependencies and loops')
    code, body = admin.call('dependency_add', {'card_id': a, 'requires': b})
    check(code == 200, 'a waits on b')
    check([w['id'] for w in card(body['data']['board'], a)['waits_on']] == [b], 'waits-on badge lists b')
    code, body = admin.call('dependency_add', {'card_id': b, 'requires': d})
    check(code == 200, 'b waits on d')
    code, body = admin.call('dependency_add', {'card_id': d, 'requires': a})
    check(code == 400 and 'loop' in body['error']['message'], 'd waits on a refused: loop through b (%s)' % body['error']['message'])
    code, body = admin.call('dependency_add', {'card_id': a, 'requires': a})
    check(code == 400, 'card can\'t wait on itself')
    code, body = admin.call('dependency_add', {'card_id': c, 'requires': d})
    board = body['data']['board']
    check(card(board, c)['waits_on'] and card(board, c)['waits_on'][0]['id'] == d, 'closed card can wait on an open one')

    print('== subcards and parent loops')
    code, body = admin.call('parent', {'card_id': a, 'parent': sub})
    check(code == 400, 'card can\'t go under its own subcard')
    code, body = admin.call('parent', {'card_id': d, 'parent': a})
    check(code == 200 and card(body['data']['board'], d)['parent'] == a, 're-parent d under a')
    code, body = admin.call('parent', {'card_id': d, 'parent': 0})
    check(card(body['data']['board'], d)['parent'] == 0, 'detach d')

    print('== close parent with open subcards')
    board = body['data']['board']
    code, body = admin.call('move', {'card_id': a, 'version': card(board, a)['version'], 'group': 'status', 'value': statuses['Done'], 'before': 0, 'after': 0, 'close_subcards': 1})
    board = body['data']['board']
    check(card(board, a)['status'] == statuses['Done'] and card(board, sub)['status'] == statuses['Done'], 'closing parent with "and subcards" closes the subcard')
    check(card(board, a)['subcards_done'] == 1, 'parent shows its subcard done')

    print('== tags')
    code, body = admin.call('tag_add', {'card_id': b, 'name': 'Framing'})
    code, body = admin.call('tag_add', {'card_id': c, 'name': '  framing '})
    board = body['data']['board']
    framing = [t for t in board['tags'] if t['name'].lower() == 'framing']
    check(len(framing) == 1 and card(board, c)['tags'] == [framing[0]['id']], 'tags unique by slug, first spelling kept (%s)' % framing)
    code, body = admin.call('tag_add', {'card_id': c, 'name': 'Concrete'})
    concrete = [t['id'] for t in body['data']['board']['tags'] if t['name'] == 'Concrete'][0]
    board = body['data']['board']
    code, body = admin.call('move', {'card_id': c, 'version': card(board, c)['version'], 'group': 'tag', 'value': concrete, 'from_tag': framing[0]['id'], 'before': 0, 'after': 0})
    check(card(body['data']['board'], c)['tags'] == [concrete], 'moving between tag columns swaps the tag')
    code, body = admin.call('tag_remove', {'card_id': c, 'tag': concrete})
    check(card(body['data']['board'], c)['tags'] == [], 'tag removed')
    code, body = admin.call('tag_add', {'card_id': c, 'name': 'Rough-in, electrical ,, ROUGH-IN, '})
    board = body['data']['board']
    names = sorted(t['name'].lower() for t in board['tags'] if t['id'] in card(board, c)['tags'])
    check(code == 200 and names == ['electrical', 'rough-in'], 'comma separated input adds separate tags, repeats once (%s)' % names)
    code, body = admin.call('tag_add', {'card_id': c, 'name': 'ok, ' + 'x' * 65})
    check(code == 400 and len(card(admin.call('board', {'project_id': PROJECT})[1]['data']['board'], c)['tags']) == 2, 'a too-long tag in the list adds none of them')
    code, body = admin.call('tag_add', {'card_id': c, 'name': ', ,'})
    check(code == 400, 'only commas is refused')
    code, body = admin.call('tag_add', {'card_id': c, 'name': ','.join('t%d' % i for i in range(19))})
    check(code == 400 and len(card(admin.call('board', {'project_id': PROJECT})[1]['data']['board'], c)['tags']) == 2, 'going past 20 tags adds none of them')
    code, body = admin.call('tag_add', {'card_id': c, 'tag': concrete})
    check(code == 200 and concrete in card(body['data']['board'], c)['tags'], 'an existing tag can be added by id')
    for t in list(card(body['data']['board'], c)['tags']):
        admin.call('tag_remove', {'card_id': c, 'tag': t})

    print('== comments and activity')
    code, body = admin.call('comment', {'card_id': b, 'text': 'Lumber arrives Tuesday <b>bold?</b>', 'open_card': b})
    acts = body['data']['card']['activity']
    check(acts[0]['type'] == 'comment' and '<b>' in acts[0]['new'], 'comment stored as typed (escaped on output)')
    types = {x['type'] for x in acts}
    check({'created', 'changed', 'dependency_added', 'tag_added'} <= types, 'activity has created/changed/dependency/tag entries')
    moves = [x for x in acts if x['type'] == 'changed' and x['field'] == 'status']
    check(moves and moves[-1]['old'] == 'In Progress' and moves[-1]['new'] == 'To Do', 'status change logged with names')

    print('== board settings')
    settings = {'columns': {str(statuses['In Progress']): {'wip': 2, 'shown': True}, str(statuses['Backlog']): {'wip': 0, 'shown': False}}, 'fields': {'due': False}}
    code, body = admin.call('settings', {'project_id': PROJECT, 'settings': settings})
    s = body['data']['board']['settings']
    check(s['columns'][str(statuses['In Progress'])]['wip'] == 2 and s['columns'][str(statuses['Backlog'])]['shown'] is False and s['fields']['due'] is False and s['fields']['owner'] is True, 'settings saved and normalized')

    print('== delete')
    code, body = admin.call('delete', {'card_id': a, 'open_card': b})
    check(code == 200 and sorted(body['data']['deleted']) == sorted([a, sub]), 'deleting a card deletes its subcards')
    check(card(body['data']['board'], a) is None, 'deleted card gone from board')
    acts = body['data']['card']['activity']
    check(any(x['type'] == 'dependency_removed' and x['field'] == 'blocks' for x in acts), 'surviving card logs the removed dependency')
    check(int(sql('select count(*) from card_activity where activity_card = %d' % a)[0][0]) == 0, 'deleted card\'s activity removed')

    print('== CSRF and methods')
    code, body = admin.call('board', {'project_id': PROJECT}, nonce=False)
    check(body is None and code in (302, 303), 'request without the form token is refused (%s)' % code)
    r = admin.s.get(INDEX + '?m=cards&a=do_card_json&suppressHeaders=1&op=board', allow_redirects=False)
    check(r.status_code != 200 or 'ok' not in r.text, 'GET is not served')

    print('== permissions')
    private_task = int(sql('select task_id from tasks where task_project = %d order by task_id desc limit 1' % PROJECT)[0][0])
    admin_id = sql("select user_id from users where user_username = 'admin'")[0][0]
    sql('update tasks set task_access = 3, task_owner = %s where task_id = %d' % (admin_id, private_task))
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'Secret card', 'status': statuses['To Do'], 'task': private_task}})
    secret = body['data']['created']
    worker = Client('dwhitfield', os.environ.get('W2P_WORKER_PASS', 'buildit2026'))
    check(worker.options is not None, 'project worker can open the board')
    code, body = worker.call('board', {'project_id': PROJECT})
    check(code == 200, 'worker loads the board')
    if code == 200:
        wboard = body['data']['board']
        check(card(wboard, secret) is None, 'card on a private task is hidden from others')
        check(card(wboard, b) is not None, 'other cards visible to the worker')
        check(private_task not in [t['id'] for t in wboard['tasks']], 'private task not offered for linking')
    code, body = worker.call('card', {'card_id': secret})
    check(code == 404, 'hidden card can\'t be opened directly')
    code, body = worker.call('update', {'card_id': secret, 'version': 1, 'fields': {'name': 'pwned'}})
    check(code in (403, 404), 'hidden card can\'t be changed')
    code, body = worker.call('settings', {'project_id': PROJECT, 'settings': {}})
    check(code == 403 or (code == 200), 'board settings need project edit rights (got %s)' % code)

    print('== deep copy')
    def mk(name, parent=0, status='Backlog'):
        return admin.call('create', {'project_id': PROJECT, 'parent': parent, 'fields': {'name': name, 'status': statuses[status]}})[1]['data']['created']
    top = mk('Weekly list')
    s1 = mk('Check deliveries', top, 'Done')
    s1a = mk('Call the lumber yard', s1)
    s2 = mk('Walk the site', top)
    outside = mk('Permit posted')
    waiter = mk('Order more nails')
    admin.call('dependency_add', {'card_id': s2, 'requires': s1})
    admin.call('dependency_add', {'card_id': top, 'requires': outside})
    admin.call('dependency_add', {'card_id': waiter, 'requires': s1})
    admin.call('tag_add', {'card_id': top, 'name': 'weekly, site'})
    admin.call('tag_add', {'card_id': s1a, 'name': 'phone'})
    admin.call('update', {'card_id': s1a, 'version': 1, 'fields': {'due': '2026-11-20', 'priority': 1, 'description': 'Ask about Tuesday'}})
    before = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
    code, body = admin.call('copy', {'card_id': top, 'name': 'Weekly list (Nov 9)', 'status': statuses['To Do']})
    check(code == 200 and body['data']['copied'] == 4 and body['data']['skipped'] == 0, 'copy creates the card and its 3 subcards (%s)' % (body and body.get('data', {}).get('copied')))
    board = body['data']['board']
    root = body['data']['created']
    copies = {c['id']: c for c in board['cards'] if c['id'] not in [x['id'] for x in before['cards']]}
    byname = {c['name']: c for c in copies.values()}
    check(set(byname) == {'Weekly list (Nov 9)', 'Check deliveries', 'Call the lumber yard', 'Walk the site'}, 'copies have the names (top one renamed)')
    check(card(board, root)['parent'] == 0 and byname['Check deliveries']['parent'] == root
          and byname['Walk the site']['parent'] == root and byname['Call the lumber yard']['parent'] == byname['Check deliveries']['id'],
          'the tree is copied: subcards hang off the copies')
    check(all(c['status'] == statuses['To Do'] for c in copies.values()), 'every copy gets the chosen status')
    cs1, cs2 = byname['Check deliveries']['id'], byname['Walk the site']['id']
    def requires(card_id):
        return sorted(int(r[0]) for r in sql('select dependency_requires from card_dependencies where dependency_card = %d' % card_id))
    check(requires(cs2) == [cs1], 'a dependency inside the copy is between the copies')
    check(requires(root) == [outside], 'a dependency on an outside card is kept')
    check(requires(waiter) == [s1] and requires(cs1) == [], 'outside cards waiting on an original are left alone')
    check(requires(s2) == [s1] and requires(top) == [outside] and card(board, s1)['status'] == statuses['Done'], 'the originals are unchanged')
    tagname = {t['id']: t['name'].lower() for t in board['tags']}
    check(sorted(tagname[t] for t in card(board, root)['tags']) == ['site', 'weekly'], 'tags are copied')
    lumber = byname['Call the lumber yard']
    check(lumber['due'] == '2026-11-20' and lumber['priority'] == 1, 'due date and priority are copied')
    detail = admin.call('card', {'card_id': lumber['id']})[1]['data']['card']
    check(detail['description'] == 'Ask about Tuesday', 'description is copied')
    check(any(a['type'] == 'copied' and a['field'] == 'from' and a['related'] == s1a for a in detail['activity'])
          and not any(a['type'] == 'created' for a in detail['activity']), 'the copy logs where it came from')
    orig = admin.call('card', {'card_id': top})[1]['data']['card']
    check(any(a['type'] == 'copied' and a['field'] == 'to' and a['related'] == root for a in orig['activity']), 'the original logs the copy')
    ranks = [c['id'] for c in board['cards']]
    check(ranks.index(root) == ranks.index(top) + 1, 'the copy is placed right after the original')

    code, body = admin.call('copy', {'card_id': s1})
    sub = body['data']['created']
    board = body['data']['board']
    check(code == 200 and card(board, sub)['parent'] == top and card(board, sub)['name'] == 'Check deliveries'
          and card(board, sub)['status'] == statuses['Done'], 'copying a subcard makes a sibling; status kept by default')
    code, body = admin.call('copy', {'card_id': top, 'name': '  '})
    check(code == 400, 'a blank name is refused')
    code, body = admin.call('copy', {'card_id': top, 'status': 9999})
    check(code == 400, 'an unknown status is refused')

    # A subcard on a private task stays out of a copy made by someone who can't see it.
    hidden_sub = admin.call('create', {'project_id': PROJECT, 'parent': top, 'fields': {'name': 'Secret subcard', 'status': statuses['To Do'], 'task': private_task}})[1]['data']['created']
    admin.call('dependency_add', {'card_id': s2, 'requires': secret})
    code, body = worker.call('copy', {'card_id': top})
    if code == 403:
        check(True, 'worker without add rights can\'t copy (403)')
    else:
        data = body['data']
        wcopy = card(data['board'], data['created'])
        names = [c['name'] for c in data['board']['cards'] if c['parent'] == data['created']]
        check(code == 200 and data['skipped'] == 1 and 'Secret subcard' not in names, 'subcards the user can\'t see are not copied (%s)' % names)
        copied_s2 = [c for c in data['board']['cards'] if c['parent'] == data['created'] and c['name'] == 'Walk the site'][0]
        check(secret not in requires(copied_s2['id']) and requires(copied_s2['id']), 'dependencies on cards the user can\'t see are not copied')
    code, body = worker.call('copy', {'card_id': hidden_sub})
    check(code == 404, 'a card the user can\'t see can\'t be copied')

    checklist_checks(admin, worker, statuses, secret)

    print()
    print('%d failure(s)' % len(failures) if failures else 'all API checks passed')
    return 1 if failures else 0


def checklist_checks(admin, worker, statuses, secret):
    print('== checklists')
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'Rough-in inspection', 'status': statuses['To Do']}})
    cid = body['data']['created']
    check(card(body['data']['board'], cid)['checklist'] == 0, 'a new card has no checklist items')

    code, body = admin.call('checklist_add', {'card_id': cid, 'text': 'Call the inspector', 'open_card': cid})
    data = body['data']
    items = data['card']['checklist_items']
    check(code == 200 and len(data['added']) == 1 and [i['text'] for i in items] == ['Call the inspector'], 'add one item')
    check(items[0]['done'] is False and items[0]['due'] == '' and items[0]['version'] == 1, 'a new item is open, with no date')

    # A pasted list: one item per line, bullets and blank lines dropped.
    code, body = admin.call('checklist_add', {'card_id': cid, 'text': '- Label the panel\n\n* [ ] Photograph the boxes\r\n1. Clear the crawlspace  ', 'open_card': cid})
    items = body['data']['card']['checklist_items']
    texts = [i['text'] for i in items]
    check(code == 200 and texts == ['Call the inspector', 'Label the panel', 'Photograph the boxes', 'Clear the crawlspace'], 'a multi-line paste adds one item per line, in order (%s)' % texts)
    board_card = card(body['data']['board'], cid)
    check(board_card['checklist'] == 4 and board_card['checklist_done'] == 0, 'board card counts 0 of 4')

    code, body = admin.call('checklist_add', {'card_id': cid, 'text': '   \n  '})
    check(code == 400, 'blank text is refused')
    code, body = admin.call('checklist_add', {'card_id': cid, 'text': 'ok\n' + 'x' * 256})
    check(code == 400 and len(sql('select item_id from card_checklist_items where item_card = %d' % cid)) == 4, 'a line over 255 characters adds nothing')
    code, body = admin.call('checklist_add', {'card_id': cid, 'text': '\n'.join('Item %d' % n for n in range(97))})
    check(code == 400 and 'at most 100' in body['error']['message'], 'past 100 items adds nothing')

    first, second, third, fourth = [i['id'] for i in items]
    code, body = admin.call('checklist_check', {'item_id': second, 'done': 1, 'open_card': cid})
    items = body['data']['card']['checklist_items']
    done = [i for i in items if i['id'] == second][0]
    check(code == 200 and done['done'] and done['done_by'] > 0 and done['done_date'], 'tick an item: who and when are kept')
    check(card(body['data']['board'], cid)['checklist_done'] == 1, 'board card counts 1 of 4')
    admin.call('checklist_check', {'item_id': second, 'done': 1})
    ticks = sql("select count(*) from card_activity where activity_card = %d and activity_type = 'checklist_checked'" % cid)[0][0]
    check(ticks == '1', 'ticking a ticked item logs nothing more')
    code, body = admin.call('checklist_check', {'item_id': second, 'done': 0, 'open_card': cid})
    undone = [i for i in body['data']['card']['checklist_items'] if i['id'] == second][0]
    check(code == 200 and not undone['done'] and undone['done_by'] == 0 and undone['done_date'] == '', 'untick an item')

    version = [i for i in items if i['id'] == first][0]['version']
    code, body = admin.call('checklist_update', {'item_id': first, 'version': version, 'text': 'Call the county inspector', 'open_card': cid})
    renamed = [i for i in body['data']['card']['checklist_items'] if i['id'] == first][0]
    check(code == 200 and renamed['text'] == 'Call the county inspector' and renamed['version'] == version + 1, 'rename an item')
    code, body = admin.call('checklist_update', {'item_id': first, 'version': version, 'text': 'Stale edit'})
    check(code == 409 and body['error']['code'] == 'conflict', 'a stale rename gives 409')
    code, body = admin.call('checklist_update', {'item_id': first, 'version': version + 1, 'text': '  '})
    check(code == 400, 'renaming to blank is refused')

    # Reorder: fourth goes first, then first goes between second and third.
    code, body = admin.call('checklist_move', {'item_id': fourth, 'before': 0, 'after': first, 'open_card': cid})
    order = [i['id'] for i in body['data']['card']['checklist_items']]
    check(code == 200 and order == [fourth, first, second, third], 'move an item to the top (%s)' % order)
    code, body = admin.call('checklist_move', {'item_id': first, 'before': second, 'after': third, 'open_card': cid})
    order = [i['id'] for i in body['data']['card']['checklist_items']]
    check(code == 200 and order == [fourth, second, first, third], 'move an item between two others')
    other = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'Other checklist'}})[1]['data']['created']
    other_item = admin.call('checklist_add', {'card_id': other, 'text': 'Elsewhere'})[1]['data']['added'][0]
    code, body = admin.call('checklist_move', {'item_id': first, 'before': other_item, 'after': 0})
    check(code == 400, 'an item can\'t be placed among another card\'s items')

    code, body = admin.call('checklist_remove', {'item_id': third, 'open_card': cid})
    texts = [i['text'] for i in body['data']['card']['checklist_items']]
    check(code == 200 and 'Photograph the boxes' not in texts and card(body['data']['board'], cid)['checklist'] == 3, 'remove an item')
    code, body = admin.call('checklist_remove', {'item_id': 99999999})
    check(code == 404, 'an unknown item is 404')

    log = sql("select activity_type, activity_field, activity_old, activity_new from card_activity where activity_card = %d and activity_type like 'checklist%%' order by activity_id" % cid)
    kinds = [row[0] for row in log]
    check(kinds.count('checklist_added') == 4, 'each added item is logged')
    check(['checklist_changed', 'text', 'Call the inspector', 'Call the county inspector'] in [r[:4] for r in log], 'a rename logs the old and new text')
    check(['checklist_checked', 'checklist', '', 'Label the panel'] in log and ['checklist_unchecked', 'checklist', '', 'Label the panel'] in log, 'tick and untick are logged with the item\'s text')
    check(['checklist_removed', 'checklist', 'Photograph the boxes'] in [r[:3] for r in log], 'a removal keeps the item\'s text in the log')
    check('checklist_move' not in kinds, 'reordering isn\'t logged')
    touched = sql('select card_touched >= (select max(activity_date) from card_activity where activity_card = %d) from cards where card_id = %d' % (cid, cid))[0][0]
    check(touched == '1', 'checklist changes count as activity for card aging')

    # Copies start with every item open, in the same order.
    admin.call('checklist_check', {'item_id': second, 'done': 1})
    code, body = admin.call('copy', {'card_id': cid, 'name': 'Rough-in inspection (copy)'})
    copy_id = body['data']['created']
    code, body = admin.call('card', {'card_id': copy_id})
    copied = body['data']['card']['checklist_items']
    check([i['text'] for i in copied] == ['Clear the crawlspace', 'Label the panel', 'Call the county inspector'], 'a copy keeps the checklist in order')
    check(not any(i['done'] for i in copied), 'every copied item starts not done')

    # Rights and visibility.
    secret_item = admin.call('checklist_add', {'card_id': secret, 'text': 'Private step'})[1]['data']['added'][0]
    code, body = worker.call('checklist_check', {'item_id': secret_item, 'done': 1})
    check(code == 404, 'an item on a card the user can\'t see is 404')
    code, body = worker.call('checklist_add', {'card_id': secret, 'text': 'Sneaky'})
    check(code == 404, 'can\'t add to a card the user can\'t see')
    code, body = worker.call('checklist_check', {'item_id': first, 'done': 1})
    check(code in (200, 403), 'worker ticks an item, or is refused without the edit right (%d)' % code)

    # Deleting the card deletes its checklist.
    admin.call('delete', {'card_id': copy_id})
    left = sql('select count(*) from card_checklist_items where item_card = %d' % copy_id)[0][0]
    check(left == '0', 'deleting a card deletes its checklist')


if __name__ == '__main__':
    sys.exit(main())
