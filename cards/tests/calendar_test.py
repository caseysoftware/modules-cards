"""Checks that a card shows on the calendar on its own due date and on the
due date of each open checklist item: in the month, week and day views and
in the calendar feed. Runs against the web2project demo data with the
module installed and active (see api_test.py):

    python3 tests/calendar_test.py

The day view lists module items only with web2project's day view hooks in
place (modules/events/vw_day_tasks.php calling calendar_links()).
"""
import datetime
import os
import re
import secrets
import sys

sys.path.insert(0, os.path.dirname(__file__))
from api_test import Client, check, failures, sql, card, PROJECT, BASE, INDEX  # noqa: E402


def month_cells(page):
    """{YYYYMMDD: html of that day's cell} from a month view."""
    cells = {}
    for part in page.split('onclick="clickDay(\'')[1:]:
        cells.setdefault(part[:8], part.split('</td>')[0])
    return cells


def week_days(page):
    """{YYYYMMDD: html of that day} from a week view."""
    days = {}
    # Each day of the grid starts with its heading link (…&tab=0); the
    # title block's links to the day view don't count.
    parts = re.split(r'a=day_view&date=(\d{8})&tab=0"', page)
    for stamp, part in zip(parts[1::2], parts[2::2]):
        days[stamp] = days.get(stamp, '') + part
    return days


def entries(html, card_id):
    """The calendar entries in a piece of a view that open card_id: (tooltip, text)."""
    found = []
    for m in re.finditer(r'<a href="\?m=cards&card=%d" [^>]*title="([^"]*)"[^>]*>(.*?)</a>' % card_id, html, re.S):
        text = re.sub(r'<[^>]+>', '', m.group(2)).strip()
        found.append((m.group(1), text))
    return found


