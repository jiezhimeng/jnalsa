"""Shared source floors for the plan and the final in-game stock check."""


def emergency_floor(defaults, source, destination, item, projected, normal, emergency=False):
    """Release the default buffer for the lowest stock range.

    Both sides must use progressive defaults. Never modify an explicit rule,
    pooled specialty, high-phase reserve or unknown destination.
    """
    src = (defaults or {}).get(source, {}).get(item)
    dst = (defaults or {}).get(destination, {}).get(item)
    if not src or not dst or normal != src[1] or projected < 0 or not emergency:
        return normal
    from module.jiangnan.core.resource import WAREHOUSE_RESOURCES
    return src[0] if item in WAREHOUSE_RESOURCES else normal


def allocation_limits(config):
    from module.jiangnan.support.task_tiers import configured_limits
    data = getattr(config, 'data', {})
    if isinstance(data, dict) and 'JiangnanTaskTiers' in data:
        return configured_limits(data['JiangnanTaskTiers'].get('ProductionBands', {}))
    return None


def refill_steps(stock, target, capacity, limits):
    """Split demand at the first reachable integer in each higher range."""
    if limits and capacity:
        low, high = limits
        boundaries = ((low * capacity + 99) // 100, high * capacity // 100 + 1, target)
    else:
        boundaries = (target,)
    for band, boundary in enumerate(boundaries, 1):
        end = min(target, boundary)
        if stock < end:
            yield band, stock, end - stock
            stock = end
