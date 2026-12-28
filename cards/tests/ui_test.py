"""Browser checks of the board (Playwright + Chromium) against the
web2project demo data. Run after a fresh demo-data install with the module
installed and active:

    python3 tests/ui_test.py [--shots DIR]

Drags cards with the mouse, uses the drawer and dialogs, checks WIP colors,
the Project and Task tabs, keyboard access, that card text can't inject
markup, and that the browser console stays free of errors.
"""
import argparse
import os
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from api_test import Client, check, failures, sql, card, PROJECT, BASE  # noqa: E402

PASSWORD = os.environ.get('W2P_ADMIN_PASS', 'passw0rd')


def drag(page, source, target):
    """Drags with real mouse steps (Playwright's drag_to skips the events
    SortableJS listens for). Scrolls the card into view and drops it into
    the target list at about the same height."""
    source.scroll_into_view_if_needed()
    src = source.bounding_box()
    dst = target.bounding_box()
    x0, y0 = src['x'] + 20, src['y'] + 12
    x1 = dst['x'] + 40
    y1 = min(max(y0, dst['y'] + 8), dst['y'] + dst['height'] - 8)
    page.mouse.move(x0, y0)
    page.mouse.down()
    for i in range(1, 21):
        page.mouse.move(x0 + (x1 - x0) * i / 20, y0 + (y1 - y0) * i / 20)
        page.wait_for_timeout(25)
    page.mouse.up()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--shots', default='')
    args = parser.parse_args()
    shots = args.shots
    if shots:
        os.makedirs(shots, exist_ok=True)

    api = Client('admin', PASSWORD)
    board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
    statuses = {s['name']: s['id'] for s in board['statuses']}
    tasks = board['tasks']

    # Sample cards through the API, so the browser has something to work with.
    def create(name, status, **fields):
        fields.update({'name': name, 'status': statuses[status]})
        data = api.call('create', {'project_id': PROJECT, 'fields': fields})[1]['data']
        created = data['created']
        # Put it at the top of its column, so the test works on a database
        # that earlier runs have filled with cards.
        column = [c for c in data['board']['cards'] if c['status'] == statuses[status] and c['id'] != created]
        mine = card(data['board'], created)
        if column:
            api.call('move', {'card_id': created, 'version': mine['version'], 'group': 'status', 'value': None,
                              'before': 0, 'after': column[0]['id']})
        return created
    c1 = create('Confirm truss delivery', 'To Do', priority=1, due='2026-11-12', task=tasks[5]['id'])
    c2 = create('Order window flashing', 'To Do', task=tasks[7]['id'])
    c3 = create('Frame interior walls', 'In Progress', priority=1, task=tasks[5]['id'])
    c4 = create('Moisture test on slab', 'Review', task=tasks[4]['id'])
    c5 = create('Pour footings', 'Done', task=tasks[3]['id'])
    c6 = create('Install blocking', 'In Progress')
    evil = create('<img src=x onerror="window.__xss=1">Evil', 'Backlog')
    api.call('create', {'project_id': PROJECT, 'parent': c3, 'fields': {'name': 'Mark stud layout', 'status': statuses['In Progress']}})
    api.call('dependency_add', {'card_id': c2, 'requires': c4})
    api.call('tag_add', {'card_id': c1, 'name': 'Framing'})
    api.call('tag_add', {'card_id': c3, 'name': 'Framing'})

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1600, 'height': 2000})
        errors = []
        page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda d: d.dismiss())

        page.goto(BASE + '/index.php')
        page.fill('input[name=username]', 'admin')
        page.fill('input[name=password]', PASSWORD)
        page.click('input[type=submit], button[type=submit]')
        page.wait_for_load_state('networkidle')

        print('== board')
        page.goto(BASE + '/index.php?m=cards&project_id=%d' % PROJECT)
        page.wait_for_selector('.w2p-cards-column')
        headers = page.locator('.w2p-cards-column-header h3').all_inner_texts()
        check(headers == ['Backlog', 'To Do', 'In Progress', 'Review', 'Done'], 'columns from the global status list')
        check(page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-blocked' % c2).inner_text() == 'Waiting on Moisture test on slab', 'waiting-on badge names the blocking card')
        evil_text = page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-name' % evil).inner_text()
        check('<img' in evil_text and page.evaluate('window.__xss') is None, 'card text is shown as text, not markup')
        if shots:
            page.screenshot(path=os.path.join(shots, '1-board.png'), full_page=True)

        print('== inline add')
        todo = page.locator('.w2p-cards-column', has=page.locator('h3', has_text='To Do'))
        todo.locator('.w2p-cards-add').click()
        lift = 'Rent a scissor lift %d' % c1
        page.fill('.w2p-cards-inline', lift)
        page.keyboard.press('Enter')
        page.wait_for_selector('.w2p-cards-card:has-text("%s")' % lift)
        check(True, 'card added inline in its column')

        print('== new card dialog')
        page.click('.w2p-cards-toolbar button:has-text("+ New card")')
        dialog_name = 'Book the crane %d' % c1
        page.fill('.w2p-cards-dialog input[aria-label="Card name"]', dialog_name)
        page.click('.w2p-cards-dialog button:has-text("Create")')
        page.wait_for_selector('.w2p-cards-card:has-text("%s")' % dialog_name)
        page.wait_for_timeout(500)
        check(page.locator('.w2p-cards-drawer').count() == 0, 'a new card shows on the board without opening it')
        page.click('.w2p-cards-card:has-text("%s")' % dialog_name)
        page.wait_for_selector('.w2p-cards-drawer')
        check(page.input_value('.w2p-cards-drawer input[aria-label="Card name"]') == dialog_name, 'it opens with a click')
        page.keyboard.press('Escape')
        page.wait_for_selector('.w2p-cards-drawer', state='detached')

        print('== drag and drop')
        src = page.locator('.w2p-cards-card[data-id="%d"]' % c1)
        target_list = page.locator('.w2p-cards-column', has=page.locator('h3', has_text='In Progress')).locator('.w2p-cards-list')
        drag(page, src, target_list)
        page.wait_for_timeout(800)
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        check(card(board, c1)['status'] == statuses['In Progress'], 'dragging to another column changes the status on the server')
        in_progress = [c['id'] for c in board['cards'] if c['status'] == statuses['In Progress']]
        shown = [int(x) for x in target_list.locator('.w2p-cards-card').evaluate_all('els => els.map(e => e.dataset.id)')]
        check(in_progress == shown, 'and keeps it where it was dropped (screen order matches the server)')

        print('== dependency warning')
        src = page.locator('.w2p-cards-card[data-id="%d"]' % c2)
        done_list = page.locator('.w2p-cards-column', has=page.locator('h3', has_text='Done')).locator('.w2p-cards-list')
        drag(page, src, done_list)
        page.wait_for_selector('.w2p-cards-dialog')
        check('Still waiting on' in page.locator('.w2p-cards-dialog').inner_text(), 'closing a card that waits on another asks first')
        if shots:
            page.screenshot(path=os.path.join(shots, '2-dependency-warning.png'))
        page.click('.w2p-cards-dialog button:has-text("Cancel")')
        page.wait_for_timeout(300)
        check(page.locator('.w2p-cards-column', has=page.locator('h3', has_text='To Do')).locator('.w2p-cards-card[data-id="%d"]' % c2).count() == 1, 'cancel puts it back')
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        check(card(board, c2)['status'] == statuses['To Do'], 'and nothing changed on the server')

        print('== parent with open subcards')
        src = page.locator('.w2p-cards-card[data-id="%d"]' % c3)
        drag(page, src, done_list)
        page.wait_for_selector('.w2p-cards-dialog')
        check('subcards are still open' in page.locator('.w2p-cards-dialog').inner_text(), 'closing a parent asks about its open subcards')
        page.check('.w2p-cards-dialog input[value=all]')
        page.click('.w2p-cards-dialog button:has-text("Move")')
        page.wait_for_timeout(800)
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        subs = [c for c in board['cards'] if c['parent'] == c3]
        check(card(board, c3)['status'] == statuses['Done'] and subs and subs[0]['status'] == statuses['Done'], 'parent and open subcard closed together')

        print('== drawer')
        page.click('.w2p-cards-card[data-id="%d"]' % c4)
        page.wait_for_selector('.w2p-cards-drawer')
        page.select_option('.w2p-cards-drawer .w2p-cards-field:has-text("Priority") select', '1')
        page.wait_for_timeout(600)
        page.fill('.w2p-cards-drawer textarea[aria-label=Comment]', 'Reading was 3.1 lbs. Good to go.')
        page.click('.w2p-cards-drawer button:has-text("Comment")')
        page.wait_for_selector('.w2p-cards-activity.is-comment')
        text = page.locator('.w2p-cards-drawer').inner_text()
        check('Reading was 3.1 lbs' in text and 'changed the priority from "Normal" to "High"' in text, 'drawer edits show up in the activity')
        page.fill('.w2p-cards-drawer input[aria-label="Add tags, separated by commas"]', 'Inspection, Punch list')
        page.keyboard.press('Enter')
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-tag:has-text("Punch list")')
        check(page.locator('.w2p-cards-drawer .w2p-cards-tag:has-text("Inspection")').count() == 1, 'comma separated tags added from the drawer')
        if shots:
            page.screenshot(path=os.path.join(shots, '3-drawer.png'))
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-drawer').count() == 0, 'Escape closes the drawer')

        print('== drawer: clicking outside')
        page.click('.w2p-cards-card[data-id="%d"]' % c4)
        page.wait_for_selector('.w2p-cards-drawer')
        box = page.locator('.w2p-cards-drawer textarea[aria-label=Comment]').bounding_box()
        page.mouse.move(box['x'] + 5, box['y'] + 5)
        page.mouse.down()
        header = page.locator('.w2p-cards-column h3').first.bounding_box()
        page.mouse.move(header['x'] + 10, header['y'] + 5, steps=5)
        page.mouse.up()
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-drawer').count() == 1, 'pressing in the drawer and letting go outside keeps it open')
        page.click('.w2p-cards-card[data-id="%d"]' % c1)
        page.wait_for_function('() => { var i = document.querySelector(\'.w2p-cards-drawer input[aria-label="Card name"]\'); return i && i.value === "Confirm truss delivery"; }')
        check(page.locator('.w2p-cards-drawer').count() == 1, 'clicking another card opens that card')
        page.fill('.w2p-cards-drawer input[aria-label="Card name"]', 'Confirm truss delivery (renamed)')
        page.click('.w2p-cards-column h3 >> nth=0')
        page.wait_for_timeout(1200)
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        check(page.locator('.w2p-cards-drawer').count() == 0, 'clicking outside closes the drawer')
        check(card(board, c1)['name'] == 'Confirm truss delivery (renamed)', 'an edit pending when clicking outside is saved, and the drawer stays closed')
        api.call('update', {'card_id': c1, 'version': card(board, c1)['version'], 'fields': {'name': 'Confirm truss delivery'}})
        page.reload()
        page.wait_for_selector('.w2p-cards-card[data-id="%d"]' % c1)

        print('== copy')
        page.click('.w2p-cards-card[data-id="%d"]' % c3)
        page.wait_for_selector('.w2p-cards-drawer button:has-text("Copy card")')
        page.click('.w2p-cards-drawer button:has-text("Copy card")')
        page.wait_for_selector('.w2p-cards-overlay input[aria-label="Name of the copy"]')
        check(page.input_value('.w2p-cards-overlay input[aria-label="Name of the copy"]') == 'Frame interior walls', 'copy dialog starts with the card name')
        page.fill('.w2p-cards-overlay input[aria-label="Name of the copy"]', 'Frame garage walls')
        page.select_option('.w2p-cards-overlay select[aria-label="Status of the copies"]', str(statuses['To Do']))
        page.click('.w2p-cards-overlay button:has-text("Copy")')
        page.wait_for_selector('.w2p-cards-toast:has-text("Copied")')
        toast = page.locator('.w2p-cards-toast:has-text("Copied")').first.inner_text()
        page.wait_for_selector('.w2p-cards-card:has-text("Frame garage walls")')
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        copy = [c for c in board['cards'] if c['name'] == 'Frame garage walls'][-1]
        kids = [c for c in board['cards'] if c['parent'] == copy['id']]
        check('Copied 2 cards' in toast and copy['status'] == statuses['To Do'] and len(kids) == 1, 'copying from the drawer copies the card and its subcard (%s)' % toast)
        check(page.input_value('.w2p-cards-drawer input[aria-label="Card name"]') == 'Frame interior walls', 'the drawer stays on the original')
        page.keyboard.press('Escape')
        page.wait_for_selector('.w2p-cards-drawer', state='detached')

        print('== move to another project')
        shed_id = sql("select project_id from projects where project_short_name = 'Shed' and project_active = 1")
        if shed_id:
            shed_id = int(shed_id[0][0])
            mv = create('Order cabinet hardware', 'Backlog', task=tasks[2]['id'])
            api.call('create', {'project_id': PROJECT, 'parent': mv, 'fields': {'name': 'Count cabinet doors', 'status': statuses['Backlog']}})
            page.reload()
            page.wait_for_selector('.w2p-cards-card[data-id="%d"]' % mv)
            page.click('.w2p-cards-card[data-id="%d"]' % mv)
            page.wait_for_selector('.w2p-cards-drawer .w2p-cards-project-row button:has-text("Move to")')
            check('Build Family Home' in page.locator('.w2p-cards-drawer .w2p-cards-project-row').inner_text(), 'Move to… sits next to the project name')
            page.click('.w2p-cards-drawer .w2p-cards-project-row button:has-text("Move to")')
            page.wait_for_selector('.w2p-cards-dialog select[aria-label="Move to project"]')
            options = page.locator('.w2p-cards-dialog select[aria-label="Move to project"] option').all_inner_texts()
            check('Backyard shed' in options and not any(o.startswith('Build Family Home') for o in options), 'it offers the other active projects (%s)' % options)
            summary = page.locator('.w2p-cards-dialog .w2p-cards-muted').first.inner_text()
            check(summary == '2 cards move. 1 loses its linked task.', 'it says what moves and what is lost (%s)' % summary)
            page.click('.w2p-cards-dialog button:has-text("Continue")')
            check(page.locator('.w2p-cards-error').inner_text() == 'Pick a project.', 'a project must be picked')
            page.select_option('.w2p-cards-dialog select[aria-label="Move to project"]', str(shed_id))
            if shots:
                page.screenshot(path=os.path.join(shots, 'move-pick.png'))
            page.click('.w2p-cards-dialog button:has-text("Continue")')
            page.wait_for_selector('.w2p-cards-dialog h3:has-text("Move 2 cards to Backyard shed?")')
            check('Order cabinet hardware · task' in page.locator('.w2p-cards-dialog').inner_text(), 'the confirm step lists the task links that go')
            if shots:
                page.screenshot(path=os.path.join(shots, 'move-confirm.png'))
            page.click('.w2p-cards-dialog button:has-text("Back")')
            page.wait_for_selector('.w2p-cards-dialog select[aria-label="Move to project"]')
            page.click('.w2p-cards-dialog button:has-text("Cancel")')
            page.wait_for_selector('.w2p-cards-overlay', state='detached')
            check(int(sql('select card_project from cards where card_id = %d' % mv)[0][0]) == PROJECT
                  and page.locator('.w2p-cards-drawer').count() == 1, 'Back, then Cancel: nothing moves and the drawer stays')
            page.click('.w2p-cards-drawer .w2p-cards-project-row button:has-text("Move to")')
            page.wait_for_selector('.w2p-cards-dialog select[aria-label="Move to project"]')
            page.select_option('.w2p-cards-dialog select[aria-label="Move to project"]', str(shed_id))
            page.click('.w2p-cards-dialog button:has-text("Continue")')
            page.click('.w2p-cards-dialog button:has-text("Move 2 cards")')
            page.wait_for_selector('.w2p-cards-toast:has-text("Moved 2 cards")')
            toast = page.locator('.w2p-cards-toast:has-text("Moved 2 cards")').first
            check(toast.inner_text().startswith('Moved 2 cards to Backyard shed as Shed-%d.' % mv)
                  and toast.locator('a').get_attribute('href').endswith('project_id=%d' % shed_id), 'a toast says where they went, with a link (%s)' % toast.inner_text())
            page.wait_for_selector('.w2p-cards-drawer', state='detached')
            check(page.locator('.w2p-cards-card[data-id="%d"]' % mv).count() == 0, 'the card leaves this board and the drawer closes')
            row = sql('select card_project, card_task from cards where card_id = %d' % mv)[0]
            check(int(row[0]) == shed_id and int(row[1]) == 0, 'on the server it is in the new project, without its task')

        print('== repeat')
        page.click('.w2p-cards-card[data-id="%d"]' % c4)
        page.wait_for_selector('.w2p-cards-drawer button:has-text("Repeat this card")')
        page.click('.w2p-cards-drawer button:has-text("Repeat this card")')
        page.wait_for_selector('.w2p-cards-overlay select[aria-label="Repeat"]')
        check(page.locator('.w2p-cards-dialog h3').inner_text() == 'Repeat Moisture test on slab', 'the repeat dialog is headed Repeat and the card name')
        for box in page.locator('.w2p-cards-overlay .w2p-cards-days input').all():
            box.uncheck()
        page.check('.w2p-cards-overlay input[aria-label="Mon"]')
        page.check('.w2p-cards-overlay input[aria-label="Thu"]')
        page.fill('.w2p-cards-overlay input[aria-label="Name of each copy"]', '{name} (week {week})')
        page.click('.w2p-cards-overlay button:has-text("Save")')
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-repeat-summary:has-text("Every Monday and Thursday")')
        text = page.locator('.w2p-cards-drawer').inner_text()
        check('next copy' in text and '(week {week})' in text and 'due dates move with each copy' in text, 'saving a repeat shows it in the drawer')
        check(page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-repeats' % c4).count() == 1, 'the card shows it repeats')
        page.click('.w2p-cards-drawer button:has-text("Change")')
        page.wait_for_selector('.w2p-cards-overlay select[aria-label="Repeat"]')
        check(page.is_checked('.w2p-cards-overlay input[aria-label="Thu"]') and not page.is_checked('.w2p-cards-overlay input[aria-label="Tue"]'),
              'Change opens with the saved days')
        page.select_option('.w2p-cards-overlay select[aria-label="Repeat"]', 'monthly')
        check(page.locator('.w2p-cards-overlay .w2p-cards-days').is_visible() is False
              and page.locator('.w2p-cards-overlay select[aria-label="Day of the month"]').is_visible(), 'switching to monthly shows the day of the month')
        page.click('.w2p-cards-overlay button:has-text("Cancel")')
        if shots:
            page.locator('.w2p-cards-drawer section:has(h3:text("Repeat"))').scroll_into_view_if_needed()
            page.screenshot(path=os.path.join(shots, '3c-repeat.png'))
        page.click('.w2p-cards-drawer button:has-text("Stop repeating")')
        page.wait_for_selector('.w2p-cards-drawer button:has-text("Repeat this card")')
        check(page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-repeats' % c4).count() == 0, 'Stop repeating removes it')
        page.keyboard.press('Escape')
        page.wait_for_selector('.w2p-cards-drawer', state='detached')

        print('== keyboard')
        page.focus('.w2p-cards-card[data-id="%d"]' % c5)
        page.keyboard.press('Enter')
        page.wait_for_selector('.w2p-cards-drawer')
        check(True, 'Enter on a focused card opens it')
        page.select_option('.w2p-cards-drawer .w2p-cards-field:has-text("Status") select', str(statuses['Review']))
        page.wait_for_timeout(800)
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        check(card(board, c5)['status'] == statuses['Review'], 'status menu moves the card without dragging')
        page.keyboard.press('Escape')

        print('== WIP limits')
        board = api.call('board', {'project_id': PROJECT})[1]['data']['board']
        count = lambda name: len([c for c in board['cards'] if c['status'] == statuses[name]])
        page.click('button:has-text("Board settings")')
        page.fill('.w2p-cards-dialog input[aria-label="WIP limit for To Do"]', str(count('To Do') + 1))
        page.fill('.w2p-cards-dialog input[aria-label="WIP limit for In Progress"]', str(count('In Progress')))
        page.fill('.w2p-cards-dialog input[aria-label="WIP limit for Review"]', str(max(1, count('Review') - 1)))
        page.click('.w2p-cards-dialog button:has-text("Save")')
        page.wait_for_selector('.w2p-cards-toast:has-text("Board settings saved")')
        check(page.locator('.w2p-cards-wip.is-over').count() == 1 and page.locator('.w2p-cards-wip.is-at').count() == 1
              and page.locator('.w2p-cards-wip.is-under').count() == 1, 'WIP badges: under, at limit, over')
        if shots:
            page.screenshot(path=os.path.join(shots, '4-wip.png'), full_page=True)

        print('== group by')
        page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'tag')
        page.wait_for_selector('.w2p-cards-column h3:has-text("Framing")')
        check(page.locator('.w2p-cards-column h3').first.inner_text() == 'No tag', 'grouping by tag')
        page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'status')

        print('== status filter')
        page.wait_for_selector('.w2p-cards-column h3:has-text("Done")')
        page.click('.w2p-cards-menu summary')
        page.click('.w2p-cards-menu-quick button:has-text("Open")')
        page.wait_for_timeout(200)
        heads = page.locator('.w2p-cards-column h3').all_inner_texts()
        check('Done' not in heads and 'To Do' in heads and ' '.join(page.locator('.w2p-cards-menu summary').inner_text().split()) == 'Status: Open',
              'Open hides the Done column (%s)' % heads)
        page.click('.w2p-cards-column h3 >> nth=0')
        page.wait_for_timeout(150)
        check(page.locator('.w2p-cards-menu[open]').count() == 0, 'the status menu closes on a click outside it')
        page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'priority')
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-card[data-id="%d"]' % c3).count() == 0 and page.locator('.w2p-cards-card[data-id="%d"]' % c1).count() == 1,
              'grouped by priority, Done cards stay hidden')
        page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'status')
        page.reload()
        page.wait_for_selector('.w2p-cards-column')
        check('Done' not in page.locator('.w2p-cards-column h3').all_inner_texts(), 'the status filter is remembered for this board')
        page.click('.w2p-cards-menu summary')
        page.click('.w2p-cards-menu-quick button:has-text("Closed")')
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-column h3').all_inner_texts() == ['Done'], 'Closed shows only the Done column')
        page.uncheck('.w2p-cards-menu input[data-status="%d"]' % statuses['Done'])
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-column').count() == 0 and page.locator('text=Every status is hidden').count() == 1
              and page.locator('.w2p-cards-menu[open]').count() == 1, 'unticking the last status says so, and the menu stays open')
        page.keyboard.press('Escape')
        page.wait_for_timeout(150)
        check(page.locator('.w2p-cards-menu[open]').count() == 0, 'Escape closes the status menu')
        page.click('.w2p-cards-menu summary')
        page.click('.w2p-cards-menu-quick button:has-text("All")')
        page.wait_for_timeout(200)
        check(page.locator('.w2p-cards-column h3').count() == 5 and page.locator('.w2p-cards-menu.is-active').count() == 0, 'All shows every status again')
        page.keyboard.press('Escape')

        print('== project tab')
        page.goto(BASE + '/index.php?m=projects&a=view&project_id=%d' % PROJECT)
        page.locator('a[id^="toptab_"]', has_text='Cards').click()
        page.wait_for_selector('.w2p-cards.is-compact .w2p-cards-column')
        check(page.locator('.w2p-cards.is-compact .w2p-cards-card').count() >= 6, 'Cards tab on the project view shows the board')
        if shots:
            page.screenshot(path=os.path.join(shots, '5-project-tab.png'), full_page=True)

        print('== task tab')
        page.goto(BASE + '/index.php?m=tasks&a=view&task_id=%d' % tasks[5]['id'])
        page.locator('a[id^="toptab_"]', has_text='Cards').click()
        page.wait_for_selector('.w2p-cards-tasktab')
        rows = page.locator('.w2p-cards-tasktable tbody tr').all_inner_texts()
        check(any('Confirm truss delivery' in r for r in rows) and any('Frame interior walls' in r for r in rows), 'Cards tab on the task view lists its cards')
        page.select_option('.w2p-cards-tasktab-bar select[aria-label="Show"]', 'closed')
        page.wait_for_selector('.w2p-cards-tasktab')
        rows = page.locator('.w2p-cards-tasktable tbody tr').all_inner_texts()
        check(rows and all('Done' in r for r in rows) and any('Frame interior walls' in r for r in rows), 'Show: closed cards lists only finished ones')
        page.select_option('.w2p-cards-tasktab-bar select[aria-label="Show"]', 'open')
        page.wait_for_selector('.w2p-cards-tasktab')
        rows = page.locator('.w2p-cards-tasktable tbody tr').all_inner_texts()
        check(rows and not any('Done' in r for r in rows) and any('Confirm truss delivery' in r for r in rows), 'Show: open cards hides finished ones')
        page.select_option('.w2p-cards-tasktab-bar select[aria-label="Show"]', 'all')
        page.wait_for_selector('.w2p-cards-tasktab')
        if shots:
            page.screenshot(path=os.path.join(shots, '6-task-tab.png'), full_page=True)

        print('== all projects')
        other = sql("select project_id from projects where project_short_name = 'Shed'")
        other = int(other[0][0]) if other else 0
        if other:
            shed = api.call('create', {'project_id': other, 'fields': {'name': 'Frame shed walls %d' % c1, 'status': statuses['To Do']}})[1]['data']['created']
        page.goto(BASE + '/index.php?m=cards&project_id=-1')
        page.wait_for_selector('.w2p-cards-column')
        names = page.locator('.w2p-cards-project').all_inner_texts()
        check(len(set(names)) >= (2 if other else 1), 'cards from several projects, each showing its project (%s)' % sorted(set(names)))
        check(page.locator('.w2p-cards-add').count() == 0 and page.locator('.w2p-cards-wip').count() == 0, 'no inline add or WIP badges across projects')
        c1_card = page.locator('.w2p-cards-card[data-id="%d"]' % c1)
        check(c1_card.locator('.w2p-cards-titlerow .w2p-cards-due').inner_text().startswith('Nov 12'), 'due date sits on the title line')
        check(('#%d' % c1) not in c1_card.inner_text() and 'CedarLane-' not in c1_card.inner_text(), 'no card number on the all-projects board')
        c3_row = page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-projectrow' % c3)
        check(c3_row.locator('.w2p-cards-project').count() == 1 and c3_row.locator('.w2p-cards-subcount').count() == 1, 'subcard count sits on the project line')
        page.click('.w2p-cards-card[data-id="%d"]' % c1)
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-pair')
        tops = page.locator('.w2p-cards-drawer .w2p-cards-pair').first.locator('.w2p-cards-field').evaluate_all('els => els.map(e => Math.round(e.getBoundingClientRect().top))')
        check(len(tops) == 2 and tops[0] == tops[1], 'drawer: status and priority share a line')
        page.keyboard.press('Escape')
        page.wait_for_selector('.w2p-cards-drawer', state='detached')
        groups = page.locator('.w2p-cards-toolbar select[aria-label="Group by"] option').all_inner_texts()
        check('Project' in groups and 'Linked task' not in groups, 'group by project instead of linked task')
        if shots:
            page.screenshot(path=os.path.join(shots, '7-all-projects.png'))
        if other:
            src = page.locator('.w2p-cards-card[data-id="%d"]' % shed)
            review = page.locator('.w2p-cards-column', has=page.locator('h3', has_text='Review')).locator('.w2p-cards-list')
            drag(page, src, review)
            page.wait_for_timeout(800)
            row = sql('select card_status, card_project from cards where card_id = %d' % shed)[0]
            check(int(row[0]) == statuses['Review'] and int(row[1]) == other, 'dragging changes the status; the project stays')
            page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'project')
            page.wait_for_selector('.w2p-cards-column h3:has-text("Backyard shed")')
            src = page.locator('.w2p-cards-card[data-id="%d"]' % shed)
            home_col = page.locator('.w2p-cards-column', has=page.locator('h3', has_text='Build Family Home')).locator('.w2p-cards-list')
            drag(page, src, home_col)
            page.wait_for_timeout(800)
            check(int(sql('select card_project from cards where card_id = %d' % shed)[0][0]) == other, 'a card can\'t be dragged into another project')
            check(page.locator('.w2p-cards-column', has=page.locator('h3', has_text='Backyard shed')).locator('.w2p-cards-card[data-id="%d"]' % shed).count() == 1, 'and it stays in its project\'s column')
            page.select_option('.w2p-cards-toolbar select[aria-label="Group by"]', 'status')
        page.click('.w2p-cards-toolbar button:has-text("+ New card")')
        check(page.locator('.w2p-cards-dialog select[aria-label="Project"]').count() == 1, 'new card asks for the project')
        page.click('.w2p-cards-dialog button:has-text("Create")')
        check('Pick a project' in page.locator('.w2p-cards-error').inner_text(), 'and requires one')
        page.click('.w2p-cards-dialog button:has-text("Cancel")')
        page.click('.w2p-cards-toolbar button:has-text("Default settings")')
        check(page.locator('.w2p-cards-dialog h3').inner_text() == 'Default board settings', 'administrators edit the default settings here')
        page.click('.w2p-cards-dialog button:has-text("Cancel")')

        print('== checklist')
        page.goto(BASE + '/index.php?m=cards&project_id=%d' % PROJECT)
        page.wait_for_selector('.w2p-cards-column')
        page.evaluate("window.localStorage.removeItem('w2p-cards-hide-checked')")
        page.click('.w2p-cards-card[data-id="%d"]' % c6)
        page.wait_for_selector('.w2p-cards-drawer h3:has-text("Checklist")')
        add = '.w2p-cards-drawer input[data-focus="checklist-add"]'
        items = '.w2p-cards-drawer .w2p-cards-item'
        page.fill(add, 'Snap chalk lines')
        page.keyboard.press('Enter')
        page.wait_for_selector(items)
        check(page.locator(items).count() == 1, 'Enter adds an item')
        check(page.evaluate('document.activeElement && document.activeElement.dataset.focus') == 'checklist-add'
              and page.input_value(add) == '', 'the add field is empty and keeps focus, for the next item')
        # A paste of several lines adds one item per line.
        page.evaluate("""(sel) => {
            const input = document.querySelector(sel);
            const data = new DataTransfer();
            data.setData('text/plain', 'Set bottom plates\\nRaise the walls\\n\\nBrace the corners');
            input.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
        }""", add)
        page.wait_for_function("document.querySelectorAll('.w2p-cards-drawer .w2p-cards-item').length === 4")
        texts = page.locator(items + ' .w2p-cards-item-text').all_inner_texts()
        check(texts == ['Snap chalk lines', 'Set bottom plates', 'Raise the walls', 'Brace the corners'], 'pasting several lines adds one item per line (%s)' % texts)
        check(page.locator('.w2p-cards-drawer h3:has-text("Checklist (0 of 4 done)")').count() == 1, 'the heading counts the items')
        badge = page.locator('.w2p-cards-card[data-id="%d"] .w2p-cards-checkcount' % c6)
        check(badge.inner_text() == '☑ 0/4', 'the board card shows a checklist badge (%s)' % badge.inner_text())

        page.locator(items).nth(1).locator('input[type=checkbox]').check()
        page.wait_for_selector('.w2p-cards-drawer h3:has-text("Checklist (1 of 4 done)")')
        check(page.locator(items).nth(1).get_attribute('class').find('is-done') >= 0, 'ticking an item marks it done')
        check(badge.inner_text() == '☑ 1/4', 'and the badge counts it')
        check(page.locator('.w2p-cards-drawer .w2p-cards-progress').get_attribute('aria-valuenow') == '1', 'the progress bar follows')

        # Edit an item's text in place.
        page.locator(items).nth(0).locator('.w2p-cards-item-text').click()
        page.fill('.w2p-cards-drawer input[data-focus="item-edit"]', 'Snap chalk lines on the slab')
        page.keyboard.press('Enter')
        page.wait_for_selector(items + ' .w2p-cards-item-text:has-text("Snap chalk lines on the slab")')
        check(True, 'clicking an item\'s text edits it; Enter saves')
        page.locator(items).nth(0).locator('.w2p-cards-item-text').click()
        page.fill('.w2p-cards-drawer input[data-focus="item-edit"]', 'Never mind')
        page.keyboard.press('Escape')
        page.wait_for_timeout(300)
        check(page.locator('.w2p-cards-drawer').count() == 1 and page.locator(items).nth(0).inner_text().find('Snap chalk lines on the slab') >= 0,
              'Escape cancels the edit and keeps the drawer open')

        # Hide checked items, kept per browser.
        page.click('.w2p-cards-drawer button:has-text("Hide checked items")')
        check(page.locator(items).count() == 3, 'hide checked items')
        page.click('.w2p-cards-drawer button:has-text("Show checked items (1)")')
        check(page.locator(items).count() == 4, 'and show them again')

        # Reorder with the handle: the last item to the top.
        handle = page.locator(items).nth(3).locator('.w2p-cards-handle')
        drag(page, handle, page.locator(items).nth(0))
        page.wait_for_function("document.querySelector('.w2p-cards-drawer .w2p-cards-item .w2p-cards-item-text').textContent === 'Brace the corners'")
        server = [i['text'] for i in api.call('card', {'card_id': c6})[1]['data']['card']['checklist_items']]
        check(server[0] == 'Brace the corners', 'dragging the handle reorders the items on the server (%s)' % server)

        page.locator(items).filter(has_text='Raise the walls').locator('.w2p-cards-x').click()
        page.wait_for_function("document.querySelectorAll('.w2p-cards-drawer .w2p-cards-item').length === 3")
        check(True, '× removes an item')
        activity = page.locator('.w2p-cards-drawer .w2p-cards-activity-text').all_inner_texts()
        check(any('removed "Raise the walls" from the checklist' in a for a in activity)
              and any('completed "Set bottom plates"' in a for a in activity)
              and any('added "Brace the corners" to the checklist' in a for a in activity), 'the activity log reads each change')
        evil_item = '<b onmouseover="window.__xss=2">bold</b>'
        page.fill(add, evil_item)
        page.keyboard.press('Enter')
        page.wait_for_selector(items + ' .w2p-cards-item-text:has-text("onmouseover")')
        check(page.locator('.w2p-cards-drawer .w2p-cards-item-text b').count() == 0, 'item text is shown as text, not markup')
        if shots:
            page.screenshot(path=os.path.join(shots, '9-checklist.png'))

        # Due dates on items: "+ Date" shows a date field; a past date on an
        # open item is overdue, on the item and on the board card's badge.
        yesterday = (__import__('datetime').date.today() - __import__('datetime').timedelta(days=1)).isoformat()
        first_item = page.locator(items).nth(0)
        first_item.hover()
        first_item.locator('button.w2p-cards-item-date').click()
        page.fill('.w2p-cards-drawer input[data-focus="item-date"]', yesterday)
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-item-date.is-overdue')
        server_items = api.call('card', {'card_id': c6})[1]['data']['card']['checklist_items']
        check(server_items[0]['due'] == yesterday, 'an item gets a due date from its date field')
        check(page.locator('.w2p-cards-drawer .w2p-cards-item').nth(0).locator('.w2p-cards-item-date').get_attribute('class').find('is-overdue') >= 0,
              'an open item past its date shows as overdue')
        check('is-overdue' in badge.get_attribute('class') and '1 overdue' in badge.get_attribute('title'), 'and the board badge says so')
        page.locator(items).nth(0).locator('button.w2p-cards-item-date').click()
        page.fill('.w2p-cards-drawer input[data-focus="item-date"]', '')
        page.wait_for_function("!document.querySelector('.w2p-cards-drawer .w2p-cards-item .w2p-cards-item-date.has-date')")
        check(api.call('card', {'card_id': c6})[1]['data']['card']['checklist_items'][0]['due'] == '', 'clearing the field removes the date')
        check(any('cleared the due date of' in a for a in page.locator('.w2p-cards-drawer .w2p-cards-activity-text').all_inner_texts()),
              'the log reads the date change')
        # A date after the card's own due date saves, with a warning.
        today = __import__('datetime').date.today()
        card_due = (today + __import__('datetime').timedelta(days=3)).isoformat()
        later = (today + __import__('datetime').timedelta(days=5)).isoformat()
        b6 = card(api.call('board', {'project_id': PROJECT})[1]['data']['board'], c6)
        api.call('update', {'card_id': c6, 'version': b6['version'], 'fields': {'due': card_due}})
        page.locator(items).nth(0).hover()
        page.locator(items).nth(0).locator('button.w2p-cards-item-date').click()
        page.fill('.w2p-cards-drawer input[data-focus="item-date"]', later)
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-item-date.is-late')
        late_chip = page.locator('.w2p-cards-drawer .w2p-cards-item-date.is-late')
        check(api.call('card', {'card_id': c6})[1]['data']['card']['checklist_items'][0]['due'] == later
              and 'After the card\'s due date' in late_chip.get_attribute('title'), 'a date after the card\'s due date saves, with a warning')

        # Closing the card with open items warns, and moves on "Move anyway".
        page.select_option('.w2p-cards-drawer label:has-text("Status") select', str(statuses['Done']))
        page.wait_for_selector('.w2p-cards-dialog:has-text("still open")')
        check('3 checklist items are still open.' in page.locator('.w2p-cards-dialog').inner_text(), 'closing a card with open items warns')
        page.click('.w2p-cards-dialog button:has-text("Move anyway")')
        page.wait_for_timeout(800)
        check(card(api.call('board', {'project_id': PROJECT})[1]['data']['board'], c6)['status'] == statuses['Done'], 'and the move goes through')
        page.keyboard.press('Escape')

        print('== calendar')
        today = __import__('datetime').date.today().isoformat()
        api.call('update', {'card_id': c4, 'version': card(api.call('board', {'project_id': PROJECT})[1]['data']['board'], c4)['version'], 'fields': {'due': today, 'owner': 1}})
        page.goto(BASE + '/index.php?m=events')
        link = page.locator('a[href="?m=cards&card=%d"]' % c4)
        check(link.count() == 1, 'the card shows on the month view on its due date')
        check(link.inner_text().strip() == 'Moisture test on slab', 'with just its name (%s)' % link.inner_text().strip())
        link.click()
        page.wait_for_selector('.w2p-cards-drawer')
        page.wait_for_selector('.w2p-cards-drawer input[aria-label="Card name"]')
        check(page.input_value('.w2p-cards-drawer input[aria-label="Card name"]') == 'Moisture test on slab', 'clicking it opens the card')

        print('== console')
        check(not errors, 'no browser errors (%s)' % errors[:3])
        browser.close()

    print()
    print('%d failure(s)' % len(failures) if failures else 'all UI checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
