"""OCR classes used exclusively by Jiangnan automation.

PP-OCRv6 is given the original RGB crop.  The threshold/letter arguments are
kept for source compatibility with the old ALAS OCR classes, but Jiangnan no
longer turns text into a binary mask before recognition.
"""

import time

import cv2

from module.base.button import Button
from module.jiangnan.recognition import text
from module.base.utils import crop, float2str
from module.logger import logger
from module.ocr.ocr import Digit as LegacyDigit
from module.ocr.ocr import Ocr as LegacyOcr


def read_confirmed_digits(image, area, *, minimum=None):
    """Require the same full number from original and padded, enlarged crops."""
    original = crop(image, area)
    if original is None or original.size == 0:
        return None
    # Padding keeps edge digits away from the recognition crop boundary.
    enlarged = cv2.resize(original, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    enlarged = cv2.copyMakeBorder(enlarged, 10, 10, 18, 18, cv2.BORDER_REPLICATE)
    if minimum is None:
        values = text.read_consensus([original, enlarged], cand_alphabet='0123456789')
    else:
        values = [value for value, _ in text.read_lines([original, enlarged], minimum=minimum)]
    valid = [int(value) for value in values if str(value).isdigit()]
    if len(valid) == 2 and valid[0] == valid[1]:
        return valid[0]
    logger.warning(f'Digit confirmation disagreed: {values}')
    return None


class _DirectPPOcrMixin:
    """Run recognition once on untouched crops, bypassing legacy preprocessing."""

    def ocr(self, image, direct_ocr=False):
        start_time = time.time()
        if direct_ocr:
            image_list = list(image)
        else:
            image_list = [crop(image, area) for area in self.buttons]

        result_list = text.read_raw(image_list, self.alphabet)
        result_list = [self.after_process(str(result)) for result in result_list]

        if len(self.buttons) == 1:
            result_list = result_list[0]
        if self.SHOW_LOG:
            logger.attr(
                name='%s %ss' % (
                    self.name,
                    float2str(time.time() - start_time),
                ),
                text=str(result_list),
            )
        return result_list


class Ocr(_DirectPPOcrMixin, LegacyOcr):
    """Direct PP-OCRv6 medium text recognition."""

    @property
    def cnocr(self):
        return text.PPOCR_V6_CASCADE


class RegionOcr(Ocr):
    """Read one named region without duplicating the OCR button setup."""

    def __init__(self, area, name, *, lang='cnocr', alphabet=None):
        super().__init__(
            buttons=Button(area=area, color=(), button=area, name=name),
            lang=lang, alphabet=alphabet, name=name,
        )


class Digit(_DirectPPOcrMixin, LegacyDigit):
    """Direct PP-OCRv6 medium digit recognition."""

    @property
    def cnocr(self):
        return text.PPOCR_V6_CASCADE

    def after_process(self, result):
        """Keep an unreadable crop distinct from a real on-screen zero."""
        result = str(result).replace('I', '1').replace('D', '0')
        result = result.replace('S', '5').replace('B', '8')
        # Mixed output or a signed error sentinel is not a stock count.
        return int(result) if result.isascii() and result.isdecimal() else -1
