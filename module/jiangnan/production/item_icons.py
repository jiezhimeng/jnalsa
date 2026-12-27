"""Read production sprites independently of the quantity and duration OCR."""
from module.jiangnan.recognition.item_match import identify, rank, CARGO


def product_at(image, slot, names, cost_top, factory=False):
    x = 375 if factory else 390
    if slot in (2, 4):
        x += 385 if factory else 380
    y = cost_top - 68 if factory else cost_top - 66
    sizes = (85, 87, 86) if factory else (96, 95, 97, 92, 90)
    region = image[max(0, y-63):y+63, x-58:x+58]
    hit = identify(region, (('cargo', name) for name in names), sizes, minimum=.73)
    return hit.name if hit else None


def material_hits(row, names):
    """Only return strong, spatially distinct matches within this recipe."""
    aliases = {'名贵珍珠': 'commerialpear', '金箔': 'icon118'}
    keys = [('bag', aliases[n]) if n in aliases else
            ('item' if n in ('花瓣', '雕版', '铜钱', '工人') else 'cargo', n) for n in names]
    hits = rank(row, keys, (42, 41, 43, 40), background=165)
    labels = {value: key for key, value in aliases.items()}
    hits = [h._replace(name=labels.get(h.name, h.name)) for h in hits]
    result = sorted((h for h in hits if h.score >= .73), key=lambda h: h.box[0])
    if any(a.box[2] > b.box[0] for a, b in zip(result, result[1:])):
        return []
    return result


def material_columns(row, names, areas, left):
    """Bind each cost to the next number. A missing number cannot shift its neighbor."""
    found = {}
    for hit in material_hits(row, names):
        indices = [i for i, area in enumerate(areas)
                   if -5 <= area[0] - left - hit.box[2] <= 23]
        if len(indices) != 1 or indices[0] in found:
            return {}
        found[indices[0]] = hit.name
    return found


def shortage_items(image, names):
    """Anchor both OCR crops on the same cargo sprite inside the dialog."""
    region = image[162:271, 330:1080]
    hits = rank(region, [('cargo', n) for n in names if n in CARGO], (120, 119, 121))
    found = []
    for hit in hits:
        if hit.score < .78:
            break
        center = 330 + (hit.box[0]+hit.box[2])//2
        if not any(abs(center-x) < 90 for x, _ in found):
            found.append((center, hit.name))
    return sorted(found)


def recipe_values(row, resources, prefix, suffix, external=()):
    """Bind each number to its own icon before reading the cost row."""
    from module.jiangnan.recognition import text

    leading = ['工人', '铜钱'][:prefix]
    trailing = list(external) + (['金箔'] if suffix else [])
    hits = material_hits(row, leading + list(resources) + trailing)
    names = [hit.name for hit in hits]
    if names[:prefix] != leading or len(hits) <= prefix+len(trailing):
        return []
    end = len(names)-len(trailing)
    if names[end:] != trailing or set(names[prefix:end]) != set(resources[:end-prefix]):
        return []
    lines = []
    for i, hit in enumerate(hits):
        x = hit.box[2]
        right = hits[i+1].box[0] if i+1 < len(hits) else min(row.shape[1], x+100)
        if not 12 <= right-x <= 110:
            return []
        lines.append(row[7:46, x:right])
    numbers = {}
    for name, (value, confidence) in zip(names, text.read_scored(lines)):
        if not value.isdecimal() or confidence < .90:
            return []
        numbers[name] = int(value)
    return [numbers[n] for n in leading+list(resources[:end-prefix])+(['金箔'] if suffix else [])]
