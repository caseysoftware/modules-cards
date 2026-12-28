<?php
/**
 * Card checklists: one checklist per card, a list of items to tick off.
 *
 * Items are light on purpose: a line of text, done or not, and an optional
 * due date. Anything that needs an owner, a status or comments is a subcard.
 * Every change is logged on the card (card_activity), which also counts as
 * activity for card aging. Reordering isn't logged, as with cards.
 *
 * Callers check permissions first (the card must be visible and the user
 * needs the edit right); this class checks the data.
 *
 * @package web2project\modules\cards
 */
class CCardChecklist
{
    /** Most items one card's checklist may hold. */
    const MAX_ITEMS = 100;

    /** Longest item text, in characters. */
    const MAX_LENGTH = 255;

    /** Ranks longer than this trigger a rebalance of the card's items. */
    const RANK_REBALANCE_LENGTH = 50;

    /** @var int user making the changes */
    protected $userId;

    /** @var string[] */
    protected $errors = array();

    /**
     * @param int $userId
     */
    public function __construct($userId)
    {
        $this->userId = (int) $userId;
    }

    /**
     * @return string[]
     */
    public function getErrors()
    {
        return $this->errors;
    }

    /**
     * @param string $field
     * @param string $message
     *
     * @return false
     */
    protected function fail($field, $message)
    {
        $this->errors[$field] = $message;

        return false;
    }

    // ---------------------------------------------------------------- reads

    /**
     * An item's row, or null.
     *
     * @param int $itemId
     *
     * @return array<string, mixed>|null
     */
    public static function load($itemId)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('*');
        $q->addWhere('item_id = ' . (int) $itemId);
        $row = $q->loadHash();