def main():
    admin = Client('admin', os.environ.get('W2P_ADMIN_PASS', 'passw0rd'))
    admin_id = int(sql("select user_id from users where user_username = 'admin'")[0][0])
    board = admin.call('board', {'project_id': PROJECT})[1]['data']['board']
    statuses = {s['name']: s['id'] for s in board['statuses']}
    tag = secrets.token_hex(3)
    today = datetime.date.today()
    day = lambda n: (today + datetime.timedelta(days=n)).isoformat()  # noqa: E731
    stamp = lambda iso: iso.replace('-', '')  # noqa: E731

    print('== dates on a card')
    name = 'Shed wiring %s' % tag
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': name, 'status': statuses['To Do'], 'owner': admin_id, 'due': day(6)}})
    cid = body['data']['created']
    code, body = admin.call('checklist_add', {'card_id': cid, 'text': 'Order breaker panel', 'due': day(2), 'open_card': cid})
    panel = body['data']['added'][0]
    check(code == 200 and body['data']['card']['checklist_items'][0]['due'] == day(2), 'an item can be added with a due date')
    ids = admin.call('checklist_add', {'card_id': cid, 'text': 'Pull permit\nRun conduit\nTest circuits', 'open_card': cid})[1]['data']['added']
    permit, conduit, circuits = ids
    item = lambda iid, data: [i for i in data['card']['checklist_items'] if i['id'] == iid][0]  # noqa: E731
    code, body = admin.call('checklist_update', {'item_id': permit, 'due': day(4), 'open_card': cid})
    check(code == 200 and item(permit, body['data'])['due'] == day(4), 'set a due date on an item')
    admin.call('checklist_check', {'item_id': permit, 'done': 1})
    code, body = admin.call('checklist_update', {'item_id': circuits, 'due': day(6), 'open_card': cid})
    code, body = admin.call('checklist_update', {'item_id': conduit, 'due': '2027-02-30'})
    check(code == 400, 'an impossible date is refused')
    code, body = admin.call('checklist_update', {'item_id': conduit, 'due': day(9), 'open_card': cid})
    v = item(conduit, body['data'])['version']
    code, body = admin.call('checklist_update', {'item_id': conduit, 'version': v, 'due': '', 'open_card': cid})
    check(code == 200 and item(conduit, body['data'])['due'] == '', 'clear an item\'s due date')
    log = sql("select activity_old, activity_new from card_activity where activity_card = %d and activity_type = 'checklist_changed' "
              "and activity_field = 'due' order by activity_id" % cid)
    log = [(r + [''])[:2] for r in log]
    check(['Order breaker panel', day(2)] in log and ['Pull permit', day(4)] in log, 'setting a date is logged with the item\'s text')
    check(log[-1] == ['Run conduit', ''], 'clearing it is logged too (%s)' % log[-1])

    # Card due day 6; open items day 2 (panel) and day 6 (circuits); day 4 (permit) is ticked.
    print('== month view')
    shown = {}
    for iso in (day(2), day(4), day(6)):
        month = admin.s.get(INDEX + '?m=events&date=%s' % stamp(iso)).text
        shown[iso] = entries(month_cells(month).get(stamp(iso), ''), cid)
    texts = {iso: [t for _, t in e] for iso, e in shown.items()}
    check(texts[day(2)] == ['%s: Order breaker panel' % name], 'an open item shows on its date, with the card\'s name (%s)' % texts[day(2)])
    check(texts[day(4)] == [], 'a ticked item doesn\'t show')
    check(texts[day(6)] == [name, '%s: Test circuits' % name], 'the card\'s own date and an item on the same day both show, card first (%s)' % texts[day(6)])
    tips = [tip for tip, _ in shown[day(2)] + shown[day(6)]]
    check('Checklist item due: Order breaker panel (%s)' % name in tips and 'Card due: %s' % name in tips, 'tooltips say which date it is')
    month = admin.s.get(INDEX + '?m=events&date=%s' % stamp(day(2))).text
    check('class="w2p-cards-cal is-item"' in month, 'item entries carry their own class')

    print('== week view')
    found = {}
    for iso in (day(2), day(4), day(6)):
        # The week page that lists the date (web2project's week view can
        # start a day early, so look at the next page too).
        for offset in (0, 1, 7):
            asked = (datetime.date.fromisoformat(iso) + datetime.timedelta(days=offset)).isoformat()
            days = week_days(admin.s.get(INDEX + '?m=events&a=week_view&date=%s' % stamp(asked)).text)
            if stamp(iso) in days:
                break
        found[iso] = [t for _, t in entries(days.get(stamp(iso), ''), cid)]
    check(found[day(2)] == ['%s: Order breaker panel' % name] and found[day(4)] == []
          and found[day(6)] == [name, '%s: Test circuits' % name], 'the week view lists each date (%s)' % found)

    print('== day view')
    found = {}
    for iso in (day(2), day(4), day(6)):
        page = admin.s.get(INDEX + '?m=events&a=day_view&date=%s&tab=1' % stamp(iso)).text
        found[iso] = [t for _, t in entries(page, cid)]
    check(found[day(2)] == ['%s: Order breaker panel' % name], 'the day view lists an item on its date (%s)' % found[day(2)])
    check(found[day(4)] == [] and found[day(6)] == [name, '%s: Test circuits' % name], 'and the card and item on the same day (%s)' % found[day(6)])

    print('== feed')
    token = secrets.token_hex(16)
    sql("delete from user_feeds where feed_user = %d" % admin_id)
    sql("insert into user_feeds (feed_user, feed_token) values (%d, '%s')" % (admin_id, token))
    ical = admin.s.get(BASE + '/calendar.php?token=%s' % token).text
    event = lambda uid: ical.split('UID:%s\r\n' % uid)[1].split('END:VEVENT')[0] if 'UID:%s\r\n' % uid in ical else ''  # noqa: E731
    card_event = event('cards_%d' % cid)
    check(card_event and 'SUMMARY:%s\r\n' % name in card_event, 'the feed has the card on its own date')
    check('UID:cards_%d_item_%d' % (cid, panel) in ical and 'UID:cards_%d_item_%d' % (cid, circuits) in ical, 'and an entry per open dated item')
    check('UID:cards_%d_item_%d' % (cid, permit) not in ical and 'UID:cards_%d_item_%d' % (cid, conduit) not in ical, 'but not ticked or undated items')
    whole = ical.replace('\r\n ', '')
    vevents = [b for b in whole.split('BEGIN:VEVENT') if 'UID:cards_%d_item_%d\r\n' % (cid, panel) in b]
    check(vevents and 'SUMMARY:%s: Order breaker panel' % name in vevents[0] and stamp(day(2)) in vevents[0].split('DTSTART')[1][:40],
          'an item\'s entry is titled with the card and item, on the item\'s date')
    seq_before = re.search(r'SEQUENCE:(\d+)', vevents[0]).group(1) if vevents else ''
    admin.call('checklist_update', {'item_id': panel, 'text': 'Order 200A breaker panel'})
    whole = admin.s.get(BASE + '/calendar.php?token=%s' % token).text.replace('\r\n ', '')
    vevents = [b for b in whole.split('BEGIN:VEVENT') if 'UID:cards_%d_item_%d\r\n' % (cid, panel) in b]
    seq_after = re.search(r'SEQUENCE:(\d+)', vevents[0]).group(1) if vevents else ''
    check(seq_before and seq_after and int(seq_after) > int(seq_before), 'editing an item raises its SEQUENCE, so calendar apps update it')

    print('== overdue items')
    code, body = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'Late %s' % tag, 'status': statuses['To Do'], 'owner': admin_id}})
    late = body['data']['created']
    late_item = admin.call('checklist_add', {'card_id': late, 'text': 'Return the rental', 'due': day(-2)})[1]['data']['added'][0]
    code, body = admin.call('board', {'project_id': PROJECT})
    check(card(body['data']['board'], late)['checklist_overdue'] == 1, 'the board counts an open item past its date as overdue')
    ical = admin.s.get(BASE + '/calendar.php?token=%s' % token).text
    check('UID:cards_%d_item_%d' % (late, late_item) in ical, 'the feed keeps overdue items, like overdue cards')
    admin.call('checklist_check', {'item_id': late_item, 'done': 1})
    code, body = admin.call('board', {'project_id': PROJECT})
    check(card(body['data']['board'], late)['checklist_overdue'] == 0, 'ticking it clears the overdue count')

    print('== closing the card')
    b = card(admin.call('board', {'project_id': PROJECT})[1]['data']['board'], cid)
    admin.call('move', {'card_id': cid, 'version': b['version'], 'group': 'status', 'value': statuses['Done'], 'before': 0, 'after': 0})
    month = admin.s.get(INDEX + '?m=events&date=%s' % stamp(day(2))).text
    ical = admin.s.get(BASE + '/calendar.php?token=%s' % token).text
    check(not entries(month, cid) and 'cards_%d' % cid not in ical, 'a closed card\'s dates and its items\' dates all drop off')

    print('== someone else\'s calendar')
    worker = Client('dwhitfield', os.environ.get('W2P_WORKER_PASS', 'buildit2026'))
    other = admin.call('create', {'project_id': PROJECT, 'fields': {'name': 'Admin only %s' % tag, 'status': statuses['To Do'], 'owner': admin_id}})[1]['data']['created']
    admin.call('checklist_add', {'card_id': other, 'text': 'Admin step', 'due': day(3)})
    page = worker.s.get(INDEX + '?m=events&date=%s' % stamp(day(3))).text
    check('Admin only %s' % tag not in page, 'items show only on the card owner\'s calendar')

    print()
    print('%d failure(s)' % len(failures) if failures else 'all calendar checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
