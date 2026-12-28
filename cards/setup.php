<?php
if (!defined('W2P_BASE_DIR')) {
    die('You should not access this file directly.');
}

$config = array();
$config['mod_name'] = 'Cards';
$config['mod_version'] = '0.6.0';
$config['mod_directory'] = 'cards';
$config['mod_setup_class'] = 'CSetupCards';
$config['mod_type'] = 'user';
$config['mod_ui_name'] = 'Cards';
$config['mod_ui_icon'] = 'icon.png';
$config['mod_description'] = 'Kanban boards of cards, attached to projects and optionally to tasks';
$config['mod_config'] = false;
$config['mod_main_class'] = 'CCard';
// Lets web2project check single cards (Smart Search, History). Which cards a
// user sees is decided by CCard::getAllowedRecords(): the card's project and
// task, plus any per-card denials set in Roles.
$config['permissions_item_table'] = 'cards';
$config['permissions_item_field'] = 'card_id';
$config['permissions_item_label'] = 'card_name';
$config['requirements'] = array(
    array('require' => 'php', 'comparator' => '>=', 'version' => '8.1'),
    array('require' => 'web2project', 'comparator' => '>=', 'version' => '5'),
);

/**
 * Installs and removes the Cards module's tables.
 *
 * Card permissions come from the card's project (and its linked task); see
 * CCardAccess.
 *
 * @package web2project\modules\cards
 */
class CSetupCards extends w2p_System_Setup
{
    /**
     * The module's tables, in the order they are dropped.
     *
     * @var string[]
     */
    protected $tables = array(
        'card_checklist_items', 'card_schedules', 'card_tag_links', 'card_tags', 'card_activity', 'card_dependencies',
        'card_settings', 'cards', 'card_statuses',
    );

    /**
     * Scheduled copies (0.4.0): one schedule per repeating card.
     */
    const SCHEDULES_TABLE = '(
                schedule_id int(11) NOT NULL AUTO_INCREMENT,
                schedule_card int(11) NOT NULL,
                schedule_user int(11) NOT NULL,
                schedule_rule varchar(16) NOT NULL,
                schedule_days varchar(32) NOT NULL,
                schedule_name varchar(255) NOT NULL DEFAULT "",
                schedule_status int(11) NOT NULL DEFAULT 0,
                schedule_shift tinyint(1) NOT NULL DEFAULT 1,
                schedule_skip_open tinyint(1) NOT NULL DEFAULT 0,
                schedule_anchor date NOT NULL,
                schedule_next date NOT NULL,
                schedule_last_run datetime DEFAULT NULL,
                schedule_last_copy int(11) NOT NULL DEFAULT 0,
                schedule_active tinyint(1) NOT NULL DEFAULT 1,
                schedule_note varchar(255) NOT NULL DEFAULT "",
                schedule_updated datetime NOT NULL,
                PRIMARY KEY (schedule_id),
                UNIQUE KEY idx_schedule_card (schedule_card),
                KEY idx_schedule_due (schedule_active, schedule_next)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8';