        return $row ? $row : null;
    }

    /**
     * A card's checklist, in order, shaped for the drawer.
     *
     * @param int $cardId
     *
     * @return array<int, array<string, mixed>>
     */
    public static function forCard($cardId)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('*');
        $q->addWhere('item_card = ' . (int) $cardId);
        $q->addOrder('item_rank, item_id');
        $items = array();
        foreach ($q->loadList() as $row) {
            $items[] = array(
                'id' => (int) $row['item_id'],
                'text' => (string) $row['item_text'],
                'done' => (bool) $row['item_done'],
                'done_by' => (int) $row['item_done_by'],
                'done_by_name' => (int) $row['item_done_by'] ? CCardStore::userName((int) $row['item_done_by']) : '',
                'done_date' => $row['item_done_date'] ? (string) $row['item_done_date'] : '',
                'due' => $row['item_due_date'] ? substr((string) $row['item_due_date'], 0, 10) : '',
                'version' => (int) $row['item_version'],
            );
        }

        return $items;
    }

    /**
     * How many items each card has, how many are done and how many open
     * ones are past their due date (by the server's date), in one query.
     *
     * @param int[] $cardIds
     *
     * @return array<int, array{total:int, done:int, overdue:int}> card_id => counts (cards without items are left out)
     */
    public static function counts(array $cardIds)
    {
        $ids = array_filter(array_map('intval', $cardIds));
        $result = array();
        if (!$ids) {
            return $result;
        }
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('item_card, COUNT(*) AS total, SUM(item_done) AS done,'
            . ' SUM(item_done = 0 AND item_due_date IS NOT NULL AND item_due_date < ' . $q->quote(date('Y-m-d')) . ') AS overdue');
        $q->addWhere('item_card IN (' . implode(',', $ids) . ')');
        $q->addGroup('item_card');
        foreach ($q->loadList() as $row) {
            $result[(int) $row['item_card']] = array('total' => (int) $row['total'], 'done' => (int) $row['done'], 'overdue' => (int) $row['overdue']);
        }

        return $result;
    }

    /**
     * The item texts in what someone typed or pasted: one item per line.
     * Lines are trimmed (inner runs of spaces kept as typed), blank ones
     * dropped. A leading "- ", "* ", "[ ] " or "1. " from a pasted list is
     * dropped too.
     *
     * @param string $input
     *
     * @return string[]
     */
    public static function split($input)
    {
        $texts = array();
        foreach (preg_split('/\r\n|\r|\n/', (string) $input) as $line) {
            $line = trim(preg_replace('/^\s*(?:[-*\x{2022}]\s+)?(?:\[[ xX]?\]\s*)?(?:\d+[.)]\s+)?/u', '', $line));
            if ('' !== $line) {
                $texts[] = $line;
            }
        }

        return $texts;
    }

    /**
     * @param string $text
     *
     * @return int characters
     */
    protected static function length($text)
    {
        return function_exists('mb_strlen') ? mb_strlen($text, 'UTF-8') : strlen($text);
    }

    /**
     * A due date as given: '' (or null) for none, else YYYY-MM-DD.
     *
     * @param mixed $due
     *
     * @return string|null|false the date, null for none, false if it isn't a date
     */
    protected static function cleanDue($due)
    {
        $due = trim((string) $due);
        if ('' === $due) {
            return null;
        }
        if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $due, $m) && checkdate((int) $m[2], (int) $m[3], (int) $m[1])) {
            return $due;
        }

        return false;
    }

    // ---------------------------------------------------------------- write

    /**
     * Adds items at the end of a card's checklist: one per line of $input.
     * Nothing is added if a line is too long or the checklist would pass
     * MAX_ITEMS.
     *
     * @param int         $cardId
     * @param string      $input
     * @param string|null $due    a due date for every new item (YYYY-MM-DD), or none
     *
     * @return int[] the new item ids, empty on failure
     */
    public function add($cardId, $input, $due = null)
    {
        $this->errors = array();
        $due = self::cleanDue($due);
        if (false === $due) {
            $this->fail('due', 'Use a date like 2026-11-30.');

            return array();
        }
        $texts = self::split($input);
        if (!$texts) {
            $this->fail('checklist', 'Type an item first. Paste several lines to add several items.');

            return array();
        }
        foreach ($texts as $text) {
            if (self::length($text) > self::MAX_LENGTH) {
                $this->fail('checklist', 'Checklist items can be at most ' . self::MAX_LENGTH . ' characters.');

                return array();
            }
        }
        $counts = self::counts(array($cardId));
        $current = isset($counts[$cardId]) ? $counts[$cardId]['total'] : 0;
        if ($current + count($texts) > self::MAX_ITEMS) {
            $this->fail('checklist', 'A checklist can have at most ' . self::MAX_ITEMS . ' items.');

            return array();
        }

        $rank = $this->lastRank($cardId);
        $ids = array();
        $now = (new w2p_Database_Query())->dbfnNowWithTZ();
        foreach ($texts as $text) {
            $rank = CCardRank::between($rank, null);
            $q = new w2p_Database_Query();
            $q->addTable('card_checklist_items');
            $q->addInsert('item_card', (int) $cardId);
            $q->addInsert('item_text', $text);
            $q->addInsert('item_rank', $rank);
            if (null !== $due) {
                $q->addInsert('item_due_date', $due);
            }
            $q->addInsert('item_creator', $this->userId);
            $q->addInsert('item_created', $now);
            $q->addInsert('item_updated', $now);
            $q->addInsert('item_version', 1);
            if (!$q->exec()) {
                $this->fail('store', 'The checklist could not be saved.');
                break;
            }
            $itemId = (int) $GLOBALS['db']->Insert_ID();
            $ids[] = $itemId;
            CCardActivity::log($cardId, $this->userId, CCardActivity::CHECKLIST_ADDED, 'checklist', '', $text, $itemId);
            if (null !== $due) {
                CCardActivity::log($cardId, $this->userId, CCardActivity::CHECKLIST_CHANGED, 'due', $text, $due, $itemId);
            }
        }
        if (strlen($rank) > self::RANK_REBALANCE_LENGTH) {
            self::rebalance($cardId);
        }

        return $ids;
    }

    /**
     * Changes an item's text or due date. Fails with a "conflict" error
     * when the item changed since the caller read it ($version).
     *
     * @param int                  $itemId
     * @param int|null             $version null to skip the check
     * @param array<string, mixed> $fields  text, due ('' for none)
     *
     * @return bool
     */
    public function update($itemId, $version, array $fields)
    {
        $this->errors = array();
        $item = self::load($itemId);
        if (!$item) {
            return $this->fail('checklist', 'That checklist item no longer exists.');
        }
        $changes = array();
        if (array_key_exists('text', $fields)) {
            $text = trim(preg_replace('/\s*[\r\n]+\s*/', ' ', (string) $fields['text']));
            if ('' === $text) {
                return $this->fail('checklist', 'Give the item some text, or remove it.');
            }
            if (self::length($text) > self::MAX_LENGTH) {
                return $this->fail('checklist', 'Checklist items can be at most ' . self::MAX_LENGTH . ' characters.');
            }
            if ($text !== (string) $item['item_text']) {
                $changes['item_text'] = $text;
            }
        }
        if (array_key_exists('due', $fields)) {
            $due = self::cleanDue($fields['due']);
            if (false === $due) {
                return $this->fail('due', 'Use a date like 2026-11-30.');
            }
            $old = $item['item_due_date'] ? substr((string) $item['item_due_date'], 0, 10) : null;
            if ($due !== $old) {
                $changes['item_due_date'] = $due;
            }
        }
        if (!$changes) {
            return true;
        }

        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        foreach ($changes as $column => $value) {
            if (null === $value) {
                $q->addUpdate($column, 'NULL', false, true);
            } else {
                $q->addUpdate($column, $value);
            }
        }
        $q->addUpdate('item_updated', $q->dbfnNowWithTZ());
        $q->addUpdate('item_version', 'item_version + 1', false, true);
        $q->addWhere('item_id = ' . (int) $itemId);
        if (null !== $version) {
            $q->addWhere('item_version = ' . (int) $version);
        }
        if (!$q->exec()) {
            return $this->fail('store', 'The checklist item could not be saved.');
        }
        if ($GLOBALS['db']->Affected_Rows() < 1) {
            return $this->fail('conflict', 'Someone else changed this checklist item. The card has been refreshed.');
        }

        $cardId = (int) $item['item_card'];
        if (isset($changes['item_text'])) {
            CCardActivity::log($cardId, $this->userId, CCardActivity::CHECKLIST_CHANGED, 'text', $item['item_text'], $changes['item_text'], (int) $itemId);
        }
        if (array_key_exists('item_due_date', $changes)) {
            // The item's text goes in "old", so the entry still reads once
            // the item is gone: set "Order panel" due 2027-01-09 / cleared it.
            $text = isset($changes['item_text']) ? $changes['item_text'] : $item['item_text'];
            CCardActivity::log($cardId, $this->userId, CCardActivity::CHECKLIST_CHANGED, 'due', $text, (string) $changes['item_due_date'], (int) $itemId);
        }

        return true;
    }

    /**
     * Ticks an item off, or marks it not done again. Doing what's already
     * done changes nothing and logs nothing.
     *
     * @param int  $itemId
     * @param bool $done
     *
     * @return bool
     */
    public function check($itemId, $done)
    {
        $this->errors = array();
        $item = self::load($itemId);
        if (!$item) {
            return $this->fail('checklist', 'That checklist item no longer exists.');
        }
        $done = (bool) $done;
        if ($done === (bool) $item['item_done']) {
            return true;
        }
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addUpdate('item_done', $done ? 1 : 0);
        $q->addUpdate('item_done_by', $done ? $this->userId : 0);
        if ($done) {
            $q->addUpdate('item_done_date', $q->dbfnNowWithTZ());
        } else {
            $q->addUpdate('item_done_date', 'NULL', false, true);
        }
        $q->addUpdate('item_updated', $q->dbfnNowWithTZ());
        $q->addUpdate('item_version', 'item_version + 1', false, true);
        $q->addWhere('item_id = ' . (int) $itemId);
        // Two people ticking at once: only one of them changes it.
        $q->addWhere('item_done = ' . ($done ? 0 : 1));
        if (!$q->exec()) {
            return $this->fail('store', 'The checklist item could not be saved.');
        }
        if ($GLOBALS['db']->Affected_Rows() < 1) {
            return true;
        }
        CCardActivity::log(
            (int) $item['item_card'],
            $this->userId,
            $done ? CCardActivity::CHECKLIST_CHECKED : CCardActivity::CHECKLIST_UNCHECKED,
            'checklist',
            '',
            $item['item_text'],
            (int) $itemId
        );

        return true;
    }

    /**
     * Moves an item between two others of the same card.
     *
     * @param int $itemId
     * @param int $beforeId item now above it, 0 if first
     * @param int $afterId  item now below it, 0 if last
     *
     * @return bool
     */
    public function move($itemId, $beforeId, $afterId)
    {
        $this->errors = array();
        $item = self::load($itemId);
        if (!$item) {
            return $this->fail('checklist', 'That checklist item no longer exists.');
        }
        $cardId = (int) $item['item_card'];
        $ranks = array();
        foreach (array((int) $beforeId, (int) $afterId) as $id) {
            if (!$id) {
                $ranks[] = null;
                continue;
            }
            $other = self::load($id);
            if (!$other || (int) $other['item_card'] !== $cardId || $id === (int) $itemId) {
                return $this->fail('checklist', 'Items can only be reordered within their own checklist.');
            }
            $ranks[] = (string) $other['item_rank'];
        }
        $before = $ranks[0];
        $after = $ranks[1];
        if (null === $before && null !== $after) {
            // First place: between nothing and the item below.
            $rank = $this->rankBefore($cardId, $after);
        } else {
            $rank = CCardRank::between($before, $after);
        }

        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addUpdate('item_rank', $rank);
        $q->addWhere('item_id = ' . (int) $itemId);
        if (!$q->exec()) {
            return $this->fail('store', 'The checklist could not be saved.');
        }
        if (strlen($rank) > self::RANK_REBALANCE_LENGTH) {
            self::rebalance($cardId);
        }

        return true;
    }

    /**
     * Removes an item for good. The activity log keeps its text.
     *
     * @param int $itemId
     *
     * @return bool
     */
    public function remove($itemId)
    {
        $this->errors = array();
        $item = self::load($itemId);
        if (!$item) {
            return true;
        }
        $q = new w2p_Database_Query();
        $q->setDelete('card_checklist_items');
        $q->addWhere('item_id = ' . (int) $itemId);
        if (!$q->exec()) {
            return $this->fail('store', 'The checklist item could not be removed.');
        }
        if ($GLOBALS['db']->Affected_Rows() > 0) {
            CCardActivity::log((int) $item['item_card'], $this->userId, CCardActivity::CHECKLIST_REMOVED, 'checklist', $item['item_text'], '', (int) $itemId);
        }

        return true;
    }

    /**
     * Copies a card's checklist onto another card (Copy card, repeats).
     * Every copied item starts not done; due dates move by $shiftDays.
     * Not logged: the copy's log already says it was copied.
     *
     * @param int $fromCardId
     * @param int $toCardId
     * @param int $shiftDays
     *
     * @return int how many items were copied
     */
    public static function copyFor($fromCardId, $toCardId, $shiftDays = 0)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('*');
        $q->addWhere('item_card = ' . (int) $fromCardId);
        $q->addOrder('item_rank, item_id');
        $rows = $q->loadList();
        $now = (new w2p_Database_Query())->dbfnNowWithTZ();
        $copied = 0;
        foreach ($rows as $row) {
            $i = new w2p_Database_Query();
            $i->addTable('card_checklist_items');
            $i->addInsert('item_card', (int) $toCardId);
            $i->addInsert('item_text', (string) $row['item_text']);
            $i->addInsert('item_rank', (string) $row['item_rank']);
            if (!empty($row['item_due_date'])) {
                $due = substr((string) $row['item_due_date'], 0, 10);
                if ($shiftDays) {
                    $due = (new DateTimeImmutable($due))->modify(($shiftDays > 0 ? '+' : '') . (int) $shiftDays . ' day')->format('Y-m-d');
                }
                $i->addInsert('item_due_date', $due);
            }
            $i->addInsert('item_creator', (int) $row['item_creator']);
            $i->addInsert('item_created', $now);
            $i->addInsert('item_updated', $now);
            $i->addInsert('item_version', 1);
            if ($i->exec()) {
                $copied++;
            }
        }

        return $copied;
    }

    /**
     * Removes the checklists of deleted cards.
     *
     * @param int[] $cardIds
     */
    public static function deleteFor(array $cardIds)
    {
        $ids = array_filter(array_map('intval', $cardIds));
        if (!$ids) {
            return;
        }
        $q = new w2p_Database_Query();
        $q->setDelete('card_checklist_items');
        $q->addWhere('item_card IN (' . implode(',', $ids) . ')');
        $q->exec();
    }

    // ---------------------------------------------------------------- ranks

    /**
     * @param int $cardId
     *
     * @return string|null the rank of the card's last item
     */
    protected function lastRank($cardId)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('MAX(item_rank)');
        $q->addWhere('item_card = ' . (int) $cardId);
        $rank = $q->loadResult();

        return $rank ? (string) $rank : null;
    }

    /**
     * A rank before $after: between the item above it (if any) and it.
     *
     * @param int    $cardId
     * @param string $after
     *
     * @return string
     */
    protected function rankBefore($cardId, $after)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('MAX(item_rank)');
        $q->addWhere('item_card = ' . (int) $cardId);
        $q->addWhere('item_rank < ' . $q->quote($after));
        $above = $q->loadResult();

        return CCardRank::between($above ? (string) $above : null, $after);
    }

    /**
     * Gives a card's items short ranks again, keeping their order.
     *
     * @param int $cardId
     */
    public static function rebalance($cardId)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_checklist_items');
        $q->addQuery('item_id');
        $q->addWhere('item_card = ' . (int) $cardId);
        $q->addOrder('item_rank, item_id');
        $rank = null;
        foreach ($q->loadColumn() as $itemId) {
            $rank = CCardRank::between($rank, null);
            $u = new w2p_Database_Query();
            $u->addTable('card_checklist_items');
            $u->addUpdate('item_rank', $rank);
            $u->addWhere('item_id = ' . (int) $itemId);
            $u->exec();
        }
    }
}
