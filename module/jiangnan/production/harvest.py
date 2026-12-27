import time

import cv2
import numpy as np

from module.jiangnan.core import gestures
from module.base.button import Button
from module.jiangnan.assets import (
    DISCARD_PROMPT_CHECK,
    HARVEST_CANCEL_BUTTON,
    HARVEST_DISCARD_BUTTON,
)
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.production.map_motion import measure_pan
from module.logger import logger


class JiangnanHarvest(JiangnanBuilding):
    """搜索指定建筑并收取其“完成”产物。"""

    # “前往目的地”后的镜头并不保证把码头和完成牌同时放在中央；
    # 部分城市的完成牌会贴近屏幕上沿。覆盖整块城市可操作区域，避开
    # 左侧等级栏和最右任务栏即可，不能再从 y=100 才开始搜索。
    COMPLETE_SEARCH_AREA = (75, 20, 1180, 680)
    # 强制收获提示跟随被点击的完成牌出现，也可能靠近画面边缘。
    FULL_SEARCH_AREA = COMPLETE_SEARCH_AREA

    def __init__(self, config, device=None, task=None):
        super().__init__(config=config, device=device, task=task)
        self.last_discarded = False
        self.last_harvest_blocked_reason = None
        self.last_harvest_count = 0
        self._harvest_click_serial = 0
        from module.jiangnan.recognition.icon_library import ui_icon
        self._force_action_template = ui_icon('force_scroll')
        self._force_action_variants = (ui_icon('normal_scroll_action'),)
        self._harvest_video_template = ui_icon('video_action')

    def find_complete(self, similarity=0.61, *, excluded_centers=(), target=None, image=None):
        """Read the two upright characters, regardless of the product above them."""
        from module.jiangnan.recognition.harvest_labels import completion
        frame = self.device.image if image is None else image
        area = self.COMPLETE_SEARCH_AREA
        if target is not None:
            x, y, right, bottom = target.button
            area = (x-48, y-105, right+48, bottom+85)
        box = completion(frame, area, excluded_centers, minimum=max(.90, similarity))
        if box is None:
            return None
        x, y, right, bottom = box
        return Button(area=(), color=(), button=(x+4, y+3, right-4, bottom-4),
                      name=f'HARVEST_COMPLETE_DYNAMIC_{x+21}_{y+39}')

    def find_top_edge_complete(self, *, excluded_centers=()):
        """Only accept a single 成 when the first character is off screen."""
        from module.jiangnan.recognition.harvest_labels import completion
        left, top, right, _ = self.COMPLETE_SEARCH_AREA
        box = completion(self.device.image, (left, 0, right, top+78), excluded_centers, edge=True)
        if box is None:
            return None
        x, y, right, bottom = box
        cx, cy = (x+right)//2, (y+bottom)//2
        return Button(area=(), color=(), button=(cx-7, cy-5, cx+7, cy+5),
                      name=f'HARVEST_TOP_EDGE_COMPLETE_{cx}_{cy}')

    def completion_blocked_tap(self, target, frame):
        """An overflow notification alone never authorizes discarding goods."""
        return (target is not None and frame is not None
                and self.find_complete(target=target, image=frame) is not None)

    def find_complete_action(self, complete):
        """Find the non-video action revealed after tapping a 完成 banner."""
        x1, y1, x2, y2 = complete.button
        center_x, center_y = (x1+x2)//2, (y1+y2)//2
        return self._find_force_action(
            (center_x - 130, center_y + 45,
             center_x + 105, center_y + 250),
            'HARVEST_NORMAL_ACTION_DYNAMIC',
        )

    def _find_force_action(self, area, name, *, banner=None):
        from module.jiangnan.recognition.vision import stable_feature_maps, template_peak
        from module.jiangnan.production.harvest_obstruction import harvest_action_obstructed

        image = self.device.image
        height, width = image.shape[:2]
        x1, y1, x2, y2 = area
        x1, y1 = max(75, x1), max(20, y1)
        x2, y2 = min(width - 20, x2), min(height - 20, y2)
        patch = image[y1:y2, x1:x2]
        best = None
        wider_match = None
        templates = (self._force_action_template,) + tuple(
            getattr(self, '_force_action_variants', ())
        )
        fitting = [(index, template) for index, template in enumerate(templates)
                   if patch.shape[0] >= template.shape[0] and patch.shape[1] >= template.shape[1]]
        score_maps = stable_feature_maps(patch, (template for _, template in fitting), components=False)
        for (index, template), scores in zip(fitting, score_maps):
            h, w = template.shape[:2]
            bounds = None
            if banner is None:
                score, (x, y) = template_peak(scores)
            else:
                banner_x, banner_y = banner
                # Anchor the button center. Its left half can extend outside
                # the banner even when the entire tool is visible on screen.
                left = max(0, banner_x - 20 - w // 2 - x1)
                top = max(0, banner_y + 115 - y1)
                right = min(patch.shape[1] - w + 1, banner_x + 205 - x1 - w + 1)
                bottom = min(patch.shape[0] - h + 1, banner_y + 325 - y1 - h + 1)
                bounds = left, top, right, bottom
                score, (x, y) = template_peak(scores, bounds)
            if score >= (0.66 if index == 0 else 0.82):
                if harvest_action_obstructed(image, (x1 + x + w // 2, y1 + y + h // 2)):
                    continue
                if best is None or score > best[0]:
                    best = score, (x, y), template
                if banner is not None and score >= 0.92:
                    # The button beside the banner is confirmed. Skip the
                    # remaining variants while the temporary action is live.
                    break
                continue
            if bounds is not None and best is None:
                # Full-map matches can recover buttons shifted away from the
                # banner. Require a stronger glyph match outside the local search.
                score, (x, y) = template_peak(scores, (
                    max(0, banner_x + 40 - 300 - x1 - w // 2),
                    max(0, banner_y + 110 - y1 - h // 2),
                    min(patch.shape[1] - w + 1, banner_x + 40 + 301 - x1 - w // 2),
                    min(patch.shape[0] - h + 1, banner_y + 346 - y1 - h // 2),
                ))
                if score < (0.87 if index == 0 else 0.92):
                    continue
                if harvest_action_obstructed(image, (x1 + x + w // 2, y1 + y + h // 2)):
                    continue
                if wider_match is None or score > wider_match[0]:
                    wider_match = score, (x, y), template
        best = best or wider_match
        if best is None:
            return None
        score, location, template = best
        logger.attr('ForceHarvestIconScore', f'{score:.3f}')
        cx = x1 + location[0] + template.shape[1] // 2
        cy = y1 + location[1] + template.shape[0] // 2
        return Button(
            area=(), color=(),
            button=(cx - 8, cy - 8, cx + 8, cy + 8),
            name=name,
        )

    def find_warehouse_full(self, similarity=0.60):
        """动态识别仓满状态，并定位实际强制收获按钮。"""
        from module.jiangnan.recognition.harvest_labels import warehouse_banner

        self._warehouse_full_banner_visible = False
        image = self.device.image
        observation = (image, getattr(self.device, 'screenshot_captured_at', None))
        match = warehouse_banner(image, self.FULL_SEARCH_AREA, minimum=max(.90, similarity))
        if match is None:
            return None
        left, top, score = match
        self._warehouse_full_banner_visible = True
        action = self._find_force_action(
            (left - 300, top + 70, left + 380, top + 385),
            'FORCE_HARVEST_DYNAMIC', banner=(left, top),
        )
        video = getattr(self, '_harvest_video_template', None)
        if action is None and video is not None:
            action = self._find_occluded_force_action(left, top, video)
        if action is not None:
            logger.info(f'Warehouse full found: score={score:.3f}, force={action.button}')
            action.harvest_observation = observation
        return action

    def _find_occluded_force_action(self, left, top, video_template):
        """Locate the visible red surface of the left button beside the video glyph."""
        from module.jiangnan.production.harvest_obstruction import harvest_action_obstructed
        image = self.device.image
        height, width = image.shape[:2]
        vh, vw = video_template.shape[:2]
        x1, x2 = max(75, left + 52), min(width, left + 238)
        y1, y2 = max(20, top + 110), min(height, top + 330)
        search = image[y1:y2, x1:x2]
        # Keep the full match first. When a flag or the edge clips the ad,
        # its teal film frame still identifies the right-hand button.
        for first, last, cutoff in ((0, vw, .85), (3, 31, .89), (17, 45, .89)):
            if x2 - x1 < last - first or y2 - y1 < vh:
                continue
            part = video_template[:, first:last]
            _, score, _, (vx, vy) = cv2.minMaxLoc(cv2.matchTemplate(
                search, part, cv2.TM_CCOEFF_NORMED,
            ))
            if score < cutoff:
                continue
            break
        else:
            return None
        # The ad anchors the search. Require a matching edge of the tool itself.
        cx, cy = x1 + vx - first + vw // 2 - 87, y1 + vy + vh // 2
        tool = self._force_action_template
        for offset in (0, tool.shape[1]-13):
            strip = tool[:, offset:offset+13]
            x, y = cx-tool.shape[1]//2+offset, cy-tool.shape[0]//2
            patch = image[max(0, y-5):y+len(strip)+5, max(0, x-5):x+18]
            if patch.shape[0] < len(strip) or patch.shape[1] < 13:
                continue
            if cv2.minMaxLoc(cv2.matchTemplate(patch, strip, cv2.TM_CCOEFF_NORMED))[1] >= .80:
                break
        else:
            return None
        x1, x2 = max(75, cx - 40), min(width, cx + 41)
        y1, y2 = max(20, cy - 40), min(height, cy + 41)
        yy, xx = np.ogrid[y1:y2, x1:x2]
        disk = (xx - cx) ** 2 + (yy - cy) ** 2 <= 34 ** 2
        # Right-side event bubbles protrude left of the visible sidebar.
        # The 02:49 failure had a perfectly red surface at (1068,449),
        # but that click opened the merchandise shop. Do not authorize an
        # inferred/partly occluded action in that HUD interception zone.
        safe = (((xx >= 145) | (yy < 480)) & ((xx < 825) | (yy < 520))
                & (xx < 1040))
        # Compare the aligned native button face. Clearance is only used to
        # choose a safe tap inside the part that is still visible.
        from module.jiangnan.recognition.icon_library import ui_icon
        face = ui_icon('harvest_face')
        ref = face[y1-cy+40:y2-cy+40, x1-cx+40:x2-cx+40]
        if not ref.size:
            return None
        matched = cv2.absdiff(image[y1:y2, x1:x2], ref).max(axis=2) <= 12
        # An uninterrupted blank face has no evidence of a covered glyph.
        if np.mean(matched[disk]) > .85:
            return None
        visible = matched & safe & disk
        spread = any(
            np.count_nonzero(visible & (axis < center - 14)) >= 65
            and np.count_nonzero(visible & (axis > center + 14)) >= 65
            for axis, center in ((xx, cx), (yy, cy))
        )
        area = np.count_nonzero(visible)
        if area < 200 or not spread:
            return None
        _, clearance, _, (px, py) = cv2.minMaxLoc(cv2.distanceTransform(
            visible.astype('uint8'), cv2.DIST_L2, 5,
        ))
        if clearance < 4:
            return None
        px, py = x1 + px, y1 + py
        if harvest_action_obstructed(image, (px, py)):
            return None
        logger.info(f'Warehouse full found: visible force surface at ({px}, {py}), video={score:.3f}')
        return Button(
            area=(), color=(), button=(px - 2, py - 2, px + 2, py + 2),
            name='FORCE_HARVEST_DYNAMIC',
        )

    def is_warehouse_full(self):
        return self.find_warehouse_full() is not None

    def find_discard_prompt_buttons(self):
        """定位仓满确认框的左右按钮；右侧可能是“丢弃”或“看广告”。"""
        x1, y1, x2, y2 = (300, 420, 980, 590)
        patch = self.device.image[y1:y2, x1:x2]
        from module.jiangnan.recognition.harvest_labels import modal_buttons
        candidates = modal_buttons(patch, x1, y1)
        pairs = []
        for index, first in enumerate(candidates):
            for second in candidates[index + 1:]:
                a, b = sorted((first, second), key=lambda item: item[0])
                ac = (a[0] + a[2] / 2, a[1] + a[3] / 2)
                bc = (b[0] + b[2] / 2, b[1] + b[3] / 2)
                if 170 <= bc[0] - ac[0] <= 360 and abs(ac[1] - bc[1]) <= 28:
                    score = abs((ac[0] + bc[0]) / 2 - 640) + abs(ac[1] - bc[1]) * 3
                    pairs.append((score, a, b))
        if not pairs:
            return None
        _, left_button, right_button = min(pairs)
        def make_button(item, name):
            left, top, width, height = item
            return Button(area=(), color=(), button=(left + 8, top + 5, left + width - 8, top + height - 5), name=name)
        return make_button(left_button, 'HARVEST_CANCEL_DYNAMIC'), make_button(right_button, 'HARVEST_DISCARD_DYNAMIC')

    def is_discard_prompt(self):
        return self.appear(DISCARD_PROMPT_CHECK, offset=(28, 28), similarity=0.76) or self.find_discard_prompt_buttons() is not None

    def _is_discard_action(self, button):
        """Require OCR confirmation of 丢弃 before clicking the right action."""
        x1, y1, x2, y2 = button.button
        from module.jiangnan.recognition import text
        cx, cy = (x1+x2)//2, (y1+y2)//2
        line = self.device.image[max(0, cy-18):cy+18, max(0, cx-38):cx+37]
        return line.shape[:2] == (36, 75) and bool(text.read_lines([line], {'丢弃'})[0][0])

    def _remember_harvest_complete(self, button):
        self._harvest_complete_reference = tuple(button.button)

    def _match_harvest_complete(self):
        from module.jiangnan.recognition.harvest_labels import completion
        x1, y1, x2, y2 = self._harvest_complete_reference
        cx, cy = (x1+x2)//2, (y1+y2)//2
        frame = self.device.image
        box = completion(frame, (cx-46, max(0, cy-64), cx+46, cy+65), ())
        if box is None:
            from module.jiangnan.recognition.harvest_labels import flag_visible
            if flag_visible(frame, cx, cy):
                return None, None
            return 0., None
        x, y, right, bottom = box
        return 1., Button(area=(), color=(), button=(x+4, y+3, right-4, bottom-4),
                          name='HARVEST_REOPEN_CONFIRMED_COMPLETE')

    def _reopen_force_action_after_pan(self, before, reference):
        """Reopen the same completion only after the camera shift is confirmed."""
        shift = measure_pan(before, self.device.image, expected=(0, -120), tolerance=55)
        if shift is None or not self.is_unobstructed_main():
            return None
        x1, y1, x2, y2 = reference
        dx, dy = map(round, shift)
        self._harvest_complete_reference = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
        deadline = time.monotonic() + .65
        while getattr(self, '_warehouse_full_banner_visible', False):
            # Tapping an already selected completion can dismiss its menu.
            if time.monotonic() >= deadline:
                return None
            self.device.sleep(.08)
            self.device.screenshot()
            action = self.find_warehouse_full()
            if action is not None:
                return action
        score, marker = self._match_harvest_complete()
        if score is None or score < .75 or not self.is_unobstructed_main():
            return None
        logger.info('Reopen relocated completion after force harvest action disappeared during pan')
        self.device.click(marker)
        deadline = time.monotonic() + 1.15
        while time.monotonic() < deadline:
            self.device.sleep(.08)
            self.device.screenshot()
            action = self.find_warehouse_full()
            if action is not None:
                return action
        return None

    def resolve_warehouse_full(self, force=True, timeout=6, force_button=None):
        """处理仓满；不点击广告，右侧不是“丢弃”时取消本次收获。"""
        def force_button_is_fresh(button):
            observation = getattr(button, 'harvest_observation', None)
            if not isinstance(observation, tuple):
                return True
            frame, captured_at = observation
            if (frame is self.device.image
                    and (captured_at is None or time.monotonic() - captured_at <= 0.25)):
                return True
            self.last_harvest_blocked_reason = 'warehouse_full_action_expired'
            logger.info('Force harvest observation expired; skip its old click position')
            return False

        def overlaps_city_seal(button):
            left, _, _, bottom = button.button
            if left >= 145 or bottom <= 480:
                return False
            # The city seal can intercept the tool at the left edge.
            self.last_harvest_blocked_reason = 'warehouse_full_action_covered'
            logger.warning('Force harvest overlaps the city seal; leave this target for a clear view')
            self.save_abnormal_screenshot('force_harvest_city_seal_overlap', interval=30)
            return True

        if force_button is None:
            # Direct production-panel calls may follow another building's
            # cleanup. Only an immediate, supplied action can reuse its flag.
            self._harvest_complete_reference = None
        self.last_harvest_blocked_reason = None
        self.last_discarded = False
        prompt_visible = (
            False if force_button is not None else self.is_discard_prompt()
        )
        if prompt_visible:
            force_button = None
        elif force_button is None:
            force_button = self.find_warehouse_full()
        if force_button is not None:
            for attempt in range(2):
                if not force_button_is_fresh(force_button):
                    return False
                x1, y1, x2, y2 = force_button.button
                if (x1 + x2) // 2 < 825 or (y1 + y2) // 2 < 520:
                    break
                # The task/build toolbar intercepts clicks well above its
                # visible top edge. Move the map and detect the live icon again.
                logger.warning('Force harvest action covered by bottom navigation')
                before = getattr(self.device, 'image', None)
                reference = getattr(self, '_harvest_complete_reference', None)
                self._harvest_complete_reference = None
                gestures.move(self.device, (650, 470), (650, 310), name='FORCE_HARVEST_UNCOVER_ACTION',
                              swipe=0.25, delay=0.4, capture=True)
                force_button = self.find_warehouse_full()
                if (force_button is None and reference is not None
                        and getattr(self, 'REOPEN_FORCE_ACTION_AFTER_PAN', False)):
                    force_button = self._reopen_force_action_after_pan(before, reference)
                if force_button is None:
                    break
            if force_button is None or (
                ((force_button.button[0] + force_button.button[2]) // 2 >= 825)
                and ((force_button.button[1] + force_button.button[3]) // 2 >= 520)
            ):
                logger.warning('Force harvest action remains covered after repositioning')
                self.last_harvest_blocked_reason = 'warehouse_full_action_covered'
                self.save_abnormal_screenshot('force_harvest_action_covered')
                return False
            if overlaps_city_seal(force_button):
                return False
        if force_button is None and not prompt_visible:
            # 强制收获按钮可能被基础 UI 或固定界面遮挡。
            # 无法安全点击时跳过本次收获，不能误报为已处理仓满。
            logger.info('Force harvest button unavailable; skip this warehouse-full harvest')
            self.last_harvest_blocked_reason = 'warehouse_full_action_unconfirmed'
            if (getattr(self, 'REOPEN_FORCE_ACTION_AFTER_PAN', False)
                    and getattr(self, '_warehouse_full_banner_visible', False)):
                self.save_abnormal_screenshot('force_harvest_action_missing', interval=30)
            return False
        logger.warning('Warehouse is full')
        action_frames = []
        if force_button is not None:
            # The banner and force action were confirmed in this frame.
            # Re-sampling can consume the entire lifetime of this temporary
            # button; tap it before taking another screenshot.
            action_frame = getattr(self.device, 'image', None)
            if not force_button_is_fresh(force_button):
                return False
            self.device.click(force_button)
            # Retain the exact flag/button frame without disk I/O during the
            # short-lived action. Persist only if the flow later times out.
            if action_frame is not None:
                action_frames.append(('force_harvest_before_click', action_frame))
        click_count = int(force_button is not None)
        last_click = time.time()
        reopened_complete = False
        target_absent_since = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.screenshot()
            prompt_buttons = self.find_discard_prompt_buttons()
            prompt_template = self.appear(
                DISCARD_PROMPT_CHECK, offset=(28, 28), similarity=0.76
            )
            if prompt_buttons is not None or prompt_template:
                if prompt_buttons is not None:
                    # The confirm dialog slides upwards after it first becomes
                    # detectable. A coordinate from that frame can end up well
                    # below the button by the time the device receives a click.
                    self.device.sleep(0.3)
                    self.device.screenshot()
                    settled_buttons = self.find_discard_prompt_buttons()
                    if settled_buttons is None:
                        logger.info('Warehouse-full modal buttons disappeared while settling')
                        continue
                    previous_right = getattr(prompt_buttons[1], 'button', None)
                    current_right = getattr(settled_buttons[1], 'button', None)
                    if previous_right is not None and current_right is not None:
                        previous_center = (
                            (previous_right[0] + previous_right[2]) // 2,
                            (previous_right[1] + previous_right[3]) // 2,
                        )
                        current_center = (
                            (current_right[0] + current_right[2]) // 2,
                            (current_right[1] + current_right[3]) // 2,
                        )
                        if max(abs(a - b) for a, b in zip(previous_center, current_center)) > 8:
                            logger.info(
                                f'Warehouse-full modal still moving: '
                                f'{previous_center} -> {current_center}'
                            )
                            continue
                    prompt_buttons = settled_buttons
                if prompt_buttons is not None:
                    cancel_button, right_button = prompt_buttons
                    logger.info('Use live warehouse-full modal buttons')
                else:
                    cancel_button = self.anchored_button(
                        DISCARD_PROMPT_CHECK, HARVEST_CANCEL_BUTTON,
                        name='HARVEST_CANCEL_DYNAMIC', inset=8,
                    )
                    right_button = self.anchored_button(
                        DISCARD_PROMPT_CHECK, HARVEST_DISCARD_BUTTON,
                        name='HARVEST_RIGHT_ACTION_DYNAMIC', inset=8,
                    )
                discard_available = force and self._is_discard_action(right_button)
                if force and not discard_available:
                    logger.info(
                        'Warehouse full: right action is not confirmed as 丢弃; '
                        'skip harvest because ads are disabled'
                    )
                    self.last_harvest_blocked_reason = 'warehouse_full_no_discard'
                target = right_button if discard_available else cancel_button
                logger.info('Discard overflow materials' if discard_available else 'Cancel harvest because warehouse is full')
                self.device.click(target)
                if not discard_available:
                    self.device.sleep(0.8)
                    return False
                # A successful click is not proof that the final discard was
                # accepted. Confirm the modal has closed on the main map.
                absent_frames = 0
                confirm_deadline = time.time() + timeout
                while time.time() < confirm_deadline:
                    self.device.sleep(0.25)
                    self.device.screenshot()
                    still_open = self.is_discard_prompt()
                    absent_frames = absent_frames + 1 if not still_open else 0
                    if absent_frames >= 2 and self.is_in_main():
                        self.last_discarded = True
                        logger.info('Discard confirmed: modal closed on main map')
                        return True
                logger.warning('Discard action did not return to main map')
                self.last_harvest_blocked_reason = 'discard_unconfirmed'
                self.save_abnormal_screenshot('discard_unconfirmed')
                return False

            # 活动居民可能截获强制收获点击。只认完整的“建筑兑换”标题，
            # 不在未知页面盲退，也不在返回后复用强制按钮的坐标。
            from module.jiangnan.recognition.text import locate
            if click_count and locate(getattr(self.device, 'image', None), 'production/harvest/exchange_title',
                                      (177, 56, 330, 476)):
                logger.warning('Force harvest opened 建筑兑换; return to map')
                self.last_harvest_blocked_reason = 'warehouse_full_exchange'
                self.device.press_back()
                for _ in range(5):
                    self.device.sleep(0.25)
                    self.device.screenshot()
                    if self.is_unobstructed_main() and not self.is_discard_prompt():
                        self.last_harvest_blocked_reason = 'warehouse_full_action_covered'
                        break
                return False
            if getattr(self, 'handle_city_map_overlays', lambda: False)():
                target_absent_since = None
                continue

            current_full = self.find_warehouse_full()
            if (current_full is None and not getattr(self, '_warehouse_full_banner_visible', False)
                    and click_count > 0
                    and time.time() - last_click >= 1.2
                    and getattr(self, '_harvest_complete_reference', None) is not None
                    and self.is_in_main()):
                score, complete = self._match_harvest_complete()
                if score is not None and score < 0.45:
                    if target_absent_since is None:
                        target_absent_since = time.time()
                    elif time.time() - target_absent_since >= 1.5:
                        self.last_discarded = bool(force)
                        logger.info('Warehouse-full target collected without a confirmation modal')
                        return True
                else:
                    target_absent_since = None
                if score is not None and score >= 0.75 and not reopened_complete:
                    self.device.click(complete)
                    reopened_complete = True
                    click_count = 0
                    last_click = time.time()
                    deadline = max(deadline, last_click + 3)
                    logger.info('Reopen unchanged completed target after lost warehouse-full action')
                    continue
            else:
                # 中途重新看到仓满旗或离开主地图，不能累计为目标持续消失。
                target_absent_since = None

            # 实机偶尔吞掉强制收获点击。只有仓满旗仍明确存在时才重试，
            # 避免在确认弹窗动画期间盲点；每次都重新定位按钮当前位置。
            # 重新展开“完成”后 click_count 为零，新出现的短暂操作钮
            # 必须立即点击，不能沿用展开旗帜那次点击的 1.2 秒等待。
            if click_count < 3 and (click_count == 0 or time.time() - last_click >= 1.2):
                retry_button = current_full
                if retry_button is not None:
                    if overlaps_city_seal(retry_button):
                        return False
                    x1, y1, x2, y2 = retry_button.button
                    if (x1 + x2) // 2 >= 825 and (y1 + y2) // 2 >= 520:
                        logger.warning(
                            'Retry force harvest action covered by bottom navigation'
                        )
                        self.last_harvest_blocked_reason = 'warehouse_full_action_covered'
                        self.save_abnormal_screenshot('force_harvest_action_covered')
                        return False
                    click_count += 1
                    last_click = time.time()
                    logger.info(
                        f'Retry force harvest button: {click_count}/3'
                    )
                    action_frame = getattr(self.device, 'image', None)
                    if not force_button_is_fresh(retry_button):
                        return False
                    self.device.click(retry_button)
                    if action_frame is not None:
                        action_frames.append(('force_harvest_before_retry', action_frame))
            self.device.sleep(0.25)
        logger.warning('Discard confirmation prompt timeout')
        for reason, action_frame in action_frames:
            self.save_abnormal_screenshot(reason, image=action_frame)
        self.save_abnormal_screenshot('discard_prompt_timeout')
        return False

    def harvest_centered_building(self, force=True):
        """收获当前居中的建筑；仓满时按 force 决定丢弃或取消。"""
        self.last_discarded = False
        self.device.screenshot()
        complete = self.find_complete()
        if complete is None:
            logger.info('Centered building has no completed production')
            return True

        logger.info('Click completed production')
        if hasattr(self, '_remember_harvest_complete'):
            self._remember_harvest_complete(complete)
        self.device.click(complete)

        # 完成点击后立即寻找棒状强制收获按钮。
        # 不等待普通清场循环，避免完成旗状态覆盖强制收获流程。
        for _ in range(10):
            self.device.sleep(0.1)
            self.device.screenshot()
            force_button = self.find_warehouse_full()
            if force_button is not None:
                logger.info('Immediate force harvest button found after complete click')
                # A second 完成 tap can close this temporary action. The
                # current frame already confirms its left-hand icon.
                if not self.resolve_warehouse_full(
                    force=force, force_button=force_button,
                ):
                    return False
                break

        click_count = 1
        last_click = time.time()
        absent_since = None
        deadline = time.time() + 8
        while time.time() < deadline:
            # 仓满旗帜大约只显示一秒，取消浮字 OCR 后直接快速
            # 采样该旗帜，不等待随机位置的增加数量动画。
            self.device.sleep(0.08)
            self.device.screenshot()
            force_button = self.find_warehouse_full()
            if force_button is not None:
                if not self.resolve_warehouse_full(
                    force=force, force_button=force_button,
                ):
                    return False
                # 强制收获只是处理仓满阻塞，不代表当前收获流程结束。
                # 仓满确认后重新扫描完成标记，继续处理剩余收获。
                absent_since = None
                last_click = time.time()
                logger.info('Force harvest handled, continue scanning completed nodes')
                continue

            current = self.find_complete()
            if current is None:
                # 点击后的缩放/闪烁动画会让模板短暂低于阈值。只有“完成”连续
                # 1.5 秒都没有恢复，才可以认定资源确实已经被收取。
                if absent_since is None:
                    absent_since = time.time()
                if self.is_in_main() and time.time() - absent_since >= 1.5:
                    logger.info('Building harvest completed')
                    return True
            else:
                absent_since = None
                # 标记仍在说明上次点击没有生效（常见于动画或随机点到边缘）。
                # 限制重试次数和间隔，避免快速连点。
                if click_count < 3 and time.time() - last_click >= 2:
                    click_count += 1
                    last_click = time.time()
                    logger.info(f'Retry completed production: {click_count}/3')
                    self.device.click(current)

        logger.warning('Building harvest result timeout')
        self.save_abnormal_screenshot('building_harvest_timeout')
        return False

    def harvest_all_visible(
        self,
        force=True,
        limit=32,
        require_one=False,
        initial_wait=4.0,
        require_main_for_empty=True,
        allow_reposition=True,
        include_top_edge=False,
        skip_blocked=False,
        blocked_centers=None,
        obstructed_centers=None,
        blocking_target=None,
    ):
        """强制收完当前城市画面中所有可见的“完成”节点。

        每次点击后重新截图和定位，不复用旧坐标。因此多个完成牌距离
        很远、动画导致短暂消失或其中一个触发仓满提示时，仍会继续
        处理剩余节点。
        """
        excluded_centers = [] if blocked_centers is None else blocked_centers
        marker_attempts = []
        action_attempts = []

        def scan_complete():
            kwargs = {'excluded_centers': excluded_centers} if excluded_centers else {}
            if blocking_target is not None:
                return self.find_complete(target=blocking_target, **kwargs)
            complete = self.find_complete(**kwargs)
            if complete is None and include_top_edge:
                complete = self.find_top_edge_complete(**kwargs)
            return complete

        def attempts_near(centers, center):
            x, y = center
            return sum(abs(cx - x) <= 20 and abs(cy - y) <= 20 for cx, cy in centers)

        def can_skip_failed_action(before):
            if not skip_blocked:
                return False
            self.device.screenshot()
            return (self.current_navigation_page() == 'main' and not self.is_discard_prompt()
                    and self._map_view_unchanged(before, self.device.image))

        discarded_any = False
        close_map_overlays = getattr(self, 'handle_city_map_overlays', lambda: False)
        click_count = 0
        self.last_harvest_count = 0
        self.last_harvest_blocked_reason = None
        empty_since = None
        last_tapped_marker = None
        last_marker_frame = None
        recover_production_panel = getattr(self, 'RECOVER_PRODUCTION_PANEL_DURING_HARVEST', False)
        last_complete_center = None
        same_complete_count = 0
        last_action_center = None
        navigation_overlap_pans = 0
        left_overlay_pans = 0
        for index in range(max(1, int(limit))):
            self.device.screenshot()
            if getattr(self, 'is_network_timeout_popup', lambda: False)():
                logger.warning('Network popup interrupted visible harvest')
                self.handle_network_timeout_popup()
                empty_since = None
                continue
            if close_map_overlays():
                empty_since = None
                continue
            complete = scan_complete()
            if complete is None:
                if blocking_target is not None and not click_count and not require_one:
                    self.last_harvest_count = 0
                    self.last_discarded = False
                    return True
                # 收获动画会让旗帜短暂消失。连续确认一小段时间，避免第
                # 二条完成节点刚好在动画结束后出现而被误判为全部清空。
                if empty_since is None:
                    empty_since = time.time()
                # A search already waited for centering before this scan.
                # Honour its shorter empty check; keep the full animation
                # grace period after any actual harvest.
                wait_time = 1.2 if click_count else max(float(initial_wait), 0.4)
                page = self.current_navigation_page()
                if (recover_production_panel and last_tapped_marker is not None
                        and page in ('production_idle', 'production_working', 'farm_idle', 'farm_working')):
                    logger.info(f'Harvest opened {page} at {last_tapped_marker}; return to city map')
                    if (not self.ui_goto_main(max_back=1, foreground_verified=True)
                            or not self._map_view_unchanged(last_marker_frame, self.device.image)):
                        self.last_harvest_count = click_count
                        self.last_discarded = discarded_any
                        return False
                    excluded_centers.append(last_tapped_marker)
                    last_tapped_marker = None
                    last_marker_frame = None
                    empty_since = None
                    continue
                if page in ('build', 'building_search', 'warehouse'):
                    logger.warning(
                        f'Harvest left city map for {page}; stop clearing'
                    )
                    self.save_abnormal_screenshot('harvest_left_map')
                    self.last_harvest_count = click_count
                    self.last_discarded = discarded_any
                    return False
                main_ready = not require_main_for_empty or page == 'main'
                elapsed_empty = time.time() - empty_since
                if recover_production_panel and not main_ready and elapsed_empty >= 3:
                    logger.warning(f'Harvest map did not return after waiting: page={page}')
                    self.last_harvest_count = click_count
                    self.last_discarded = discarded_any
                    return False
                if main_ready and elapsed_empty >= wait_time:
                    self.last_harvest_count = click_count
                    if require_one and click_count == 0:
                        logger.warning(
                            'Arrived transport has no visible completed node; '
                            'do not mark it collected'
                        )
                        self.last_discarded = discarded_any
                        return False
                    if excluded_centers:
                        logger.info(
                            f'Visible harvest finished: clicks={click_count}, '
                            f'blocked={len(excluded_centers)}'
                        )
                    else:
                        logger.info(f'All completed production harvested: clicks={click_count}')
                    self.last_discarded = discarded_any
                    return True
                self.device.sleep(0.2)
                continue

            empty_since = None
            x1, y1, x2, y2 = complete.button
            center = ((x1 + x2) // 2, (y1 + y2) // 2)
            action = self.find_complete_action(complete)
            if (allow_reposition and action is None and 75 <= center[0] <= 365
                    and 200 <= center[1] <= 500
                    and left_overlay_pans < 2):
                # 建筑搜索留下的左侧展开菜单可能盖住“完成”旗帜下方
                # 的普通收获按钮。仅将地图移开遮挡区，再从新画面识别，
                # 不按旧位置盲点或把被挡住的按钮当成不存在。
                left_overlay_pans += 1
                logger.info('Move left-edge harvest action away from overlay')
                gestures.move(self.device, (640, 400), (820, 400), name='HARVEST_UNCOVER_LEFT_ACTION',
                              swipe=0.25, delay=0.4)
                excluded_centers.clear()
                marker_attempts.clear()
                action_attempts.clear()
                last_complete_center = None
                last_action_center = None
                continue
            if action is not None:
                ax1, ay1, ax2, ay2 = action.button
                action_x = (ax1 + ax2) // 2
                action_y = (ay1 + ay2) // 2
                if action_x >= 825 and action_y >= 570:
                    # Bottom navigation intercepts this action: an actual
                    # 造纸厂 run clicked 营造 128 times. Pan the map upward,
                    # then locate the banner and action again from new pixels.
                    if not allow_reposition or navigation_overlap_pans >= 2:
                        logger.warning(
                            'Harvest action remains covered by bottom navigation'
                        )
                        self.save_abnormal_screenshot('harvest_action_covered')
                        if skip_blocked:
                            excluded_centers.append(center)
                            if obstructed_centers is not None:
                                obstructed_centers.append(center)
                            continue
                        self.last_harvest_count = click_count
                        self.last_discarded = discarded_any
                        return False
                    navigation_overlap_pans += 1
                    gestures.move(self.device, (650, 470), (650, 310), name='HARVEST_UNCOVER_ACTION',
                                  swipe=0.25, delay=0.4)
                    excluded_centers.clear()
                    marker_attempts.clear()
                    action_attempts.clear()
                    last_complete_center = None
                    last_action_center = None
                    continue
                prior_actions = action_attempts if skip_blocked else (
                    [last_action_center] if last_action_center is not None else []
                )
                if attempts_near(prior_actions, center):
                    logger.warning(
                        f'Completed normal action unchanged after click: '
                        f'center={center}'
                    )
                    self.save_abnormal_screenshot('harvest_action_unchanged')
                    if skip_blocked:
                        excluded_centers.append(center)
                        continue
                    self.last_harvest_count = click_count
                    self.last_discarded = discarded_any
                    return False
                action_frame = self.device.image.copy() if skip_blocked or recover_production_panel else None
                if recover_production_panel:
                    last_tapped_marker = center
                    last_marker_frame = action_frame
                self.device.click(action)
                if skip_blocked:
                    action_attempts.append(center)
                click_count += 1
                last_action_center = center
                same_complete_count = 0
                last_complete_center = None
                self.device.sleep(0.5)
                self.device.screenshot()
                if self.is_discard_prompt():
                    if not self.resolve_warehouse_full(force=force):
                        if can_skip_failed_action(action_frame):
                            excluded_centers.append(center)
                            continue
                        self.last_harvest_count = click_count
                        self.last_discarded = discarded_any
                        return False
                    discarded_any = discarded_any or self.last_discarded
                    last_tapped_marker = None
                    last_marker_frame = None
                continue
            if (
                last_complete_center is not None
                and abs(center[0] - last_complete_center[0]) <= 20
                and abs(center[1] - last_complete_center[1]) <= 20
            ):
                same_complete_count += 1
            else:
                same_complete_count = 1
                last_complete_center = center
            prior_taps = attempts_near(marker_attempts, center) if skip_blocked else same_complete_count - 1
            if prior_taps >= 2:
                logger.warning(
                    f'Completed marker unchanged after repeated clicks: center={center}'
                )
                # 同一位置连续三次仍是“完成”时，盲目重复点击只会把整轮
                # 清场拖到 32 次上限。保留现场，交给下一轮重试。
                self.save_abnormal_screenshot('harvest_marker_unchanged')
                if skip_blocked:
                    excluded_centers.append(center)
                    continue
                self.last_harvest_count = click_count
                self.last_discarded = discarded_any
                return False

            logger.info(f'Harvest completed node {index + 1}/{limit}')
            target = complete
            self._harvest_click_serial += 1
            # Device 的防连点按按钮名统计。批量清场会在短时间内合法点击
            # 很多不同的完成牌，不能都共用 HARVEST_COMPLETE_DYNAMIC。
            target.name = f'HARVEST_COMPLETE_{self._harvest_click_serial}'
            if hasattr(self, '_remember_harvest_complete'):
                self._remember_harvest_complete(complete)
            if recover_production_panel:
                last_tapped_marker = center
                last_marker_frame = self.device.image.copy()
            self.device.click(target)
            if skip_blocked:
                marker_attempts.append(center)
            click_count += 1

            # 仓满提示出现时间很短，点击后快速检查。若没有仓满提示，
            # 外层循环重新识别当前位置；既能点击下一条，也能重试一次
            # 未生效的点击，始终不复用旧坐标。
            check_deadline = time.time() + 1.2
            saw_full_banner = False
            full_banner_frames = 0
            blocked_frame = None
            while time.time() < check_deadline:
                self.device.sleep(0.08)
                self.device.screenshot()
                force_button = self.find_warehouse_full()
                if getattr(self, '_warehouse_full_banner_visible', False):
                    saw_full_banner = True
                    full_banner_frames += 1
                    if (full_banner_frames <= 3 and force_button is None
                            and getattr(self, 'REOPEN_FORCE_ACTION_AFTER_PAN', False)):
                        # The banner can be visible before its buttons finish appearing.
                        blocked_frame = self.device.image
                if not force and (saw_full_banner or force_button is not None):
                    self.last_harvest_count = click_count
                    self.last_discarded = discarded_any
                    return not require_one
                if force_button is not None:
                    force_frame = self.device.image.copy() if skip_blocked else None
                    may_pan = False
                    if skip_blocked:
                        fx1, fy1, fx2, fy2 = force_button.button
                        may_pan = (fx1 + fx2) // 2 >= 825 and (fy1 + fy2) // 2 >= 520
                    if not self.resolve_warehouse_full(
                        force=force, force_button=force_button,
                    ):
                        if can_skip_failed_action(force_frame):
                            logger.info(f'Skip unresolved warehouse-full marker: center={center}')
                            excluded_centers.append(center)
                            if (obstructed_centers is not None
                                    and self.last_harvest_blocked_reason == 'warehouse_full_action_covered'):
                                obstructed_centers.append(center)
                            break
                        if self.last_harvest_blocked_reason == 'warehouse_full_no_discard':
                            logger.info('Skip remaining visible harvest: warehouse full, ads disabled')
                        else:
                            logger.warning('Warehouse full unresolved; stop visible harvest')
                        self.last_harvest_count = click_count
                        self.last_discarded = discarded_any
                        return False
                    discarded_any = discarded_any or self.last_discarded
                    last_tapped_marker = None
                    last_marker_frame = None
                    if may_pan:
                        excluded_centers.clear()
                        if obstructed_centers is not None:
                            obstructed_centers.clear()
                        marker_attempts.clear()
                        action_attempts.clear()
                        last_action_center = None
                    # 仓满弹窗会让完成旗产生视觉残留，清除旧位置缓存，等待下一轮真实截图识别。
                    same_complete_count = 0
                    last_complete_center = None
                    # 丢弃后已连续两帧确认弹窗消失并回到主地图，下一轮会重新截图。
                    self.device.sleep(0.2)
                    break
            else:
                if skip_blocked and saw_full_banner:
                    if blocked_frame is not None:
                        self.save_abnormal_screenshot('force_harvest_action_missing', interval=30, image=blocked_frame)
                    logger.info(f'Skip warehouse-full marker without a confirmed action: center={center}')
                    excluded_centers.append(center)
                    if obstructed_centers is not None:
                        obstructed_centers.append(center)

        self.device.screenshot()
        if scan_complete() is not None:
            logger.warning(
                f'Completed production remains after {limit} harvests'
            )
            self.save_abnormal_screenshot('harvest_limit_reached')
            self.last_harvest_count = click_count
            self.last_discarded = discarded_any
            return False
        self.last_harvest_count = click_count
        self.last_discarded = discarded_any
        return not require_one or click_count > 0

    def harvest_all_centered_building(self, force=True, limit=32):
        """兼容旧调用；识别范围现在是当前画面的全部可操作区域。"""
        return self.harvest_all_visible(force=force, limit=limit)

    def harvest_building(self, name, force=True):
        logger.hr(f'JIANGNAN HARVEST: {name}, force={force}', level=0)
        if not self.search_building(name):
            return False
        return self.harvest_centered_building(force=force)

    def harvest_all_building(
        self,
        name,
        force=True,
        limit=32,
        exact=False,
    ):
        logger.hr(
            f'JIANGNAN HARVEST ALL: {name}, force={force}',
            level=0,
        )
        if not self.search_building(name, exact=exact):
            return False
        return self.harvest_all_visible(
            force=force,
            limit=limit,
        )
