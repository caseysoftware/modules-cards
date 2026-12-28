<?php
/**
 * @package web2project\modules\cards
 */

require_once __DIR__ . '/includes/CardRank.php';
require_once __DIR__ . '/includes/CardAccess.php';
require_once __DIR__ . '/includes/CardActivity.php';
require_once __DIR__ . '/includes/CardTags.php';
require_once __DIR__ . '/includes/CardChecklist.php';
require_once __DIR__ . '/includes/CardStatuses.php';
require_once __DIR__ . '/includes/CardSettings.php';
require_once __DIR__ . '/includes/CardStore.php';
require_once __DIR__ . '/includes/CardBoard.php';
require_once __DIR__ . '/includes/CardMaintenance.php';
require_once __DIR__ . '/includes/CardSchedules.php';
require_once __DIR__ . '/includes/CardJson.php';
require_once __DIR__ . '/includes/CardView.php';

/**
 * A card: the module's main class.
 *
 * web2project instantiates it for module hooks (hook_cron). Reads and writes
 * go through CCardBoard and CCardStore, which apply the module's own
 * permission rules (CCardAccess): cards follow their project and task, and
 * have no permission items of their own.
 */
class CCard extends w2p_Core_BaseObject
{
    public $card_id = null;
    public $card_project = null;
    public $card_task = null;
    public $card_parent = null;
    public $card_name = null;
    public $card_description = null;
    public $card_status = null;
    public $card_priority = null;
    public $card_owner = null;
    public $card_due_date = null;
    public $card_rank = null;
    public $card_creator = null;
    public $card_created = null;
    public $card_updator = null;
    public $card_updated = null;
    public $card_version = null;

    public function __construct()
    {
        parent::__construct('cards', 'card_id', 'cards');
    }

    /**
     * A card is visible when its project (and task, if any) are.
     *
     * @return bool
     */
    public function canView()
    {
        $access = new CCardAccess($this->_AppUI);

        return $this->card_id ? $access->canSeeCard($this->card_id) : $access->can('view');
    }

    /**
     * @return bool
     */
    public function canEdit()
    {
        $access = new CCardAccess($this->_AppUI);

        return $access->can('edit') && (!$this->card_id || $access->canSeeCard($this->card_id));
    }

    /**
     * @param string     $notUsed
     * @param int|null   $oid
     * @param array|null $joins
     *
     * @return bool
     */
    public function canDelete($notUsed = '', $oid = null, $joins = null)
    {
        $access = new CCardAccess($this->_AppUI);
        $id = $oid ? (int) $oid : (int) $this->card_id;

        return $access->can('delete') && $access->canSeeCard($id);
    }

    /**
     * The cards a user may see, as card_id => card_name.
     *
     * web2project asks this (through getViewableItems()) whenever it checks
     * a single card, for example Smart Search results and the History list.
     * Card visibility follows the project and the task (CCardAccess), so
     * the per-item lists the base class would read are not enough.
     *
     * @return array<int, string>
     */
    public function getAllowedRecords($uid, $fields = '*', $orderby = '', $index = null, $extra = null, $table_alias = '')
    {
        $access = new CCardAccess($this->_AppUI, (int) $uid);
        $q = new w2p_Database_Query();
        $q->addTable('cards', 'c');
        $q->addQuery('c.card_id, c.card_name');
        $access->restrict($q);
        $q->addOrder('c.card_id');

        return $q->loadHashList();
    }

    /**
     * Per-card rules from web2project's permission system (denials set for
     * individual cards in Roles or user permissions), as SQL conditions.
     *
     * @param int    $uid
     * @param string $index the card id column
     *
     * @return string[]
     */
    public function getModuleSQL($uid, $index)
    {
        return parent::getAllowedSQL($uid, $index);
    }

    /**
     * Smart Search: card names and descriptions.
     *
     * Smart Search checks each result with checkModuleItem(), which only
     * knows module rights, so the card rules (project and task visibility)
     * are added here as conditions on the query itself.
     *
     * @return array<string, mixed>
     */
    public function hook_search()
    {
        $access = new CCardAccess($this->_AppUI);

        return array(
            'table' => 'cards',
            'table_alias' => 'c',
            'table_module' => 'cards',
            'table_key' => 'c.card_id',
            'table_link' => 'index.php?m=cards&card=',
            'table_title' => 'Cards',
            'table_orderby' => 'c.card_name',
            'search_fields' => array('c.card_name', 'c.card_description'),
            'display_fields' => array('c.card_name', 'c.card_description'),
            'table_joins' => array(
                array('table' => 'projects', 'alias' => 'p', 'join' => 'p.project_id = c.card_project'),
                array('table' => 'tasks', 'alias' => 't', 'join' => 't.task_id = c.card_task'),
            ),
            'table_extra' => implode(' AND ', $access->conditions()),
        );
    }

