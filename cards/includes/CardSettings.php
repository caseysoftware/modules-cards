<?php
/**
 * Board settings: soft WIP limits, which status columns are shown, which
 * fields cards show, and the optional features (links in text, card aging,
 * the new-card highlight). Stored as JSON, one row per project.
 *
 * Project 0 (DEFAULTS) holds the default configuration. The all-projects
 * view uses it, and so does any project that hasn't saved settings of its
 * own. Administrators change it from the all-projects view.
 *
 * @package web2project\modules\cards
 */
class CCardSettings
{
    /** The settings row that holds the defaults. */
    const DEFAULTS = 0;

    /** Fields a card can show on the board, and their built-in defaults. */
    const FIELDS = array(
        'key' => true, 'owner' => true, 'priority' => true, 'due' => true,
        'tags' => true, 'subcards' => true, 'checklist' => true, 'dependencies' => true, 'task' => true,
        'project' => true,
    );

    /** How descriptions and comments show: as typed, with links, or as Markdown. */
    const LINK_MODES = array('off', 'links', 'markdown');

    /** Card aging looks: fading (Regular) or yellowing and tearing (Pirate). */
    const AGING_STYLES = array('regular', 'pirate');

    /** Colors a new card can start in. */
    const HIGHLIGHT_COLORS = array('yellow', 'blue', 'green');

    /** Ranges for the numbers: [min, max]. */
    const AGING_DAYS = array(1, 90);
    const HIGHLIGHT_SECONDS = array(10, 600);

    /**
     * The optional features and their built-in defaults. Links show as links
     * from the start; Markdown, aging and the highlight are turned on per board.
     */
    const FEATURES = array(
        'links' => array('mode' => 'links'),
        'aging' => array('enabled' => false, 'style' => 'regular', 'days' => 7),
        'highlight' => array('enabled' => false, 'seconds' => 60, 'color' => 'yellow'),
    );

    /**
     * The default configuration (row 0, else the built-in defaults).
     *
     * @return array<string, mixed> columns, fields, links, aging, highlight
     */
    public static function defaults()
    {
        $stored = self::stored(self::DEFAULTS);

        return self::normalize(is_array($stored) ? $stored : array());
    }

    /**
     * A project's settings; anything it hasn't set comes from the defaults.
     *
     * @param int $projectId
     *
     * @return array<string, mixed> columns, fields, links, aging, highlight
     */
    public static function forProject($projectId)
    {
        if (self::DEFAULTS == (int) $projectId) {
            return self::defaults();
        }
        $stored = self::stored((int) $projectId);

        return self::normalize(is_array($stored) ? $stored : array(), self::defaults());
    }

    /**
     * @param int $projectId
     *
     * @return array<string, mixed>|null
     */
    protected static function stored($projectId)
    {
        $q = new w2p_Database_Query();
        $q->addTable('card_settings');
        $q->addQuery('settings_json');
        $q->addWhere('settings_project = ' . (int) $projectId);
        $json = $q->loadResult();
        $stored = $json ? json_decode((string) $json, true) : null;

        return is_array($stored) ? $stored : null;
    }

    /**
     * Keeps only known keys and sane values; missing ones come from $base,
     * else the built-in defaults.
     *
     * @param array<string, mixed>      $input
     * @param array<string, mixed>|null $base
     *
     * @return array<string, mixed> columns, fields, links, aging, highlight
     */
    public static function normalize(array $input, $base = null)
    {
        $columns = array();
        foreach (CCardStatuses::all() as $status) {
            $id = $status['id'];
            $fallback = isset($base['columns'][$id]) ? $base['columns'][$id] : array('wip' => 0, 'shown' => true);
            $given = (isset($input['columns'][$id]) && is_array($input['columns'][$id])) ? $input['columns'][$id] : array();
            $wip = isset($given['wip']) ? (int) $given['wip'] : (int) $fallback['wip'];
            $columns[$id] = array(
                'wip' => max(0, min(999, $wip)),
                'shown' => isset($given['shown']) ? (bool) $given['shown'] : (bool) $fallback['shown'],
            );
        }

        $fields = array();
        foreach (self::FIELDS as $field => $default) {
            $fallback = isset($base['fields'][$field]) ? (bool) $base['fields'][$field] : $default;
            $fields[$field] = isset($input['fields'][$field]) ? (bool) $input['fields'][$field] : $fallback;
        }

        $settings = array('columns' => $columns, 'fields' => $fields);
        foreach (self::FEATURES as $group => $defaults) {
            $settings[$group] = array();
            foreach ($defaults as $key => $default) {
                $fallback = isset($base[$group][$key]) ? $base[$group][$key] : $default;
                $given = (isset($input[$group]) && is_array($input[$group]) && array_key_exists($key, $input[$group]))
                    ? $input[$group][$key] : $fallback;
                $settings[$group][$key] = self::feature($group, $key, $given, $default);
            }
        }

        return $settings;
    }

    /**
     * One feature setting, checked: booleans as booleans, numbers clamped to
     * their range, choices from their list (anything else is the default).
     *
     * @param string $group
     * @param string $key
     * @param mixed  $value
     * @param mixed  $default
     *
     * @return mixed
     */
    protected static function feature($group, $key, $value, $default)
    {
        if (is_bool($default)) {
            return (bool) $value;
        }
        $ranges = array('aging.days' => self::AGING_DAYS, 'highlight.seconds' => self::HIGHLIGHT_SECONDS);
        if (isset($ranges[$group . '.' . $key])) {
            list($min, $max) = $ranges[$group . '.' . $key];
            return is_numeric($value) ? max($min, min($max, (int) $value)) : $default;
        }
        $choices = array('links.mode' => self::LINK_MODES, 'aging.style' => self::AGING_STYLES, 'highlight.color' => self::HIGHLIGHT_COLORS);
        $list = isset($choices[$group . '.' . $key]) ? $choices[$group . '.' . $key] : array();

        return in_array($value, $list, true) ? $value : $default;
    }

    /**
     * @param int                  $projectId DEFAULTS for the default configuration
     * @param array<string, mixed> $input
     *
     * @return array<string, mixed> columns, fields, links, aging, highlight
     */
    public static function save($projectId, array $input)
    {
        $base = (self::DEFAULTS == (int) $projectId) ? null : self::defaults();
        $settings = self::normalize($input, $base);
        $q = new w2p_Database_Query();
        $q->addTable('card_settings');
        $q->addReplace('settings_project', (int) $projectId);
        $q->addReplace('settings_json', json_encode($settings));
        $q->exec();

        return $settings;
    }

    /**
     * @param int[] $projectIds never the defaults row
     */
    public static function deleteFor(array $projectIds)
    {
        $ids = array_filter(array_map('intval', $projectIds));
        if (!$ids) {
            return;
        }
        $q = new w2p_Database_Query();
        $q->setDelete('card_settings');
        $q->addWhere('settings_project IN (' . implode(',', $ids) . ')');
        $q->exec();
    }
}
