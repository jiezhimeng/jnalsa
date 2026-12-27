"""Identify the fee beside the drum button independently of account balances."""
from module.jiangnan.recognition.item_match import identify


CURRENCY_AREA = (970, 576, 1008, 610)
COIN_AMOUNT_AREA = (999, 578, 1060, 609)


def drum_cost_currency(image, area=CURRENCY_AREA):
    if image is None:
        return None
    x1, y1, x2, y2 = area
    currencies = {'补天石': 'gem', '铜钱': 'coin'}
    hit = identify(image[y1:y2, x1:x2], [('item', n) for n in currencies],
                   (30,), minimum=.86, margin=.12, background=170)
    return currencies[hit.name] if hit else None
