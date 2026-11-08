"""Checks the 0.5.0 board options against the web2project demo data: links
and Markdown in descriptions and comments, card aging, and the new-card
highlight, each through the API and in the browser (Playwright + Chromium).

    W2P_DIR=/path/to/web2project python3 tests/features_test.py [--shots DIR]

Changes the demo project's board settings while it runs and puts them back
at the end.
"""
import argparse
import json
import os
import secrets
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from api_test import Client, check, failures, sql, card, PROJECT, BASE  # noqa: E402

PASSWORD = os.environ.get('W2P_ADMIN_PASS', 'passw0rd')

DESCRIPTION = '\n'.join([
    'See https://example.com/specs. Or www.example.org, or mail bob@example.com.',
    'Not links: notes.md, Shed-42, [bad](javascript:alert(1)), [data](data:text/html,x)',
    '<img src=x onerror="window.__xss=1"> **bold** _italic_',
    '',
    '- first',
    '- second',
    '',
    '![photo](https://example.com/a.png) [docs](https://example.com/docs)',
])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--shots', default='')
    args = parser.parse_args()
    shots = args.shots
    if shots:
        os.makedirs(shots, exist_ok=True)

    admin = Client('admin', PASSWORD)
    board = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
    statuses = {s['name']: s['id'] for s in board['statuses']}
    tag = secrets.token_hex(3)
    saved = sql('select settings_json from card_settings where settings_project = %d' % PROJECT)
    saved_defaults = sql('select settings_json from card_settings where settings_project = 0')

    def settings(**groups):
        """Saves the project's settings with these feature groups changed."""
        current = admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']
        for group, values in groups.items():
            current[group] = dict(current[group], **values)
        code, body = admin.call('settings', {'project_id': PROJECT, 'settings': current})
        assert code == 200, body
        return body['data']['board']['settings']

    def mk(name, status='To Do', parent=0, **fields):
        fields.update({'name': '%s %s' % (name, tag), 'status': statuses[status]})
        code, body = admin.call('create', {'project_id': PROJECT, 'parent': parent, 'fields': fields})
        assert code == 200, body
        return body['data']['created']

    def version(card_id):
        return int(sql('select card_version from cards where card_id = %d' % card_id)[0][0])

    def describe(card_id, text):
        code, body = admin.call('update', {'card_id': card_id, 'version': version(card_id), 'fields': {'description': text}})
        assert code == 200, body

    def description(card_id):
        return admin.call('card', {'card_id': card_id})[1]['data']['card']['description']

    print('== settings')
    sql('delete from card_settings where settings_project in (0, %d)' % PROJECT)
    s = admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']
    check(s['links'] == {'mode': 'links'}, 'links show as links from the start (%s)' % s['links'])
    check(s['aging'] == {'enabled': False, 'style': 'regular', 'days': 7}, 'aging is off from the start')
    check(s['highlight'] == {'enabled': False, 'seconds': 60, 'color': 'yellow'}, 'the highlight is off from the start')
    old = {'columns': {}, 'fields': {'due': False}}
    sql("insert into card_settings (settings_project, settings_json) values (%d, '%s')" % (PROJECT, json.dumps(old)))
    s = admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']
    check(s['links']['mode'] == 'links' and s['fields']['due'] is False, 'settings saved before 0.5.0 get links too')
    code, body = admin.call('settings', {'project_id': PROJECT, 'settings': {
        'links': {'mode': '<b>'}, 'aging': {'enabled': 1, 'style': 'sepia', 'days': 500},
        'highlight': {'enabled': 'yes', 'seconds': 1, 'color': 'red'}}})
    s = body['data']['board']['settings'] if code == 200 else {}
    check(s.get('links') == {'mode': 'links'} and s['aging'] == {'enabled': True, 'style': 'regular', 'days': 90}
          and s['highlight'] == {'enabled': True, 'seconds': 10, 'color': 'yellow'},
          'bad values are reset or clamped (%s)' % {k: s.get(k) for k in ('links', 'aging', 'highlight')})
    sql('delete from card_settings where settings_project = %d' % PROJECT)
    admin.call('settings', {'project_id': 0, 'settings': {'links': {'mode': 'markdown'}, 'aging': {'enabled': True, 'days': 3}}})
    s = admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']
    check(s['links']['mode'] == 'markdown' and s['aging']['days'] == 3 and s['highlight']['enabled'] is False,
          'a project without its own settings takes them from the defaults')
    sql('delete from card_settings where settings_project = 0')
    settings(links={'mode': 'links'}, aging={'enabled': False}, highlight={'enabled': False})

    linked = mk('Window specs')
    describe(linked, DESCRIPTION)
    check(description(linked) == DESCRIPTION, 'the description is stored exactly as typed')

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1400})
        errors = []
        page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda d: d.dismiss())
        # Links open in a new tab; the test only checks where they point.
        page.context.on('page', lambda other: other.close())

        page.goto(BASE + '/index.php')
        page.fill('input[name=username]', 'admin')
        page.fill('input[name=password]', PASSWORD)
        page.click('input[type=submit], button[type=submit]')
        page.wait_for_load_state('networkidle')

        def open_board():
            page.goto(BASE + '/index.php?m=cards&project_id=%d' % PROJECT)
            page.wait_for_selector('.w2p-cards-column')

        def open_card(card_id):
            page.click('.w2p-cards-card[data-id="%d"]' % card_id)
            page.wait_for_selector('.w2p-cards-drawer input[aria-label="Card name"]')

        def close_card():
            page.keyboard.press('Escape')
            page.wait_for_selector('.w2p-cards-drawer', state='detached')

        print('== links only')
        open_board()
        open_card(linked)
        view = page.locator('.w2p-cards-drawer .w2p-cards-description')
        hrefs = view.locator('a').evaluate_all('(links) => links.map((a) => [a.getAttribute("href"), a.target, a.rel])')
        check([h[0] for h in hrefs] == ['https://example.com/specs', 'http://www.example.org', 'mailto:bob@example.com',
                                         'https://example.com/a.png', 'https://example.com/docs'],
              'web, www and email addresses are links; nothing else is (%s)' % [h[0] for h in hrefs])
        check(all(h[1] == '_blank' and h[2] == 'noopener noreferrer nofollow' for h in hrefs), 'they open in a new tab, without referrer')
        check(view.inner_text() == DESCRIPTION, 'the rest is the text as typed, spaces and line breaks included')
        check(page.evaluate('window.__xss') is None and view.locator('img').count() == 0, 'markup in the text stays text')

        print('== editing')
        view.locator('a').first.click()
        page.wait_for_timeout(300)
        check(page.locator('.w2p-cards-drawer textarea[aria-label="Description"]').count() == 0, 'clicking a link doesn\'t start editing')
        view.click(position={'x': 5, 'y': 5})
        box = page.locator('.w2p-cards-drawer textarea[aria-label="Description"]')
        box.wait_for()
        check(box.evaluate('(b) => b === document.activeElement') and box.input_value() == DESCRIPTION, 'clicking the text edits it')
        check(page.locator('.w2p-cards-drawer .w2p-cards-hint:has-text("Markdown:")').count() == 0, 'no Markdown hint in links mode')
        box.press('End')
        box.type(' Cancel me')
        box.press('Escape')
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-description')
        check(page.locator('.w2p-cards-drawer').count() == 1 and description(linked) == DESCRIPTION, 'Esc puts it back without saving or closing the card')
        page.locator('.w2p-cards-drawer .w2p-cards-description').focus()
        page.keyboard.press('Enter')
        box.wait_for()
        box.press('Control+End')
        box.type('\nMore at https://example.net')
        page.click('.w2p-cards-drawer .w2p-cards-drawer-key')
        page.wait_for_selector('.w2p-cards-drawer .w2p-cards-description a[href="https://example.net"]')
        check(description(linked) == DESCRIPTION + '\nMore at https://example.net', 'Enter edits too, and leaving the box saves')
        describe(linked, DESCRIPTION)
        code, body = admin.call('comment', {'card_id': linked, 'text': 'Spec sheet: https://example.com/sheet **not bold**'})
        empty = mk('No description yet')
        close_card()
        open_board()
        open_card(linked)
        comment = page.locator('.w2p-cards-drawer .w2p-cards-activity.is-comment').first
        check(comment.locator('a[href="https://example.com/sheet"]').count() == 1 and '**not bold**' in comment.inner_text(),
              'comments show links the same way')
        close_card()
        open_card(empty)
        check(page.locator('.w2p-cards-drawer .w2p-cards-description.is-empty').inner_text() == 'Add a description', 'an empty description says so')
        close_card()

        print('== markdown')
        settings(links={'mode': 'markdown'})
        open_board()
        open_card(linked)
        view = page.locator('.w2p-cards-drawer .w2p-cards-description')
        check(view.locator('strong').inner_text() == 'bold' and view.locator('em').inner_text() == 'italic'
              and view.locator('li').count() == 2, 'Markdown: bold, italic and lists')
        hrefs = view.locator('a').evaluate_all('(links) => links.map((a) => a.getAttribute("href"))')
        check(hrefs == ['https://example.com/specs', 'http://www.example.org', 'mailto:bob@example.com',
                        'https://example.com/a.png', 'https://example.com/docs'], 'links, but no javascript: or data: ones (%s)' % hrefs)
        check('[bad](javascript:alert(1))' in view.inner_text() and '<img src=x' in view.inner_text(), 'unsafe links and HTML show as text')
        check(view.locator('img, script, iframe').count() == 0 and page.evaluate('window.__xss') is None, 'no images and nothing runs')
        comment = page.locator('.w2p-cards-drawer .w2p-cards-activity.is-comment').first
        check(comment.locator('strong').inner_text() == 'not bold', 'comments are Markdown too')
        view.click(position={'x': 5, 'y': 5})
        page.wait_for_selector('.w2p-cards-drawer textarea[aria-label="Description"]')
        check(page.locator('.w2p-cards-drawer .w2p-cards-hint:has-text("Markdown:")').count() == 1, 'editing shows a Markdown hint')
        page.keyboard.press('Escape')
        if shots:
            page.screenshot(path=os.path.join(shots, 'markdown.png'))
        close_card()

        print('== off')
        settings(links={'mode': 'off'})
        open_board()
        open_card(linked)
        check(page.locator('.w2p-cards-drawer textarea[aria-label="Description"]').input_value() == DESCRIPTION
              and page.locator('.w2p-cards-drawer .w2p-cards-description').count() == 0, 'off: the plain textarea, as before')
        comment_text = page.locator('.w2p-cards-drawer .w2p-cards-activity.is-comment .w2p-cards-activity-text').first.inner_text()
        check(comment_text.endswith('commented: Spec sheet: https://example.com/sheet **not bold**'), 'and comments as plain text')
        close_card()

        print('== settings dialog')
        page.click('.w2p-cards-toolbar button:has-text("Board settings")')
        mode = page.locator('.w2p-cards-dialog select[aria-label="Links in descriptions and comments"]')
        check(mode.input_value() == 'off', 'the dialog shows the links setting')
        mode.select_option('markdown')
        page.click('.w2p-cards-dialog button:has-text("Save")')
        page.wait_for_selector('.w2p-cards-toast:has-text("Board settings saved")')
        s = admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']
        check(s['links']['mode'] == 'markdown', 'and saves it')

        print('== console')
        check(not errors, 'no browser errors (%s)' % errors[:3])
        browser.close()

    # Put the board settings back as they were.
    sql('delete from card_settings where settings_project in (0, %d)' % PROJECT)
    for project, rows in ((PROJECT, saved), (0, saved_defaults)):
        if rows:
            sql("insert into card_settings (settings_project, settings_json) values (%d, '%s')" % (project, rows[0][0].replace("'", "''")))

    print()
    print('%d failure(s)' % len(failures) if failures else 'all feature checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