    /**
     * Checklist items (0.6.0): one checklist per card, in rank order. The
     * due date is optional; the calendar shows open items on it.
     */
    const CHECKLIST_TABLE = '(
                item_id int(11) NOT NULL AUTO_INCREMENT,
                item_card int(11) NOT NULL,
                item_text varchar(255) NOT NULL,
                item_done tinyint(1) NOT NULL DEFAULT 0,
                item_done_by int(11) NOT NULL DEFAULT 0,
                item_done_date datetime DEFAULT NULL,
                item_due_date date DEFAULT NULL,
                item_rank varchar(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                item_creator int(11) NOT NULL DEFAULT 0,
                item_created datetime NOT NULL,
                item_updated datetime NOT NULL,
                item_version int(11) NOT NULL DEFAULT 1,
                PRIMARY KEY (item_id),
                KEY idx_item_card (item_card, item_rank),
                KEY idx_item_due (item_due_date, item_done)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8';

    public function install()
    {
        if (!$this->_meetsRequirements()) {
            return false;
        }

        $definitions = array(
            'card_statuses' => '(
                card_status_id int(11) NOT NULL AUTO_INCREMENT,
                card_status_name varchar(64) NOT NULL,
                card_status_category tinyint(1) NOT NULL DEFAULT 0,
                card_status_order int(11) NOT NULL DEFAULT 0,
                PRIMARY KEY (card_status_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'cards' => '(
                card_id int(11) NOT NULL AUTO_INCREMENT,
                card_project int(11) NOT NULL,
                card_task int(11) NOT NULL DEFAULT 0,
                card_parent int(11) NOT NULL DEFAULT 0,
                card_name varchar(255) NOT NULL,
                card_description text,
                card_status int(11) NOT NULL,
                card_priority tinyint(4) NOT NULL DEFAULT 0,
                card_owner int(11) NOT NULL DEFAULT 0,
                card_due_date date DEFAULT NULL,
                card_rank varchar(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                card_creator int(11) NOT NULL DEFAULT 0,
                card_created datetime NOT NULL,
                card_updator int(11) NOT NULL DEFAULT 0,
                card_updated datetime NOT NULL,
                card_version int(11) NOT NULL DEFAULT 1,
                card_touched datetime DEFAULT NULL,
                card_evergreen tinyint(1) NOT NULL DEFAULT 0,
                PRIMARY KEY (card_id),
                KEY idx_card_project (card_project),
                KEY idx_card_task (card_task),
                KEY idx_card_parent (card_parent),
                KEY idx_card_status (card_status),
                KEY idx_card_rank (card_project, card_rank),
                KEY idx_card_touched (card_project, card_touched)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_dependencies' => '(
                dependency_card int(11) NOT NULL,
                dependency_requires int(11) NOT NULL,
                PRIMARY KEY (dependency_card, dependency_requires),
                KEY idx_dependency_requires (dependency_requires)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_activity' => '(
                activity_id int(11) NOT NULL AUTO_INCREMENT,
                activity_card int(11) NOT NULL,
                activity_user int(11) NOT NULL DEFAULT 0,
                activity_date datetime NOT NULL,
                activity_type varchar(32) NOT NULL,
                activity_field varchar(32) NOT NULL DEFAULT "",
                activity_old text,
                activity_new text,
                activity_related int(11) NOT NULL DEFAULT 0,
                PRIMARY KEY (activity_id),
                KEY idx_activity_card (activity_card, activity_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_tags' => '(
                card_tag_id int(11) NOT NULL AUTO_INCREMENT,
                card_tag_name varchar(64) NOT NULL,
                card_tag_slug varchar(64) NOT NULL,
                PRIMARY KEY (card_tag_id),
                UNIQUE KEY idx_card_tag_slug (card_tag_slug)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_tag_links' => '(
                link_card int(11) NOT NULL,
                link_tag int(11) NOT NULL,
                PRIMARY KEY (link_card, link_tag),
                KEY idx_link_tag (link_tag)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_settings' => '(
                settings_project int(11) NOT NULL,
                settings_json text NOT NULL,
                PRIMARY KEY (settings_project)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8',
            'card_schedules' => self::SCHEDULES_TABLE,
            'card_checklist_items' => self::CHECKLIST_TABLE,
        );

        foreach ($definitions as $table => $definition) {
            $q = $this->_getQuery();
            $q->createTable($table);
            $q->createDefinition($definition);
            if (!$q->exec()) {
                $this->_errors[$table] = 'Could not create table ' . $table;
                return false;
            }
        }

        // The default global status list. Category: 0 not started, 1 started, 2 closed.
        $statuses = array(
            array('Backlog', 0), array('To Do', 0), array('In Progress', 1),
            array('Review', 1), array('Done', 2),
        );
        foreach ($statuses as $order => $status) {
            $q = $this->_getQuery();
            $q->addTable('card_statuses');
            $q->addInsert('card_status_name', $status[0]);
            $q->addInsert('card_status_category', $status[1]);
            $q->addInsert('card_status_order', $order + 1);
            $q->exec();
        }

        return parent::install();
    }

    public function remove()
    {
        foreach ($this->tables as $table) {
            $q = $this->_getQuery();
            $q->dropTable($table);
            $q->exec();
        }

        return parent::remove();
    }

    public function upgrade($old_version)
    {
        if (version_compare($old_version, '0.2.0', '<')) {
            // 0.2.0 declares cards as permission items (Smart Search, History);
            // System Admin stores the new settings, this adds the section.
            $this->_perms->addModuleSection('cards');
        }
        if (version_compare($old_version, '0.4.0', '<')) {
            // 0.4.0 adds scheduled copies.
            $q = $this->_getQuery();
            $q->createTable('card_schedules');
            $q->createDefinition(self::SCHEDULES_TABLE);
            if (!$q->exec()) {
                $this->_errors['card_schedules'] = 'Could not create table card_schedules';
                return false;
            }
        }
        if (version_compare($old_version, '0.5.0', '<')) {
            // 0.5.0 adds card aging: when a card last saw activity, and
            // cards that never age.
            $q = $this->_getQuery();
            $q->alterTable('cards');
            $q->createDefinition('card_touched datetime DEFAULT NULL, ADD card_evergreen tinyint(1) NOT NULL DEFAULT 0,'
                . ' ADD KEY idx_card_touched (card_project, card_touched)');
            if (!$q->exec()) {
                $this->_errors['cards'] = 'Could not add the card aging columns';
                return false;
            }
            $this->backfillTouched();
        }
        if (version_compare($old_version, '0.6.0', '<')) {
            // 0.6.0 adds checklists.
            $q = $this->_getQuery();
            $q->createTable('card_checklist_items');
            $q->createDefinition(self::CHECKLIST_TABLE);
            if (!$q->exec()) {
                $this->_errors['card_checklist_items'] = 'Could not create table card_checklist_items';
                return false;
            }
        }

        return true;
    }

    /**
     * Sets card_touched on existing cards: the later of their creation and
     * the newest activity by a person on the card or any card below it.
     */
    protected function backfillTouched()
    {
        $q = $this->_getQuery();
        $q->addTable('card_activity');
        $q->addQuery('activity_card, MAX(activity_date) AS touched');
        $q->addWhere('activity_user > 0');
        $q->addWhere("activity_type <> 'system'");
        $q->addGroup('activity_card');
        $active = $q->loadHashList();

        $q = $this->_getQuery();
        $q->addTable('cards');
        $q->addQuery('card_id, card_parent, card_created');
        $cards = array();
        foreach ($q->loadList() as $row) {
            $id = (int) $row['card_id'];
            $touched = (string) $row['card_created'];
            if (isset($active[$id]) && (string) $active[$id] > $touched) {
                $touched = (string) $active[$id];
            }
            $cards[$id] = array('parent' => (int) $row['card_parent'], 'touched' => $touched);
        }
        // Each card's time also counts for every card above it.
        $result = array();
        foreach ($cards as $id => $card) {
            $result[$id] = $card['touched'];
        }
        foreach ($cards as $id => $card) {
            $parent = $card['parent'];
            $seen = array($id => true);
            while ($parent && isset($cards[$parent]) && !isset($seen[$parent])) {
                $seen[$parent] = true;
                if ($card['touched'] > $result[$parent]) {
                    $result[$parent] = $card['touched'];
                }
                $parent = $cards[$parent]['parent'];
            }
        }
        foreach ($result as $id => $touched) {
            $q = $this->_getQuery();
            $q->addTable('cards');
            $q->addUpdate('card_touched', $touched);
            $q->addWhere('card_id = ' . (int) $id);
            $q->exec();
        }
    }
}