    /** Most entries each kind of date (cards, checklist items) adds to one calendar. */
    const CALENDAR_LIMIT = 1000;

    /**
     * Every date the user's open cards fall on, between $from and $to: each
     * card's own due date, and the due date of each of its open checklist
     * items. Cards are the ones the user owns and can still see, not in a
     * closed status. Sorted by date; on one date a card's own entry comes
     * before its items, which keep their checklist order.
     *
     * Each row: kind ('card' or 'item'), date (Y-m-d), the card's columns
     * (card_id, card_name, ...) and, for items, item_id, item_text,
     * item_version and item_updated.
     *
     * @param int    $userId
     * @param string $from   Y-m-d, inclusive ('' for no lower bound)
     * @param string $to     Y-m-d, inclusive
     *
     * @return array<int, array<string, mixed>>
     */
    protected function dueDates($userId, $from, $to)
    {
        $access = new CCardAccess($this->_AppUI);
        $closed = CCardStatuses::closedIds();
        $cardColumns = 'c.card_id, c.card_name, c.card_description, c.card_updated,'
            . ' c.card_version, c.card_project, p.project_name, p.project_short_name';
        $limit = function (w2p_Database_Query $q, $column) use ($access, $userId, $from, $to, $closed) {
            $access->restrict($q);
            $q->addWhere('c.card_owner = ' . (int) $userId);
            $q->addWhere($column . ' IS NOT NULL');
            if ('' !== $from) {
                $q->addWhere($column . ' >= ' . $q->quote($from));
            }
            $q->addWhere($column . ' <= ' . $q->quote($to));
            if ($closed) {
                $q->addWhere('c.card_status NOT IN (' . implode(',', $closed) . ')');
            }
            $q->setLimit(self::CALENDAR_LIMIT);
        };

        $rows = array();
        $q = new w2p_Database_Query();
        $q->addTable('cards', 'c');
        $q->addQuery($cardColumns . ', c.card_due_date AS due');
        $limit($q, 'c.card_due_date');
        $q->addOrder('c.card_due_date, c.card_id');
        foreach ($q->loadList() as $row) {
            $row['kind'] = 'card';
            $row['date'] = substr((string) $row['due'], 0, 10);
            $row['order'] = '';
            $rows[] = $row;
        }

        $q = new w2p_Database_Query();
        $q->addTable('cards', 'c');
        $q->innerJoin('card_checklist_items', 'i', 'i.item_card = c.card_id');
        $q->addQuery($cardColumns . ', i.item_due_date AS due, i.item_id, i.item_text, i.item_version, i.item_rank, i.item_updated');
        $q->addWhere('i.item_done = 0');
        $limit($q, 'i.item_due_date');
        $q->addOrder('i.item_due_date, c.card_id, i.item_rank, i.item_id');
        foreach ($q->loadList() as $row) {
            $row['kind'] = 'item';
            $row['date'] = substr((string) $row['due'], 0, 10);
            $row['order'] = '1' . $row['item_rank'];
            $rows[] = $row;
        }

        usort($rows, function ($a, $b) {
            return array($a['date'], (int) $a['card_id'], $a['order'], isset($a['item_id']) ? (int) $a['item_id'] : 0)
                <=> array($b['date'], (int) $b['card_id'], $b['order'], isset($b['item_id']) ? (int) $b['item_id'] : 0);
        });

        return $rows;
    }

    /**
     * What a calendar shows for one date row: the card's name, and for a
     * checklist item "Card name: item text". Plain text (not HTML).
     *
     * @param array<string, mixed> $row from dueDates()
     *
     * @return string
     */
    protected static function calendarTitle(array $row)
    {
        $name = html_entity_decode((string) $row['card_name'], ENT_QUOTES, 'UTF-8');
        if ('item' !== $row['kind']) {
            return $name;
        }

        return $name . ': ' . (string) $row['item_text'];
    }

