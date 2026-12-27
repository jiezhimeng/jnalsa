import re
import time
from datetime import datetime
from pathlib import Path

import cv2

from module.base.base import ModuleBase
from module.config.config import AzurLaneConfig
from module.exception import RequestHumanTakeover
from module.jiangnan.core.device import JiangnanDevice
from module.jiangnan.storage.retention import prune_abnormal_screenshots, prune_error_screenshots
from module.logger import logger


_ABNORMAL_SCREENSHOT_LAST = {}
_ABNORMAL_RETENTION_LAST = float('-inf')
_DIAGNOSTIC_POLICY_LOGGED = False


def _prune_diagnostic_screenshots():
    global _ABNORMAL_RETENTION_LAST, _DIAGNOSTIC_POLICY_LOGGED
    if not _DIAGNOSTIC_POLICY_LOGGED:
        logger.info('Jiangnan diagnostics policy v20261106: rolling 48h; '
                    'no screenshot count/size cap; default capture interval=0s')
        _DIAGNOSTIC_POLICY_LOGGED = True
    now = time.monotonic()
    if now - _ABNORMAL_RETENTION_LAST < 300:
        return
    _ABNORMAL_RETENTION_LAST = now
    root = Path(__file__).resolve().parents[3] / 'log'
    for folder, prune in (('screenshots', prune_abnormal_screenshots),
                          ('error', prune_error_screenshots)):
        removed, removed_bytes = prune(root / folder)
        if removed:
            logger.info(f'Rotated {removed} diagnostic screenshots older than 48h '
                        f'from {folder} ({removed_bytes // 1024 // 1024} MiB)')


class JiangnanBase(ModuleBase):

    def save_abnormal_screenshot(self, reason, interval=0, image=None):
        """保存当前诊断画面；默认不限频率，按拍摄时间滚动保留48小时。"""
        if image is None:
            image = getattr(self.device, 'image', None)
        if image is None:
            return None
        now = time.monotonic()
        if now - _ABNORMAL_SCREENSHOT_LAST.get(reason, float('-inf')) < interval:
            return None
        _ABNORMAL_SCREENSHOT_LAST[reason] = now
        try:
            captured_at = datetime.now()
            directory = (Path(__file__).resolve().parents[3] / 'log'
                         / 'screenshots' / captured_at.strftime('%Y-%m-%d'))
            directory.mkdir(parents=True, exist_ok=True)
            safe_reason = re.sub(r'[^a-zA-Z0-9_-]', '_', str(reason))[:64]
            stem = f'{captured_at:%H%M%S_%f}_{safe_reason}'
            # device.image 是 RGB；OpenCV 写文件前转换为 BGR。
            encoded_ok, encoded = cv2.imencode(
                '.png', cv2.cvtColor(image, cv2.COLOR_RGB2BGR),
                [cv2.IMWRITE_PNG_COMPRESSION, 3],
            )
            if not encoded_ok:
                return None
            # Windows can return the same timestamp for consecutive frames.
            # Exclusive creation also prevents another writer overwriting one.
            for sequence in range(1000):
                suffix = f'_{sequence}' if sequence else ''
                path = directory / f'{stem}{suffix}.png'
                try:
                    with path.open('xb') as stream:
                        stream.write(encoded.tobytes())
                    break
                except FileExistsError:
                    continue
            else:
                raise OSError('Too many diagnostic screenshots at the same timestamp')
            logger.warning(f'Abnormal screenshot saved: {path}')
            _prune_diagnostic_screenshots()
            return path
        except (OSError, ValueError, cv2.error) as exc:
            logger.warning(f'Unable to save abnormal screenshot ({reason}): {exc}')
            return None

    def app_is_running_recoverable(self):
        """Recover the connection; MuMu may only reconnect, never restart."""
        try:
            return self.device.app_is_running()
        except RequestHumanTakeover as error:
            if getattr(self, '_jiangnan_emulator_recovery_active', False):
                raise
            if getattr(self.device, 'is_mumu_family', False):
                logger.warning('MuMu restart is disabled; attempt ADB reconnect only')
                self._jiangnan_emulator_recovery_active = True
                try:
                    self.device.adb_reconnect()
                    return self.device.app_is_running()
                finally:
                    self._jiangnan_emulator_recovery_active = False
            self._jiangnan_emulator_recovery_active = True
            try:
                logger.error(
                    f'Jiangnan device connection lost: {error}; '
                    'restart emulator (up to 3 internal attempts)'
                )
                for attempt in range(1, 4):
                    logger.info(f'Jiangnan emulator recovery attempt {attempt}/3')
                    try:
                        if not self.device.emulator_start():
                            continue
                        running = self.device.app_is_running()
                        if not running:
                            self.device.app_start()
                            self.device.sleep(3)
                            running = self.device.app_is_running()
                        if not running:
                            continue
                        logger.info('Jiangnan emulator connection recovered, app_running=True')
                        return True
                    except RequestHumanTakeover as retry_error:
                        logger.warning(f'Jiangnan emulator recovery attempt failed: {retry_error}')
                raise RequestHumanTakeover('Jiangnan emulator recovery failed after 3 attempts')
            finally:
                self._jiangnan_emulator_recovery_active = False

    def __init__(self, config, device=None, task=None):
        """
        Jiangnan 专用初始化。

        与 ModuleBase 的主要区别：
        默认创建 JiangnanDevice，而不是原版 Device。
        """

        # 配置名称，例如 'alas'
        if isinstance(config, str):
            config = AzurLaneConfig(config, task=task)

        # 默认使用江南专用 Device
        if device is None:
            device = JiangnanDevice(config=config)

        # 如果开发时传入 serial
        elif isinstance(device, str):
            config.override(Emulator_Serial=device)
            device = JiangnanDevice(config=config)

        # config 和 device 已经初始化，
        # 所以这里 task=None，避免重复 init_task
        super().__init__(
            config=config,
            device=device,
            task=None
        )
        _prune_diagnostic_screenshots()

    def app_check(self):
        """
        检查江南百景图是否正在前台。
        """
        logger.hr('JIANGNAN APP CHECK')

        running = self.app_is_running_recoverable()
        logger.attr('JiangnanRunning', running)

        return running

    def screenshot_test(self, filename='jiangnan_test.png'):
        """
        截取一张当前游戏画面并保存。
        """
        logger.hr('JIANGNAN SCREENSHOT')

        image = self.device.screenshot()

        logger.attr('ImageShape', image.shape)

        self.device.image_save(filename)

        logger.info(f'Screenshot saved: {filename}')

        return image
