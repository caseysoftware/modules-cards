<?php
/**
 * The board's JSON endpoint: index.php?m=cards&a=do_card_json&suppressHeaders=1
 *
 * POST only. Fields: __nonce (the session form token; index.php checks it
 * for every a=do_* request), op, and payload (a JSON object).
 *
 * Every change answers with the refreshed board (and the open card, when the
 * request names one), so the page never drifts from the server.
 *
 * @package web2project\modules\cards
 */
/** @var w2p_Core_CAppUI $AppUI */
if (!defined('W2P_BASE_DIR')) {
    die('You should not access this file directly.');
}
require_once W2P_BASE_DIR . '/modules/cards/cards.class.php';

if ('POST' !== $_SERVER['REQUEST_METHOD']) {
    CCardJson::error(405, 'method', 'Use POST.');
}

$access = new CCardAccess($AppUI);
if (!$access->can('access')) {
    CCardJson::error(403, 'forbidden', 'You don\'t have access to Cards.');
}

$op = (string) w2PgetParam($_POST, 'op', '');
$in = CCardJson::input();
$board = new CCardBoard($AppUI, $access);
$store = new CCardStore($AppUI->user_id);

$int = function ($key) use ($in) {
    return isset($in[$key]) ? (int) $in[$key] : 0;
};

/**
 * The board the page is showing ("board": a project id, or -1 for all
 * projects), else the project the change was made in.
 */
$boardFor = function ($projectId) use ($in, $access) {
    $shown = isset($in['board']) ? (int) $in['board'] : 0;
    if (!$shown && CCardSettings::DEFAULTS === (int) $projectId) {
        // The default settings belong to the all-projects board.
        $shown = CCardBoard::ALL;
    }
    if (CCardBoard::ALL === $shown || ($shown && $access->canSeeProject($shown))) {
        return $shown;
    }
    return (int) $projectId;
};

/**
 * Sends the board the page is showing, and the drawer's card if one is open.
 */
$respond = function ($projectId, $extra = array()) use ($board, $access, $in, $boardFor) {
    $data = array('board' => $board->board($boardFor($projectId)));
    $open = isset($in['open_card']) ? (int) $in['open_card'] : 0;
    if ($open && $access->canSeeCard($open)) {
        $data['card'] = $board->card($open);
    }
    CCardJson::send(array_merge($data, $extra));
};

/**
 * Loads a card the user may see, or stops with 404.
 */
$visibleCard = function ($cardId) use ($access) {
    $card = $cardId ? CCardStore::load($cardId) : null;
    if (!$card || !$access->canSeeCard($cardId)) {
        CCardJson::error(404, 'not_found', 'That card doesn\'t exist or you can\'t see it.');
    }
    return $card;
};

$requireRight = function ($right) use ($access) {
    if (!$access->can($right)) {
        CCardJson::error(403, 'forbidden', 'You don\'t have permission to ' . $right . ' cards.');
    }
};

$failed = function (CCardStore $store, $projectId) use ($board, $boardFor) {
    $errors = $store->getErrors();
    if (isset($errors['conflict'])) {
        CCardJson::error(409, 'conflict', $errors['conflict'], array(), array('board' => $board->board($boardFor($projectId))));
    }
    CCardJson::error(400, 'invalid', implode(' ', $errors), $errors);
};

$checklistFailed = function (CCardChecklist $list, $projectId) use ($board, $boardFor) {
    $errors = $list->getErrors();
    if (isset($errors['conflict'])) {
        CCardJson::error(409, 'conflict', $errors['conflict'], array(), array('board' => $board->board($boardFor($projectId))));
    }
    CCardJson::error(400, 'invalid', implode(' ', $errors), $errors);
};

/**
 * Loads a checklist item on a card the user may see, or stops with 404.
 * Returns the item and its card.
 */
$visibleItem = function ($itemId) use ($access) {
    $item = $itemId ? CCardChecklist::load($itemId) : null;
    if (!$item || !$access->canSeeCard((int) $item['item_card'])) {
        CCardJson::error(404, 'not_found', 'That checklist item doesn\'t exist or you can\'t see it.');
    }
    return array($item, CCardStore::load((int) $item['item_card']));
};

/**
 * A task link must be a task the user can see, in the card's project.
 */
$checkTask = function ($taskId, $projectId) use ($access) {
    if ($taskId && !$access->canSeeTask($taskId, $projectId)) {
        CCardJson::error(400, 'invalid', 'Pick a task from this project.', array('task' => 'Pick a task from this project.'));
    }
};