    /**
     * The calendar feed (calendar.php): every date of the user's open cards
     * (their own due dates and their open checklist items' dates) in the
     * next 30 days, and any overdue ones, as all-day items.
     *
     * @param int $userId
     *
     * @return array<int, array<string, mixed>>
     */
    public function hook_calendar($userId)
    {
        $items = array();
        foreach ($this->dueDates($userId, '', date('Y-m-d', strtotime('+30 days'))) as $row) {
            $isItem = 'item' === $row['kind'];
            $project = html_entity_decode((string) $row['project_name'], ENT_QUOTES, 'UTF-8');
            $key = CCardStore::key($row);
            $items[] = array(
                'id' => (int) $row['card_id'],
                'UID' => 'cards_' . (int) $row['card_id'] . ($isItem ? '_item_' . (int) $row['item_id'] : ''),
                // The title is the card's name (and the item); the project is in the description.
                'name' => self::calendarTitle($row),
                'description' => $isItem
                    ? 'Checklist item on ' . $key . ' (' . $project . ')'
                    : (string) $row['card_description'],
                'startDate' => $row['date'] . ' 00:00:00',
                'endDate' => $row['date'] . ' 23:59:59',
                'updatedDate' => $isItem ? $row['item_updated'] : $row['card_updated'],
                'sequence' => $isItem ? (int) $row['item_version'] : (int) $row['card_version'],
                'url' => rtrim(W2P_BASE_URL, '/') . '/index.php?m=cards&card=' . (int) $row['card_id'],
                'project_id' => (int) $row['card_project'],
                'project_name' => $project,
            );
        }

        return $items;
    }

    /**
     * The Calendar module's month, week and day views: every date of the
     * user's open cards, a year either side of today. A card shows on its
     * own due date and on each open checklist item's date.
     *
     * @param int $userId
     *
     * @return array<int, array<string, mixed>>
     */
    public function hook_calendar_links($userId)
    {
        $items = array();
        $from = date('Y-m-d', strtotime('-1 year'));
        $to = date('Y-m-d', strtotime('+1 year'));
        foreach ($this->dueDates($userId, $from, $to) as $row) {
            $items[] = array(
                'startDate' => str_replace('-', '', $row['date']),
                'id' => (int) $row['card_id'],
                'kind' => $row['kind'],
                'name' => html_entity_decode((string) $row['card_name'], ENT_QUOTES, 'UTF-8'),
                'item' => 'item' === $row['kind'] ? (string) $row['item_text'] : '',
            );
        }

        return $items;
    }

    /**
     * One calendar entry, as the Calendar views draw them (text is HTML,
     * alt goes into a title attribute unescaped, so both are escaped here).
     *
     * @param mixed                $notUsed
     * @param array<string, mixed> $item from hook_calendar_links()
     *
     * @return array{href:string, alt:string, text:string}
     */
    public function getCalendarLink($notUsed, $item)
    {
        $isItem = isset($item['kind']) && 'item' === $item['kind'];
        if ($isItem) {
            // The card's name, then the item: "Shed wiring: Order breaker panel".
            $alt = $this->_AppUI->_('Checklist item due', UI_OUTPUT_RAW) . ': ' . $item['item'] . ' (' . $item['name'] . ')';
            $text = '<span class="w2p-cards-cal is-item">' . CCardView::e($item['name'] . ': ' . $item['item']) . '</span>';
        } else {
            // Just the card's name, as in the calendar feed.
            $alt = $this->_AppUI->_('Card due', UI_OUTPUT_RAW) . ': ' . $item['name'];
            $text = '<span class="w2p-cards-cal">' . CCardView::e($item['name']) . '</span>';
        }

        return array(
            'href' => '?m=cards&card=' . (int) $item['id'],
            'alt' => CCardView::e($alt),
            'text' => $text,
        );
    }

    /**
     * Run by queuescanner.php: the consistency sweep (modules-cards #3).
     */
    public function hook_cron()
    {
        global $AppUI;
        $maintenance = new CCardMaintenance();
        $counts = $maintenance->sweep();
        if (array_sum($counts)) {
            error_log('Cards sweep: ' . json_encode($counts));
        }
        $copies = CCardSchedules::runDue($AppUI);
        if (array_sum($copies)) {
            error_log('Cards schedules: ' . json_encode($copies));
        }
    }
}
