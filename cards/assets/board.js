/*
 * Cards board for web2project.
 *
 * Mounts on every .w2p-cards element (see CCardView::mount). Talks to
 * do_card_json.php; every change answers with the refreshed board, which is
 * rendered again from scratch, so the page always shows the server's state.
 *
 * All card data goes into the page as text (textContent), never as HTML.
 * The one exception is Markdown (when a board turns it on): markdown-it
 * renders it with raw HTML off, images off and only http(s)/mailto links.
 */
(function () {
    'use strict';

    var PRIORITIES = [
        { value: 1, label: 'High' },
        { value: 0, label: 'Normal' },
        { value: -1, label: 'Low' }
    ];
    var CLOSED = 2;

    // ------------------------------------------------------------ helpers

    function el(tag, attrs, children) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (key) {
            var value = attrs[key];
            if (value === null || value === undefined || value === false) {
                return;
            }
            if (key === 'text') {
                node.textContent = value;
            } else if (key === 'className') {
                node.className = value;
            } else if (key.indexOf('on') === 0 && typeof value === 'function') {
                node.addEventListener(key.substring(2).toLowerCase(), value);
            } else if (key === 'value') {
                node.value = value;
            } else if (key === 'checked' || key === 'disabled' || key === 'selected') {
                node[key] = !!value;
            } else {
                node.setAttribute(key, value === true ? '' : String(value));
            }
        });
        (children || []).forEach(function (child) {
            if (child === null || child === undefined || child === false) {
                return;
            }
            node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
        });
        return node;
    }

    function option(value, label, selected) {
        return el('option', { value: String(value), text: label, selected: !!selected });
    }

    function initials(name) {
        var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
        if (!parts.length) {
            return '?';
        }
        return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
    }

    /** "Order windows, Pour slab and 1 card you can't see" */
    function waitingOn(list) {
        var names = [];
        (list || []).forEach(function (w) {
            if (w.hidden) {
                names.push(w.hidden + (w.hidden === 1 ? ' card' : ' cards') + ' you can\'t see');
            } else {
                names.push(w.name);
            }
        });
        if (names.length < 2) { return names.join(''); }
        return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    }

    var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

    /** "2026-11-12" -> "Nov 12" ("Nov 12, 2027" outside the current year). */
    function shortDate(ymd) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || '');
        if (!m) { return ymd; }
        var text = MONTHS[parseInt(m[2], 10) - 1] + ' ' + parseInt(m[3], 10);
        return parseInt(m[1], 10) === new Date().getFullYear() ? text : text + ', ' + m[1];
    }

    /** "Mon, Nov 9" (with the year when it isn't this year). */
    function longDate(ymd) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || '');
        if (!m) { return ymd || ''; }
        var d = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
        return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getDay()] + ', ' + shortDate(ymd);
    }

    /** Today in this browser, as YYYY-MM-DD. */
    function isoToday() {
        var d = new Date();
        var pad = function (n) { return (n < 10 ? '0' : '') + n; };
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
    }

    /** Inline style for a project pill: its color, with readable text. */
    function projectColors(hex) {
        hex = /^[0-9a-fA-F]{6}$/.test(hex || '') ? hex : 'D0D7DE';
        var r = parseInt(hex.substr(0, 2), 16), g = parseInt(hex.substr(2, 2), 16), b = parseInt(hex.substr(4, 2), 16);
        var lum = function (c) { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
        var l = 0.2126 * lum(r) + 0.7152 * lum(g) + 0.0722 * lum(b);
        // Dark ink (#1F2328, luminance 0.0165) or white, whichever contrasts more.
        var ink = (l + 0.05) / (0.0165 + 0.05) >= 1.05 / (l + 0.05) ? '#1F2328' : '#FFFFFF';
        return 'background-color: #' + hex + '; color: ' + ink + ';';
    }

    // ----------------------------------------------------------- rich text

    var LINK_REL = 'noopener noreferrer nofollow';
    var markdownParser = null;

    /**
     * The shared markdown-it instance, or null if the script didn't load.
     * Links: http(s), mailto and bare www. addresses only ("notes.md" or a
     * card key stays text); no raw HTML, images or tables.
     */
    function parser() {
        if (markdownParser || !window.markdownit) { return markdownParser; }
        var md = window.markdownit('default', { html: false, linkify: true, breaks: true });
        md.disable(['image', 'table'], true);
        md.linkify.add('//', null).add('ftp:', null);
        var match = md.linkify.match.bind(md.linkify);
        md.linkify.match = function (text) {
            return (match(text) || []).filter(function (m) { return m.schema || /^www\./i.test(m.raw); });
        };
        md.validateLink = function (url) { return /^(https?:|mailto:)/i.test(String(url).trim()); };
        var linkOpen = md.renderer.rules.link_open || function (tokens, idx, opts, env, self) { return self.renderToken(tokens, idx, opts); };
        md.renderer.rules.link_open = function (tokens, idx, opts, env, self) {
            tokens[idx].attrSet('target', '_blank');
            tokens[idx].attrSet('rel', LINK_REL);
            return linkOpen(tokens, idx, opts, env, self);
        };
        markdownParser = md;
        return md;
    }

    /**
     * Text as a board shows it. mode: 'off' (as typed), 'links' (as typed,
     * addresses clickable) or 'markdown'. Off and links keep every space and
     * line break.
     */
    function richText(text, mode) {
        var md = mode === 'off' ? null : parser();
        var box = el('div', { className: 'w2p-cards-rendered' });
        text = String(text || '');
        if (md && mode === 'markdown') {
            box.classList.add('is-markdown');
            box.innerHTML = md.render(text);
            return box;
        }
        box.classList.add('is-plain');
        var last = 0;
        (md ? md.linkify.match(text) : []).forEach(function (m) {
            var href = md.normalizeLink(m.url);
            if (!md.validateLink(href)) { return; }
            box.appendChild(document.createTextNode(text.slice(last, m.index)));
            box.appendChild(el('a', { href: href, target: '_blank', rel: LINK_REL, text: m.text }));
            last = m.lastIndex;
        });
        box.appendChild(document.createTextNode(text.slice(last)));
        return box;
    }

    /**
     * One line of text (a checklist item) as a board shows it: like
     * richText, but inline, so Markdown keeps to bold, italic, code and
     * links (no lists or headings).
     */
    function inlineText(text, mode) {
        var md = mode === 'off' ? null : parser();
        text = String(text || '');
        if (md && mode === 'markdown') {
            var span = el('span', { className: 'w2p-cards-rendered is-inline is-markdown' });
            span.innerHTML = md.renderInline(text);
            return span;
        }
        var line = richText(text, mode);
        var out = el('span', { className: 'w2p-cards-rendered is-inline is-plain' });
        while (line.firstChild) { out.appendChild(line.firstChild); }
        return out;
    }

    /** "3 checklist items" */
    function itemsText(n) {
        return n + (n === 1 ? ' checklist item' : ' checklist items');
    }

    // --------------------------------------------------------------- aging

    /** "2026-11-02 05:09:45" (UTC) -> whole days since then, by this browser's clock. */
    function daysSince(utc) {
        var t = Date.parse(String(utc || '').replace(' ', 'T') + 'Z');
        return isNaN(t) ? 0 : Math.max(0, Math.floor((Date.now() - t) / 86400000));
    }

    function daysText(days) {
        return days === 0 ? 'today' : (days === 1 ? '1 day ago' : days + ' days ago');
    }

    function byId(list) {
        var map = {};
        (list || []).forEach(function (item) { map[item.id] = item; });
        return map;
    }

    // --------------------------------------------------------------- board

    function Board(root, options) {
        this.root = root;
        this.options = options;
        this.compact = options.mode === 'compact';
        // All projects: every visible card, default settings, no project changes.
        this.isAll = options.projectId === -1;
        this.viewKey = 'w2p-cards-view' + (this.isAll ? '-all' : '');
        this.data = null;
        this.group = 'status';
        this.filters = { owner: '', tag: '', q: '', subcards: true, aging: false };
        // Statuses this viewer has hidden on this board ({ statusId: true }),
        // e.g. Done to see what's left, or everything but Done to see what's finished.
        this.hiddenStatuses = {};
        this.statusKey = 'w2p-cards-statuses-' + (this.isAll ? 'all' : options.projectId);
        this.statusMenuOpen = false;
        // Checklists: hide ticked items (kept per browser), the item being
        // edited ({ card, id, draft }) and what's typed in the add field.
        this.hideChecked = false;
        this.editingItem = null;
        this.editingDate = null;
        this.checklistDraft = null;
        this.openCardId = 0;
        this.cardData = null;
        this.sortables = [];
        this.busy = false;
        // New-card highlight: when the board data arrived (its new_seconds
        // count from then), and the timers that end each card's highlight.
        this.boardAt = 0;
        this.newTimers = [];

        try {
            var saved = JSON.parse(window.localStorage.getItem(this.viewKey) || '{}');
            if (saved.group) { this.group = saved.group; }
            // Linked task only makes sense in one project; project only across them.
            if ((this.isAll && saved.group === 'task') || (!this.isAll && saved.group === 'project')) {
                this.group = 'status';
            }
            if (typeof saved.subcards === 'boolean') { this.filters.subcards = saved.subcards; }
            this.hideChecked = window.localStorage.getItem('w2p-cards-hide-checked') === '1';
            var hidden = JSON.parse(window.localStorage.getItem(this.statusKey) || '[]');
            if (Array.isArray(hidden)) {
                hidden.forEach(function (id) { this.hiddenStatuses[id] = true; }, this);
            }
        } catch (e) { /* storage unavailable: use the defaults */ }

        this.toastBox = el('div', { className: 'w2p-cards-toasts', role: 'status', 'aria-live': 'polite' });
        document.body.appendChild(this.toastBox);
        document.addEventListener('keydown', this.onKey.bind(this));
        document.addEventListener('mousedown', this.onPointer.bind(this), true);
        document.addEventListener('click', this.onOutsideClick.bind(this), true);

        var self = this;
        this.api('board', { project_id: options.projectId }).then(function (data) {
            self.update(data);
            if (options.openCard) {
                self.openCard(options.openCard);
            } else if (options.newCardTask) {
                self.newCardDialog({ task: options.newCardTask });
            }
        }).catch(function (err) {
            root.textContent = err.message;
        });
    }

    Board.prototype.saveStatuses = function () {
        var ids = Object.keys(this.hiddenStatuses).filter(function (id) { return this.hiddenStatuses[id]; }, this).map(Number);
        try { window.localStorage.setItem(this.statusKey, JSON.stringify(ids)); } catch (e) { /* ignore */ }
    };

    Board.prototype.saveView = function () {
        try {
            window.localStorage.setItem(this.viewKey, JSON.stringify({ group: this.group, subcards: this.filters.subcards }));
        } catch (e) { /* ignore */ }
    };

    /**
     * POSTs one request. Resolves with the response's data; rejects with an
     * Error whose message is fit to show, and whose .data holds any data the
     * error came with (a refreshed board after a conflict).
     */
    Board.prototype.api = function (op, payload) {
        var body = new FormData();
        body.append('__nonce', this.options.nonce);
        body.append('op', op);
        body.append('payload', JSON.stringify(payload || {}));
        return fetch(this.options.endpoint, { method: 'POST', body: body, credentials: 'same-origin' })
            .then(function (response) {
                var type = response.headers.get('Content-Type') || '';
                if (type.indexOf('application/json') === -1) {
                    throw new Error('Your session may have expired. Reload the page and try again.');
                }
                return response.json();
            })
            .then(function (json) {
                if (!json.ok) {
                    var error = new Error((json.error && json.error.message) || 'Something went wrong.');
                    error.data = json.data;
                    error.code = json.error && json.error.code;
                    throw error;
                }
                return json.data;
            });
    };

    /** Runs a change, then shows the refreshed board (and card). */
    Board.prototype.change = function (op, payload) {
        var self = this;
        payload = payload || {};
        payload.board = this.options.projectId;
        if (this.openCardId) {
            payload.open_card = this.openCardId;
        }
        return this.api(op, payload).then(function (data) {
            self.update(data);
            return data;
        }).catch(function (err) {
            if (err.data) {
                self.update(err.data);
            } else {
                self.render();
            }
            if (err.code === 'conflict' && self.openCardId) {
                self.openCard(self.openCardId);
            }
            self.toast(err.message, true);
            throw err;
        });
    };

    Board.prototype.update = function (data) {
        if (data.board) {
            this.data = data.board;
            this.boardAt = Date.now();
            this.users = byId(this.data.users);
            this.tags = byId(this.data.tags);
            this.tasks = byId(this.data.tasks);
            this.statuses = byId(this.data.statuses);
            this.cards = byId(this.data.cards);
            this.render();
        }
        // A reply for a card that's no longer open (the drawer was closed, or
        // another card opened, while it was on its way) doesn't reopen it.
        if (data.card && data.card.id === this.openCardId) {
            this.cardData = data.card;
            this.renderDrawer();
        } else if (this.openCardId && data.board && !this.cards[this.openCardId]) {
            this.closeDrawer();
        }
    };

    /** link: optional { href, text }, shown after the message (and kept up longer). */
    Board.prototype.toast = function (message, isError, link) {
        var note = el('div', { className: 'w2p-cards-toast' + (isError ? ' is-error' : '') }, [
            message,
            link ? ' ' : null,
            link ? el('a', { href: link.href, text: link.text }) : null
        ]);
        this.toastBox.appendChild(note);
        setTimeout(function () { note.remove(); }, (isError || link) ? 7000 : 3500);
    };

    // -------------------------------------------------------------- render

    Board.prototype.render = function () {
        var self = this;
        this.sortables.forEach(function (s) { s.destroy(); });
        this.sortables = [];
        this.newTimers.forEach(function (t) { clearTimeout(t); });
        this.newTimers = [];
        this.root.textContent = '';
        this.root.classList.toggle('is-compact', this.compact);

        this.root.appendChild(this.renderToolbar());

        var lanes = el('div', { className: 'w2p-cards-columns' });
        var columns = this.columns();
        columns.forEach(function (column) {
            lanes.appendChild(self.renderColumn(column));
        });
        if (!columns.length && this.group === 'status') {
            lanes.appendChild(el('p', { className: 'w2p-cards-none', text: 'Every status is hidden. Pick some under Status.' }));
        }
        this.root.appendChild(lanes);
    };

    Board.prototype.renderToolbar = function () {
        var self = this;
        var bar = el('div', { className: 'w2p-cards-toolbar' });
        var groupSelect = el('select', {
            'aria-label': 'Group by',
            onChange: function () { self.group = this.value; self.saveView(); self.render(); }
        }, [
            option('status', 'Status', this.group === 'status'),
            option('priority', 'Priority', this.group === 'priority'),
            option('owner', 'Owner', this.group === 'owner'),
            this.isAll ? option('project', 'Project', this.group === 'project') : option('task', 'Linked task', this.group === 'task'),
            option('tag', 'Tag', this.group === 'tag')
        ]);
        bar.appendChild(el('label', {}, ['Group by ', groupSelect]));
        bar.appendChild(this.renderStatusMenu());

        if (!this.compact) {
            var ownerSelect = el('select', {
                'aria-label': 'Owner',
                onChange: function () { self.filters.owner = this.value; self.render(); }
            }, [option('', 'Anyone', this.filters.owner === '')]
                .concat(this.data.users.map(function (u) { return option(u.id, u.name, String(u.id) === self.filters.owner); })));
            bar.appendChild(el('label', {}, ['Owner ', ownerSelect]));

            var tagSelect = el('select', {
                'aria-label': 'Tag',
                onChange: function () { self.filters.tag = this.value; self.render(); }
            }, [option('', 'Any', this.filters.tag === '')]
                .concat(this.data.tags.map(function (t) { return option(t.id, t.name, String(t.id) === self.filters.tag); })));
            bar.appendChild(el('label', {}, ['Tag ', tagSelect]));
        }

        bar.appendChild(el('label', { className: 'w2p-cards-check' }, [
            el('input', {
                type: 'checkbox', checked: this.filters.subcards,
                onChange: function () { self.filters.subcards = this.checked; self.saveView(); self.render(); }
            }),
            ' Subcards as cards'
        ]));
        if (this.aging()) {
            bar.appendChild(el('label', { className: 'w2p-cards-check', title: 'Only cards that have started to age' }, [
                el('input', {
                    type: 'checkbox', checked: this.filters.aging, 'aria-label': 'Only aging cards',
                    onChange: function () { self.filters.aging = this.checked; self.render(); }
                }),
                ' Aging only'
            ]));
        }

        var search = el('input', {
            type: 'search', placeholder: 'Filter cards', 'aria-label': 'Filter cards', value: this.filters.q,
            onInput: function () {
                self.filters.q = this.value;
                clearTimeout(self.searchTimer);
                self.searchTimer = setTimeout(function () {
                    self.render();
                    var box = self.root.querySelector('.w2p-cards-toolbar input[type=search]');
                    if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
                }, 200);
            }
        });
        bar.appendChild(el('span', { className: 'w2p-cards-spacer' }));
        bar.appendChild(search);

        if (this.compact) {
            bar.appendChild(el('a', { href: this.options.boardUrl + '&project_id=' + this.data.project.id, text: 'Open full board' }));
        } else if (this.data.can.configure) {
            bar.appendChild(el('button', {
                type: 'button', className: 'w2p-cards-button', text: this.isAll ? 'Default settings' : 'Board settings',
                onClick: function () { self.settingsDialog(); }
            }));
        }
        if (this.data.can.add) {
            bar.appendChild(el('button', {
                type: 'button', className: 'w2p-cards-button is-primary', text: '+ New card',
                onClick: function () { self.newCardDialog({}); }
            }));
        }
        return bar;
    };

    /**
     * "Status: All" menu: tick the statuses to show. Shortcuts for open cards
     * (hide the closed statuses, like Done) and closed cards (only those).
     * Remembered per board in this browser.
     */
    Board.prototype.renderStatusMenu = function () {
        var self = this;
        var statuses = this.data.statuses;
        var hidden = this.hiddenStatuses;
        var setHidden = function (test) {
            self.hiddenStatuses = {};
            statuses.forEach(function (s) { if (test(s)) { self.hiddenStatuses[s.id] = true; } });
            self.saveStatuses();
            self.render();
        };
        var shownCount = statuses.filter(function (s) { return !hidden[s.id]; }).length;
        var closed = statuses.filter(function (s) { return s.category === 2; });
        var onlyClosed = closed.length && statuses.every(function (s) { return (s.category === 2) === !hidden[s.id]; });
        var onlyOpen = closed.length && statuses.every(function (s) { return (s.category === 2) === !!hidden[s.id]; });
        var summary = shownCount === statuses.length ? 'All'
            : (onlyOpen ? 'Open' : (onlyClosed ? 'Closed' : shownCount + ' of ' + statuses.length));

        var menu = el('details', { className: 'w2p-cards-menu' + (shownCount < statuses.length ? ' is-active' : '') });
        menu.open = this.statusMenuOpen;
        menu.addEventListener('toggle', function () { self.statusMenuOpen = menu.open; });
        menu.appendChild(el('summary', { 'aria-label': 'Statuses shown: ' + summary }, ['Status: ', el('strong', { text: summary })]));
        var panel = el('div', { className: 'w2p-cards-menu-panel' });
        panel.appendChild(el('div', { className: 'w2p-cards-menu-quick' }, [
            el('button', { type: 'button', className: 'w2p-cards-link', text: 'All', onClick: function () { setHidden(function () { return false; }); } }),
            el('button', { type: 'button', className: 'w2p-cards-link', text: 'Open', title: 'Hide closed statuses, like Done', onClick: function () { setHidden(function (s) { return s.category === 2; }); } }),
            el('button', { type: 'button', className: 'w2p-cards-link', text: 'Closed', title: 'Only closed statuses, like Done', onClick: function () { setHidden(function (s) { return s.category !== 2; }); } })
        ]));
        statuses.forEach(function (s) {
            panel.appendChild(el('label', { className: 'w2p-cards-check' }, [
                el('input', {
                    type: 'checkbox', checked: !hidden[s.id], 'data-status': String(s.id),
                    onChange: function () {
                        if (this.checked) { delete self.hiddenStatuses[s.id]; } else { self.hiddenStatuses[s.id] = true; }
                        self.saveStatuses();
                        self.render();
                    }
                }),
                ' ' + s.name
            ]));
        });
        menu.appendChild(panel);
        return menu;
    };

    /** The columns for the current grouping. */
    Board.prototype.columns = function () {
        var self = this;
        var data = this.data;
        var present = function (field) {
            var seen = {};
            data.cards.forEach(function (c) { seen[c[field]] = true; });
            return seen;
        };
        switch (this.group) {
            case 'priority':
                return PRIORITIES.map(function (p) { return { field: 'priority', value: p.value, label: p.label }; });
            case 'owner':
                var owners = present('owner');
                var cols = [{ field: 'owner', value: 0, label: 'Unassigned' }];
                data.users.forEach(function (u) {
                    if (owners[u.id]) { cols.push({ field: 'owner', value: u.id, label: u.name }); }
                });
                return cols;
            case 'task':
                var linked = present('task');
                var taskCols = [{ field: 'task', value: 0, label: 'No task' }];
                data.tasks.forEach(function (t) {
                    if (linked[t.id]) { taskCols.push({ field: 'task', value: t.id, label: '#' + t.id + ' ' + t.name }); }
                });
                return taskCols;
            case 'project':
                var inProject = present('project');
                return data.projects.filter(function (pr) { return inProject[pr.id]; }).map(function (pr) {
                    return { field: 'project', value: pr.id, label: pr.name, locked: true };
                });
            case 'tag':
                var used = {};
                data.cards.forEach(function (c) { c.tags.forEach(function (id) { used[id] = true; }); });
                var tagCols = [{ field: 'tag', value: 0, label: 'No tag' }];
                data.tags.forEach(function (t) {
                    if (used[t.id]) { tagCols.push({ field: 'tag', value: t.id, label: t.name }); }
                });
                return tagCols;
            default:
                return data.statuses.filter(function (s) {
                    var col = data.settings.columns[s.id];
                    return (!col || col.shown) && !self.hiddenStatuses[s.id];
                }).map(function (s) {
                    var col = data.settings.columns[s.id] || {};
                    // WIP limits belong to one team's board; the all-projects view shows none.
                    return { field: 'status', value: s.id, label: s.name, wip: self.isAll ? 0 : (col.wip || 0), category: s.category };
                });
        }
    };

    Board.prototype.matchesFilters = function (card) {
        var f = this.filters;
        if (!f.subcards && card.parent) { return false; }
        if (this.hiddenStatuses[card.status]) { return false; }
        if (f.aging && this.aging() && !(card.age_stage > 0)) { return false; }
        if (f.owner !== '' && String(card.owner) !== f.owner) { return false; }
        if (f.tag !== '' && card.tags.indexOf(parseInt(f.tag, 10)) === -1) { return false; }
        if (f.q) {
            var q = f.q.toLowerCase();
            var text = (card.key + ' ' + card.name + ' ' + card.task_name).toLowerCase();
            if (text.indexOf(q) === -1) { return false; }
        }
        return true;
    };

    Board.prototype.inColumn = function (card, column) {
        if (column.field === 'tag') {
            return column.value === 0 ? card.tags.length === 0 : card.tags.indexOf(column.value) !== -1;
        }
        return card[column.field] === column.value;
    };

    Board.prototype.renderColumn = function (column) {
        var self = this;
        var all = this.data.cards.filter(function (c) { return self.inColumn(c, column); });
        var shown = all.filter(function (c) { return self.matchesFilters(c); });

        var header = el('div', { className: 'w2p-cards-column-header' }, [
            el('h3', { text: column.label }),
            el('span', { className: 'w2p-cards-count', text: String(all.length) })
        ]);
        if (column.wip) {
            var state = all.length < column.wip ? 'under' : (all.length === column.wip ? 'at' : 'over');
            var label = 'WIP ' + all.length + ' / ' + column.wip + (state === 'at' ? ' · at limit' : (state === 'over' ? ' · over' : ''));
            header.appendChild(el('span', { className: 'w2p-cards-wip is-' + state, text: label, title: 'Soft work-in-progress limit' }));
        }

        var list = el('div', {
            className: 'w2p-cards-list',
            'data-field': column.field,
            'data-value': String(column.value)
        });
        shown.forEach(function (card) { list.appendChild(self.renderCard(card)); });

        var section = el('section', { className: 'w2p-cards-column', 'aria-label': column.label }, [header, list]);
        if (this.data.can.add && !this.isAll) {
            section.appendChild(el('button', {
                type: 'button', className: 'w2p-cards-add', text: '+ Add card',
                onClick: function () { self.inlineAdd(section, column); }
            }));
        }

        if (this.data.can.edit && window.Sortable) {
            this.sortables.push(window.Sortable.create(list, {
                // A project column keeps its cards: reorder inside it, never move out.
                group: column.locked ? { name: 'w2p-cards-locked-' + column.value, pull: false, put: false } : 'w2p-cards',
                animation: 150,
                ghostClass: 'is-placeholder',
                dragClass: 'is-dragging',
                delay: 200,
                delayOnTouchOnly: true,
                onEnd: function (evt) { self.onDrop(evt); }
            }));
        }
        return section;
    };

    Board.prototype.renderCard = function (card) {
        var self = this;
        var fields = this.data.settings.fields;
        // All-projects view: the project shows as a pill, so keys drop the short name.
        var pill = this.isAll && fields.project;
        var parts = [];

        if (card.parent && this.cards[card.parent]) {
            var parent = this.cards[card.parent];
            parts.push(el('div', { className: 'w2p-cards-parent', text: '↳ subcard of ' + (this.isAll ? '' : parent.key + ' ') + parent.name }));
        }
        if (fields.tags && card.tags.length) {
            parts.push(el('div', { className: 'w2p-cards-tags' }, card.tags.map(function (id) {
                return el('span', { className: 'w2p-cards-tag', text: self.tags[id] ? self.tags[id].name : '#' + id });
            })));
        }
        var hasSubcards = fields.subcards && card.subcards;
        var subcardText = hasSubcards ? '☐ ' + card.subcards_done + '/' + card.subcards : '';
        // The checklist badge: items done of all, green once they all are.
        // An open item past its date turns it to the overdue color.
        var checklistBadge = (fields.checklist && card.checklist) ? el('span', {
            className: 'w2p-cards-checkcount' + (card.checklist_overdue ? ' is-overdue' : (card.checklist_done === card.checklist ? ' is-done' : '')),
            title: card.checklist_done + ' of ' + itemsText(card.checklist) + ' done'
                + (card.checklist_overdue ? ', ' + card.checklist_overdue + ' overdue' : ''),
            text: '☑ ' + card.checklist_done + '/' + card.checklist
        }) : null;
        if (this.isAll) {
            // All projects: the due date sits right of the title, and the
            // subcard count right of the project pill. No card number.
            parts.push(el('div', { className: 'w2p-cards-titlerow' }, [
                el('div', { className: 'w2p-cards-name', text: card.name }),
                fields.due && card.due ? el('span', { className: 'w2p-cards-due', title: 'Due ' + card.due, text: shortDate(card.due) }) : null
            ]));
            var showPill = pill && this.group !== 'project';
            if (showPill || hasSubcards || checklistBadge) {
                parts.push(el('div', { className: 'w2p-cards-projectrow' }, [
                    showPill ? el('span', { className: 'w2p-cards-project', style: projectColors(card.project_color), title: card.project_name, text: card.project_name }) : el('span'),
                    (hasSubcards || checklistBadge) ? el('span', { className: 'w2p-cards-counts' }, [
                        checklistBadge,
                        hasSubcards ? el('span', { className: 'w2p-cards-subcount', title: card.subcards_done + ' of ' + card.subcards + ' subcards done', text: subcardText }) : null
                    ]) : null
                ]));
            }
        } else {
            parts.push(el('div', { className: 'w2p-cards-name', text: card.name }));
        }
        if (fields.task && card.task) {
            parts.push(el('div', { className: 'w2p-cards-chip', text: 'Task #' + card.task + ' ' + card.task_name }));
        }
        if (fields.dependencies && card.waits_on.length) {
            parts.push(el('div', {
                className: 'w2p-cards-blocked',
                text: 'Waiting on ' + waitingOn(card.waits_on),
                title: card.waits_on.filter(function (w) { return w.id; }).map(function (w) { return w.key; }).join(', ')
            }));
        }

        var meta = el('div', { className: 'w2p-cards-meta' });
        if (fields.key && !this.isAll) { meta.appendChild(el('span', { text: card.key })); }
        if (fields.priority && card.priority === 1) { meta.appendChild(el('span', { className: 'w2p-cards-high', text: '▲ High' })); }
        if (fields.priority && card.priority === -1) { meta.appendChild(el('span', { text: '▼ Low' })); }
        if (fields.due && card.due && !this.isAll) { meta.appendChild(el('span', { text: 'Due ' + card.due })); }
        if (hasSubcards && !this.isAll) { meta.appendChild(el('span', { text: subcardText })); }
        if (checklistBadge && !this.isAll) { meta.appendChild(checklistBadge); }
        if (card.repeats !== null && card.repeats !== undefined) {
            meta.appendChild(el('span', {
                className: 'w2p-cards-repeats' + (card.repeats ? '' : ' is-paused'),
                title: card.repeats ? 'This card repeats' : 'This card\'s repeat is paused',
                text: card.repeats ? '↻ Repeats' : '↻ Paused'
            }));
        }
        if (fields.owner && card.owner) {
            var owner = this.users[card.owner];
            var name = owner ? owner.name : '#' + card.owner;
            meta.appendChild(el('span', { className: 'w2p-cards-avatar', title: name, text: initials(name) }));
        }
        if (meta.childNodes.length) {
            parts.push(meta);
        }

        var aging = this.aging();
        var stage = aging ? (card.age_stage || 0) : 0;
        var ageText = stage ? 'No activity for ' + card.age_days + ' days' : '';
        var label = card.key + ' ' + card.name + (ageText ? ', ' + ageText.toLowerCase() : '');
        var newFor = this.newFor(card);
        var node = el('article', {
            className: 'w2p-cards-card' + (card.id === this.openCardId ? ' is-open' : '')
                + (stage ? ' is-age-' + stage + (aging.style === 'pirate' ? ' is-pirate' : '') : ''),
            'data-id': String(card.id),
            'data-age': stage ? String(stage) : null,
            title: ageText || null,
            tabindex: '0',
            role: 'button',
            'aria-label': label,
            onClick: function () { self.openCard(card.id); },
            onKeydown: function (e) {
                if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); self.openCard(card.id); }
            }
        }, parts);
        if (newFor >= 0) {
            // Starts in the highlight color and fades to normal; a redraw
            // continues the fade (negative delay) instead of restarting it.
            var highlight = this.highlight();
            node.classList.add('is-new', 'is-new-' + highlight.color);
            node.style.setProperty('--cards-new-time', highlight.seconds + 's');
            node.style.setProperty('--cards-new-delay', (-newFor).toFixed(2) + 's');
            node.setAttribute('aria-label', label + ', new');
            this.newTimers.push(setTimeout(function () {
                node.classList.remove('is-new', 'is-new-' + highlight.color);
                node.setAttribute('aria-label', label);
            }, Math.max(0, (highlight.seconds - newFor) * 1000)));
        }
        return node;
    };

    // ---------------------------------------------------------------- drop

    Board.prototype.onDrop = function (evt) {
        var self = this;
        var cardId = parseInt(evt.item.getAttribute('data-id'), 10);
        var card = this.cards[cardId];
        var from = evt.from;
        var to = evt.to;
        if (!card || (from === to && evt.oldIndex === evt.newIndex)) {
            return;
        }
        var field = to.getAttribute('data-field');
        var value = parseInt(to.getAttribute('data-value'), 10);
        // Order is kept per project, so the neighbours that count are the
        // nearest cards of the same project (all of them, on a project board).
        var sameProject = function (node) {
            var other = node && self.cards[parseInt(node.getAttribute('data-id'), 10)];
            return !other || other.project === card.project;
        };
        var prev = evt.item.previousElementSibling;
        while (prev && !sameProject(prev)) { prev = prev.previousElementSibling; }
        var next = evt.item.nextElementSibling;
        while (next && !sameProject(next)) { next = next.nextElementSibling; }
        var payload = {
            card_id: cardId,
            version: card.version,
            group: field,
            value: from === to ? null : value,
            before: prev ? parseInt(prev.getAttribute('data-id'), 10) : 0,
            after: next ? parseInt(next.getAttribute('data-id'), 10) : 0
        };
        if (field === 'tag' && from !== to) {
            payload.from_tag = parseInt(from.getAttribute('data-value'), 10);
        }

        var checks = Promise.resolve(true);
        if (field === 'status' && from !== to) {
            var status = this.statuses[value];
            if (status && status.category === CLOSED) {
                if (card.waits_on.length) {
                    checks = checks.then(function (ok) {
                        return ok && self.confirmDialog(
                            card.key + ' ' + card.name,
                            'Still waiting on ' + waitingOn(card.waits_on) + '.',
                            'Move anyway');
                    });
                }
                checks = this.openItemsCheck(card, checks);
                var open = card.subcards - card.subcards_done;
                if (open > 0) {
                    checks = checks.then(function (ok) {
                        return ok && self.subcardsDialog(card, open).then(function (choice) {
                            if (choice === 'all') { payload.close_subcards = 1; }
                            return choice !== null;
                        });
                    });
                }
            }
        }

        checks.then(function (ok) {
            if (!ok) {
                self.render();
                return;
            }
            self.change('move', payload).catch(function () { /* change() already reported it */ });
        });
    };

    // -------------------------------------------------------------- dialogs

    Board.prototype.dialog = function (title, body, buttons) {
        var self = this;
        return new Promise(function (resolve) {
            var previous = document.activeElement;
            var overlay = el('div', { className: 'w2p-cards-overlay' });
            var box = el('div', { className: 'w2p-cards-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': title });
            var close = function (result) {
                overlay.remove();
                self.activeDialog = null;
                if (previous && previous.focus) { previous.focus(); }
                resolve(result);
            };
            box.appendChild(el('h3', { text: title }));
            body.forEach(function (node) { box.appendChild(node); });
            var row = el('div', { className: 'w2p-cards-dialog-buttons' });
            buttons.forEach(function (b) {
                row.appendChild(el('button', {
                    type: 'button',
                    className: 'w2p-cards-button' + (b.primary ? ' is-primary' : ''),
                    text: b.label,
                    onClick: function () {
                        var result = b.value;
                        if (typeof result === 'function') {
                            result = result();
                            if (result === false) { return; }
                        }
                        close(result);
                    }
                }));
            });
            box.appendChild(row);
            overlay.appendChild(box);
            overlay.addEventListener('click', function (e) { if (e.target === overlay) { close(null); } });
            document.body.appendChild(overlay);
            self.activeDialog = { close: close };
            var first = box.querySelector('input, select, textarea, button.is-primary, button');
            if (first) { first.focus(); }
        });
    };

    Board.prototype.confirmDialog = function (title, message, okLabel) {
        return this.dialog(title, [el('p', { text: message })], [
            { label: okLabel, value: true, primary: true },
            { label: 'Cancel', value: false }
        ]).then(function (r) { return r === true; });
    };

    Board.prototype.subcardsDialog = function (card, open) {
        var parentOnly = el('input', { type: 'radio', name: 'w2p-cards-close', value: 'parent', checked: true });
        var all = el('input', { type: 'radio', name: 'w2p-cards-close', value: 'all' });
        return this.dialog(card.key + ' ' + card.name, [
            el('p', { text: open + ' of ' + card.subcards + ' subcards are still open.' }),
            el('label', { className: 'w2p-cards-radio' }, [parentOnly, ' Move this card only']),
            el('label', { className: 'w2p-cards-radio' }, [all, ' Move this card and its open subcards'])
        ], [
            { label: 'Move', primary: true, value: function () { return all.checked ? 'all' : 'parent'; } },
            { label: 'Cancel', value: null }
        ]);
    };

    Board.prototype.newCardDialog = function (preset) {
        var self = this;
        var name = el('input', { type: 'text', maxlength: '255', 'aria-label': 'Card name' });
        var status = el('select', { 'aria-label': 'Status' }, this.data.statuses.map(function (s) {
            return option(s.id, s.name, preset.status ? s.id === preset.status : false);
        }));
        var error = el('p', { className: 'w2p-cards-error' });
        var body = [
            el('label', { className: 'w2p-cards-field' }, ['Name', name]),
            el('label', { className: 'w2p-cards-field' }, ['Status', status])
        ];
        // On the all-projects board, pick the project (the task can be linked
        // from the card afterwards); on a project board, optionally a task.
        var project = null;
        var task = null;
        if (this.isAll) {
            project = el('select', { 'aria-label': 'Project' }, [option('', 'Pick a project', true)].concat(
                this.data.projects.map(function (pr) { return option(pr.id, pr.name); })));
            body.unshift(el('label', { className: 'w2p-cards-field' }, ['Project', project]));
        } else {
            task = el('select', { 'aria-label': 'Linked task' }, [option(0, 'No task', !preset.task)].concat(
                this.data.tasks.map(function (t) { return option(t.id, '#' + t.id + ' ' + t.name, t.id === preset.task); })));
            body.push(el('label', { className: 'w2p-cards-field' }, ['Linked task (optional)', task]));
        }
        body.push(error);
        this.dialog('New card', body, [
            {
                label: 'Create', primary: true, value: function () {
                    if (project && !project.value) { error.textContent = 'Pick a project.'; project.focus(); return false; }
                    if (!name.value.trim()) { error.textContent = 'Give the card a name.'; name.focus(); return false; }
                    var fields = { name: name.value, status: parseInt(status.value, 10) };
                    if (task) { fields.task = parseInt(task.value, 10); }
                    return { projectId: project ? parseInt(project.value, 10) : self.data.project.id, fields: fields };
                }
            },
            { label: 'Cancel', value: null }
        ]).then(function (result) {
            if (!result) { return; }
            // The new card shows on the board; it opens with another click.
            self.change('create', { project_id: result.projectId, fields: result.fields }).then(function (data) {
                if (data.created) { self.toast('Card created.'); }
            }).catch(function () {});
        });
    };

    Board.prototype.inlineAdd = function (section, column) {
        var self = this;
        var input = el('input', { type: 'text', className: 'w2p-cards-inline', placeholder: 'Card name, then Enter', maxlength: '255', 'aria-label': 'New card name' });
        var addButton = section.querySelector('.w2p-cards-add');
        addButton.replaceWith(input);
        input.focus();
        var done = false;
        var finish = function (save) {
            if (done) { return; }
            done = true;
            var name = input.value.trim();
            if (!save || !name) { self.render(); return; }
            var fields = { name: name };
            if (column.field === 'tag') {
                fields.status = self.data.statuses[0].id;
            } else {
                fields[column.field] = column.value;
            }
            self.change('create', { project_id: self.data.project.id, fields: fields }).then(function (data) {
                if (column.field === 'tag' && column.value && data.created) {
                    var tag = self.tags[column.value];
                    if (tag) { self.change('tag_add', { card_id: data.created, tag: tag.id }).catch(function () {}); }
                }
            }).catch(function () {});
        };
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); finish(true); }
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
        });
        input.addEventListener('blur', function () { finish(true); });
    };

    Board.prototype.settingsDialog = function () {
        var self = this;
        var settings = this.data.settings;
        var rows = this.data.statuses.map(function (s) {
            var col = settings.columns[s.id] || { wip: 0, shown: true };
            var shown = el('input', { type: 'checkbox', checked: col.shown, 'aria-label': 'Show ' + s.name });
            var wip = el('input', { type: 'number', min: '0', max: '999', value: col.wip ? String(col.wip) : '', placeholder: 'none', 'aria-label': 'WIP limit for ' + s.name });
            return { id: s.id, shown: shown, wip: wip, row: el('tr', {}, [el('td', { text: s.name }), el('td', {}, [wip]), el('td', {}, [shown])]) };
        });
        var labels = { key: 'Card key', owner: 'Owner', priority: 'Priority', due: 'Due date', tags: 'Tags', subcards: 'Subcard progress', checklist: 'Checklist progress', dependencies: 'Dependency badge', task: 'Linked task', project: 'Project name (all-projects view)' };
        var fieldBoxes = Object.keys(labels).map(function (key) {
            var box = el('input', { type: 'checkbox', checked: settings.fields[key] });
            return { key: key, box: box, label: el('label', { className: 'w2p-cards-check' }, [box, ' ' + labels[key]]) };
        });
        var links = settings.links || { mode: 'off' };
        var linkMode = el('select', { 'aria-label': 'Links in descriptions and comments' }, [
            option('off', 'Off: text as typed', links.mode === 'off'),
            option('links', 'Links only: web and email addresses are clickable', links.mode === 'links'),
            option('markdown', 'Markdown: links, bold, lists, quotes and code', links.mode === 'markdown')
        ]);
        var agingSet = settings.aging || { enabled: false, style: 'regular', days: 7 };
        var agingOn = el('input', { type: 'checkbox', checked: agingSet.enabled, 'aria-label': 'Age cards' });
        var agingStyle = el('select', { 'aria-label': 'Aging style' }, [
            option('regular', 'Regular: cards fade', agingSet.style === 'regular'),
            option('pirate', 'Pirate: cards yellow, tear and crack', agingSet.style === 'pirate')
        ]);
        var agingDays = el('input', { type: 'number', min: '1', max: '90', value: String(agingSet.days), 'aria-label': 'Start aging after (days)' });
        var agingSync = function () { agingStyle.disabled = agingDays.disabled = !agingOn.checked; };
        agingOn.addEventListener('change', agingSync);
        agingSync();
        var hl = settings.highlight || { enabled: false, seconds: 60, color: 'yellow' };
        var hlOn = el('input', { type: 'checkbox', checked: hl.enabled, 'aria-label': 'Highlight new cards' });
        var hlSeconds = el('input', { type: 'number', min: '10', max: '600', value: String(hl.seconds), 'aria-label': 'Fade over (seconds)' });
        var hlColor = el('select', { 'aria-label': 'Highlight color' }, [
            option('yellow', 'Yellow', hl.color === 'yellow'),
            option('blue', 'Blue', hl.color === 'blue'),
            option('green', 'Green', hl.color === 'green')
        ]);
        var hlSync = function () { hlSeconds.disabled = hlColor.disabled = !hlOn.checked; };
        hlOn.addEventListener('change', hlSync);
        hlSync();
        var hint = this.isAll
            ? 'The default board settings: the all-projects view uses them, and so does every project that hasn\'t saved its own. WIP limits apply on project boards only.'
            : 'Statuses are one global list. WIP limits are soft: a column turns amber at its limit and red above it; moves are never blocked.';
        var body = [
            el('p', { className: 'w2p-cards-hint', text: hint }),
            el('table', { className: 'w2p-cards-settings' }, [
                el('thead', {}, [el('tr', {}, [el('th', { text: 'Column' }), el('th', { text: 'WIP limit' }), el('th', { text: 'Shown' })])]),
                el('tbody', {}, rows.map(function (r) { return r.row; }))
            ]),
            el('h4', { text: 'Show on cards' }),
            el('div', { className: 'w2p-cards-fieldlist' }, fieldBoxes.map(function (f) { return f.label; })),
            el('h4', { text: 'Links in descriptions and comments' }),
            el('div', { className: 'w2p-cards-feature' }, [
                linkMode,
                el('p', { className: 'w2p-cards-hint', text: 'Only http, https and email links. Images and HTML never show; the text is stored as typed either way.' })
            ]),
            el('h4', { text: 'Card aging' }),
            el('div', { className: 'w2p-cards-feature' }, [
                el('label', { className: 'w2p-cards-check' }, [agingOn, ' Age cards nobody has worked on']),
                el('div', { className: 'w2p-cards-feature-row' }, [
                    agingStyle,
                    el('label', { className: 'w2p-cards-inline-field' }, ['Starts after ', agingDays, ' days'])
                ]),
                el('p', { className: 'w2p-cards-hint', text: 'Cards look older after N, 2N and 4N days without activity; activity on a subcard counts for its parent. Evergreen and Done cards never age.' })
            ]),
            el('h4', { text: 'New cards' }),
            el('div', { className: 'w2p-cards-feature' }, [
                el('label', { className: 'w2p-cards-check' }, [hlOn, ' Highlight new cards']),
                el('div', { className: 'w2p-cards-feature-row' }, [
                    hlColor,
                    el('label', { className: 'w2p-cards-inline-field' }, ['Fade over ', hlSeconds, ' seconds'])
                ]),
                el('p', { className: 'w2p-cards-hint', text: 'A new card starts in this color and fades to normal. Others see it when their board next loads.' })
            ])
        ];
        if (this.data.can.statuses) {
            body.push(el('p', {}, [el('a', { href: this.options.statusesUrl, text: 'Edit the global status list' })]));
        }
        this.dialog(this.isAll ? 'Default board settings' : 'Board settings', body, [
            {
                label: 'Save', primary: true, value: function () {
                    var out = { columns: {}, fields: {}, links: { mode: linkMode.value },
                        aging: { enabled: agingOn.checked, style: agingStyle.value, days: parseInt(agingDays.value, 10) || 7 },
                        highlight: { enabled: hlOn.checked, seconds: parseInt(hlSeconds.value, 10) || 60, color: hlColor.value } };
                    rows.forEach(function (r) { out.columns[r.id] = { wip: parseInt(r.wip.value, 10) || 0, shown: r.shown.checked }; });
                    fieldBoxes.forEach(function (f) { out.fields[f.key] = f.box.checked; });
                    return out;
                }
            },
            { label: 'Cancel', value: null }
        ]).then(function (out) {
            if (out) {
                self.change('settings', { project_id: self.isAll ? 0 : self.data.project.id, settings: out }).then(function () {
                    self.toast('Board settings saved.');
                }).catch(function () {});
            }
        });
    };

    // -------------------------------------------------------------- drawer

    Board.prototype.openCard = function (cardId) {
        var self = this;
        this.openCardId = cardId;
        this.root.querySelectorAll('.w2p-cards-card.is-open').forEach(function (n) { n.classList.remove('is-open'); });
        var node = this.root.querySelector('.w2p-cards-card[data-id="' + cardId + '"]');
        if (node) { node.classList.add('is-open'); }
        this.api('card', { card_id: cardId }).then(function (data) {
            self.cardData = data.card;
            self.renderDrawer();
        }).catch(function (err) {
            self.openCardId = 0;
            self.toast(err.message, true);
        });
    };

    Board.prototype.closeDrawer = function () {
        this.openCardId = 0;
        this.cardData = null;
        this.editingItem = null;
        this.editingDate = null;
        this.checklistDraft = null;
        if (this.checklistSortable) { this.checklistSortable.destroy(); this.checklistSortable = null; }
        if (this.drawer) {
            this.drawer.remove();
            this.drawer = null;
        }
        this.root.querySelectorAll('.w2p-cards-card.is-open').forEach(function (n) { n.classList.remove('is-open'); });
    };

    Board.prototype.onKey = function (e) {
        if (e.key !== 'Escape') { return; }
        if (this.activeDialog) {
            this.activeDialog.close(null);
        } else if (this.statusMenuOpen) {
            this.closeStatusMenu();
        } else if (this.drawer && !e.defaultPrevented) {
            this.closeDrawer();
        }
    };

    /**
     * Clicking outside the drawer closes it. Both the press and the click
     * have to land outside, so selecting text in the drawer and letting go
     * beyond it doesn't close it. Clicks on another card open that card
     * instead; dialogs and toasts don't count as outside.
     */
    Board.prototype.onPointer = function (e) {
        this.pressedOutside = this.isOutside(e.target);
    };

    Board.prototype.closeStatusMenu = function () {
        var menu = this.root.querySelector('.w2p-cards-menu[open]');
        this.statusMenuOpen = false;
        if (menu) { menu.open = false; }
    };

    Board.prototype.onOutsideClick = function (e) {
        // The status menu closes on a click anywhere outside it.
        if (this.statusMenuOpen && !(e.target.closest && e.target.closest('.w2p-cards-menu'))) {
            this.closeStatusMenu();
        }
        if (!this.drawer || this.activeDialog || !this.pressedOutside || !this.isOutside(e.target)) { return; }
        if (e.target.closest && e.target.closest('.w2p-cards-card')) { return; }
        this.closeDrawer();
    };

    Board.prototype.isOutside = function (target) {
        if (!this.drawer || !target || !target.closest) { return false; }
        return !this.drawer.contains(target)
            && !target.closest('.w2p-cards-overlay, .w2p-cards-toasts');
    };

    Board.prototype.renderDrawer = function () {
        var self = this;
        var card = this.cardData;
        if (!card) { return; }
        var can = this.data.can;
        var edit = can.edit;
        var focusedName = document.activeElement && document.activeElement.getAttribute('data-focus');

        var setField = function (field, value) {
            var fields = {};
            fields[field] = value;
            return self.change('update', { card_id: card.id, version: card.version, fields: fields }).catch(function () {});
        };

        if (!this.drawer) {
            this.drawer = el('aside', { className: 'w2p-cards-drawer', 'aria-label': 'Card details' });
            document.body.appendChild(this.drawer);
        }
        var drawer = this.drawer;
        var scroll = drawer.scrollTop;
        if (this.editingDescription && this.editingDescription !== card.id) {
            this.editingDescription = 0;
            this.descriptionDraft = null;
        }
        this.drawerRendering = true;
        if (this.checklistSortable) { this.checklistSortable.destroy(); this.checklistSortable = null; }
        if (this.editingItem && this.editingItem.card !== card.id) { this.editingItem = null; }
        if (this.editingDate && this.editingDate.card !== card.id) { this.editingDate = null; }
        if (this.checklistDraft && this.checklistDraft.card !== card.id) { this.checklistDraft = null; }
        drawer.textContent = '';

        // Header
        var name = el('input', {
            type: 'text', className: 'w2p-cards-title', value: card.name, maxlength: '255',
            'aria-label': 'Card name', disabled: !edit, 'data-focus': 'name'
        });
        name.addEventListener('change', function () {
            if (name.value.trim() && name.value !== card.name) { setField('name', name.value); }
        });
        drawer.appendChild(el('div', { className: 'w2p-cards-drawer-head' }, [
            el('div', { className: 'w2p-cards-drawer-key', text: card.project_name + ' › ' + card.key }),
            el('button', { type: 'button', className: 'w2p-cards-close', 'aria-label': 'Close', text: '×', onClick: function () { self.closeDrawer(); } })
        ]));
        drawer.appendChild(name);
        var aging = this.aging();
        if (aging) {
            drawer.appendChild(el('p', { className: 'w2p-cards-touched' }, [
                'Last activity ' + longDate(String(card.touched).substr(0, 10)) + ', ' + daysText(daysSince(card.touched)),
                card.evergreen ? el('span', { className: 'w2p-cards-evergreen-note', text: ' · Evergreen: doesn\'t age' }) : null
            ]));
        }

        // Fields
        var grid = el('div', { className: 'w2p-cards-grid' });
        var field = function (label, control) {
            return el('label', { className: 'w2p-cards-field' }, [el('span', { className: 'w2p-cards-label', text: label }), control]);
        };
        var addField = function (label, control) {
            grid.appendChild(field(label, control));
        };
        // Two fields on one line; they stack when the drawer is narrow.
        var addPair = function (first, second) {
            grid.appendChild(el('div', { className: 'w2p-cards-pair' }, [first, second]));
        };
        addPair(
            field('Status', el('select', { disabled: !edit, onChange: function () { self.moveFromDrawer(card, parseInt(this.value, 10)); } },
                this.data.statuses.map(function (s) { return option(s.id, s.name, s.id === card.status); }))),
            field('Priority', el('select', { disabled: !edit, onChange: function () { setField('priority', parseInt(this.value, 10)); } },
                PRIORITIES.map(function (p) { return option(p.value, p.label, p.value === card.priority); })))
        );
        addPair(
            field('Owner', el('select', { disabled: !edit, onChange: function () { setField('owner', parseInt(this.value, 10)); } },
                [option(0, 'Unassigned', !card.owner)].concat(this.data.users.map(function (u) { return option(u.id, u.name, u.id === card.owner); })))),
            field('Due date', el('input', { type: 'date', value: card.due, disabled: !edit, onChange: function () { setField('due', this.value); } }))
        );
        var taskSelect = el('select', { disabled: !edit, onChange: function () { setField('task', parseInt(this.value, 10)); } },
            [option(0, 'No task', !card.task)].concat((card.tasks || []).map(function (t) { return option(t.id, '#' + t.id + ' ' + t.name, t.id === card.task); })));
        addField('Linked task', taskSelect);
        grid.appendChild(el('div', { className: 'w2p-cards-field' }, [
            el('span', { className: 'w2p-cards-label', text: 'Project' }),
            el('span', { className: 'w2p-cards-static w2p-cards-project-row' }, [
                el('span', { text: card.project_name }),
                (edit && can.add) ? el('button', { type: 'button', className: 'w2p-cards-link', text: 'Move to…', onClick: function () { self.moveDialog(card); } }) : null
            ])
        ]));
        if (aging) {
            grid.appendChild(el('label', { className: 'w2p-cards-check w2p-cards-evergreen' }, [
                el('input', { type: 'checkbox', checked: card.evergreen, disabled: !edit, 'aria-label': 'Doesn\'t age (Evergreen)', onChange: function () { setField('evergreen', this.checked); } }),
                ' Doesn\'t age (Evergreen)'
            ]));
        }
        drawer.appendChild(grid);
        if (card.task) {
            drawer.appendChild(el('p', { className: 'w2p-cards-hint' }, [el('a', { href: this.options.taskUrl + card.task, text: 'Open task #' + card.task })]));
        }

        // Tags
        // Several tags at once: "electrical, rough-in". The server splits them.
        var tagInput = el('input', { type: 'text', list: 'w2p-cards-taglist', placeholder: 'Add tags, comma separated', 'aria-label': 'Add tags, separated by commas', maxlength: '1400', disabled: !edit });
        tagInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && tagInput.value.trim()) {
                e.preventDefault();
                self.change('tag_add', { card_id: card.id, name: tagInput.value }).catch(function () {});
            }
        });
        drawer.appendChild(this.section('Tags', [
            el('div', { className: 'w2p-cards-tags' }, card.tags.map(function (id) {
                var tagName = card.tag_names[id] || (self.tags[id] && self.tags[id].name) || '#' + id;
                return el('span', { className: 'w2p-cards-tag' }, [tagName, edit ? el('button', {
                    type: 'button', className: 'w2p-cards-x', 'aria-label': 'Remove tag ' + tagName, text: '×',
                    onClick: function () { self.change('tag_remove', { card_id: card.id, tag: id }).catch(function () {}); }
                }) : null]);
            }).concat([edit ? tagInput : null])),
            el('datalist', { id: 'w2p-cards-taglist' }, this.data.tags.map(function (t) { return option(t.name, t.name); }))
        ]));

        // Description: as typed, or shown with links (or Markdown) until
        // clicked, then edited as text.
        drawer.appendChild(this.section('Description', this.descriptionField(card, edit, setField)));

        // Checklist
        var items = card.checklist_items || [];
        var doneCount = items.filter(function (item) { return item.done; }).length;
        drawer.appendChild(this.section(items.length ? 'Checklist (' + doneCount + ' of ' + items.length + ' done)' : 'Checklist',
            this.checklistField(card, items, doneCount, edit)));

        // Parent and subcards
        var related = [];
        if (card.parent_card) {
            related.push(el('p', {}, [
                'Subcard of ',
                this.cardLink(card.parent_card),
                edit ? el('button', { type: 'button', className: 'w2p-cards-link', text: 'Detach', onClick: function () {
                    self.change('parent', { card_id: card.id, parent: 0 }).catch(function () {});
                } }) : null
            ]));
        }
        card.subcard_list.forEach(function (sub) {
            related.push(el('div', { className: 'w2p-cards-row' }, [
                self.cardLink(sub),
                el('span', { className: 'w2p-cards-muted', text: self.statuses[sub.status] ? self.statuses[sub.status].name : '' })
            ]));
        });
        if (can.add) {
            var subInput = el('input', { type: 'text', placeholder: '+ Add subcard', 'aria-label': 'Add subcard', maxlength: '255' });
            subInput.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && subInput.value.trim()) {
                    e.preventDefault();
                    self.change('create', { project_id: card.project, parent: card.id, fields: { name: subInput.value, status: card.status, task: card.task } }).catch(function () {});
                }
            });
            related.push(subInput);
        }
        if (edit) {
            related.push(this.cardPicker('Move under another card', card, function (id) {
                self.change('parent', { card_id: card.id, parent: id }).catch(function () {});
            }));
        }
        drawer.appendChild(this.section(card.subcards ? 'Subcards (' + card.subcards_done + ' of ' + card.subcards + ' done)' : 'Subcards', related));

        // Dependencies
        var deps = [];
        var depRow = function (other, requiresId, cardId) {
            return el('div', { className: 'w2p-cards-row' }, [
                self.cardLink(other),
                el('span', { className: 'w2p-cards-muted', text: self.statuses[other.status] ? self.statuses[other.status].name : '' }),
                edit ? el('button', { type: 'button', className: 'w2p-cards-x', 'aria-label': 'Remove dependency', text: '×', onClick: function () {
                    self.change('dependency_remove', { card_id: cardId, requires: requiresId }).catch(function () {});
                } }) : null
            ]);
        };
        deps.push(el('h4', { text: 'Waiting on' }));
        card.waits_on_list.forEach(function (other) { deps.push(depRow(other, other.id, card.id)); });
        if (!card.waits_on_list.length) { deps.push(el('p', { className: 'w2p-cards-muted', text: 'Nothing.' })); }
        deps.push(el('h4', { text: 'Blocks' }));
        card.blocks_list.forEach(function (other) { deps.push(depRow(other, card.id, other.id)); });
        if (!card.blocks_list.length) { deps.push(el('p', { className: 'w2p-cards-muted', text: 'Nothing.' })); }
        if (card.hidden_relations > 0) {
            deps.push(el('p', { className: 'w2p-cards-muted', text: card.hidden_relations + ' more on cards you can\'t see.' }));
        }
        if (edit) {
            deps.push(this.cardPicker('This card waits on…', card, function (id) {
                self.change('dependency_add', { card_id: card.id, requires: id }).catch(function () {});
            }));
        }
        drawer.appendChild(this.section('Dependencies', deps));

        // Repeat: a copy of this card (and its subcards) on a schedule.
        var repeat = [];
        var sched = card.schedule;
        var canRepeat = can.add && edit;
        if (!sched) {
            repeat.push(el('p', { className: 'w2p-cards-muted', text: 'This card doesn\'t repeat.' }));
        } else {
            repeat.push(el('p', { className: 'w2p-cards-repeat-summary' }, [
                el('strong', { text: sched.summary }),
                sched.active ? ' · next copy ' + longDate(sched.next) : ' · paused'
            ]));
            var parts = ['Copies are named "' + (sched.name || '{name}') + '"'];
            parts.push(sched.status && this.statuses[sched.status] ? 'go to ' + this.statuses[sched.status].name : 'keep each card\'s status');
            if (sched.shift) { parts.push('due dates move with each copy'); }
            if (sched.skip_open) { parts.push('a copy is skipped while the last one is open'); }
            repeat.push(el('p', { className: 'w2p-cards-muted', text: parts.join('; ') + '. Runs as ' + sched.user_name + '.' }));
            if (sched.note) {
                repeat.push(el('p', { className: 'w2p-cards-repeat-note' + (sched.active ? '' : ' is-paused'), text: sched.note }));
            }
            if (sched.last_copy) {
                repeat.push(el('div', { className: 'w2p-cards-row' }, [el('span', { className: 'w2p-cards-muted', text: 'Last copy' }), this.cardLink(sched.last_copy)]));
            }
        }
        if (canRepeat) {
            var repeatButtons = [el('button', {
                type: 'button', className: 'w2p-cards-button',
                text: !sched ? 'Repeat this card…' : (sched.active ? 'Change…' : 'Resume…'),
                onClick: function () { self.repeatDialog(card); }
            })];
            if (sched) {
                repeatButtons.push(el('button', { type: 'button', className: 'w2p-cards-button', text: 'Stop repeating', onClick: function () {
                    self.change('schedule_remove', { card_id: card.id }).then(function () { self.toast('This card no longer repeats.'); }).catch(function () {});
                } }));
            }
            repeat.push(el('div', { className: 'w2p-cards-buttons' }, repeatButtons));
        }
        drawer.appendChild(this.section('Repeat', repeat));

        // Activity
        var activity = [];
        if (edit) {
            var comment = el('textarea', { rows: '2', placeholder: 'Write a comment', 'aria-label': 'Comment', 'data-focus': 'comment' });
            activity.push(comment);
            activity.push(el('button', { type: 'button', className: 'w2p-cards-button', text: 'Comment', onClick: function () {
                if (comment.value.trim()) {
                    self.change('comment', { card_id: card.id, text: comment.value }).catch(function () {});
                }
            } }));
        }
        var mode = this.linksMode();
        card.activity.forEach(function (a) {
            // Comments show like the description (links or Markdown); other
            // lines stay plain.
            var rich = a.type === 'comment' && mode !== 'off';
            activity.push(el('div', { className: 'w2p-cards-activity' + (a.type === 'comment' ? ' is-comment' : '') }, [
                el('span', { className: 'w2p-cards-avatar', title: a.user_name, text: a.user ? initials(a.user_name) : 'S' }),
                el('div', {}, [
                    el('div', { className: 'w2p-cards-activity-text', text: a.user_name + ' ' + (rich ? 'commented:' : self.describe(a)) },
                        [rich ? richText(a['new'], mode) : null]),
                    el('div', { className: 'w2p-cards-muted', text: a.date + ' UTC' })
                ])
            ]));
        });
        drawer.appendChild(this.section('Activity', activity));

        var foot = [];
        if (can.add) {
            foot.push(el('button', { type: 'button', className: 'w2p-cards-button', text: 'Copy card…', onClick: function () { self.copyDialog(card); } }));
        }
        if (can['delete']) {
            foot.push(el('button', { type: 'button', className: 'w2p-cards-button is-danger', text: 'Delete card', onClick: function () {
                var message = card.subcards ? 'This also deletes its ' + card.subcards + ' subcard(s).' : 'This can\'t be undone.';
                self.confirmDialog('Delete ' + card.key + '?', message, 'Delete').then(function (ok) {
                    if (ok) {
                        self.change('delete', { card_id: card.id }).then(function () { self.closeDrawer(); }).catch(function () {});
                    }
                });
            } }));
        }
        if (foot.length) {
            drawer.appendChild(el('div', { className: 'w2p-cards-drawer-foot' }, foot));
        }

        drawer.scrollTop = scroll;
        var refocus = focusedName && drawer.querySelector('[data-focus="' + focusedName + '"]');
        if (refocus) { refocus.focus(); }
        this.drawerRendering = false;
    };

    /** The board's highlight settings when it highlights new cards, else null. */
    Board.prototype.highlight = function () {
        var highlight = this.data && this.data.settings && this.data.settings.highlight;
        return highlight && highlight.enabled ? highlight : null;
    };

    /**
     * Seconds a card has been new for, right now, or -1 when it isn't new
     * (any more). Counts from the server's figure, so every viewer and
     * every redraw sees the same point in the fade.
     */
    Board.prototype.newFor = function (card) {
        var highlight = this.highlight();
        if (!highlight || card.new_seconds === null || card.new_seconds === undefined) { return -1; }
        var elapsed = card.new_seconds + (Date.now() - this.boardAt) / 1000;
        return elapsed < highlight.seconds ? elapsed : -1;
    };

    /** The board's aging settings when it ages cards, else null. */
    Board.prototype.aging = function () {
        var aging = this.data && this.data.settings && this.data.settings.aging;
        return aging && aging.enabled ? aging : null;
    };

    /** How this board shows descriptions and comments: off, links or markdown. */
    Board.prototype.linksMode = function () {
        var links = this.data && this.data.settings && this.data.settings.links;
        return (links && links.mode) || 'off';
    };

    /**
     * The description: a textarea when the board shows text as typed (as
     * before), else the rendered text, which turns into a textarea when
     * clicked (not on a link) or on Enter. Leaving the textarea saves; Esc
     * puts the text back as it was. A draft survives the drawer redrawing.
     */
    Board.prototype.descriptionField = function (card, edit, setField) {
        var self = this;
        var mode = this.linksMode();
        var editing = edit && this.editingDescription === card.id;
        if (mode !== 'off' && !editing) {
            var view = richText(card.description, mode);
            view.classList.add('w2p-cards-description');
            if (!card.description) {
                view.classList.add('is-empty');
                view.textContent = edit ? 'Add a description' : 'No description.';
            }
            if (edit) {
                view.setAttribute('tabindex', '0');
                view.setAttribute('aria-label', 'Description. Press Enter to edit.');
                view.setAttribute('data-focus', 'description-view');
                var start = function () {
                    self.editingDescription = card.id;
                    self.descriptionDraft = card.description;
                    self.renderDrawer();
                    var box = self.drawer && self.drawer.querySelector('textarea[data-focus="description"]');
                    if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
                };
                view.addEventListener('click', function (e) {
                    if (e.target.closest && e.target.closest('a')) { return; }
                    if (window.getSelection && String(window.getSelection())) { return; }
                    start();
                });
                view.addEventListener('keydown', function (e) {
                    if (e.key === 'Enter' && e.target === view) { e.preventDefault(); start(); }
                });
            }
            return [view];
        }

        var description = el('textarea', { rows: mode === 'off' ? '4' : '6', 'aria-label': 'Description', disabled: !edit, 'data-focus': 'description' });
        description.value = editing && typeof this.descriptionDraft === 'string' ? this.descriptionDraft : card.description;
        if (mode === 'off') {
            description.addEventListener('change', function () {
                if (description.value !== card.description) { setField('description', description.value); }
            });
            return [description];
        }
        var finish = function (save) {
            if (self.editingDescription !== card.id) { return; }
            self.editingDescription = 0;
            self.descriptionDraft = null;
            if (save && description.value !== card.description) {
                setField('description', description.value);
            } else {
                self.renderDrawer();
                var shown = self.drawer && self.drawer.querySelector('[data-focus="description-view"]');
                if (shown && !save) { shown.focus(); }
            }
        };
        description.addEventListener('input', function () { self.descriptionDraft = description.value; });
        description.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { e.preventDefault(); finish(false); }
        });
        // The drawer redrawing (a reply to another change) takes the
        // textarea away; that isn't leaving it.
        description.addEventListener('blur', function () { if (!self.drawerRendering) { finish(true); } });
        var parts = [description];
        if (mode === 'markdown') {
            parts.push(el('p', { className: 'w2p-cards-hint', text: 'Markdown: **bold**, _italic_, - list, [text](https://…). No images or HTML.' }));
        }
        return parts;
    };

    /**
     * The drawer's checklist: a progress bar, the items (tick, click the
     * text to edit it, × to remove, drag the handle to reorder) and a field
     * that adds one item per Enter, or one per line of a paste. Ticked items
     * can be hidden; that choice is kept per browser.
     */
    Board.prototype.checklistField = function (card, items, doneCount, edit) {
        var self = this;
        var mode = this.linksMode();
        var parts = [];
        var editing = this.editingItem && this.editingItem.card === card.id ? this.editingItem : null;

        if (items.length) {
            var percent = Math.round(100 * doneCount / items.length);
            parts.push(el('div', {
                className: 'w2p-cards-progress' + (doneCount === items.length ? ' is-done' : ''),
                role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': String(items.length), 'aria-valuenow': String(doneCount),
                'aria-label': doneCount + ' of ' + itemsText(items.length) + ' done'
            }, [el('span', { style: 'width: ' + percent + '%' })]));
        }

        var shown = this.hideChecked ? items.filter(function (item) { return !item.done; }) : items;
        var list = el('ul', { className: 'w2p-cards-checklist' });
        shown.forEach(function (item) {
            var row = el('li', { className: 'w2p-cards-item' + (item.done ? ' is-done' : ''), 'data-item': String(item.id) });
            if (edit) {
                row.appendChild(el('span', { className: 'w2p-cards-handle', title: 'Drag to reorder', 'aria-hidden': 'true', text: '⋮⋮' }));
            }
            row.appendChild(el('input', {
                type: 'checkbox', checked: item.done, disabled: !edit,
                'aria-label': (item.done ? 'Done: ' : 'Not done: ') + item.text, 'data-focus': 'item-check-' + item.id,
                onChange: function () {
                    self.change('checklist_check', { item_id: item.id, done: this.checked ? 1 : 0 }).catch(function () {});
                }
            }));
            if (editing && editing.id === item.id) {
                var input = el('input', { type: 'text', className: 'w2p-cards-item-edit', maxlength: '255', 'aria-label': 'Checklist item', 'data-focus': 'item-edit' });
                input.value = typeof editing.draft === 'string' ? editing.draft : item.text;
                var finish = function (save) {
                    if (!self.editingItem || self.editingItem.id !== item.id) { return; }
                    self.editingItem = null;
                    var text = input.value.trim();
                    if (save && text && text !== item.text) {
                        self.change('checklist_update', { item_id: item.id, version: item.version, text: text }).catch(function () {});
                    } else {
                        self.renderDrawer();
                    }
                };
                input.addEventListener('input', function () { if (self.editingItem) { self.editingItem.draft = input.value; } });
                input.addEventListener('keydown', function (e) {
                    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
                    if (e.key === 'Escape') { e.preventDefault(); finish(false); }
                });
                input.addEventListener('blur', function () { if (!self.drawerRendering) { finish(true); } });
                row.appendChild(input);
            } else {
                var text = inlineText(item.text, mode);
                text.classList.add('w2p-cards-item-text');
                if (item.done && item.done_by_name) {
                    text.setAttribute('title', 'Done by ' + item.done_by_name + (item.done_date ? ', ' + longDate(item.done_date.substr(0, 10)) : ''));
                }
                if (edit) {
                    text.setAttribute('tabindex', '0');
                    text.setAttribute('role', 'button');
                    text.setAttribute('aria-label', 'Edit ' + item.text);
                    text.setAttribute('data-focus', 'item-text-' + item.id);
                    var start = function () {
                        self.editingItem = { card: card.id, id: item.id, draft: item.text };
                        self.renderDrawer();
                        var box = self.drawer && self.drawer.querySelector('input[data-focus="item-edit"]');
                        if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
                    };
                    text.addEventListener('click', function (e) {
                        if (e.target.closest && e.target.closest('a')) { return; }
                        start();
                    });
                    text.addEventListener('keydown', function (e) {
                        if (e.key === 'Enter' && e.target === text) { e.preventDefault(); start(); }
                    });
                }
                row.appendChild(text);
            }
            row.appendChild(self.itemDate(card, item, edit));
            if (edit) {
                row.appendChild(el('button', {
                    type: 'button', className: 'w2p-cards-x', 'aria-label': 'Remove ' + item.text, text: '×',
                    onClick: function () { self.change('checklist_remove', { item_id: item.id }).catch(function () {}); }
                }));
            }
            list.appendChild(row);
        });
        if (shown.length) {
            parts.push(list);
        }
        if (items.length && !shown.length) {
            parts.push(el('p', { className: 'w2p-cards-muted', text: 'Every item is done.' }));
        }

        if (doneCount) {
            parts.push(el('button', {
                type: 'button', className: 'w2p-cards-link w2p-cards-hide-checked',
                text: this.hideChecked ? 'Show checked items (' + doneCount + ')' : 'Hide checked items',
                onClick: function () {
                    self.hideChecked = !self.hideChecked;
                    try { window.localStorage.setItem('w2p-cards-hide-checked', self.hideChecked ? '1' : '0'); } catch (e) { /* ignore */ }
                    self.renderDrawer();
                }
            }));
        }

        if (edit) {
            var add = el('input', {
                type: 'text', className: 'w2p-cards-item-add', placeholder: '+ Add an item', maxlength: '255',
                'aria-label': 'Add a checklist item. Paste several lines to add several items.', 'data-focus': 'checklist-add'
            });
            add.value = this.checklistDraft && this.checklistDraft.card === card.id ? this.checklistDraft.text : '';
            var send = function (text) {
                self.checklistDraft = null;
                self.change('checklist_add', { card_id: card.id, text: text }).catch(function () {
                    self.checklistDraft = { card: card.id, text: text.split(/\r\n|\r|\n/).join(' ') };
                });
            };
            add.addEventListener('input', function () { self.checklistDraft = { card: card.id, text: add.value }; });
            add.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && add.value.trim()) { e.preventDefault(); send(add.value); }
            });
            // A text field drops line breaks on paste, so several lines are
            // sent as they are: one item per line.
            add.addEventListener('paste', function (e) {
                var pasted = e.clipboardData && e.clipboardData.getData('text');
                if (pasted && /[\r\n]/.test(pasted.trim())) {
                    e.preventDefault();
                    var start = add.value.substring(0, add.selectionStart || 0);
                    var end = add.value.substring(add.selectionEnd || 0);
                    send(start + pasted + end);
                }
            });
            parts.push(add);
        }

        if (edit && shown.length > 1 && window.Sortable) {
            this.checklistSortable = window.Sortable.create(list, {
                handle: '.w2p-cards-handle',
                animation: 120,
                onEnd: function (evt) {
                    if (evt.oldIndex === evt.newIndex) { return; }
                    var id = function (node) { return node ? parseInt(node.getAttribute('data-item'), 10) : 0; };
                    self.change('checklist_move', {
                        item_id: id(evt.item),
                        before: id(evt.item.previousElementSibling),
                        after: id(evt.item.nextElementSibling)
                    }).catch(function () {});
                }
            });
        }

        return parts;
    };

    /**
     * A checklist item's due date: a chip with the date (red once an open
     * item is past it, amber with a hint when it's after the card's own due
     * date), or a small "+ Date" button. Clicking either shows a date field;
     * clearing it removes the date.
     */
    Board.prototype.itemDate = function (card, item, edit) {
        var self = this;
        var picking = this.editingDate && this.editingDate.card === card.id && this.editingDate.id === item.id;
        if (picking && edit) {
            var input = el('input', { type: 'date', className: 'w2p-cards-item-datefield', value: item.due, 'aria-label': 'Due date of ' + item.text, 'data-focus': 'item-date' });
            var done = false;
            var finish = function (save) {
                if (done) { return; }
                done = true;
                self.editingDate = null;
                if (save && input.value !== item.due) {
                    self.change('checklist_update', { item_id: item.id, version: item.version, due: input.value }).catch(function () {});
                } else {
                    self.renderDrawer();
                }
            };
            input.addEventListener('change', function () { finish(true); });
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') { e.preventDefault(); finish(true); }
                if (e.key === 'Escape') { e.preventDefault(); finish(false); }
            });
            input.addEventListener('blur', function () { if (!self.drawerRendering) { finish(true); } });
            return input;
        }
        if (!item.due && !edit) { return el('span'); }
        var overdue = !!item.due && !item.done && item.due < isoToday();
        var afterCard = !!item.due && !!card.due && item.due > card.due;
        var title = item.due ? 'Due ' + longDate(item.due) : 'Add a due date';
        if (overdue) { title += ' (overdue)'; }
        if (afterCard) { title += '. After the card\'s due date (' + shortDate(card.due) + ')'; }
        var chip = el(edit ? 'button' : 'span', {
            type: edit ? 'button' : null,
            className: 'w2p-cards-item-date' + (item.due ? ' has-date' : '') + (overdue ? ' is-overdue' : '') + (afterCard && !overdue ? ' is-late' : ''),
            title: title,
            'aria-label': edit ? (item.due ? 'Change the due date of ' + item.text + ': ' + title : 'Add a due date to ' + item.text) : title,
            'data-focus': edit ? 'item-date-' + item.id : null,
            text: item.due ? shortDate(item.due) + (afterCard ? ' !' : '') : '+ Date',
            onClick: edit ? function () {
                self.editingDate = { card: card.id, id: item.id };
                self.renderDrawer();
                var box = self.drawer && self.drawer.querySelector('input[data-focus="item-date"]');
                if (box) {
                    box.focus();
                    try { if (box.showPicker) { box.showPicker(); } } catch (e) { /* not allowed here: the field is enough */ }
                }
            } : null
        });
        return chip;
    };

    /**
     * Deep copy: the card, its subcards and their dependencies. The copy
     * shows on the board; the drawer stays on the original.
     */
    Board.prototype.copyDialog = function (card) {
        var self = this;
        var name = el('input', { type: 'text', maxlength: '255', value: card.name, 'aria-label': 'Name of the copy' });
        var status = el('select', { 'aria-label': 'Status of the copies' }, [option('', 'Keep each card\'s status', true)].concat(
            this.data.statuses.map(function (s) { return option(s.id, s.name); })));
        var error = el('p', { className: 'w2p-cards-error' });
        var what = card.subcards
            ? 'Copies this card and all its subcards, with their tags and dependencies.'
            : 'Copies this card with its tags and dependencies.';
        this.dialog('Copy ' + card.key, [
            el('p', { text: what + ' Comments and activity aren\'t copied.' }),
            el('label', { className: 'w2p-cards-field' }, ['Name', name]),
            el('label', { className: 'w2p-cards-field' }, ['Status', status]),
            error
        ], [
            {
                label: 'Copy', primary: true, value: function () {
                    if (!name.value.trim()) { error.textContent = 'Give the copy a name.'; name.focus(); return false; }
                    return { name: name.value, status: status.value ? parseInt(status.value, 10) : null };
                }
            },
            { label: 'Cancel', value: null }
        ]).then(function (result) {
            if (!result) { return; }
            self.change('copy', { card_id: card.id, name: result.name, status: result.status }).then(function (data) {
                var message = data.copied > 1 ? 'Copied ' + data.copied + ' cards as ' + data.key + '.' : 'Copied as ' + data.key + '.';
                if (data.skipped) { message += ' ' + data.skipped + ' subcard(s) you can\'t see weren\'t copied.'; }
                self.toast(message);
            }).catch(function () {});
        });
    };

    /**
     * Move to another project: pick the project (and whether the cards
     * connected by dependencies come too), then confirm what gets unlinked.
     * The server's preview says what would move; the move itself checks the
     * same cards still would.
     */
    Board.prototype.moveDialog = function (card) {
        var self = this;
        this.api('move_project_preview', { card_id: card.id }).then(function (preview) {
            self.movePick(card, preview.move);
        }).catch(function (err) { self.toast(err.message, true); });
    };

    Board.prototype.movePick = function (card, move) {
        var self = this;
        var hasRelated = move.with_related.ids.length > move.plain.ids.length;
        var extra = move.with_related.ids.length - move.plain.ids.length;
        var subs = move.plain.ids.length - 1;
        if (!move.projects.length) {
            this.dialog('Move ' + card.key, [el('p', { text: 'There\'s no other active project you can move this card to.' })], [{ label: 'Close', value: null }]);
            return;
        }
        var project = el('select', { 'aria-label': 'Move to project' }, [option('', 'Pick a project', true)].concat(
            move.projects.map(function (pr) { return option(pr.id, pr.name); })));
        var related = el('input', { type: 'checkbox', checked: true, 'aria-label': 'Also move the cards connected by dependencies' });
        var list = el('ul', { className: 'w2p-cards-movelist' });
        var summary = el('p', { className: 'w2p-cards-muted' });
        var error = el('p', { className: 'w2p-cards-error' });
        var plan = function () { return (hasRelated && related.checked) ? move.with_related : move.plain; };
        var refresh = function () {
            var p = plan();
            list.textContent = '';
            p.cards.forEach(function (c) {
                list.appendChild(el('li', {}, [
                    c.key + ' ' + c.name,
                    c.related ? el('span', { className: 'w2p-cards-muted', text: ' · connected by a dependency' }) : null,
                    c.task ? el('span', { className: 'w2p-cards-muted', text: ' · task ' + c.task }) : null
                ]));
            });
            var parts = [p.ids.length === 1 ? '1 card moves.' : p.ids.length + ' cards move.'];
            if (p.tasks) { parts.push(p.tasks === 1 ? '1 loses its linked task.' : p.tasks + ' lose their linked task.'); }
            if (p.cut.length) { parts.push(p.cut.length === 1 ? '1 dependency on a card that stays is removed.' : p.cut.length + ' dependencies on cards that stay are removed.'); }
            summary.textContent = parts.join(' ');
            error.textContent = '';
        };
        related.addEventListener('change', refresh);
        project.addEventListener('change', function () { error.textContent = ''; });
        refresh();

        var what = subs ? 'Moves this card and its ' + (subs === 1 ? 'subcard' : subs + ' subcards') + ' to another active project.' : 'Moves this card to another active project.';
        this.dialog('Move ' + card.key, [
            el('p', { text: what }),
            el('label', { className: 'w2p-cards-field' }, ['Project', project]),
            hasRelated ? el('label', { className: 'w2p-cards-radio' }, [related, ' Also move the ' + (extra === 1 ? 'card' : extra + ' cards') + ' connected to ' + (subs ? 'them' : 'it') + ' by dependencies']) : null,
            summary,
            list,
            error
        ].filter(Boolean), [
            {
                label: 'Continue…', primary: true, value: function () {
                    var p = plan();
                    if (!project.value) { error.textContent = 'Pick a project.'; project.focus(); return false; }
                    if (p.too_many) { error.textContent = 'A move can take at most ' + move.max + ' cards.'; return false; }
                    if (p.hidden) {
                        error.textContent = (p.hidden === 1 ? '1 card' : p.hidden + ' cards') + ' that would move ' + (p.hidden === 1 ? 'is' : 'are') + ' on tasks you can\'t see, so you can\'t move ' + (hasRelated && related.checked ? 'them. Try without the connected cards.' : 'this card.');
                        return false;
                    }
                    var target = move.projects.filter(function (pr) { return String(pr.id) === project.value; })[0];
                    return { project: target, related: hasRelated && related.checked, plan: p };
                }
            },
            { label: 'Cancel', value: null }
        ]).then(function (choice) {
            if (choice) { self.moveConfirm(card, move, choice); }
        });
    };

    Board.prototype.moveConfirm = function (card, move, choice) {
        var self = this;
        var p = choice.plan;
        var count = p.ids.length;
        var body = [];
        var lost = p.cards.filter(function (c) { return c.task; });
        if (lost.length) {
            body.push(el('p', { text: (lost.length === 1 ? 'This card loses its linked task' : 'These cards lose their linked task') + ', because tasks stay in ' + move.project_name + ':' }));
            body.push(el('ul', { className: 'w2p-cards-movelist' }, lost.map(function (c) { return el('li', { text: c.key + ' ' + c.name + ' · task ' + c.task }); })));
        }
        if (p.cut.length) {
            body.push(el('p', { text: 'These dependencies on cards that stay in ' + move.project_name + ' are removed:' }));
            body.push(el('ul', { className: 'w2p-cards-movelist' }, p.cut.map(function (d) {
                return el('li', { text: d.waits ? d.moving + ' waits on ' + d.staying : d.staying + ' waits on ' + d.moving });
            })));
        }
        p.cards.filter(function (c) { return c.leaves_parent; }).forEach(function (c) {
            body.push(el('p', { text: c.key + ' leaves its parent card ' + c.leaves_parent + ' and becomes a top-level card.' }));
        });
        if (!body.length) {
            body.push(el('p', { text: count === 1
                ? 'Nothing gets unlinked: the card has no linked task and no ties to cards that stay.'
                : 'Nothing gets unlinked: none of these cards has a linked task or ties to cards that stay.' }));
        }
        body.push(el('p', { className: 'w2p-cards-muted', text: 'Comments, tags, activity and repeats move with the cards. Card numbers stay the same; keys take the new project\'s short name.' }));

        this.dialog('Move ' + (count === 1 ? card.key : count + ' cards') + ' to ' + choice.project.name + '?', body, [
            { label: count === 1 ? 'Move card' : 'Move ' + count + ' cards', primary: true, value: true },
            { label: 'Back', value: 'back' },
            { label: 'Cancel', value: null }
        ]).then(function (answer) {
            if (answer === 'back') { self.movePick(card, move); return; }
            if (answer !== true) { return; }
            self.change('move_project', {
                card_id: card.id, version: card.version, project_id: choice.project.id,
                related: choice.related, expected: p.ids
            }).then(function (data) {
                // On the old project's board the card is gone: close its panel.
                if (!self.cards[card.id]) { self.closeDrawer(); }
                var message = (data.moved === 1 ? 'Moved to ' : 'Moved ' + data.moved + ' cards to ') + data.project_name + ' as ' + data.key + '.';
                var link = self.isAll ? null : { href: self.options.boardUrl + '&project_id=' + data.project_id, text: 'Open its board' };
                self.toast(message, false, link);
            }).catch(function () {});
        });
    };

    /**
     * Sets up (or changes) a card's repeat: how often, from when, and what
     * each copy looks like. Copies are deep copies, like Copy card.
     */
    Board.prototype.repeatDialog = function (card) {
        var self = this;
        var sched = card.schedule || {};
        var today = isoToday();
        var rule = el('select', { 'aria-label': 'Repeat' }, [
            option('weekly', 'Every week', (sched.rule || 'weekly') === 'weekly'),
            option('monthly', 'Every month', sched.rule === 'monthly'),
            option('days', 'Every few days', sched.rule === 'days')
        ]);
        var weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
        var chosenDays = sched.rule === 'weekly' ? sched.days : [new Date().getDay() || 7];
        var dayBoxes = weekdays.map(function (name, i) {
            return el('label', { className: 'w2p-cards-day' }, [
                el('input', { type: 'checkbox', value: String(i + 1), checked: chosenDays.indexOf(i + 1) !== -1, 'aria-label': name }),
                ' ' + name
            ]);
        });
        var weekly = el('div', { className: 'w2p-cards-field' }, ['On', el('div', { className: 'w2p-cards-days' }, dayBoxes)]);
        var monthDay = el('select', { 'aria-label': 'Day of the month' }, Array.apply(null, Array(31)).map(function (x, i) {
            var d = i + 1;
            return option(d, d === 31 ? '31 (or the last day)' : String(d), sched.rule === 'monthly' ? sched.days === d : d === 1);
        }));
        var monthly = el('label', { className: 'w2p-cards-field' }, ['On day', monthDay]);
        var every = el('input', { type: 'number', min: '1', max: '365', value: sched.rule === 'days' ? String(sched.days) : '14', 'aria-label': 'Every how many days' });
        var everyN = el('label', { className: 'w2p-cards-field' }, ['Every how many days', every]);
        var start = el('input', { type: 'date', value: sched.start && sched.start > today ? sched.start : today, min: today, 'aria-label': 'Starting' });
        var name = el('input', { type: 'text', maxlength: '255', value: sched.name !== undefined ? sched.name : '{name} – {date}', 'aria-label': 'Name of each copy' });
        var todo = this.data.statuses.filter(function (s) { return s.name === 'To Do'; })[0];
        var defaultStatus = sched.rule ? sched.status : (todo ? todo.id : 0);
        var status = el('select', { 'aria-label': 'Status of the copies' }, [option(0, 'Keep each card\'s status', !defaultStatus)].concat(
            this.data.statuses.map(function (s) { return option(s.id, s.name, s.id === defaultStatus); })));
        var shift = el('input', { type: 'checkbox', checked: sched.rule ? sched.shift : true });
        var skip = el('input', { type: 'checkbox', checked: !!sched.skip_open });
        var error = el('p', { className: 'w2p-cards-error' });
        var showRule = function () {
            weekly.style.display = rule.value === 'weekly' ? '' : 'none';
            monthly.style.display = rule.value === 'monthly' ? '' : 'none';
            everyN.style.display = rule.value === 'days' ? '' : 'none';
        };
        rule.addEventListener('change', showRule);
        showRule();

        this.dialog('Repeat ' + card.name, [
            el('p', { text: 'On each date this card is copied with its subcards, tags and dependencies, like Copy card. Copies are made when the day comes, not at a set time.' }),
            el('label', { className: 'w2p-cards-field' }, ['Repeat', rule]),
            weekly, monthly, everyN,
            el('label', { className: 'w2p-cards-field' }, ['Starting', start]),
            el('label', { className: 'w2p-cards-field' }, ['Name of each copy', name]),
            el('p', { className: 'w2p-cards-hint', text: '{name} is this card\'s name, {date} the copy\'s date ("Nov 9"), {week} the week number, {month} and {year}.' }),
            el('label', { className: 'w2p-cards-field' }, ['Status of the copies', status]),
            el('label', { className: 'w2p-cards-radio' }, [shift, ' Move due dates with each copy']),
            el('p', { className: 'w2p-cards-hint', text: 'This card\'s due dates are for the first copy; each later copy moves them by the days since then.' }),
            el('label', { className: 'w2p-cards-radio' }, [skip, ' Skip a copy while the last one is still open']),
            error
        ], [
            {
                label: 'Save', primary: true, value: function () {
                    var days;
                    if (rule.value === 'weekly') {
                        days = dayBoxes.map(function (l) { return l.querySelector('input'); })
                            .filter(function (i) { return i.checked; }).map(function (i) { return parseInt(i.value, 10); });
                        if (!days.length) { error.textContent = 'Pick at least one day of the week.'; return false; }
                    } else if (rule.value === 'monthly') {
                        days = parseInt(monthDay.value, 10);
                    } else {
                        days = parseInt(every.value, 10);
                        if (!(days >= 1 && days <= 365)) { error.textContent = 'Repeat every 1 to 365 days.'; every.focus(); return false; }
                    }
                    return {
                        rule: rule.value, days: days, start: start.value, name: name.value,
                        status: parseInt(status.value, 10), shift: shift.checked, skip_open: skip.checked
                    };
                }
            },
            { label: 'Cancel', value: null }
        ]).then(function (result) {
            if (!result) { return; }
            self.change('schedule_save', { card_id: card.id, schedule: result }).then(function (data) {
                var saved = data.card && data.card.schedule;
                if (saved) { self.toast(saved.summary + '. First copy ' + longDate(saved.next) + '.'); }
            }).catch(function () {});
        });
    };

    /** Moving from the drawer's Status menu: same checks as a drag. */
    Board.prototype.moveFromDrawer = function (card, statusId) {
        var self = this;
        var boardCard = this.cards[card.id] || card;
        var status = this.statuses[statusId];
        var checks = Promise.resolve(true);
        var payload = { card_id: card.id, version: card.version, group: 'status', value: statusId, before: 0, after: 0 };
        // Keep its place: after the last card of the new column.
        var inColumn = this.data.cards.filter(function (c) { return c.status === statusId && c.id !== card.id && c.project === card.project; });
        if (inColumn.length) { payload.before = inColumn[inColumn.length - 1].id; }
        if (status && status.category === CLOSED) {
            if (boardCard.waits_on.length) {
                checks = checks.then(function (ok) {
                    return ok && self.confirmDialog(card.key + ' ' + card.name,
                        'Still waiting on ' + waitingOn(boardCard.waits_on) + '.', 'Move anyway');
                });
            }
            checks = this.openItemsCheck(boardCard, checks);
            var open = boardCard.subcards - boardCard.subcards_done;
            if (open > 0) {
                checks = checks.then(function (ok) {
                    return ok && self.subcardsDialog(boardCard, open).then(function (choice) {
                        if (choice === 'all') { payload.close_subcards = 1; }
                        return choice !== null;
                    });
                });
            }
        }
        checks.then(function (ok) {
            if (ok) {
                self.change('move', payload).catch(function () {});
            } else {
                self.renderDrawer();
            }
        });
    };

    /**
     * Closing a card with checklist items still open: a warning, and the
     * move goes ahead if the person says so.
     */
    Board.prototype.openItemsCheck = function (card, checks) {
        var self = this;
        var open = (card.checklist || 0) - (card.checklist_done || 0);
        if (open <= 0) { return checks; }
        return checks.then(function (ok) {
            return ok && self.confirmDialog(card.key + ' ' + card.name,
                itemsText(open).replace(/^1 checklist item$/, 'One checklist item') + (open === 1 ? ' is' : ' are') + ' still open.', 'Move anyway');
        });
    };

    Board.prototype.section = function (title, children) {
        return el('section', { className: 'w2p-cards-section' }, [el('h3', { text: title })].concat(children));
    };

    Board.prototype.cardLink = function (card) {
        var self = this;
        return el('button', {
            type: 'button', className: 'w2p-cards-link', text: '#' + card.id + ' ' + card.name, title: card.key,
            onClick: function () { self.openCard(card.id); }
        });
    };

    /** A select of the other cards in this project. */
    Board.prototype.cardPicker = function (label, card, onPick) {
        // Relationships stay inside one project.
        var others = this.data.cards.filter(function (c) { return c.id !== card.id && c.project === card.project; });
        var select = el('select', { 'aria-label': label }, [option('', label, true)].concat(
            others.map(function (c) { return option(c.id, '#' + c.id + ' ' + c.name); })));
        select.addEventListener('change', function () {
            if (select.value) { onPick(parseInt(select.value, 10)); }
        });
        return select;
    };

    var FIELD_LABELS = { name: 'the name', description: 'the description', status: 'the status', priority: 'the priority', owner: 'the owner', due: 'the due date', task: 'the linked task', parent: 'the parent card', repeat: 'the repeat' };

    Board.prototype.describe = function (a) {
        var q = function (v) { return '"' + v + '"'; };
        switch (a.type) {
            case 'created': return 'created this card';
            case 'comment': return 'commented: ' + a['new'];
            case 'changed':
                if (a.field === 'description') { return 'changed the description'; }
                if (a.field === 'evergreen') { return a['new'] === 'Evergreen' ? 'marked this card Evergreen, so it doesn\'t age' : 'let this card age again'; }
                if (!a.old) { return 'set ' + (FIELD_LABELS[a.field] || a.field) + ' to ' + q(a['new']); }
                if (!a['new']) { return 'cleared ' + (FIELD_LABELS[a.field] || a.field) + ' (was ' + q(a.old) + ')'; }
                return 'changed ' + (FIELD_LABELS[a.field] || a.field) + ' from ' + q(a.old) + ' to ' + q(a['new']);
            case 'moved_project': return 'moved this card from ' + a.old + ' to ' + a['new'];
            case 'dependency_added': return a.field === 'blocks' ? 'made ' + a['new'] + ' wait on this card' : 'made this card wait on ' + a['new'];
            case 'dependency_removed':
                var why = a['new'] ? ' (' + a['new'] + ')' : '';
                return (a.field === 'blocks' ? a.old + ' no longer waits on this card' : 'this card no longer waits on ' + a.old) + why;
            case 'subcard_added': return 'added subcard ' + a['new'];
            case 'subcard_removed': return 'removed subcard ' + a.old + (a['new'] ? ' (' + a['new'] + ')' : '');
            case 'tag_added': return 'added tag ' + q(a['new']);
            case 'tag_removed': return 'removed tag ' + q(a.old);
            case 'copied': return a.field === 'to' ? 'copied this card as ' + a['new'] : 'created this card as a copy of ' + a['new'];
            case 'checklist_added': return 'added ' + q(a['new']) + ' to the checklist';
            case 'checklist_changed':
                if (a.field === 'due') {
                    return a['new'] ? 'set ' + q(a.old) + ' due ' + shortDate(a['new']) : 'cleared the due date of ' + q(a.old);
                }
                return 'changed checklist item ' + q(a.old) + ' to ' + q(a['new']);
            case 'checklist_checked': return 'completed ' + q(a['new']);
            case 'checklist_unchecked': return 'marked ' + q(a['new']) + ' not done';
            case 'checklist_removed': return 'removed ' + q(a.old) + ' from the checklist';
            default: return a['new'];
        }
    };

    // --------------------------------------------------------------- start

    function start() {
        document.querySelectorAll('.w2p-cards').forEach(function (root) {
            if (root.getAttribute('data-mounted')) { return; }
            root.setAttribute('data-mounted', '1');
            var options = {};
            try { options = JSON.parse(root.getAttribute('data-options') || '{}'); } catch (e) { return; }
            new Board(root, options);
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }
})();
