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

    def back(card_id, days):
        """Makes a card's last activity `days` days (and an hour) ago."""
        sql('update cards set card_touched = utc_timestamp() - interval %d day - interval 1 hour where card_id = %d' % (days, card_id))

    def touched_days(card_id):
        return int(sql('select timestampdiff(day, card_touched, utc_timestamp()) from cards where card_id = %d' % card_id)[0][0])

    def aged(card_id):
        b = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
        c = card(b, card_id)
        return c.get('age_stage'), c.get('age_days')

    print('== aging: what counts as activity')
    top = mk('Kitchen cabinets')
    sub = mk('Pick cabinet hardware', parent=top)
    subsub = mk('Order hinges', parent=sub)
    other = mk('Paint the shed')
    for c in (top, sub, subsub, other):
        back(c, 30)
    admin.call('comment', {'card_id': subsub, 'text': 'Ordered.'})
    check([touched_days(c) for c in (subsub, sub, top, other)] == [0, 0, 0, 30], 'a comment on a sub-subcard counts for it, its parent and the top card')
    b = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
    todo = [c for c in b['cards'] if c['status'] == statuses['To Do'] and c['id'] != other]
    admin.call('move', {'card_id': other, 'version': version(other), 'group': 'status', 'value': None, 'before': 0, 'after': todo[0]['id']})
    admin.call('card', {'card_id': other})
    check(touched_days(other) == 30, 'reordering a card in its column or opening it doesn\'t')
    admin.call('move', {'card_id': other, 'version': version(other), 'group': 'status', 'value': statuses['In Progress'], 'before': 0, 'after': 0})
    check(touched_days(other) == 0, 'moving it to another column does')
    for field, call in (('tag', lambda c: admin.call('tag_add', {'card_id': c, 'name': 'aging-' + tag})),
                        ('field edit', lambda c: admin.call('update', {'card_id': c, 'version': version(c), 'fields': {'priority': 1}}))):
        back(other, 30)
        call(other)
        check(touched_days(other) == 0, 'so does a %s' % field)
    check(aged(other) == (None, None), 'boards without aging send no ages')

    print('== aging: stages')
    settings(aging={'enabled': True, 'days': 7})
    stages = {}
    for days in (6, 7, 14, 28):
        stages[days] = mk('Aged %d days' % days)
        back(stages[days], days)
    check([aged(stages[d]) for d in (6, 7, 14, 28)] == [(0, 6), (1, 7), (2, 14), (3, 28)], 'stages at 7, 14 and 28 days (%s)' % [aged(stages[d]) for d in (6, 7, 14, 28)])
    settings(aging={'days': 3})
    check(aged(stages[6])[0] == 2, 'and at 3, 6 and 12 days when it starts after 3')
    settings(aging={'days': 7})
    ever = mk('House rules')
    admin.call('update', {'card_id': ever, 'version': version(ever), 'fields': {'evergreen': True}})
    back(ever, 60)
    check(aged(ever) == (0, 60), 'Evergreen cards don\'t age')
    log = admin.call('card', {'card_id': ever})[1]['data']['card']['activity']
    check(log[0]['field'] == 'evergreen' and log[0]['new'] == 'Evergreen', 'marking a card Evergreen is in its activity')
    done = mk('Finished long ago', status='Done')
    back(done, 60)
    check(aged(done) == (0, 60), 'neither do Done cards')

    print('== new-card highlight')
    fresh = mk('Fresh off the truck')
    check('new_seconds' not in card(admin.call('board', {'project_id': PROJECT})[1]['data']['board'], fresh), 'boards without the highlight send no new_seconds')
    settings(highlight={'enabled': True, 'seconds': 60, 'color': 'yellow'})
    sql('update cards set card_created = utc_timestamp() - interval 1 day where card_id = %d' % stages[28])
    b = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
    check(0 <= card(b, fresh)['new_seconds'] < 10, 'a card made just now is new (%s s)' % card(b, fresh)['new_seconds'])
    check(card(b, stages[28])['new_seconds'] is None, 'an older one isn\'t')
    sql('update cards set card_created = utc_timestamp() - interval 61 second where card_id = %d' % fresh)
    check(card(admin.call('board', {'project_id': PROJECT})[1]['data']['board'], fresh)['new_seconds'] is None, 'a card stops being new after the set time')
    settings(highlight={'enabled': False})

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

        print('== aging on the board')
        open_board()
        old = page.locator('.w2p-cards-card[data-id="%d"]' % stages[28])
        check(old.get_attribute('class').split()[-1] == 'is-age-3' and old.get_attribute('title') == 'No activity for 28 days',
              'an old card fades and says why')
        check(old.evaluate('(n) => getComputedStyle(n).opacity') == '0.4', 'faded to 40%')
        old.hover()
        check(old.evaluate('(n) => getComputedStyle(n).opacity') == '1', 'and shows in full under the mouse')
        check(page.locator('.w2p-cards-card[data-id="%d"]' % stages[6]).get_attribute('data-age') is None, 'a newer card doesn\'t')
        page.check('.w2p-cards-toolbar input[aria-label="Only aging cards"]')
        shown = page.locator('.w2p-cards-card').evaluate_all('(cards) => cards.map((c) => +c.getAttribute("data-age") || 0)')
        check(shown and min(shown) >= 1, 'Aging only shows just the aging cards (%d)' % len(shown))
        page.uncheck('.w2p-cards-toolbar input[aria-label="Only aging cards"]')
        open_card(stages[14])
        line = page.locator('.w2p-cards-drawer .w2p-cards-touched').inner_text()
        check(line.startswith('Last activity ') and line.endswith(', 14 days ago'), 'the card says when it last saw activity (%s)' % line)
        page.check('.w2p-cards-drawer input[aria-label="Doesn\'t age (Evergreen)"]')
        page.wait_for_selector('.w2p-cards-evergreen-note')
        check(page.locator('.w2p-cards-card[data-id="%d"]' % stages[14]).get_attribute('data-age') is None
              and int(sql('select card_evergreen from cards where card_id = %d' % stages[14])[0][0]) == 1, 'Evergreen stops it aging')
        close_card()
        settings(aging={'style': 'pirate'})
        open_board()
        pirate = page.locator('.w2p-cards-card[data-id="%d"]' % stages[28])
        check('is-pirate' in pirate.get_attribute('class') and pirate.evaluate('(n) => getComputedStyle(n).clipPath') != 'none'
              and pirate.evaluate('(n) => getComputedStyle(n).opacity') == '1', 'Pirate: yellowed and torn instead of faded')
        if shots:
            pirate.scroll_into_view_if_needed()
            page.locator('.w2p-cards-column', has=pirate).screenshot(path=os.path.join(shots, 'pirate.png'))
        page.click('.w2p-cards-toolbar button:has-text("Board settings")')
        check(page.locator('.w2p-cards-dialog input[aria-label="Age cards"]').is_checked()
              and page.locator('.w2p-cards-dialog select[aria-label="Aging style"]').input_value() == 'pirate', 'the dialog shows the aging settings')
        page.uncheck('.w2p-cards-dialog input[aria-label="Age cards"]')
        check(page.locator('.w2p-cards-dialog input[aria-label="Start aging after (days)"]').is_disabled(), 'its options switch off with it')
        page.click('.w2p-cards-dialog button:has-text("Save")')
        page.wait_for_selector('.w2p-cards-toast:has-text("Board settings saved")')
        check(page.locator('.w2p-cards-card[data-age]').count() == 0 and page.locator('input[aria-label="Only aging cards"]').count() == 0,
              'turning aging off shows every card as normal')

        print('== highlight on the board')
        settings(highlight={'enabled': True, 'seconds': 60, 'color': 'yellow'})
        open_board()
        page.click('.w2p-cards-toolbar button:has-text("+ New card")')
        page.fill('.w2p-cards-dialog input[aria-label="Card name"]', 'Just made %s' % tag)
        page.click('.w2p-cards-dialog button:has-text("Create")')
        made = page.locator('.w2p-cards-card.is-new:has-text("Just made %s")' % tag)
        made.wait_for()
        style = made.evaluate('(n) => { const s = getComputedStyle(n); return [s.animationName, s.backgroundColor, n.getAttribute("aria-label")]; }')
        check(style[0] == 'w2p-cards-new' and style[1] != 'rgb(255, 255, 255)' and style[2].endswith(', new'),
              'a new card starts highlighted and fading (%s)' % style)
        delay = lambda: float(made.evaluate('(n) => n.style.getPropertyValue("--cards-new-delay")').rstrip('s'))
        first = delay()
        page.wait_for_timeout(1500)
        page.click('.w2p-cards-toolbar input[type=checkbox]:near(:text("Subcards as cards"))')
        page.click('.w2p-cards-toolbar input[type=checkbox]:near(:text("Subcards as cards"))')
        made = page.locator('.w2p-cards-card.is-new:has-text("Just made %s")' % tag)
        check(delay() <= first - 1.2, 'redrawing the board carries on with the fade (%.1f s, then %.1f s)' % (first, delay()))
        made_id = int(made.get_attribute('data-id'))
        sql('update cards set card_created = utc_timestamp() - interval 30 second where card_id = %d' % made_id)
        open_board()
        late = page.locator('.w2p-cards-card[data-id="%d"]' % made_id)
        check(-32 < float(late.evaluate('(n) => n.style.getPropertyValue("--cards-new-delay")').rstrip('s')) <= -29.5,
              'someone loading the board later sees it partway through the fade')
        top = mk('Weekly list')
        mk('Order lumber', parent=top)
        sql('update cards set card_created = utc_timestamp() - interval 1 hour where card_id in (%d, %d)' % (top, top + 1))
        code, body = admin.call('copy', {'card_id': top})
        open_board()
        copies = [body['data']['created'], body['data']['created'] + 1]
        check(all('is-new' in page.locator('.w2p-cards-card[data-id="%d"]' % c).get_attribute('class') for c in copies)
              and 'is-new' not in page.locator('.w2p-cards-card[data-id="%d"]' % top).get_attribute('class'),
              'a deep copy highlights every card it makes, not the original')
        settings(highlight={'seconds': 10, 'color': 'green'})
        short = mk('Short highlight')
        open_board()
        green = page.locator('.w2p-cards-card[data-id="%d"]' % short)
        check('is-new-green' in green.get_attribute('class'), 'in the chosen color')
        page.wait_for_timeout(11000)
        check('is-new' not in green.get_attribute('class') and not green.get_attribute('aria-label').endswith(', new'),
              'and back to normal when the time is up')
        if shots:
            settings(highlight={'seconds': 60, 'color': 'yellow'})
            mk('Measure the deck')
            open_board()
            page.wait_for_timeout(1000)
            page.locator('.w2p-cards-column', has=page.locator('h3', has_text='To Do')).locator('.w2p-cards-card').last.scroll_into_view_if_needed()
            page.locator('.w2p-cards-column', has=page.locator('h3', has_text='To Do')).locator('.w2p-cards-card').last.screenshot(path=os.path.join(shots, 'new-card.png'))

        calm = browser.new_page(viewport={'width': 1500, 'height': 1400}, reduced_motion='reduce')
        calm.goto(BASE + '/index.php')
        calm.fill('input[name=username]', 'admin')
        calm.fill('input[name=password]', PASSWORD)
        calm.click('input[type=submit], button[type=submit]')
        calm.wait_for_load_state('networkidle')
        settings(highlight={'seconds': 60, 'color': 'yellow'})
        still = mk('No motion please')
        calm.goto(BASE + '/index.php?m=cards&project_id=%d' % PROJECT)
        calm.wait_for_selector('.w2p-cards-card[data-id="%d"].is-new' % still)
        style = calm.locator('.w2p-cards-card[data-id="%d"]' % still).evaluate('(n) => { const s = getComputedStyle(n); return [s.animationName, s.backgroundColor]; }')
        check(style == ['none', 'rgb(255, 241, 184)'], 'with reduced motion it stays highlighted without fading (%s)' % style)
        calm.close()

        open_board()
        page.click('.w2p-cards-toolbar button:has-text("Board settings")')
        check(page.locator('.w2p-cards-dialog input[aria-label="Highlight new cards"]').is_checked()
              and page.locator('.w2p-cards-dialog input[aria-label="Fade over (seconds)"]').input_value() == '60', 'the dialog shows the highlight settings')
        page.select_option('.w2p-cards-dialog select[aria-label="Highlight color"]', 'blue')
        page.click('.w2p-cards-dialog button:has-text("Save")')
        page.wait_for_selector('.w2p-cards-toast:has-text("Board settings saved")')
        check(admin.call('board', {'project_id': PROJECT})[1]['data']['board']['settings']['highlight']['color'] == 'blue', 'and saves them')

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
