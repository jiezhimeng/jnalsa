"""Geometry-only direct opens."""
import cv2

from module.jiangnan.recognition.foundation_locator import locate_foundation


def _button(parcel, arrow, offset, excluded, footprint=None, ridge=False):
    from module.base.button import Button
    x, y = parcel.point
    target = Button(area=(), color=(), button=(x-3, y-3, x+3, y+3),
                    name='FOUNDATION_PARCEL_DYNAMIC')
    target.parcel_context = (parcel, arrow, offset, excluded)
    target.parcel_footprint = footprint
    target.parcel_ridge = ridge
    return target


def refresh(frame, previous):
    """Refit before a retry. A stale point must never bypass overlay checks."""
    if getattr(previous, 'plot_context', None) is not None:
        return plot_button(frame, previous.name, *previous.plot_context)
    old, arrow, offset, excluded = previous.parcel_context
    footprint = getattr(previous, 'parcel_footprint', None)
    ridge = getattr(previous, "parcel_ridge", False)
    context = getattr(previous, 'book_context', None)
    if context is not None:
        from .foundation_book import project
        current = project(frame, context, excluded)
    else:
        current = locate_foundation(frame, arrow, offset=offset, excluded=excluded, footprint=footprint, ridge=ridge)
    if current is None or any(abs(a-b) > 10 for p, q in zip(old.polygon, current.polygon)
                              for a, b in zip(p, q)):
        return None
    target = _button(current, arrow, offset, excluded, footprint, ridge)
    target.book_context = context
    return target


def plot_button(frame, name, center, size, neighbors, bounds):
    from module.base.button import Button
    from module.jiangnan.recognition.foundation_locator import projected_plot
    neighbors = tuple(neighbors)
    point = projected_plot(frame, center, size, neighbors, bounds)
    if point is None:
        return None
    x, y = point
    button = Button(area=(), color=(), button=(x-3, y-3, x+3, y+3), name=name)
    button.plot_context = (center, size, neighbors, bounds)
    button.plot_frame = frame
    return button


def tap_plot(owner, target, selector):
    """The selector can close onto a transient panel or a moving camera."""
    before = owner.device.image
    owner.device.click(target)
    if selector:
        owner.device.sleep(.12)
        owner.device.screenshot()
        if owner._map_view_unchanged(before, owner.device.image):
            second = refresh(owner.device.image, target)
            if second is not None:
                owner.device.click(second)


def _settled_selection(owner, expected, logger):
    """Wait only at the destination, never at intermediate selector stops."""
    previous = owner.device.image
    steady = 0
    for attempt in range(1, 9):
        owner.device.sleep(.18)
        owner.device.screenshot()
        frame = owner.device.image
        # Registration alone tolerates fading glyphs. Check the ground below
        # the bouncing arrow too, allowing isolated walkers and harvest flags.
        delta = cv2.absdiff(previous[305:515, 345:935], frame[305:515, 345:935])
        gray = cv2.cvtColor(delta, cv2.COLOR_RGB2GRAY)
        changed = cv2.countNonZero(cv2.inRange(gray, 13, 255))
        if changed < .035 * gray.size and owner._map_view_unchanged(previous, frame):
            steady += 1
        else:
            steady = 0
        previous = frame
        if steady < 2:
            continue
        actual = owner._farm_navigation_index(owner._find_navigation_buttons())
        if actual == expected:
            arrow = owner.find_building_search_arrow(allow_retained=False, report_missing=False)
            if arrow is not None:
                logger.info(f'Foundation map settled: {expected}, samples={attempt + 1}')
                return arrow
        elif actual is not None:
            break
    logger.warning(f'Foundation map or selector not confirmed: {expected}, skip observation')
    return None


def resolve(owner, logger, *, offset=None, excluded=(), footprint=None, alternate_sizes=None):
    """Never fall back to an icon or the landmark on an uncertain frame."""

    pending = getattr(owner, '_pending_foundation_index', None)
    switched = isinstance(pending, tuple) and offset is None and not excluded
    if switched:
        arrow = _settled_selection(owner, pending, logger)
        if arrow is not None:
            owner._pending_foundation_index = None
    else:
        arrow = owner.find_building_search_arrow(report_missing=False)
    if arrow is None:
        # No live arrow or retained anchor on an unchanged map.
        return None
    # The search arrow appears before the white selection flash fades.
    # Only refit on a live arrow on the same axis. Never transfer an
    # offset or an exclusion mask to another camera position.
    sizes = (footprint, alternate_sizes) if alternate_sizes else (footprint,)
    ridge = getattr(owner, "facility", None) == "徽墨作坊"
    frame = owner.device.image
    for attempt in range(3):
        if attempt:
            owner.device.sleep(.25)
            owner.device.screenshot()
            current = owner.find_building_search_arrow(allow_retained=False, report_missing=False)
            if (current is None or abs(current[0] - arrow[0]) > 3
                    or current[2:] != arrow[2:] or abs(current[1] - arrow[1]) > 45
                    or not owner._map_view_unchanged(frame, owner.device.image)):
                if switched:
                    logger.warning('Foundation map changed during retry, skip observation')
                    return None
                break
            frame, arrow = owner.device.image, current
        for footprint in sizes:
            parcel = locate_foundation(frame, arrow, offset=offset, excluded=excluded, footprint=footprint, ridge=ridge)
            if parcel is not None and alternate_sizes and footprint is None:
                # A confident fit to an adjacent parcel is still the wrong
                # target when its dimensions contradict the search result.
                poly = parcel.polygon
                size = tuple(round(abs(poly[k][0] - poly[k+1][0]) / 80.8) for k in (0, 1))
                if size != alternate_sizes and size not in alternate_sizes:
                    parcel = None
            if parcel is not None:
                break
        if parcel is not None:
            if attempt:
                logger.info(f'Foundation geometry confirmed after settling: {arrow}')
            break
    context = None
    try:
        from .foundation_book import observe
        override = observe(owner, frame, arrow, offset, excluded, parcel)
        if override:
            parcel, context = override
            logger.info('Foundation: matched annotated layout' if parcel else 'Foundation: no safe selected tile')
    except Exception as exc:
        logger.warning(f'Foundation annotation unavailable: {exc}')
    if parcel is None:
        session = getattr(owner, '_building_search_session', None)
        if session is not None:
            session.clear()
        logger.warning(f'Foundation geometry: no safe parcel at {arrow}, sizes={sizes}')
        save = getattr(owner, 'save_abnormal_screenshot', None)
        if save:
            save('foundation_no_safe_parcel', interval=60, image=frame)
        return None
    target = _button(parcel, arrow, offset, excluded, footprint, ridge)
    target.book_context = context
    owner.device.screenshot()
    if not owner._map_view_unchanged(frame, owner.device.image):
        return None
    target = refresh(owner.device.image, target)
    logger.info(f'Foundation geometry: parcel={parcel}, confirmed={target is not None}')
    return target