switch ($op) {
    case 'board':
        $projectId = $int('project_id');
        if (CCardBoard::ALL === $projectId) {
            CCardJson::send(array('board' => $board->board(CCardBoard::ALL)));
        }
        if (!$access->canSeeProject($projectId)) {
            CCardJson::error(404, 'not_found', 'That project doesn\'t exist or you can\'t see it.');
        }
        $respond($projectId);
        break;

    case 'card':
        $card = $visibleCard($int('card_id'));
        CCardJson::send(array('card' => $board->card($card['card_id'])));
        break;

    case 'create':
        $requireRight('add');
        $projectId = $int('project_id');
        $parentId = $int('parent');
        if (!$access->canSeeProject($projectId)) {
            CCardJson::error(404, 'not_found', 'That project doesn\'t exist or you can\'t see it.');
        }
        if ($parentId) {
            $parent = $visibleCard($parentId);
            if ((int) $parent['card_project'] !== $projectId) {
                CCardJson::error(400, 'invalid', 'A subcard must be in the same project as its parent.');
            }
        }
        $fields = isset($in['fields']) && is_array($in['fields']) ? $in['fields'] : array();
        $checkTask(isset($fields['task']) ? (int) $fields['task'] : 0, $projectId);
        $cardId = $store->create($projectId, $fields, $parentId);
        if (!$cardId) {
            $failed($store, $projectId);
        }
        $respond($projectId, array('created' => $cardId));
        break;

    case 'update':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $projectId = (int) $card['card_project'];
        $fields = isset($in['fields']) && is_array($in['fields']) ? $in['fields'] : array();
        if (array_key_exists('task', $fields)) {
            $checkTask((int) $fields['task'], $projectId);
        }
        if (!$store->update($card['card_id'], $int('version'), $fields)) {
            $failed($store, $projectId);
        }
        $respond($projectId);
        break;

    case 'move':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $projectId = (int) $card['card_project'];
        $fields = array();
        $group = isset($in['group']) ? (string) $in['group'] : 'status';
        $value = isset($in['value']) ? $in['value'] : null;
        switch ($group) {
            case 'status':
            case 'priority':
            case 'owner':
                if (null !== $value) {
                    $fields[$group] = (int) $value;
                }
                break;
            case 'task':
                if (null !== $value) {
                    $checkTask((int) $value, $projectId);
                    $fields['task'] = (int) $value;
                }
                break;
            case 'tag':
                // Handled after the move: drop the old column's tag, add the new one's.
                break;
            case 'project':
                // Reordering within the card's own project is fine; changing it is not.
                if (null !== $value && (int) $value !== $projectId) {
                    CCardJson::error(400, 'invalid', 'Cards can\'t be dragged between projects. Open the card and use Move to… next to its project.');
                }
                break;
            default:
                CCardJson::error(400, 'invalid', 'Unknown grouping.');
        }
        if (!$store->move($card['card_id'], $int('version'), $fields, $int('before'), $int('after'))) {
            $failed($store, $projectId);
        }
        if ('tag' == $group) {
            $from = $int('from_tag');
            $to = (int) $value;
            if ($from && $from !== $to) {
                $store->removeTag($card['card_id'], $from);
            }
            if ($to) {
                $names = CCardTags::names(array($to));
                if ($names) {
                    $store->addTag($card['card_id'], $names[$to]);
                }
            }
        }
        // Closing a parent may close its open subcards too, when asked.
        if ('status' == $group && !empty($in['close_subcards'])) {
            $status = CCardStatuses::get((int) $value);
            if ($status && CCardStatuses::CLOSED == $status['category']) {
                foreach (array_slice(CCardStore::withDescendants($card['card_id']), 1) as $subId) {
                    $sub = CCardStore::load($subId);
                    if ($sub && $access->canSeeCard($subId)
                        && !in_array((int) $sub['card_status'], CCardStatuses::closedIds(), true)) {
                        $store->update($subId, null, array('status' => (int) $value));
                    }
                }
            }
        }
        $respond($projectId);
        break;

    case 'delete':
        $requireRight('delete');
        $card = $visibleCard($int('card_id'));
        $deleted = $store->delete($card['card_id']);
        $respond((int) $card['card_project'], array('deleted' => $deleted));
        break;

    case 'comment':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        if (!$store->comment($card['card_id'], isset($in['text']) ? $in['text'] : '')) {
            $failed($store, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'dependency_add':
    case 'dependency_remove':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $other = $visibleCard($int('requires'));
        $ok = ('dependency_add' == $op)
            ? $store->addDependency($card['card_id'], $other['card_id'])
            : $store->removeDependency($card['card_id'], $other['card_id']);
        if (!$ok) {
            $failed($store, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'parent':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $parentId = $int('parent');
        if ($parentId) {
            $visibleCard($parentId);
        }
        if (!$store->setParent($card['card_id'], $parentId)) {
            $failed($store, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'copy':
        // Deep copy: the card, its subcards and their dependencies. Cards the
        // user can't see stay out of the copy.
        $requireRight('add');
        $card = $visibleCard($int('card_id'));
        $hidden = $access->hiddenForCopy($card['card_id']);
        $copied = $store->copy(
            $card['card_id'],
            isset($in['name']) ? (string) $in['name'] : null,
            isset($in['status']) && '' !== $in['status'] && null !== $in['status'] ? (int) $in['status'] : null,
            $hidden
        );
        if (!$copied) {
            $failed($store, (int) $card['card_project']);
        }
        $copy = CCardStore::load($copied['root']);
        $respond((int) $card['card_project'], array(
            'created' => $copied['root'],
            'copied' => count($copied['map']),
            'skipped' => $copied['skipped'],
            'key' => CCardStore::key($copy),
        ));
        break;

    case 'move_project_preview':
        // What "Move to…" would do, both with and without the cards
        // connected by dependencies, and where the card can go.
        $card = $visibleCard($int('card_id'));
        $projectId = (int) $card['card_project'];
        $projects = array();
        foreach ($access->visibleProjects(true) as $project) {
            if ($project['id'] !== $projectId) {
                $projects[] = array('id' => $project['id'], 'name' => $project['name']);
            }
        }
        $describe = function ($withRelated) use ($card, $access) {
            $plan = CCardStore::moveSet($card['card_id'], $withRelated);
            $parents = array();
            foreach ($plan['detached'] as $id) {
                $row = CCardStore::load($id);
                $parents[] = (int) $row['card_parent'];
            }
            $others = array_merge($parents, array_map(function ($p) { return $p[0]; }, $plan['cut']), array_map(function ($p) { return $p[1]; }, $plan['cut']));
            $visible = array_flip($access->visibleAmong(array_merge($plan['cards'], $others)));
            $related = array_flip($plan['related']);
            $detached = array_flip($plan['detached']);
            $inSet = array_flip($plan['cards']);
            $cards = array();
            $hidden = 0;
            foreach ($plan['cards'] as $id) {
                if (!isset($visible[$id])) {
                    $hidden++;
                    continue;
                }
                $row = CCardStore::load($id);
                $parent = isset($detached[$id]) ? CCardStore::load((int) $row['card_parent']) : null;
                $cards[] = array(
                    'id' => $id,
                    'key' => CCardStore::key($row),
                    'name' => $row['card_name'],
                    'task' => (int) $row['card_task'] ? CCardStore::taskLabel((int) $row['card_task']) : '',
                    'related' => isset($related[$id]),
                    'leaves_parent' => $parent ? (isset($visible[(int) $parent['card_id']]) ? CCardStore::label($parent) : 'a card you can\'t see') : '',
                );
            }
            $cut = array();
            foreach ($plan['cut'] as $pair) {
                list($from, $to) = $pair;
                $stays = isset($inSet[$from]) ? $to : $from;
                $moves = isset($inSet[$from]) ? $from : $to;
                $cut[] = array(
                    'moving' => isset($visible[$moves]) ? CCardStore::key(CCardStore::load($moves)) : '',
                    'staying' => isset($visible[$stays]) ? CCardStore::label(CCardStore::load($stays)) : 'a card you can\'t see',
                    'waits' => $moves === $from, // the moving card waits on the one staying
                );
            }

            return array(
                'ids' => $plan['cards'],
                'cards' => $cards,
                'hidden' => $hidden,
                'tasks' => count($plan['tasks']),
                'cut' => $cut,
                'too_many' => $plan['too_many'],
            );
        };
        CCardJson::send(array('move' => array(
            'card' => (int) $card['card_id'],
            'project' => $projectId,
            'project_name' => CCardStore::projectName($projectId),
            'projects' => $projects,
            'max' => CCardStore::MAX_MOVE,
            'plain' => $describe(false),
            'with_related' => $describe(true),
        )));
        break;

    case 'move_project':
        // Moves the card, its subcards and (when asked) the cards connected
        // to them by dependencies to another active project. Task links are
        // removed: tasks stay in their own project.
        $requireRight('add');
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $from = (int) $card['card_project'];
        $withRelated = !empty($in['related']);
        // Moving clears task links, so cards on tasks the user can't see
        // would turn up for everyone in the new project: refuse.
        $plan = CCardStore::moveSet($card['card_id'], $withRelated);
        if (count($access->visibleAmong($plan['cards'])) < count($plan['cards'])) {
            CCardJson::error(403, 'forbidden', 'Some of the cards that would move are on tasks you can\'t see. Ask someone who can see them to move this card.');
        }
        $to = $int('project_id');
        $allowed = false;
        foreach ($access->visibleProjects(true) as $project) {
            $allowed = $allowed || $project['id'] === $to;
        }
        if (!$allowed || $to === $from) {
            CCardJson::error(400, 'invalid', 'Pick another active project.', array('project' => 'Pick another active project.'));
        }
        $expected = isset($in['expected']) && is_array($in['expected']) ? $in['expected'] : null;
        $moved = $store->moveToProject($card['card_id'], $int('version'), $to, $withRelated, $expected);
        if (!$moved) {
            $failed($store, $from);
        }
        $respond($from, array(
            'moved' => count($moved),
            'project_id' => $to,
            'project_name' => CCardStore::projectName($to),
            'key' => CCardStore::key(CCardStore::load($card['card_id'])),
        ));
        break;

    case 'schedule_save':
        // Repeat a card: copy it on a schedule. The schedule runs as whoever
        // saved it last, so saving needs the rights a copy needs.
        $requireRight('add');
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $saved = CCardSchedules::save($card['card_id'], $AppUI->user_id, isset($in['schedule']) && is_array($in['schedule']) ? $in['schedule'] : array());
        if (is_string($saved)) {
            CCardJson::error(400, 'invalid', $saved, array('schedule' => $saved));
        }
        $respond((int) $card['card_project']);
        break;

    case 'schedule_remove':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        CCardSchedules::remove($card['card_id'], $AppUI->user_id);
        $respond((int) $card['card_project']);
        break;

    case 'tag_add':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        // "name" may hold several tags separated by commas; "tag" adds an
        // existing tag by id (its name may have a comma from before 0.3.0).
        $added = $int('tag')
            ? $store->attachTag($card['card_id'], $int('tag'))
            : $store->addTags($card['card_id'], isset($in['name']) ? $in['name'] : '');
        if (!$added) {
            $failed($store, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'tag_remove':
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $store->removeTag($card['card_id'], $int('tag'));
        $respond((int) $card['card_project']);
        break;

    case 'checklist_add':
        // "text" may hold several lines: one item per line.
        $requireRight('edit');
        $card = $visibleCard($int('card_id'));
        $list = new CCardChecklist($AppUI->user_id);
        $added = $list->add($card['card_id'], isset($in['text']) ? (string) $in['text'] : '', isset($in['due']) ? (string) $in['due'] : null);
        if (!$added) {
            $checklistFailed($list, (int) $card['card_project']);
        }
        $respond((int) $card['card_project'], array('added' => $added));
        break;

    case 'checklist_update':
        $requireRight('edit');
        list($item, $card) = $visibleItem($int('item_id'));
        $list = new CCardChecklist($AppUI->user_id);
        $fields = array();
        if (array_key_exists('text', $in)) {
            $fields['text'] = (string) $in['text'];
        }
        if (array_key_exists('due', $in)) {
            $fields['due'] = null === $in['due'] ? '' : (string) $in['due'];
        }
        if (!$list->update($item['item_id'], array_key_exists('version', $in) ? $int('version') : null, $fields)) {
            $checklistFailed($list, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'checklist_check':
        $requireRight('edit');
        list($item, $card) = $visibleItem($int('item_id'));
        $list = new CCardChecklist($AppUI->user_id);
        if (!$list->check($item['item_id'], !empty($in['done']))) {
            $checklistFailed($list, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'checklist_move':
        $requireRight('edit');
        list($item, $card) = $visibleItem($int('item_id'));
        $list = new CCardChecklist($AppUI->user_id);
        if (!$list->move($item['item_id'], $int('before'), $int('after'))) {
            $checklistFailed($list, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'checklist_remove':
        $requireRight('edit');
        list($item, $card) = $visibleItem($int('item_id'));
        $list = new CCardChecklist($AppUI->user_id);
        if (!$list->remove($item['item_id'])) {
            $checklistFailed($list, (int) $card['card_project']);
        }
        $respond((int) $card['card_project']);
        break;

    case 'settings':
        // project_id 0: the default settings (all-projects view), administrators only.
        $projectId = $int('project_id');
        if (CCardSettings::DEFAULTS === $projectId) {
            if (!$access->canConfigure(CCardSettings::DEFAULTS)) {
                CCardJson::error(403, 'forbidden', 'Only administrators can change the default board settings.');
            }
        } elseif (!$access->canSeeProject($projectId) || !$access->canConfigure($projectId)) {
            CCardJson::error(403, 'forbidden', 'You need edit rights on this project to change its board.');
        }
        CCardSettings::save($projectId, isset($in['settings']) && is_array($in['settings']) ? $in['settings'] : array());
        $respond($projectId);
        break;

    case 'statuses':
        if (!$access->canManageStatuses()) {
            CCardJson::error(403, 'forbidden', 'Only administrators can change the status list.');
        }
        $errors = CCardStatuses::save(isset($in['statuses']) && is_array($in['statuses']) ? $in['statuses'] : array());
        if ($errors) {
            CCardJson::error(400, 'invalid', implode(' ', $errors));
        }
        CCardJson::send(array('statuses' => CCardStatuses::all()));
        break;

    default:
        CCardJson::error(400, 'unknown_op', 'Unknown request.');
}
